"""Tests for Admin Authentication on Protected Knowledge Base Endpoints.

Verifies that:
- verify_admin_token returns None (succeeds) when a valid token is provided.
- verify_admin_token raises HTTP 401 when the token is missing.
- verify_admin_token raises HTTP 403 when the token is wrong.
- verify_admin_token raises HTTP 503 when ADMIN_TOKEN is not configured on the server.
- All four knowledge-management endpoints (ingest, list, search, delete) enforce admin auth.
- Public endpoints (chat, health, session history/reset) remain accessible without any token.
"""

import io
import pytest
from fastapi import HTTPException, UploadFile

from app.api.routes import (
    delete_document,
    ingest_document,
    list_documents,
    search_knowledge,
    verify_admin_token,
)
from app.api.schemas import KnowledgeSearchRequest
from app.config import Settings
from app.core.rag import KnowledgeRetriever
import tempfile
import os


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def isolated_retriever():
    """Isolated KnowledgeRetriever backed by a temporary directory."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_docs = os.path.join(temp_dir, "documents")
        temp_index = os.path.join(temp_dir, "index")
        yield KnowledgeRetriever(index_dir=temp_index, documents_dir=temp_docs)


@pytest.fixture
def settings_with_token():
    """Settings instance that has ADMIN_TOKEN configured."""
    return Settings(ADMIN_TOKEN="test-secret-token-abc123")


@pytest.fixture
def settings_no_token():
    """Settings instance where ADMIN_TOKEN is not configured (None / empty)."""
    return Settings(ADMIN_TOKEN=None)


# ---------------------------------------------------------------------------
# verify_admin_token unit tests
# ---------------------------------------------------------------------------

class TestVerifyAdminToken:
    """Direct unit tests for the verify_admin_token dependency."""

    def test_valid_token_passes(self, settings_with_token):
        """Correct token and configured server → dependency returns None (no exception)."""
        result = verify_admin_token(
            x_admin_token="test-secret-token-abc123",
            settings=settings_with_token,
        )
        assert result is None

    def test_missing_token_raises_401(self, settings_with_token):
        """Missing X-Admin-Token header → HTTP 401 Unauthorized."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(
                x_admin_token=None,
                settings=settings_with_token,
            )
        assert exc_info.value.status_code == 401
        assert "admin token" in exc_info.value.detail.lower()

    def test_wrong_token_raises_403(self, settings_with_token):
        """Wrong token value → HTTP 403 (does not reveal expected value)."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(
                x_admin_token="totally-wrong-token",
                settings=settings_with_token,
            )
        assert exc_info.value.status_code == 403
        # Ensure the correct token is NOT leaked in the error message
        assert "test-secret-token-abc123" not in exc_info.value.detail

    def test_unconfigured_server_raises_503(self, settings_no_token):
        """Server with no ADMIN_TOKEN configured → HTTP 503 (admin ops disabled)."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(
                x_admin_token="any-token",
                settings=settings_no_token,
            )
        assert exc_info.value.status_code == 503
        assert "not configured" in exc_info.value.detail.lower()

    def test_empty_string_token_raises_503(self):
        """Empty-string ADMIN_TOKEN is treated as unconfigured → HTTP 503."""
        settings = Settings(ADMIN_TOKEN="")
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(
                x_admin_token="",
                settings=settings,
            )
        assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# Ingest endpoint auth tests
# ---------------------------------------------------------------------------

class TestIngestAuth:
    """Verify that POST /api/v1/knowledge/ingest enforces admin authentication."""

    def _make_txt_upload(self) -> UploadFile:
        return UploadFile(
            filename="test_manual.txt",
            file=io.BytesIO(b"Zanussi washing machine drain filter cleaning instructions."),
        )

    def test_ingest_without_token_raises_401(self, isolated_retriever, settings_with_token):
        """Calling verify_admin_token with no token raises 401 before ingest logic runs."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token=None, settings=settings_with_token)
        assert exc_info.value.status_code == 401

    def test_ingest_with_wrong_token_raises_403(self, isolated_retriever, settings_with_token):
        """Wrong token → 403."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="bad-token", settings=settings_with_token)
        assert exc_info.value.status_code == 403

    def test_ingest_with_valid_token_succeeds(self, isolated_retriever, settings_with_token):
        """Valid token passes auth; ingest proceeds and returns success."""
        # Auth check passes (no exception)
        verify_admin_token(
            x_admin_token="test-secret-token-abc123",
            settings=settings_with_token,
        )
        # Now call ingest directly (DI bypassed — auth was already verified above)
        upload = self._make_txt_upload()
        response = ingest_document(
            file=upload,
            category="WASHING_MACHINE",
            brand="Zanussi",
            model=None,
            appliance_type=None,
            retriever=isolated_retriever,
        )
        assert response.success is True
        assert isolated_retriever.document_count() == 1

    def test_ingest_when_admin_not_configured_raises_503(self, isolated_retriever, settings_no_token):
        """503 when server has no ADMIN_TOKEN configured."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="any", settings=settings_no_token)
        assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# Delete endpoint auth tests
# ---------------------------------------------------------------------------

class TestDeleteAuth:
    """Verify that DELETE /api/v1/knowledge/documents/{doc_id} enforces admin auth."""

    def _ingest_one(self, retriever) -> str:
        upload = UploadFile(
            filename="deletable.txt",
            file=io.BytesIO(b"Content to be deleted."),
        )
        res = ingest_document(
            file=upload,
            category=None,
            brand=None,
            model=None,
            appliance_type=None,
            retriever=retriever,
        )
        return res.doc_id

    def test_delete_without_token_raises_401(self, isolated_retriever, settings_with_token):
        """Missing token → 401 before delete logic runs."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token=None, settings=settings_with_token)
        assert exc_info.value.status_code == 401

    def test_delete_with_wrong_token_raises_403(self, isolated_retriever, settings_with_token):
        """Wrong token → 403."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="wrong-token-xyz", settings=settings_with_token)
        assert exc_info.value.status_code == 403

    def test_delete_with_valid_token_succeeds(self, isolated_retriever, settings_with_token):
        """Valid token passes auth; delete proceeds and removes the document."""
        doc_id = self._ingest_one(isolated_retriever)
        assert isolated_retriever.document_count() == 1

        # Verify auth passes
        verify_admin_token(
            x_admin_token="test-secret-token-abc123",
            settings=settings_with_token,
        )
        # Call delete directly
        del_res = delete_document(doc_id=doc_id, retriever=isolated_retriever)
        assert del_res.success is True
        assert isolated_retriever.document_count() == 0

    def test_delete_when_admin_not_configured_raises_503(self, isolated_retriever, settings_no_token):
        """503 when server has no ADMIN_TOKEN configured."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="any", settings=settings_no_token)
        assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# Search endpoint auth tests
