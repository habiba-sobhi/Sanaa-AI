"""Reliability and Graceful Fallback Tests for Gemini LLM & ChatService."""

from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.schemas import BookingPathway, ChatRequest, HazardLevel, UserRole
from app.config import Settings
from app.core.memory import InMemorySessionStorage
from app.core.rag import DocumentIngester, DocumentRecord, KnowledgeRetriever
from app.services.chat_service import ChatService
from app.services.llm_service import (
    BaseLLMService,
    GeminiLLMService,
    RateLimitExceededError,
    ServiceUnavailableError,
    clear_llm_service_cache,
    get_llm_service,
)


def _assert_no_raw_error_leakage(text: str) -> None:
    forbidden = [
        "503",
        "429",
        "500",
        "UNAVAILABLE",
        "RESOURCE_EXHAUSTED",
        "Traceback",
        "RateLimitExceededError",
        "ServiceUnavailableError",
        "الخادم المجاني",
        "15 طلب/دقيقة",
        "10 ثوانٍ",
    ]
    for token in forbidden:
        assert token not in text, f"Raw/technical token '{token}' leaked to user reply: {text}"


def test_gemini_503_triggers_single_free_fallback_model_and_succeeds():
    """On transient 503 from primary model, a single Free Tier fallback attempt succeeds."""
    service = GeminiLLMService(
        api_key="",
        model_name="gemini-flash-lite-latest",
        fallback_model="gemini-3.1-flash-lite",
    )
    mock_client = MagicMock()
    service.api_key = "fake-valid-key"
    service._client = mock_client

    calls = []

    def side_effect(model, contents, config):
        calls.append(model)
        if model == "gemini-flash-lite-latest":
            raise RuntimeError("503 UNAVAILABLE. high demand")
        return SimpleNamespace(text='{"reply": "تم الرد بنجاح", "suggested_actions": [], "hazard_level": "LOW"}')

    mock_client.models.generate_content.side_effect = side_effect

    res = service.generate_chat_response([{"role": "user", "content": "الغسالة مش بتعصر"}], "sys")
    assert calls == ["gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
    assert res["reply"] == "تم الرد بنجاح"


def test_gemini_429_does_not_call_fallback_model_and_sanitizes_error():
    """429 quota errors must not trigger fallback model calls or leak status codes."""
    service = GeminiLLMService(
        api_key="",
        model_name="gemini-flash-lite-latest",
        fallback_model="gemini-3.1-flash-lite",
    )
    mock_client = MagicMock()
    service.api_key = "fake-valid-key"
    service._client = mock_client
    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED quota")

    with pytest.raises(RateLimitExceededError) as exc_info:
        service.generate_chat_response([{"role": "user", "content": "hi"}], "sys")

    assert mock_client.models.generate_content.call_count == 1
    _assert_no_raw_error_leakage(str(exc_info.value))


def test_gemini_timeout_connection_failure_and_retry_exhaustion():
    """Timeout, connection failures, and 503 retry exhaustion raise ServiceUnavailableError cleanly."""
    for err in [
        TimeoutError("Request timed out after 12000ms"),
        ConnectionError("Connection reset by peer"),
        RuntimeError("503 UNAVAILABLE"),
    ]:
        service = GeminiLLMService(
            api_key="",
            model_name="gemini-flash-lite-latest",
            fallback_model="gemini-3.1-flash-lite",
        )
        mock_client = MagicMock()
        service.api_key = "fake-valid-key"
        service._client = mock_client
        mock_client.models.generate_content.side_effect = err

        with pytest.raises(ServiceUnavailableError) as exc_info:
            service.generate_chat_response([{"role": "user", "content": "test"}], "sys")

        # Tried primary + 1 free fallback = 2 calls
        assert mock_client.models.generate_content.call_count == 2
        _assert_no_raw_error_leakage(str(exc_info.value))


def test_chat_service_rag_fallback_when_gemini_unavailable():
    """When Gemini fails and relevant RAG docs exist, ChatService gives grounded manual answer with sources."""
    class FailingLLM(BaseLLMService):
        def generate_chat_response(self, messages, system_instruction):
            raise ServiceUnavailableError("upstream busy")

    with tempfile.TemporaryDirectory() as tmp_dir:
        retriever = KnowledgeRetriever(
            index_dir=os.path.join(tmp_dir, "idx"),
            documents_dir=os.path.join(tmp_dir, "docs"),
        )
        manual = (
            b"Toshiba Washing Machine Error E1 indicates a drainage blockage. "
            b"Disconnect power and clean the lower drain pump filter carefully."
        )
        passages = DocumentIngester.ingest_txt(
            manual,
            "toshiba_manual.txt",
            {"brand": "Toshiba", "category": "WASHING_MACHINE", "audience": "shared"},
        )
        from app.core.rag import DocumentRecord
        retriever.add_passages(
            passages,
            DocumentRecord(
                doc_id=passages[0].doc_id,
                filename="toshiba_manual.txt",
                category="WASHING_MACHINE",
                brand="Toshiba",
                appliance_type="Top Load",
                model=None,
                page_count=1,
                passage_count=len(passages),
                ingested_at="2026-12-04T00:00:00Z",
                audience="shared",
            ),
        )

        service = ChatService(
            llm_service=FailingLLM(),
            session_storage=InMemorySessionStorage(),
            retriever=retriever,
        )
        resp = service.process_message(
            ChatRequest(
                session_id="rag-fb-1",
                message="عندي غسالة توشيبا بتطلع كود E1 ومش بتصرف",
                user_role=UserRole.CUSTOMER,
            )
        )

        assert resp.reply
        assert "toshiba_manual.txt" in resp.reply
        assert len(resp.sources) == 1
        assert resp.sources[0]["document"] == "toshiba_manual.txt"
        _assert_no_raw_error_leakage(resp.reply)


def test_chat_service_clean_fallback_without_rag_and_preserves_safety():
    """Without RAG hits, fallback is concise/natural; emergencies and dangerous DIY still enforce safety."""
    class FailingLLM(BaseLLMService):
        def generate_chat_response(self, messages, system_instruction):
            raise RateLimitExceededError("quota hit")

    with tempfile.TemporaryDirectory() as tmp_dir:
        empty_retriever = KnowledgeRetriever(
            index_dir=os.path.join(tmp_dir, "idx"),
            documents_dir=os.path.join(tmp_dir, "docs"),
        )
        service = ChatService(
            llm_service=FailingLLM(),
            session_storage=InMemorySessionStorage(),
            retriever=empty_retriever,
        )

        # 1. Normal query with no RAG matches
        resp = service.process_message(
            ChatRequest(session_id="fb-no-rag", message="صباح الخير، ممكن تساعدني؟")
        )
        assert len(resp.reply) > 10
        assert resp.sources == []
        _assert_no_raw_error_leakage(resp.reply)

        # 2. High-risk DIY during LLM outage still preserves safety warning and escalation
        diy_resp = service.process_message(
            ChatRequest(session_id="fb-diy", message="إزاي أشحن فريون الثلاجة بنفسي؟")
        )
        assert diy_resp.hazard_level == HazardLevel.HIGH
        assert diy_resp.safety_warning is not None
        assert diy_resp.escalate_to_technician is True
        assert diy_resp.escalation_details.booking_pathway == BookingPathway.EMERGENCY_MAINTENANCE
        _assert_no_raw_error_leakage(diy_resp.reply)

        # 3. Critical emergency still bypasses LLM completely
        em_resp = service.process_message(
            ChatRequest(session_id="fb-em", message="شامم ريحة غاز قوية جداً جنب السخان")
        )
        assert em_resp.hazard_level == HazardLevel.CRITICAL
        assert em_resp.escalation_details.emergency_contacts.gas == "129"


def test_concurrent_singleton_llm_access():
    """Concurrent requests safely share the exact same cached LLM client singleton."""
    clear_llm_service_cache()
    s = Settings(GEMINI_API_KEY="concurrent-test-key", GEMINI_MODEL="gemini-flash-lite-latest")

    with ThreadPoolExecutor(max_workers=8) as pool:
        instances = list(pool.map(lambda _: get_llm_service(s), range(16)))

    first = instances[0]
    assert all(inst is first for inst in instances)
    clear_llm_service_cache()
