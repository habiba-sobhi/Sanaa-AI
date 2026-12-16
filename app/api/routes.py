"""API Router Definitions for Sana'a AI."""

import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse

from app.api.schemas import (
    BookingListResponse,
    BookingRequest,
    BookingResponse,
    ChatRequest,
    ChatResponse,
    DocumentAudience,
    DocumentDeleteResponse,
    DocumentIngestResponse,
    DocumentListResponse,
    DocumentMetadata,
    HealthResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    ResetSessionRequest,
    ResetSessionResponse,
    RetrievedPassageItem,
    TTSRequest,
    UserRole,
)
from app.config import Settings, get_settings
from app.core.memory import BaseSessionStorage, get_session_storage
from app.core.rag import (
    DocumentIngester,
    DocumentRecord,
    KnowledgeRetriever,
    get_retriever,
)
from app.services.booking_service import (
    BookingService,
    BookingValidationError,
    EmergencyHazardBookingError,
    get_booking_service,
)
from app.services.chat_service import ChatService
from app.services.llm_service import GeminiLLMService, get_llm_service
from app.services.tts_service import EdgeTTSService, TTSUnavailableError, get_tts_service

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB limit
ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".txt"}


def verify_admin_token(
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce admin authentication for protected knowledge-base endpoints.

    Raises:
        HTTP 503: When ADMIN_TOKEN is not configured on the server.
        HTTP 401: When the X-Admin-Token header is missing entirely.
        HTTP 403: When the provided X-Admin-Token does not match the configured token.

    Never exposes the expected token value or internal secrets in error responses.
    """
    if not settings.ADMIN_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Admin operations are not configured on this server.",
        )
    if not x_admin_token:
        raise HTTPException(
            status_code=401,
            detail="Missing admin token. Provide a valid X-Admin-Token header.",
        )
    if x_admin_token != settings.ADMIN_TOKEN:
        raise HTTPException(
            status_code=403,
            detail="Invalid admin token.",
        )


def get_chat_service(
    settings: Settings = Depends(get_settings),
    storage: BaseSessionStorage = Depends(get_session_storage),
    retriever: KnowledgeRetriever = Depends(get_retriever),
) -> ChatService:
    """Dependency injection provider for ChatService."""
    llm = get_llm_service(settings)
    return ChatService(
        llm_service=llm,
        session_storage=storage,
        settings=settings,
        retriever=retriever,
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Health and configuration check",
)
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Check service health and whether the LLM API key is configured."""
    llm = get_llm_service(settings)
    is_configured = getattr(llm, "is_configured", False)

    return HealthResponse(
        status="healthy",
        version="0.1.0",
        llm_provider=settings.LLM_PROVIDER,
        model=settings.GEMINI_MODEL,
        api_key_configured=is_configured,
    )


def _resolve_validated_role(
    request: ChatRequest,
    settings: Settings,
    x_backend_service_key: Optional[str],
    x_sanaa_user_role: Optional[str],
) -> UserRole:
    """Enforce role authenticity boundary identically across standard and streaming chat."""
    actual_settings = settings if isinstance(settings, Settings) else get_settings()
    if actual_settings.DEMO_MODE:
        return request.user_role

    if not actual_settings.BACKEND_SERVICE_KEY:
        raise HTTPException(
            status_code=503,
            detail="Production authentication service is not configured on this server.",
        )
    if not x_backend_service_key:
        raise HTTPException(
            status_code=401,
            detail="Missing backend service key. Direct client calls without trusted backend credentials are forbidden in production.",
        )
    if x_backend_service_key != actual_settings.BACKEND_SERVICE_KEY:
        raise HTTPException(
            status_code=403,
            detail="Invalid backend service key.",
        )
    if not x_sanaa_user_role:
        raise HTTPException(
            status_code=400,
            detail="Missing required trusted header: X-Sanaa-User-Role.",
        )
    clean_role_header = x_sanaa_user_role.strip().lower()
    try:
        return UserRole(clean_role_header)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid verified role '{x_sanaa_user_role}'. Must be 'customer' or 'worker'.",
        )


