"""Tests for dual-role (Customer and Worker) architecture.

Phase 1: Schemas, configuration, and backward-compatibility tests.
"""

import os
import tempfile
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import chat_endpoint
from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    DocumentAudience,
    DocumentIngestResponse,
    DocumentMetadata,
    KnowledgeSearchRequest,
    RepairReport,
    UserRole,
)
from app.config import Settings
from app.core.prompts import (
    CUSTOMER_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    WORKER_SYSTEM_PROMPT,
    get_system_prompt,
)
from app.core.rag import DocumentRecord, KnowledgeRetriever, Passage
from app.services.chat_service import ChatService


def test_user_role_enum():
    """Verify UserRole enum values."""
    assert UserRole.CUSTOMER == "customer"
    assert UserRole.WORKER == "worker"
    assert UserRole("customer") == UserRole.CUSTOMER
    assert UserRole("worker") == UserRole.WORKER


def test_document_audience_enum():
    """Verify DocumentAudience enum values."""
    assert DocumentAudience.SHARED == "shared"
    assert DocumentAudience.CUSTOMER == "customer"
    assert DocumentAudience.WORKER == "worker"


def test_chat_request_default_role():
    """ChatRequest defaults to customer role if omitted."""
    req = ChatRequest(session_id="s1", message="الغسالة عطلانة")
    assert req.user_role == "customer"


def test_chat_request_explicit_worker_role():
    """ChatRequest accepts explicit worker role."""
    req = ChatRequest(session_id="s1", message="كود E02 على الغسالة", user_role="worker")
    assert req.user_role == "worker"


def test_chat_response_default_role_and_repair_report():
    """ChatResponse defaults user_role to customer and repair_report to None."""
    res = ChatResponse(
        session_id="s1",
        reply="أهلاً بك",
        language="ar",
    )
    assert res.user_role == "customer"
    assert res.repair_report is None


def test_repair_report_schema_and_serialization():
    """RepairReport stores structured technical observations without requiring invented fields."""
    report = RepairReport(
        symptoms=["صوت عالي عند العصر"],
        inspection_steps=["فحص سير الماتور", "تحريك الحلة باليد"],
        findings=["تآكل في رولمان البلي الداخلي"],
        actions_taken=["إبلاغ العميل بضرورة استبدال طقم البلي"],
        replaced_parts=[],
        outcome="PENDING_PARTS",
        technician_notes="يجب استخدام زرّاجين مخصصة عند فك الصليبة",
    )
    data = report.model_dump()
    assert data["symptoms"] == ["صوت عالي عند العصر"]
    assert data["outcome"] == "PENDING_PARTS"
    assert data["replaced_parts"] == []


def test_repair_report_optional_in_chat_response():
    """ChatResponse can embed a valid RepairReport for worker responses."""
    report = RepairReport(
        symptoms=["تسريب مياه"],
        findings=["تلف خرطوم الصرف"],
        outcome="RESOLVED",
    )
    res = ChatResponse(
        session_id="s1",
        reply="تم فحص التسريب",
        language="ar",
        user_role="worker",
        repair_report=report,
    )
    assert res.user_role == "worker"
    assert res.repair_report is not None
    assert res.repair_report.outcome == "RESOLVED"


def test_document_metadata_default_audience():
    """DocumentMetadata defaults audience to 'shared' for backward compatibility."""
    doc = DocumentMetadata(
        doc_id="abc123456789",
        filename="manual.pdf",
        page_count=10,
        passage_count=15,
        ingested_at="2026-11-13T00:00:00Z",
    )
    assert doc.audience == "shared"


def test_document_ingest_response_default_audience():
    """DocumentIngestResponse defaults audience to 'shared'."""
    resp = DocumentIngestResponse(
        doc_id="abc123456789",
        filename="manual.pdf",
        page_count=5,
        passage_count=8,
        message="OK",
    )
    assert resp.audience == "shared"


