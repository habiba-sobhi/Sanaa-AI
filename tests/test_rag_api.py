"""Unit and Integration Tests for RAG Knowledge Base API Endpoints.

Follows the project's deterministic direct endpoint invocation pattern (as in test_api.py)
to avoid Starlette/HTTPX event loop deadlocks on Windows Python 3.13.

Verifies:
- Document upload and ingestion for PDF and TXT
- Extension, size, empty file, and scanned PDF validation
- Document listing without filesystem exposure
- Knowledge search with relevance scoring and brand boosting
- Document deletion and 404 handling
- Complete test isolation using temporary test directories
"""

import io
import os
import tempfile
import pytest
from fastapi import HTTPException, UploadFile
from pypdf import PdfWriter

from app.api.routes import (
    delete_document,
    ingest_document,
    list_documents,
    search_knowledge,
)
from app.api.schemas import KnowledgeSearchRequest
from app.core.rag import KnowledgeRetriever

# Minimal valid PDF with extractable text for testing
VALID_TEST_PDF_BYTES = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
    b"4 0 obj << /Length 55 >> stream\n"
    b"BT /F1 12 Tf 50 250 Td (Toshiba Washing Machine Error E1 Drain Filter) Tj ET\n"
    b"endstream endobj\n"
    b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
    b"xref\n"
    b"0 6\n"
    b"0000000000 65535 f \n"
    b"0000000009 00000 n \n"
    b"0000000058 00000 n \n"
    b"0000000115 00000 n \n"
    b"0000000244 00000 n \n"
    b"0000000350 00000 n \n"
    b"trailer << /Size 6 /Root 1 0 R >>\n"
    b"startxref\n"
    b"424\n"
    b"%%EOF"
)


def make_blank_pdf_bytes() -> bytes:
    """Generate an unpopulated PDF with no text stream (simulating scanned image)."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def isolated_retriever():
    """Provides an isolated KnowledgeRetriever pointing to a temporary directory."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_docs = os.path.join(temp_dir, "documents")
        temp_index = os.path.join(temp_dir, "index")
        yield KnowledgeRetriever(index_dir=temp_index, documents_dir=temp_docs)


def test_ingest_txt_success(isolated_retriever):
    """Verify ingesting a valid TXT manual indexes passages and returns structured response."""
    raw_content = b"Zanussi Front Load Washing Machine User Guide. Clean the detergent drawer monthly."
    upload = UploadFile(filename="zanussi_manual.txt", file=io.BytesIO(raw_content))

    response = ingest_document(
        file=upload,
        category="WASHING_MACHINE",
        brand="Zanussi",
        model="Front Load",
        appliance_type="Front Load",
        retriever=isolated_retriever,
    )

    assert response.success is True
    assert response.filename == "zanussi_manual.txt"
    assert response.page_count == 1
    assert response.passage_count >= 1
    assert len(response.doc_id) == 12
    assert "ingested successfully" in response.message
    assert isolated_retriever.document_count() == 1


def test_ingest_pdf_success(isolated_retriever):
    """Verify ingesting a valid PDF manual extracts text and pages correctly."""
    upload = UploadFile(filename="toshiba_manual.pdf", file=io.BytesIO(VALID_TEST_PDF_BYTES))

    response = ingest_document(
        file=upload,
        category="WASHING_MACHINE",
        brand="Toshiba",
        model=None,
        appliance_type=None,
        retriever=isolated_retriever,
    )

    assert response.success is True
    assert response.filename == "toshiba_manual.pdf"
    assert response.page_count >= 1
    assert response.passage_count >= 1


def test_ingest_invalid_extension_rejected(isolated_retriever):
    """Verify unsupported extensions (docx, png, etc.) are rejected with HTTP 400."""
    upload = UploadFile(filename="unsupported_doc.docx", file=io.BytesIO(b"dummy docx content"))

    with pytest.raises(HTTPException) as exc_info:
        ingest_document(
            file=upload,
            category=None,
            brand=None,
            model=None,
            appliance_type=None,
            retriever=isolated_retriever,
        )

    assert exc_info.value.status_code == 400
    assert "Unsupported file type" in exc_info.value.detail


def test_ingest_empty_file_rejected(isolated_retriever):
    """Verify empty 0-byte files are rejected with HTTP 400."""
    upload = UploadFile(filename="empty.txt", file=io.BytesIO(b""))

    with pytest.raises(HTTPException) as exc_info:
        ingest_document(
            file=upload,
            category=None,
            brand=None,
            model=None,
            appliance_type=None,
            retriever=isolated_retriever,
        )

    assert exc_info.value.status_code == 400
    assert "empty" in exc_info.value.detail.lower()


