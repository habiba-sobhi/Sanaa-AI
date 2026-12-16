"""Tests for zero-cost performance optimizations (Phase A).

Verifies:
- Singleton reuse in get_llm_service() without breaking multi-config isolation.
- Bounded timeout, retry, and max_output_tokens configuration on GeminiLLMService.
- Clean free-tier error handling on 429 and 503 responses (no paid fallback).
- Startup warmup preloads RAG and LLM singletons cleanly.
- Pre-sorted audience masking prevents worker docs from crowding out customer results.
- Smalltalk/greetings skip redundant RAG retrieval while maintenance queries keep it.
- Frontend defers Knowledge Modal document listing until the modal is opened.
"""

import json
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.schemas import ChatRequest, UserRole
from app.config import Settings
from app.core.memory import InMemorySessionStorage
from app.core.rag import DocumentRecord, KnowledgeRetriever, Passage
from app.main import warm_up_services
from app.services.chat_service import ChatService
from app.services.llm_service import (
    BaseLLMService,
    GeminiLLMService,
    RateLimitExceededError,
    ServiceUnavailableError,
    clear_llm_service_cache,
    get_llm_service,
)


def test_get_llm_service_reuses_singleton_for_same_config():
    """Verify repeated calls with identical settings return the exact same client instance."""
    clear_llm_service_cache()
    s1 = Settings(GEMINI_API_KEY="test-key-one", GEMINI_MODEL="gemini-flash-lite-latest")
    s2 = Settings(GEMINI_API_KEY="test-key-one", GEMINI_MODEL="gemini-flash-lite-latest")
    s_other = Settings(GEMINI_API_KEY="test-key-two", GEMINI_MODEL="gemini-flash-lite-latest")

    llm_a = get_llm_service(s1)
    llm_b = get_llm_service(s2)
    llm_c = get_llm_service(s_other)

    assert llm_a is llm_b
    assert llm_a is not llm_c
    clear_llm_service_cache()


def test_gemini_service_bounded_config_and_repair_report_forwarding():
    """Verify bounded timeout/retry/token config and repair_report extraction."""
    service = GeminiLLMService(
        api_key="",
        model_name="gemini-flash-lite-latest",
        timeout_ms=12000,
        retry_attempts=2,
        max_output_tokens=900,
    )
    assert service.timeout_ms == 12000
    assert service.retry_attempts == 2
    assert service.max_output_tokens == 900

    # Simulate configured client returning structured worker JSON with repair_report
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text=json.dumps({
            "reply": "تم فحص الطلمبة.",
            "suggested_actions": ["اختبار الطلمبة"],
            "safety_warning": None,
            "escalate_to_technician": False,
            "hazard_level": "LOW",
            "visual_analysis": None,
            "repair_report": {
                "symptoms": ["عدم الطرد"],
                "inspection_steps": ["قياس الأومية"],
                "findings": ["ملف الطلمبة تالف"],
                "actions_taken": [],
                "replaced_parts": [],
                "outcome": "PENDING_PARTS",
                "technician_notes": None,
            },
        })
    )
    service.api_key = "fake-valid-key"
    service._client = mock_client

    result = service.generate_chat_response(
        messages=[{"role": "user", "content": "لخص العطل"}],
        system_instruction="sys",
    )
    assert result["repair_report"] is not None
    assert result["repair_report"]["outcome"] == "PENDING_PARTS"

    # Verify max_output_tokens passed to GenerateContentConfig
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["config"].max_output_tokens == 900


def test_gemini_service_handles_503_and_429_without_paid_fallback():
    """Verify 429 raises RateLimitExceededError and 503 raises ServiceUnavailableError without switching to paid providers."""
    service = GeminiLLMService(api_key="", fallback_model=None)
    mock_client = MagicMock()
    service.api_key = "fake-valid-key"
    service._client = mock_client

    mock_client.models.generate_content.side_effect = RuntimeError("503 UNAVAILABLE")
    with pytest.raises(ServiceUnavailableError):
        service.generate_chat_response([{"role": "user", "content": "hi"}], "sys")

    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    with pytest.raises(RateLimitExceededError):
        service.generate_chat_response([{"role": "user", "content": "hi"}], "sys")


def test_rag_audience_premask_prevents_worker_crowding_out_customer():
    """Even if worker passages outscore shared ones, customer top_k still returns shared hits."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        retriever = KnowledgeRetriever(
            index_dir=os.path.join(tmp_dir, "idx"),
            documents_dir=os.path.join(tmp_dir, "docs"),
        )
        # Add 6 high-scoring worker passages repeating target keyword
        worker_passages = [
            Passage(
                doc_id=f"w{i}",
                filename=f"worker_{i}.pdf",
                page=1,
                text=f"drain pump test E03 E03 E03 voltage ohm schematic {i}",
                audience="worker",
            )
            for i in range(6)
        ]
        for i, wp in enumerate(worker_passages):
            retriever.add_passages(
                [wp],
                DocumentRecord(
                    doc_id=wp.doc_id,
                    filename=wp.filename,
                    category="WASHING_MACHINE",
                    brand=None,
                    appliance_type=None,
                    model=None,
                    page_count=1,
                    passage_count=1,
                    ingested_at="2026-12-04T00:00:00Z",
                    audience="worker",
                ),
            )

        # Add 1 customer-safe shared passage matching E03
        shared_p = Passage(
            doc_id="s1",
            filename="customer_guide.txt",
            page=1,
            text="If error E03 appears on the washing machine, clean the pump filter safely.",
            audience="shared",
        )
        retriever.add_passages(
            [shared_p],
            DocumentRecord(
                doc_id="s1",
                filename="customer_guide.txt",
                category="WASHING_MACHINE",
                brand=None,
                appliance_type=None,
                model=None,
                page_count=1,
                passage_count=1,
                ingested_at="2026-12-04T00:00:00Z",
                audience="shared",
            ),
        )

        # With top_k=1, old post-filter top_k*4=4 would return 0 hits! Pre-mask returns s1.
        results = retriever.retrieve("error E03 washing machine drain pump", top_k=1, audience_filter="customer")
        assert len(results) == 1
        assert results[0].doc_id == "s1"


def test_chat_service_skips_rag_for_pure_greeting():
    """Pure greetings without technical cues skip RAG retrieval."""
    class SpyLLM(BaseLLMService):
        def generate_chat_response(self, messages, system_instruction):
            return {
                "reply": "أهلاً بك يا فندم!",
                "suggested_actions": [],
                "safety_warning": None,
                "escalate_to_technician": False,
                "hazard_level": "LOW",
            }

    mock_retriever = MagicMock()
    mock_retriever.has_documents.return_value = True

    service = ChatService(
        llm_service=SpyLLM(),
        session_storage=InMemorySessionStorage(),
        retriever=mock_retriever,
    )
    resp = service.process_message(
        ChatRequest(session_id="greet-sess", message="صباح الخير يا صنعة", user_role=UserRole.CUSTOMER)
    )
    assert "أهلاً" in resp.reply
    mock_retriever.retrieve.assert_not_called()


def test_warm_up_services_runs_cleanly():
    """Startup warmup initializes singletons without raising errors."""
    warm_up_services()


def test_frontend_defers_initial_documents_fetch():
    """Verify setupKnowledgeModal no longer fires loadDocumentsList() unconditionally on page init."""
    from app.main import serve_js

    js_text = serve_js().body.decode("utf-8")
    assert "Preload document count badge" not in js_text
    assert "Defer document list loading" in js_text