def test_knowledge_search_request_optional_audience():
    """KnowledgeSearchRequest accepts optional audience filter."""
    req_no_aud = KnowledgeSearchRequest(query="تسريب مياه")
    assert req_no_aud.audience is None

    req_worker = KnowledgeSearchRequest(query="تسريب مياه", audience="worker")
    assert req_worker.audience == "worker"


def test_settings_demo_mode_configuration():
    """Settings defaults DEMO_MODE to True for local development and contains backend key placeholder."""
    settings = Settings()
    assert settings.DEMO_MODE is True
    assert settings.BACKEND_SERVICE_KEY is None


def test_invalid_user_role_rejected():
    """ChatRequest rejects unknown or invalid role strings."""
    with pytest.raises(ValidationError):
        ChatRequest(session_id="s1", message="مرحبا", user_role="admin")

    with pytest.raises(ValidationError):
        ChatRequest(session_id="s1", message="مرحبا", user_role="superuser")

    with pytest.raises(ValidationError):
        ChatRequest(session_id="s1", message="مرحبا", user_role="")


def test_invalid_document_audience_rejected():
    """Document metadata and search requests reject invalid audience values."""
    with pytest.raises(ValidationError):
        DocumentMetadata(
            doc_id="abc123456789",
            filename="manual.pdf",
            page_count=10,
            passage_count=15,
            ingested_at="2026-11-13T00:00:00Z",
            audience="classified",
        )

    with pytest.raises(ValidationError):
        DocumentIngestResponse(
            doc_id="abc123456789",
            filename="manual.pdf",
            page_count=5,
            passage_count=8,
            message="OK",
            audience="top_secret",
        )

    with pytest.raises(ValidationError):
        KnowledgeSearchRequest(query="تسريب مياه", audience="everyone")


def test_get_system_prompt_customer():
    """get_system_prompt returns CUSTOMER_SYSTEM_PROMPT for UserRole.CUSTOMER and 'customer'."""
    prompt_enum = get_system_prompt(UserRole.CUSTOMER)
    prompt_str = get_system_prompt("customer")
    assert prompt_enum == CUSTOMER_SYSTEM_PROMPT
    assert prompt_str == CUSTOMER_SYSTEM_PROMPT
    assert SYSTEM_PROMPT == CUSTOMER_SYSTEM_PROMPT


def test_get_system_prompt_worker():
    """get_system_prompt returns WORKER_SYSTEM_PROMPT for UserRole.WORKER and 'worker'."""
    prompt_enum = get_system_prompt(UserRole.WORKER)
    prompt_str = get_system_prompt("worker")
    prompt_str_upper = get_system_prompt("WORKER ")
    assert prompt_enum == WORKER_SYSTEM_PROMPT
    assert prompt_str == WORKER_SYSTEM_PROMPT
    assert prompt_str_upper == WORKER_SYSTEM_PROMPT


def test_get_system_prompt_invalid_role_rejected():
    """get_system_prompt raises ValueError for invalid roles and does not fallback to worker."""
    with pytest.raises(ValueError, match="Invalid user role"):
        get_system_prompt("admin")

    with pytest.raises(ValueError, match="Invalid user role"):
        get_system_prompt("supervisor")

    with pytest.raises(ValueError, match="Invalid user role"):
        get_system_prompt("")

    with pytest.raises(ValueError, match="Invalid role type"):
        get_system_prompt(12345)


def test_customer_prompt_content_and_boundaries():
    """CUSTOMER_SYSTEM_PROMPT enforces customer clarity, safe checks, and technician escalation."""
    prompt = CUSTOMER_SYSTEM_PROMPT
    # Must instruct simple non-technical communication
    assert "بسيطة ومفهومة" in prompt
    # Must instruct clarifying questions
    assert "اطرح سؤالاً أو سؤالين" in prompt
    # Must prohibit dangerous disassembly
    assert "ممنوع نهائياً توجيه العميل لفك أي أغطية معدنية" in prompt
    # Must contain escalation to certified technician
    assert "لحجز فني متخصص عبر منصة صَنعة" in prompt
    # Must not invent models or codes
    assert "Zero Hallucination" in prompt