def test_ingest_oversized_file_rejected(isolated_retriever):
    """Verify files exceeding 10MB are rejected with HTTP 400."""
    oversized = b"x" * (10 * 1024 * 1024 + 1024)
    upload = UploadFile(filename="huge.txt", file=io.BytesIO(oversized))

    with pytest.raises(HTTPException) as exc_info:
        ingest_document(
            file=upload,
            category=None,
            brand=None,
            model=None,
            appliance_type=None,
            retriever=isolated_retriever,
        )

    assert exc_info.value.status_code == 400
    assert "maximum allowed size" in exc_info.value.detail


def test_ingest_scanned_pdf_rejected(isolated_retriever):
    """Verify scanned / blank PDFs without extractable text fail gracefully with OCR notice."""
    blank_pdf = make_blank_pdf_bytes()
    upload = UploadFile(filename="scanned.pdf", file=io.BytesIO(blank_pdf))

    with pytest.raises(HTTPException) as exc_info:
        ingest_document(
            file=upload,
            category=None,
            brand=None,
            model=None,
            appliance_type=None,
            retriever=isolated_retriever,
        )

    assert exc_info.value.status_code == 400
    assert "extractable text" in exc_info.value.detail or "OCR is not supported" in exc_info.value.detail


def test_list_documents(isolated_retriever):
    """Verify document listing returns metadata without exposing internal server filesystem paths."""
    # Initially empty
    empty_list = list_documents(retriever=isolated_retriever)
    assert empty_list.total_count == 0
    assert empty_list.documents == []

    # Upload two documents
    up1 = UploadFile(filename="guide1.txt", file=io.BytesIO(b"First guide instructions for cleaning filter."))
    ingest_document(file=up1, category="WASHING_MACHINE", brand="Kiriazi", model=None, appliance_type=None, retriever=isolated_retriever)

    up2 = UploadFile(filename="guide2.txt", file=io.BytesIO(b"Second guide instructions for defrosting coils."))
    ingest_document(file=up2, category="REFRIGERATOR", brand="Sharp", model=None, appliance_type=None, retriever=isolated_retriever)

    doc_list = list_documents(retriever=isolated_retriever)
    assert doc_list.total_count == 2
    assert len(doc_list.documents) == 2

    first_doc = doc_list.documents[0]
    assert first_doc.doc_id is not None
    assert first_doc.filename in ["guide1.txt", "guide2.txt"]
    assert not any(slash in first_doc.filename for slash in ["/", "\\"])
    assert first_doc.page_count >= 1
    assert first_doc.passage_count >= 1


def test_search_knowledge_endpoint(isolated_retriever):
    """Verify search returns ranked passages with TF-IDF scores and brand boosting."""
    up = UploadFile(
        filename="drain_troubleshooting.txt",
        file=io.BytesIO(b"If error E1 appears, clear the washing machine drain pump filter immediately."),
    )
    ingest_document(file=up, category="WASHING_MACHINE", brand="Toshiba", model=None, appliance_type=None, retriever=isolated_retriever)

    req = KnowledgeSearchRequest(
        query="drain pump filter error E1",
        top_k=2,
        brand="Toshiba",
    )
    result = search_knowledge(request=req, retriever=isolated_retriever)

    assert result.query == "drain pump filter error E1"
    assert result.total_results >= 1
    assert len(result.passages) >= 1

    top = result.passages[0]
    assert top.relevance_score > 0.1
    assert top.brand == "Toshiba"
    assert "E1" in top.text
    assert "Relevance scores reflect TF-IDF" in result.note


def test_search_query_too_short_rejected(isolated_retriever):
    """Verify search queries shorter than 2 characters are rejected."""
    # 1. Pydantic validation rejects length < 2
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        KnowledgeSearchRequest(query="x")

    # 2. Whitespace-only query that passes min_length is rejected by endpoint logic with HTTP 400
    req_whitespace = KnowledgeSearchRequest(query="   ")
    with pytest.raises(HTTPException) as exc_info:
        search_knowledge(request=req_whitespace, retriever=isolated_retriever)

    assert exc_info.value.status_code == 400
    assert "at least 2 characters" in exc_info.value.detail


def test_delete_document_success_and_404(isolated_retriever):
    """Verify deleting an existing document works and non-existent doc returns 404."""
    up = UploadFile(filename="to_delete.txt", file=io.BytesIO(b"Content that will be deleted shortly."))
    ingest_res = ingest_document(file=up, category=None, brand=None, model=None, appliance_type=None, retriever=isolated_retriever)
    doc_id = ingest_res.doc_id

    assert isolated_retriever.document_count() == 1

    # Delete existing
    del_res = delete_document(doc_id=doc_id, retriever=isolated_retriever)
    assert del_res.success is True
    assert del_res.doc_id == doc_id
    assert isolated_retriever.document_count() == 0

    # Delete again -> 404
    with pytest.raises(HTTPException) as exc_info:
        delete_document(doc_id=doc_id, retriever=isolated_retriever)

    assert exc_info.value.status_code == 404
    assert "not found" in exc_info.value.detail.lower()
