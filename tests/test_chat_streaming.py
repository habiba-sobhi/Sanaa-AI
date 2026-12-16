"""Tests for Phase 1 SSE Chat Streaming, Incremental JSON Extraction, and Retry Policy."""

import json
import os
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api.routes import chat_stream_endpoint
from app.api.schemas import ChatRequest, HazardLevel, UserRole
from app.config import Settings
from app.core.memory import InMemorySessionStorage
from app.core.rag import DocumentIngester, DocumentRecord, KnowledgeRetriever
from app.services.chat_service import ChatService
from app.services.llm_service import (
    BaseLLMService,
    GeminiLLMService,
    RateLimitExceededError,
    ServiceUnavailableError,
    StreamingJSONReplyExtractor,
)


def _parse_sse_frames(raw_frames: List[str]) -> List[Tuple[str, Dict[str, Any]]]:
    events = []
    for frame in raw_frames:
        event_name = "message"
        data_lines = []
        for line in frame.strip().splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_streaming_json_reply_extractor_incremental_arabic_and_escapes():
    """Extractor emits clean unescaped Arabic/Unicode reply deltas across arbitrary splits."""
    payload = (
        '{"reply": "أهلاً \\"صنعة\\"\\nالخطوة 1: افصل الفيشة \\u0627\\u0644\\u0622\\u0646 \\uD83D\\uDD27", '
        '"suggested_actions": ["فحص الفلتر"], '
        '"hazard_level": "LOW"}'
    )
    extractor = StreamingJSONReplyExtractor()
    deltas = []
    for i in range(0, len(payload), 3):
        delta = extractor.feed(payload[i : i + 3])
        if delta:
            deltas.append(delta)

    combined = "".join(deltas)
    assert combined == 'أهلاً "صنعة"\nالخطوة 1: افصل الفيشة الآن 🔧'
    assert "suggested_actions" not in combined
    assert "LOW" not in combined


def test_streaming_json_reply_extractor_when_reply_not_first_key():
    """Extractor skips earlier keys accurately and streams only `reply` string content."""
    payload = (
        '{"safety_warning": null, "metadata": {"nested": [1, 2, "a,b"]}, '
        '"reply": "افحص خرطوم الصرف", "escalate_to_technician": false}'
    )
    extractor = StreamingJSONReplyExtractor()
    deltas = [extractor.feed(ch) for ch in payload]
    assert "".join(deltas) == "افحص خرطوم الصرف"