@router.post(
    "/api/v1/chat",
    response_model=ChatResponse,
    tags=["Chat"],
    summary="Send a message to the Sana'a AI assistant",
)
def chat_endpoint(
    request: ChatRequest,
    service: ChatService = Depends(get_chat_service),
    settings: Settings = Depends(get_settings),
    x_backend_service_key: Optional[str] = Header(None, alias="X-Backend-Service-Key"),
    x_sanaa_user_role: Optional[str] = Header(None, alias="X-Sanaa-User-Role"),
    x_sanaa_user_id: Optional[str] = Header(None, alias="X-Sanaa-User-Id"),
) -> ChatResponse:
    """Send user troubleshooting queries and receive structured guidance."""
    request.user_role = _resolve_validated_role(
        request=request,
        settings=settings,
        x_backend_service_key=x_backend_service_key,
        x_sanaa_user_role=x_sanaa_user_role,
    )

    try:
        return service.process_message(request)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"An error occurred while processing the chat request: {str(e)}",
        )


@router.post(
    "/api/v1/chat/stream",
    tags=["Chat"],
    summary="Stream a message response from the Sana'a AI assistant via Server-Sent Events (SSE)",
)
def chat_stream_endpoint(
    request: ChatRequest,
    service: ChatService = Depends(get_chat_service),
    settings: Settings = Depends(get_settings),
    x_backend_service_key: Optional[str] = Header(None, alias="X-Backend-Service-Key"),
    x_sanaa_user_role: Optional[str] = Header(None, alias="X-Sanaa-User-Role"),
    x_sanaa_user_id: Optional[str] = Header(None, alias="X-Sanaa-User-Id"),
) -> StreamingResponse:
    """Stream troubleshooting guidance incrementally while preserving all safety, RAG, and role rules."""
    request.user_role = _resolve_validated_role(
        request=request,
        settings=settings,
        x_backend_service_key=x_backend_service_key,
        x_sanaa_user_role=x_sanaa_user_role,
    )

    return StreamingResponse(
        service.stream_message(request),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/api/v1/chat/history/{session_id}",
    response_model=List[Dict[str, str]],
    tags=["Chat"],
    summary="Get conversation history for a session",
)
def get_session_history(
    session_id: str,
    storage: BaseSessionStorage = Depends(get_session_storage),
) -> List[Dict[str, str]]:
    """Retrieve all turns for an active session."""
    return storage.get_history(session_id)


@router.post(
    "/api/v1/chat/reset",
    response_model=ResetSessionResponse,
    tags=["Chat"],
    summary="Reset conversation history for a session",
)
def reset_session(
    request: ResetSessionRequest,
    storage: BaseSessionStorage = Depends(get_session_storage),
) -> ResetSessionResponse:
    """Clear history for a specific session."""
    storage.clear_history(request.session_id)
    return ResetSessionResponse(session_id=request.session_id)


# ===========================================================================
# Knowledge Base & RAG Endpoints (Milestone 3)
# ===========================================================================