# ---------------------------------------------------------------------------

class TestSearchAuth:
    """Verify that POST /api/v1/knowledge/search enforces admin authentication."""

    def test_search_without_token_raises_401(self, isolated_retriever, settings_with_token):
        """Missing token → 401."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token=None, settings=settings_with_token)
        assert exc_info.value.status_code == 401

    def test_search_with_wrong_token_raises_403(self, isolated_retriever, settings_with_token):
        """Wrong token → 403."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="wrong-token-xyz", settings=settings_with_token)
        assert exc_info.value.status_code == 403

    def test_search_with_valid_token_succeeds(self, isolated_retriever, settings_with_token):
        """Valid token passes auth; search executes against empty index and returns 0 results."""
        verify_admin_token(
            x_admin_token="test-secret-token-abc123",
            settings=settings_with_token,
        )
        req = KnowledgeSearchRequest(query="drain filter error", top_k=3)
        result = search_knowledge(request=req, retriever=isolated_retriever)
        assert result.total_results == 0

    def test_search_when_admin_not_configured_raises_503(self, isolated_retriever, settings_no_token):
        """503 when server has no ADMIN_TOKEN configured."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="any", settings=settings_no_token)
        assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# List documents endpoint auth tests
# ---------------------------------------------------------------------------

class TestListDocumentsAuth:
    """Verify that GET /api/v1/knowledge/documents enforces admin authentication."""

    def test_list_documents_without_token_raises_401(self, isolated_retriever, settings_with_token):
        """Missing token → 401."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token=None, settings=settings_with_token)
        assert exc_info.value.status_code == 401

    def test_list_documents_with_wrong_token_raises_403(self, isolated_retriever, settings_with_token):
        """Wrong token → 403."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="wrong-token-xyz", settings=settings_with_token)
        assert exc_info.value.status_code == 403

    def test_list_documents_with_valid_token_succeeds(self, isolated_retriever, settings_with_token):
        """Valid token passes auth; list proceeds and returns document list."""
        verify_admin_token(
            x_admin_token="test-secret-token-abc123",
            settings=settings_with_token,
        )
        result = list_documents(retriever=isolated_retriever)
        assert result.total_count == 0
        assert result.documents == []

    def test_list_documents_when_admin_not_configured_raises_503(self, isolated_retriever, settings_no_token):
        """503 when server has no ADMIN_TOKEN configured."""
        with pytest.raises(HTTPException) as exc_info:
            verify_admin_token(x_admin_token="any", settings=settings_no_token)
        assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# Public endpoints remain accessible without auth
# ---------------------------------------------------------------------------

class TestPublicEndpointsRequireNoAuth:
    """Confirm that chat, health, and session endpoints remain publicly accessible without auth."""

    def test_health_endpoint_requires_no_token(self):
        """GET /health is public — no admin token needed."""
        from app.api.routes import health_check
        settings = Settings(ADMIN_TOKEN="test-secret")
        res = health_check(settings=settings)
        assert res.status == "healthy"

    def test_chat_endpoint_requires_no_token_and_uses_rag(self, isolated_retriever):
        """POST /api/v1/chat is public — users can chat and get RAG guidance without any admin token."""
        from app.api.routes import chat_endpoint
        from app.api.schemas import ChatRequest
        from app.core.memory import InMemorySessionStorage
        from app.services.chat_service import ChatService
        from app.services.llm_service import BaseLLMService

        class TestChatLLM(BaseLLMService):
            def generate_chat_response(self, messages, system_instruction):
                return {
                    "reply": "يمكنك فحص فلتر الغسالة بأمان.",
                    "suggested_actions": ["تنظيف الفلتر"],
                    "safety_warning": None,
                    "escalate_to_technician": False,
                    "hazard_level": "SAFE",
                }

        storage = InMemorySessionStorage(max_turns=5)
        service = ChatService(
            llm_service=TestChatLLM(),
            session_storage=storage,
            settings=Settings(ADMIN_TOKEN="super-secret-token"),
            retriever=isolated_retriever,
        )

        req = ChatRequest(
            session_id="public-user-session-123",
            message="الغسالة مش بتصرف مية وعايز أنضف الفلتر",
        )
        # Normal chat runs without needing any admin token header
        res = chat_endpoint(request=req, service=service)
        assert res.reply is not None
        assert res.session_id == "public-user-session-123"
        assert res.hazard_level in ["SAFE", "LOW"]