def test_retry_policy_config_and_stream_fallback_behavior():
    """Primary uses bounded retry_attempts=2, skips 429 retry/fallback, and recovers 503 pre-delta."""
    cfg = Settings()
    assert cfg.GEMINI_RETRY_ATTEMPTS == 2
    assert cfg.GEMINI_MODEL == "gemini-flash-lite-latest"
    assert cfg.GEMINI_FALLBACK_MODEL == "gemini-3.1-flash-lite"

    # 1) Pre-delta 503 switches cleanly to free sibling fallback stream
    service = GeminiLLMService(
        api_key="",
        model_name="gemini-flash-lite-latest",
        retry_attempts=2,
        fallback_model="gemini-3.1-flash-lite",
    )
    mock_client = MagicMock()
    service.api_key = "fake-valid-key"
    service._client = mock_client

    called_models = []

    def stream_side_effect(model, contents, config):
        called_models.append(model)
        if model == "gemini-flash-lite-latest":
            raise RuntimeError("503 UNAVAILABLE")
        return iter(
            [
                SimpleNamespace(text='{"reply": "افحص '),
                SimpleNamespace(text='فلتر الطلمبة", "hazard_level": "LOW"}'),
            ]
        )

    mock_client.models.generate_content_stream.side_effect = stream_side_effect
    events = list(service.generate_chat_response_stream([{"role": "user", "content": "E03"}], "sys"))
    assert called_models == ["gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
    deltas = [v for k, v in events if k == "delta"]
    done = [v for k, v in events if k == "done"][0]
    assert "".join(deltas) == "افحص فلتر الطلمبة"
    assert done["reply"] == "افحص فلتر الطلمبة"

    # 2) 429 never invokes fallback model
    mock_client.models.generate_content_stream.reset_mock()
    mock_client.models.generate_content_stream.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    with pytest.raises(RateLimitExceededError):
        list(service.generate_chat_response_stream([{"role": "user", "content": "hi"}], "sys"))
    assert mock_client.models.generate_content_stream.call_count == 1

    # 3) Mid-stream failure AFTER delta never mixes sibling fallback stream
    def partial_crash(model, contents, config):
        yield SimpleNamespace(text='{"reply": "بداية ')
        raise RuntimeError("503 UNAVAILABLE mid-stream")

    mock_client.models.generate_content_stream.reset_mock()
    mock_client.models.generate_content_stream.side_effect = partial_crash
    emitted = []
    with pytest.raises(ServiceUnavailableError):
        for ev in service.generate_chat_response_stream([{"role": "user", "content": "E03"}], "sys"):
            emitted.append(ev)
    assert emitted == [("delta", "بداية ")]
    assert mock_client.models.generate_content_stream.call_count == 1

    # 4) Retry exhaustion (both primary and fallback 503 before first chunk) raises ServiceUnavailableError
    mock_client.models.generate_content_stream.reset_mock()
    mock_client.models.generate_content_stream.side_effect = RuntimeError("503 UNAVAILABLE")
    with pytest.raises(ServiceUnavailableError):
        list(service.generate_chat_response_stream([{"role": "user", "content": "E03"}], "sys"))
    assert mock_client.models.generate_content_stream.call_count == 2


class _FakeStreamingLLM(BaseLLMService):
    def __init__(self, chunks: Optional[List[str]] = None, parsed: Optional[Dict[str, Any]] = None, fail_midstream: bool = False):
        self.chunks = chunks or ["تم ", "فحص ", "العطل."]
        self.parsed = parsed or {
            "reply": "".join(self.chunks),
            "suggested_actions": ["تنظيف الفلتر"],
            "safety_warning": None,
            "escalate_to_technician": False,
            "hazard_level": "LOW",
            "visual_analysis": None,
            "repair_report": None,
        }
        self.fail_midstream = fail_midstream
        self.calls = 0

    def generate_chat_response(self, messages, system_instruction, image_bytes=None, image_mime_type=None):
        self.calls += 1
        return dict(self.parsed)

    def generate_chat_response_stream(self, messages, system_instruction, image_bytes=None, image_mime_type=None):
        self.calls += 1
        for chunk in self.chunks:
            yield ("delta", chunk)
            if self.fail_midstream:
                raise ServiceUnavailableError("mid-stream disconnect")
        yield ("done", dict(self.parsed))


def _empty_retriever(tmpdir: str) -> KnowledgeRetriever:
    return KnowledgeRetriever(
        index_dir=os.path.join(tmpdir, "idx"),
        documents_dir=os.path.join(tmpdir, "docs"),
    )


def _build_role_isolated_retriever(tmpdir: str) -> KnowledgeRetriever:
    retriever = _empty_retriever(tmpdir)

    cust_passages = DocumentIngester.ingest_txt(
        "كود E03 في الغسالة يعني مشكلة تصريف المياه وفحص فلتر الطلمبة الأمامي.".encode("utf-8"),
        "customer_washer_guide.txt",
        {"brand": "LG", "model": "F4V5", "category": "WASHING_MACHINE", "audience": "customer"},
    )
    retriever.add_passages(
        cust_passages,
        DocumentRecord(
            doc_id=cust_passages[0].doc_id,
            filename="customer_washer_guide.txt",
            category="WASHING_MACHINE",
            brand="LG",
            appliance_type="Front Load",
            model="F4V5",
            page_count=1,
            passage_count=len(cust_passages),
            ingested_at="2026-12-05T00:00:00Z",
            audience="customer",
        ),
    )

    work_passages = DocumentIngester.ingest_txt(
        "قياس مقاومة طلمبة التصريف بالملتيميتر: القيمة القياسية 180-220 أوم على كود E03.".encode("utf-8"),
        "worker_washer_service_manual.txt",
        {"brand": "LG", "model": "F4V5", "category": "WASHING_MACHINE", "audience": "worker"},
    )
    retriever.add_passages(
        work_passages,
        DocumentRecord(
            doc_id=work_passages[0].doc_id,
            filename="worker_washer_service_manual.txt",
            category="WASHING_MACHINE",
            brand="LG",
            appliance_type="Front Load",
            model="F4V5",
            page_count=1,
            passage_count=len(work_passages),
            ingested_at="2026-12-05T00:00:00Z",
            audience="worker",
        ),
    )
    return retriever


def test_chat_service_stream_roles_rag_isolation_and_single_history_save():
    """Customer and Worker roles preserve RAG audience isolation and persist history exactly once."""
    with tempfile.TemporaryDirectory() as tmpdir:
        retriever = _build_role_isolated_retriever(tmpdir)
        storage = InMemorySessionStorage(max_turns=6)

        # Customer turn
        cust_llm = _FakeStreamingLLM(chunks=["افصل الكهرباء ", "ونظف فلتر التصريف."])
        cust_service = ChatService(llm_service=cust_llm, session_storage=storage, retriever=retriever)
        cust_req = ChatRequest(
            session_id="stream-cust-1",
            message="الغسالة مش بتصرف الميه وبتطلع كود E03",
            user_role=UserRole.CUSTOMER,
        )
        cust_events = _parse_sse_frames(list(cust_service.stream_message(cust_req)))
        cust_deltas = [p["text"] for name, p in cust_events if name == "delta"]
        cust_done = [p for name, p in cust_events if name == "done"][0]

        assert cust_deltas == ["افصل الكهرباء ", "ونظف فلتر التصريف."]
        assert cust_done["user_role"] == "customer"
        assert [s["document"] for s in cust_done["sources"]] == ["customer_washer_guide.txt"]
        assert cust_done["repair_report"] is None
        cust_hist = storage.get_history("stream-cust-1")
        assert len(cust_hist) == 2
        assert cust_hist[0]["content"] == cust_req.message
        assert cust_hist[1]["content"] == "افصل الكهرباء ونظف فلتر التصريف."

        # Worker turn
        work_llm = _FakeStreamingLLM(
            chunks=["يا هندسة قس ", "مقاومة الطلمبة."],
            parsed={
                "reply": "يا هندسة قس مقاومة الطلمبة.",
                "suggested_actions": ["قياس 180-220 أوم"],
                "safety_warning": None,
                "escalate_to_technician": False,
                "hazard_level": "LOW",
                "repair_report": {
                    "symptoms": ["عدم تصريف المياه مع كود E03"],
                    "inspection_steps": ["فحص مقاومة الطلمبة"],
                    "findings": ["تلف طلمبة التصريف"],
                    "actions_taken": [],
                    "replaced_parts": [],
                    "outcome": "تحتاج استبدال طلمبة",
                    "technician_notes": None,
                },
            },
        )
        work_service = ChatService(llm_service=work_llm, session_storage=storage, retriever=retriever)
        work_req = ChatRequest(
            session_id="stream-work-1",
            message="كود E03 في الغسالة",
            user_role=UserRole.WORKER,
        )
        work_events = _parse_sse_frames(list(work_service.stream_message(work_req)))
        work_done = [p for name, p in work_events if name == "done"][0]
        assert work_done["user_role"] == "worker"
        assert "worker_washer_service_manual.txt" in [s["document"] for s in work_done["sources"]]
        assert work_done["repair_report"]["outcome"] == "تحتاج استبدال طلمبة"
        assert len(storage.get_history("stream-work-1")) == 2


def test_chat_service_stream_emergency_bypass_and_safety_sanitization():
    """Emergencies skip LLM; post-LLM SafetySanitizer still blocks dangerous instructions cleanly."""
    with tempfile.TemporaryDirectory() as tmpdir:
        retriever = _empty_retriever(tmpdir)
        storage = InMemorySessionStorage(max_turns=6)
        llm = _FakeStreamingLLM(chunks=["ممنوع: ", "لمس الأسلاك المكشوفة والكهرباء شغالة"])
        service = ChatService(llm_service=llm, session_storage=storage, retriever=retriever)

        # 1. Pre-LLM active gas emergency
        emerg_req = ChatRequest(
            session_id="emerg-stream",
            message="في ريحة غاز جامدة في المطبخ",
            user_role=UserRole.CUSTOMER,
        )
        emerg_events = _parse_sse_frames(list(service.stream_message(emerg_req)))
        assert llm.calls == 0
        emerg_done = [p for name, p in emerg_events if name == "done"][0]
        assert emerg_done["hazard_level"] == HazardLevel.CRITICAL.value
        assert emerg_done["escalation_details"]["life_threatening_emergency"] is True
        assert emerg_done["escalate_to_technician"] is False
        assert len(storage.get_history("emerg-stream")) == 2

        # 2. Post-LLM SafetySanitizer overrides dangerous LLM instruction before final done + history save
        unsafe_req = ChatRequest(
            session_id="unsafe-stream",
            message="الغسالة بتكهربني",
            user_role=UserRole.CUSTOMER,
        )
        unsafe_events = _parse_sse_frames(list(service.stream_message(unsafe_req)))
        unsafe_done = [p for name, p in unsafe_events if name == "done"][0]
        assert "حجب هذه الخطوة" in unsafe_done["reply"] or unsafe_done["safety_warning"]
        saved = storage.get_history("unsafe-stream")
        assert len(saved) == 2
        assert saved[1]["content"] == unsafe_done["reply"]


def test_chat_service_stream_abort_and_midstream_error_never_persist_partial_turn():
    """Cancelled or mid-stream failed streams must never write partial replies into session memory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        retriever = _empty_retriever(tmpdir)
        storage = InMemorySessionStorage(max_turns=6)

        # 1. Client abort after first chunk
        abort_flag = {"stopped": False}
        llm_ok = _FakeStreamingLLM(chunks=["الجزء الأول ", "الجزء الثاني"])
        service_ok = ChatService(llm_service=llm_ok, session_storage=storage, retriever=retriever)

        frames = []
        for frame in service_ok.stream_message(
            ChatRequest(session_id="abort-sess", message="مشكلة غسالة", user_role=UserRole.CUSTOMER),
            should_abort=lambda: abort_flag["stopped"],
        ):
            frames.append(frame)
            abort_flag["stopped"] = True

        parsed_abort = _parse_sse_frames(frames)
        assert [n for n, _ in parsed_abort] == ["delta"]
        assert storage.get_history("abort-sess") == []

        # 2. Mid-stream error after delta
        llm_crash = _FakeStreamingLLM(chunks=["بداية الرد "], fail_midstream=True)
        service_crash = ChatService(llm_service=llm_crash, session_storage=storage, retriever=retriever)
        crash_events = _parse_sse_frames(
            list(
                service_crash.stream_message(
                    ChatRequest(session_id="crash-sess", message="مشكلة تلاجة", user_role=UserRole.CUSTOMER)
                )
            )
        )
        assert [n for n, _ in crash_events] == ["delta", "error"]
        assert crash_events[1][1]["partial"] is True
        assert storage.get_history("crash-sess") == []


def test_chat_stream_endpoint_headers_and_production_auth_boundary():
    """SSE endpoint sets proper streaming headers and enforces identical auth boundary as /api/v1/chat."""
    with tempfile.TemporaryDirectory() as tmpdir:
        retriever = _empty_retriever(tmpdir)
        storage = InMemorySessionStorage(max_turns=6)
        service = ChatService(llm_service=_FakeStreamingLLM(), session_storage=storage, retriever=retriever)

        req = ChatRequest(session_id="route-sess", message="تحية طيبة", user_role=UserRole.CUSTOMER)
        resp = chat_stream_endpoint(
            request=req,
            service=service,
            settings=Settings(DEMO_MODE=True),
            x_backend_service_key=None,
            x_sanaa_user_role=None,
            x_sanaa_user_id=None,
        )
        assert resp.media_type == "text/event-stream; charset=utf-8"
        assert resp.headers.get("cache-control") == "no-cache"
        assert resp.headers.get("x-accel-buffering") == "no"

        # Production mode enforces trusted headers identically to /api/v1/chat
        prod_req = ChatRequest(session_id="route-prod-sess", message="عطل غسالة", user_role=UserRole.CUSTOMER)
        prod_resp = chat_stream_endpoint(
            request=prod_req,
            service=service,
            settings=Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY="secret-123"),
            x_backend_service_key="secret-123",
            x_sanaa_user_role="worker",
            x_sanaa_user_id="u1",
        )
        assert prod_resp.status_code == 200
        assert prod_req.user_role == UserRole.WORKER

        # Production mode rejects missing trusted service key
        with pytest.raises(HTTPException) as exc_info:
            chat_stream_endpoint(
                request=req,
                service=service,
                settings=Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY="secret-123"),
                x_backend_service_key=None,
                x_sanaa_user_role="customer",
                x_sanaa_user_id="u1",
            )
        assert exc_info.value.status_code == 401