@router.post(
    "/api/v1/knowledge/ingest",
    response_model=DocumentIngestResponse,
    tags=["Knowledge Base"],
    summary="Upload and ingest a technical manual (PDF or TXT)",
)
def ingest_document(
    file: UploadFile = File(..., description="PDF or plain-text maintenance manual"),
    category: Optional[str] = Form(None, description="Appliance trade/category (e.g. WASHING_MACHINE, REFRIGERATOR)"),
    brand: Optional[str] = Form(None, description="Appliance brand (e.g. Toshiba, Zanussi, LG)"),
    model: Optional[str] = Form(None, description="Appliance model number or qualifier"),
    appliance_type: Optional[str] = Form(None, description="Appliance subtype (e.g. Top Load, Front Load, No-Frost)"),
    audience: Optional[str] = Form("shared", description="Target audience: 'shared', 'customer', or 'worker'"),
    retriever: KnowledgeRetriever = Depends(get_retriever),
    _: None = Depends(verify_admin_token),
) -> DocumentIngestResponse:
    """Ingest a PDF or plain-text technical document into the knowledge base."""
    # 1. Filename & Extension Validation
    raw_filename = file.filename or ""
    clean_filename = os.path.basename(raw_filename)
    if not clean_filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a valid filename.")

    ext = os.path.splitext(clean_filename)[1].lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Only PDF (.pdf) and TXT (.txt) files are supported.",
        )

    # Validate audience
    raw_audience = audience if isinstance(audience, str) else getattr(audience, "default", "shared")
    clean_audience = (raw_audience.strip().lower() if raw_audience else "shared")
    try:
        target_audience = DocumentAudience(clean_audience)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid audience '{audience}'. Must be 'shared', 'customer', or 'worker'.",
        )

    # 2. Read and Validate Size
    try:
        file_bytes = file.file.read()
    except Exception as e:
        logger.error(f"Error reading upload file: {e}")
        raise HTTPException(status_code=400, detail="Failed to read uploaded file payload.")

    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

    if len(file_bytes) > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds maximum allowed size of {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)}MB.",
        )

    # 3. Parse and Chunk Content
    metadata = {
        "category": category.strip() if category else None,
        "brand": brand.strip() if brand else None,
        "model": model.strip() if model else None,
        "appliance_type": appliance_type.strip() if appliance_type else None,
        "audience": target_audience.value,
    }

    try:
        if ext == ".pdf":
            passages = DocumentIngester.ingest_pdf(file_bytes, clean_filename, metadata)
            page_count = max((p.page for p in passages if p.page is not None), default=1)
        elif ext == ".txt":
            passages = DocumentIngester.ingest_txt(file_bytes, clean_filename, metadata)
            page_count = 1
        else:
            raise HTTPException(status_code=400, detail="Unsupported file format.")
    except ValueError as e:
        err_msg = str(e)
        if "No extractable text" in err_msg or "no pages" in err_msg:
            raise HTTPException(
                status_code=400,
                detail="PDF does not contain extractable text. Scanned or image-only PDFs without a text layer are not supported (OCR is not supported).",
            )
        raise HTTPException(status_code=400, detail=f"Failed to process document: {err_msg}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to parse document {clean_filename}: {e}")
        raise HTTPException(
            status_code=400,
            detail="Could not read or parse the uploaded file. Ensure it is a valid, unencrypted PDF or UTF-8 text document.",
        )

    # 4. Save Raw Document & Index
    doc_id = passages[0].doc_id
    retriever.save_raw_document(doc_id, clean_filename, file_bytes)

    record = DocumentRecord(
        doc_id=doc_id,
        filename=clean_filename,
        category=metadata.get("category"),
        brand=metadata.get("brand"),
        appliance_type=metadata.get("appliance_type"),
        model=metadata.get("model"),
        page_count=page_count,
        passage_count=len(passages),
        ingested_at=datetime.now(timezone.utc).isoformat(),
        audience=target_audience.value,
    )
    retriever.add_passages(passages, record)

    return DocumentIngestResponse(
        success=True,
        doc_id=doc_id,
        filename=clean_filename,
        page_count=page_count,
        passage_count=len(passages),
        audience=target_audience,
        message=f"Document '{clean_filename}' ingested successfully ({len(passages)} passages indexed).",
    )


@router.get(
    "/api/v1/knowledge/documents",
    response_model=DocumentListResponse,
    tags=["Knowledge Base"],
    summary="List all ingested maintenance documents",
)
def list_documents(
    retriever: KnowledgeRetriever = Depends(get_retriever),
    _: None = Depends(verify_admin_token),
) -> DocumentListResponse:
    """Retrieve metadata of all indexed technical manuals without exposing internal paths."""
    records = retriever.list_documents()
    docs = [
        DocumentMetadata(
            doc_id=r.doc_id,
            filename=r.filename,
            category=r.category,
            brand=r.brand,
            appliance_type=r.appliance_type,
            model=r.model,
            page_count=r.page_count,
            passage_count=r.passage_count,
            ingested_at=r.ingested_at,
            audience=getattr(r, "audience", "shared") or "shared",
        )
        for r in records
    ]
    return DocumentListResponse(
        documents=docs,
        total_count=len(docs),
        total_passages=retriever.passage_count(),
    )


@router.post(
    "/api/v1/knowledge/search",
    response_model=KnowledgeSearchResponse,
    tags=["Knowledge Base"],
    summary="Test knowledge retrieval against ingested manuals",
)
def search_knowledge(
    request: KnowledgeSearchRequest,
    retriever: KnowledgeRetriever = Depends(get_retriever),
    _: None = Depends(verify_admin_token),
) -> KnowledgeSearchResponse:
    """Execute TF-IDF lexical search over the technical knowledge base."""
    query = request.query.strip()
    if len(query) < 2:
        raise HTTPException(status_code=400, detail="Search query must be at least 2 characters.")

    results = retriever.retrieve(
        query=query,
        top_k=request.top_k,
        brand_filter=request.brand,
        model_filter=request.model,
        audience_filter=request.audience.value if request.audience else None,
    )
    items = [
        RetrievedPassageItem(
            doc_id=p.doc_id,
            filename=p.filename,
            page=p.page,
            text=p.text,
            relevance_score=round(p.score, 4),
            brand=p.brand,
            category=p.category,
            audience=getattr(p, "audience", "shared") or "shared",
        )
        for p in results
    ]
    return KnowledgeSearchResponse(
        query=query,
        passages=items,
        total_results=len(items),
    )