def test_worker_prompt_content_and_technical_rigor():
    """WORKER_SYSTEM_PROMPT enforces technical precision, manuals reliance, and repair report."""
    prompt = WORKER_SYSTEM_PROMPT
    # Must address technician with trade respect
    assert "يا هندسة" in prompt or "يا أسطى" in prompt
    # Must use technical trade vocabulary
    assert "أفوميتر" in prompt
    assert "بوردة" in prompt
    # Must support service manuals & avoid hallucinated specs
    assert "Wiring Schematics" in prompt
    assert "Zero Spec Hallucination" in prompt
    # Must support structured repair report schema
    assert "repair_report" in prompt
    assert "symptoms" in prompt
    assert "findings" in prompt
    assert "replaced_parts" in prompt


# ===========================================================================
# Phase 3 Tests: RAG Audience Isolation & Backward Compatibility
# ===========================================================================

def test_retrieval_audience_isolation():
    """Verify that Customer retrieval excludes worker docs, and Worker retrieval excludes customer docs."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        index_dir = os.path.join(tmp_dir, "index")
        docs_dir = os.path.join(tmp_dir, "docs")
        retriever = KnowledgeRetriever(index_dir=index_dir, documents_dir=docs_dir)

        p_shared = Passage(
            doc_id="doc_shared",
            filename="user_manual.pdf",
            page=1,
            text="تنظيف فلتر تصريف مياه الغسالة خطوة آمنة وسهلة",
            audience="shared",
        )
        rec_shared = DocumentRecord(
            doc_id="doc_shared",
            filename="user_manual.pdf",
            category="WASHING_MACHINE",
            brand="LG",
            appliance_type=None,
            model=None,
            page_count=1,
            passage_count=1,
            ingested_at="2026-11-14T00:00:00Z",
            audience="shared",
        )

        p_cust = Passage(
            doc_id="doc_cust",
            filename="customer_quick_tips.txt",
            page=None,
            text="إرشادات العميل لتشغيل دورة الغسيل السريع وتوفير استهلاك الكهرباء",
            audience="customer",
        )
        rec_cust = DocumentRecord(
            doc_id="doc_cust",
            filename="customer_quick_tips.txt",
            category="WASHING_MACHINE",
            brand="LG",
            appliance_type=None,
            model=None,
            page_count=1,
            passage_count=1,
            ingested_at="2026-11-14T00:00:00Z",
            audience="customer",
        )

        p_work = Passage(
            doc_id="doc_work",
            filename="workshop_service_schematic.pdf",
            page=12,
            text="مخطط قياس أومية ملفات طلمبة الطرد واختبار ريلاي كارتة الغسالة بالأفوميتر",
            audience="worker",
        )
        rec_work = DocumentRecord(
            doc_id="doc_work",
            filename="workshop_service_schematic.pdf",
            category="WASHING_MACHINE",
            brand="LG",
            appliance_type=None,
            model=None,
            page_count=20,
            passage_count=1,
            ingested_at="2026-11-14T00:00:00Z",
            audience="worker",
        )

        retriever.add_passages([p_shared], rec_shared)
        retriever.add_passages([p_cust], rec_cust)
        retriever.add_passages([p_work], rec_work)

        # 1. Customer retrieval: shared + customer allowed; worker forbidden
        cust_results = retriever.retrieve(query="الغسالة", top_k=5, audience_filter="customer")
        cust_doc_ids = {r.doc_id for r in cust_results}
        assert "doc_work" not in cust_doc_ids, "Worker documents must NEVER be returned to customers"
        assert len(cust_results) >= 1

        # 2. Worker retrieval: shared + worker allowed; customer forbidden
        work_results = retriever.retrieve(query="الغسالة", top_k=5, audience_filter="worker")
        work_doc_ids = {r.doc_id for r in work_results}
        assert "doc_cust" not in work_doc_ids, "Customer-only tips must not be returned to workers"
        assert len(work_results) >= 1


def test_retrieval_backward_compatibility_untagged_docs():
    """Verify that documents with missing or None audience are treated as 'shared'."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        index_dir = os.path.join(tmp_dir, "index")
        docs_dir = os.path.join(tmp_dir, "docs")
        retriever = KnowledgeRetriever(index_dir=index_dir, documents_dir=docs_dir)

        p_legacy = Passage(
            doc_id="doc_legacy",
            filename="old_manual.pdf",
            page=3,
            text="دليل صيانة قديم بدون وسم الفئة يشرح فحص الغسالة والثلاجة وطريقة حل أعطال التصريف والتشغيل",
            audience=None,  # Simulating pre-existing record without audience
        )
        rec_legacy = DocumentRecord(
            doc_id="doc_legacy",
            filename="old_manual.pdf",
            category="WASHING_MACHINE",
            brand="Toshiba",
            appliance_type=None,
            model=None,
            page_count=5,
            passage_count=1,
            ingested_at="2026-11-01T00:00:00Z",
            audience=None,
        )
        retriever.add_passages([p_legacy], rec_legacy)

        # Both customer and worker queries retrieve it
        cust_res = retriever.retrieve(query="دليل صيانة الغسالة", top_k=3, audience_filter="customer")
        work_res = retriever.retrieve(query="دليل صيانة الغسالة", top_k=3, audience_filter="worker")

        assert len(cust_res) == 1
        assert len(work_res) == 1
        assert cust_res[0].audience == "shared"
        assert work_res[0].audience == "shared"