@router.delete(
    "/api/v1/knowledge/documents/{doc_id}",
    response_model=DocumentDeleteResponse,
    tags=["Knowledge Base"],
    summary="Remove a document from the knowledge base",
)
def delete_document(
    doc_id: str,
    retriever: KnowledgeRetriever = Depends(get_retriever),
    _: None = Depends(verify_admin_token),
) -> DocumentDeleteResponse:
    """Remove a technical document and rebuild the TF-IDF index."""
    deleted = retriever.remove_document(doc_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Document with ID '{doc_id}' not found.",
        )
    return DocumentDeleteResponse(
        success=True,
        doc_id=doc_id,
        message=f"Document '{doc_id}' removed successfully from knowledge base.",
    )


# ===========================================================================
# Technician Booking Endpoints (Part 8)
# ===========================================================================

@router.post(
    "/api/v1/booking/request",
    response_model=BookingResponse,
    tags=["Booking"],
    summary="Submit a certified technician booking request",
)
def create_booking_request(
    request: BookingRequest,
    booking_service: BookingService = Depends(get_booking_service),
    session_storage: BaseSessionStorage = Depends(get_session_storage),
) -> BookingResponse:
    """Submit a technician request for standard or emergency maintenance."""
    # Check if session currently has active life-threatening emergency
    history = session_storage.get_history(request.session_id)
    history_text = " ".join([m.get("content", "") for m in history])
    from app.core.safety import SafetyClassifier

    safety_eval = SafetyClassifier.evaluate(
        current_message=f"{request.problem_description} {history_text}",
        history=history,
    )

    try:
        return booking_service.create_booking(
            request=request,
            is_active_emergency=safety_eval.is_emergency and safety_eval.life_threatening_emergency,
        )
    except BookingValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except EmergencyHazardBookingError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating technician booking: {e}")
        raise HTTPException(status_code=500, detail="حدث خطأ أثناء معالجة طلب الحجز.")


@router.get(
    "/api/v1/booking/{booking_id}",
    response_model=BookingResponse,
    tags=["Booking"],
    summary="Retrieve booking details by ID",
)
def get_booking_by_id(
    booking_id: str,
    booking_service: BookingService = Depends(get_booking_service),
) -> BookingResponse:
    """Check booking confirmation and dispatch status."""
    booking = booking_service.get_booking(booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail=f"طلب الحجز برقم '{booking_id}' غير موجود.")
    return booking


@router.get(
    "/api/v1/booking/session/{session_id}",
    response_model=BookingListResponse,
    tags=["Booking"],
    summary="List all bookings created in an active session",
)
def list_session_bookings(
    session_id: str,
    booking_service: BookingService = Depends(get_booking_service),
) -> BookingListResponse:
    """Retrieve all booking requests made in a conversation session."""
    bookings = booking_service.list_bookings_for_session(session_id)
    return BookingListResponse(
        bookings=bookings,
        total_count=len(bookings),
    )


# ===========================================================================
# Free Multilingual Text-to-Speech Endpoint (Phase B)
# ===========================================================================

@router.post(
    "/api/v1/tts",
    tags=["Voice"],
    summary="Synthesize speech using free edge-tts neural voices",
)
async def synthesize_speech(
    request: TTSRequest,
    tts_service: EdgeTTSService = Depends(get_tts_service),
) -> Response:
    """Convert assistant text to MP3 audio via free edge-tts.

    If the unofficial edge-tts endpoint fails or times out, returns HTTP 503
    with X-TTS-Fallback: web-speech so the frontend seamlessly falls back to
    the browser Web Speech API.
    """
    try:
        if hasattr(type(tts_service), "synthesize_with_metadata"):
            audio_bytes, detected_lang, voice_used, provider, media_type = await tts_service.synthesize_with_metadata(
                text=request.text,
                language=request.language,
                voice_gender=request.voice_gender,
                voice=request.voice,
            )
        else:
            audio_bytes, detected_lang, voice_used = await tts_service.synthesize(
                text=request.text,
                language=request.language,
                voice_gender=request.voice_gender,
                voice=request.voice,
            )
            provider = "edge-tts"
            media_type = "audio/mpeg"
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers={
                "X-TTS-Provider": provider,
                "X-TTS-Language": detected_lang,
                "X-TTS-Voice": voice_used,
                "Cache-Control": "no-store",
            },
        )
    except TTSUnavailableError as exc:
        logger.warning(f"TTS fallback triggered (edge-tts unavailable): {exc}")
        raise HTTPException(
            status_code=503,
            detail="Free neural TTS temporarily unavailable; falling back to browser Web Speech API.",
            headers={"X-TTS-Fallback": "web-speech"},
        )