# ===========================================================================
# Phase 4 Tests: Chat Service, Security Boundary & Repair Report
# ===========================================================================

def test_chat_endpoint_demo_mode_accepts_roles():
    """In DEMO_MODE, client payload user_role is trusted directly."""
    mock_service = MagicMock()
    mock_service.process_message.return_value = ChatResponse(
        session_id="s1",
        reply="مرحبا",
        language="ar",
        user_role=UserRole.WORKER,
    )
    settings = Settings(DEMO_MODE=True)

    # Worker request
    req = ChatRequest(session_id="s1", message="فحص بوردة", user_role="worker")
    resp = chat_endpoint(request=req, service=mock_service, settings=settings)
    assert resp.user_role == "worker"
    assert req.user_role == UserRole.WORKER


def test_chat_endpoint_production_mode_fails_closed_when_key_unset():
    """In production mode, if BACKEND_SERVICE_KEY is unset, endpoints fail closed with 503."""
    mock_service = MagicMock()
    settings = Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY=None)

    req = ChatRequest(session_id="s1", message="مشكلة صيانة")
    with pytest.raises(HTTPException) as exc_info:
        chat_endpoint(request=req, service=mock_service, settings=settings)
    assert exc_info.value.status_code == 503
    assert "Production authentication service is not configured" in exc_info.value.detail


def test_chat_endpoint_production_mode_rejects_missing_or_invalid_key():
    """In production mode, requests without valid backend service key are rejected."""
    mock_service = MagicMock()
    settings = Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY="super-secret-key-123")

    req = ChatRequest(session_id="s1", message="مشكلة صيانة")

    # Missing key -> 401
    with pytest.raises(HTTPException) as exc_401:
        chat_endpoint(
            request=req,
            service=mock_service,
            settings=settings,
            x_backend_service_key=None,
        )
    assert exc_401.value.status_code == 401

    # Invalid key -> 403
    with pytest.raises(HTTPException) as exc_403:
        chat_endpoint(
            request=req,
            service=mock_service,
            settings=settings,
            x_backend_service_key="wrong-key",
        )
    assert exc_403.value.status_code == 403


def test_chat_endpoint_production_mode_validates_role_header():
    """In production mode, valid backend key requires valid X-Sanaa-User-Role header."""
    mock_service = MagicMock()
    settings = Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY="secret-123")
    req = ChatRequest(session_id="s1", message="فحص فني", user_role="customer")

    # Missing role header -> 400
    with pytest.raises(HTTPException) as exc_missing:
        chat_endpoint(
            request=req,
            service=mock_service,
            settings=settings,
            x_backend_service_key="secret-123",
            x_sanaa_user_role=None,
        )
    assert exc_missing.value.status_code == 400

    # Invalid role header -> 400
    with pytest.raises(HTTPException) as exc_invalid:
        chat_endpoint(
            request=req,
            service=mock_service,
            settings=settings,
            x_backend_service_key="secret-123",
            x_sanaa_user_role="superadmin",
        )
    assert exc_invalid.value.status_code == 400


def test_chat_endpoint_production_mode_overrides_untrusted_client_role():
    """In production mode, client role in body is overridden by verified header."""
    mock_service = MagicMock()
    mock_service.process_message.side_effect = lambda r: ChatResponse(
        session_id=r.session_id,
        reply="تم الفحص",
        language="ar",
        user_role=r.user_role,
    )
    settings = Settings(DEMO_MODE=False, BACKEND_SERVICE_KEY="secret-123")

    # Client claims to be 'customer' in body, but trusted backend header certifies 'worker'
    req = ChatRequest(session_id="s1", message="تقرير فني", user_role="customer")
    resp = chat_endpoint(
        request=req,
        service=mock_service,
        settings=settings,
        x_backend_service_key="secret-123",
        x_sanaa_user_role="worker",
        x_sanaa_user_id="usr_99",
    )
    assert req.user_role == UserRole.WORKER
    assert resp.user_role == "worker"


def test_chat_service_parses_worker_repair_report():
    """ChatService parses structured repair report for worker role."""
    mock_llm = MagicMock()
    mock_llm.generate_chat_response.return_value = {
        "reply": "يا هندسة تم فحص طلمبة الطرد وتجهيز التقرير.",
        "suggested_actions": ["فحص دورة العصر"],
        "safety_warning": None,
        "escalate_to_technician": False,
        "hazard_level": "LOW",
        "repair_report": {
            "symptoms": ["كود E02"],
            "inspection_steps": ["قياس أومية الطلمبة"],
            "findings": ["ملف محترق"],
            "actions_taken": ["استبدال طلمبة الطرد"],
            "replaced_parts": ["طلمبة 35 وات"],
            "outcome": "RESOLVED",
            "technician_notes": "تم الاختبار بنجاح",
        },
    }

    service = ChatService(llm_service=mock_llm)
    req = ChatRequest(session_id="s_work_1", message="كود E02", user_role="worker")
    res = service.process_message(req)

    assert res.user_role == "worker"
    assert res.repair_report is not None
    assert isinstance(res.repair_report, RepairReport)
    assert res.repair_report.symptoms == ["كود E02"]
    assert res.repair_report.outcome == "RESOLVED"
    assert res.repair_report.replaced_parts == ["طلمبة 35 وات"]


def test_chat_service_customer_ignores_repair_report():
    """ChatService keeps repair_report None for customer role even if LLM includes one."""
    mock_llm = MagicMock()
    mock_llm.generate_chat_response.return_value = {
        "reply": "أهلاً بحضرتك يا فندم، تم فحص المشكلة.",
        "suggested_actions": ["التأكد من الفلتر"],
        "repair_report": {
            "symptoms": ["كود E02"],
            "outcome": "RESOLVED",
        },
    }

    service = ChatService(llm_service=mock_llm)
    req = ChatRequest(session_id="s_cust_1", message="الغسالة مش بتعصر", user_role="customer")
    res = service.process_message(req)

    assert res.user_role == "customer"
    assert res.repair_report is None


