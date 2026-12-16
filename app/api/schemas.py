"""Pydantic schemas for API request and response data models."""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class HazardLevel(str, Enum):
    """Hazard severity classification."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class UserRole(str, Enum):
    """User operational role for dual-role assistance."""

    CUSTOMER = "customer"
    WORKER = "worker"


class DocumentAudience(str, Enum):
    """Access audience tier for indexed technical documents."""

    SHARED = "shared"      # Accessible to both customers and technicians
    CUSTOMER = "customer"  # Customer-oriented simplified guides/manuals
    WORKER = "worker"      # Internal technical service manuals, wiring schematics


class MaintenanceCategory(str, Enum):
    """Domain trade or conversational category."""

    WASHING_MACHINE = "WASHING_MACHINE"
    REFRIGERATOR = "REFRIGERATOR"
    ELECTRICAL = "ELECTRICAL"
    GAS_AND_PLUMBING = "GAS_AND_PLUMBING"
    PAINTING = "PAINTING"
    GENERAL_MAINTENANCE = "GENERAL_MAINTENANCE"
    GENERAL_CONVERSATION = "GENERAL_CONVERSATION"


class BookingPathway(str, Enum):
    """Sana'a platform technician booking pathways."""

    NONE = "NONE"                                    # General chat, non-maintenance, or suppressed during acute emergency
    DIY = "DIY"                                      # Customer can solve safely with chatbot guidance
    STANDARD = "STANDARD"                            # Standard scheduled maintenance visit
    EMERGENCY_MAINTENANCE = "EMERGENCY_MAINTENANCE"  # Urgent same-day technician dispatch


class EmergencyContacts(BaseModel):
    """Verified official emergency civil services relevant to active hazard."""

    gas: Optional[str] = Field(None, description="Natural gas emergency hotline")
    electricity: Optional[str] = Field(None, description="Electricity emergency hotline")
    fire: Optional[str] = Field(None, description="Fire & civil defense emergency hotline")
    ambulance: Optional[str] = Field(None, description="Medical ambulance emergency hotline")


class SourceCitation(BaseModel):
    """Citation to a technical document or manual."""

    document: str = Field(..., description="Document or manual name")
    section: Optional[str] = Field(None, description="Section or chapter name")
    page: Optional[int] = Field(None, description="Page number in manual")


class EscalationDetails(BaseModel):
    """Machine-readable metadata for future Sana'a technician booking integration."""

    required: bool = Field(
        ...,
        description="Whether professional technician intervention is recommended",
    )
    escalation_reason: Optional[str] = Field(
        None,
        description="Clear technical explanation for escalation",
    )
    hazard_level: HazardLevel = Field(
        HazardLevel.LOW,
        description="Assessed physical hazard level",
    )
    category: MaintenanceCategory = Field(
        MaintenanceCategory.GENERAL_CONVERSATION,
        description="Identified trade or conversational domain",
    )
    reported_symptoms: List[str] = Field(
        default_factory=list,
        description="Extracted problem symptoms",
    )
    recommended_specialist: Optional[str] = Field(
        None,
        description="Recommended trade specialist title (e.g., فني صيانة غسالات معتمد)",
    )
    is_emergency: bool = Field(
        False,
        description="Backward-compatible emergency flag",
    )
    appliance_brand: Optional[str] = Field(
        None,
        description="Confirmed appliance brand, or None if unknown",
    )
    appliance_model: Optional[str] = Field(
        None,
        description="Confirmed appliance model, or None if unknown",
    )
    missing_information: List[str] = Field(
        default_factory=list,
        description="Crucial diagnostic parameters not yet provided by user",
    )
    booking_pathway: BookingPathway = Field(
        BookingPathway.NONE,
        description="Selected booking pathway: NONE, DIY, STANDARD, or EMERGENCY_MAINTENANCE",
    )
    booking_urgency_reason: Optional[str] = Field(
        None,
        description="Technical justification for booking urgency level",
    )
    life_threatening_emergency: bool = Field(
        False,
        description="True ONLY if acute life-threat hazard is active (civil defense priority)",
    )
    emergency_contacts: Optional[EmergencyContacts] = Field(
        None,
        description="Relevant official hotlines populated only during active life-threatening emergencies",
    )


class VisualAnalysis(BaseModel):
    """Structured observations extracted from user-uploaded appliance image."""

    appliance_detected: Optional[str] = Field(None, description="Appliance type detected from image")
    brand_detected: Optional[str] = Field(None, description="Appliance brand identified on unit or label")
    model_detected: Optional[str] = Field(None, description="Model number or qualifier visible on sticker")
    error_code_detected: Optional[str] = Field(None, description="Error code displayed on LED/digital panel")
    visible_observations: List[str] = Field(
        default_factory=list,
        description="Definite physical observations (e.g. water leakage, rust, loose belt)",
    )
    possible_causes: List[str] = Field(
        default_factory=list,
        description="Tentative technical hypotheses for the visible problem",
    )
    safety_advisory: Optional[str] = Field(
        None,
        description="Safety notice warning user not to touch live parts or open sealed units",
    )


class RepairReport(BaseModel):
    """Structured technician job report generated for worker role.

    Must contain only verified technical observations and actions.
    Never invents inspection results, parts, measurements, or outcomes.
    """

    symptoms: List[str] = Field(default_factory=list, description="Verified fault symptoms")
    inspection_steps: List[str] = Field(default_factory=list, description="Inspection steps performed")
    findings: List[str] = Field(default_factory=list, description="Technical findings or component status")
    actions_taken: List[str] = Field(default_factory=list, description="Actions taken during service")
    replaced_parts: List[str] = Field(default_factory=list, description="Replaced or required spare parts")
    outcome: Optional[str] = Field(None, description="Current repair status (e.g. resolved, pending parts)")
    technician_notes: Optional[str] = Field(None, description="Technical observations, precautions, or follow-up")


class ChatRequest(BaseModel):
    """Incoming user chat message."""

    session_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Unique session identifier for multi-turn conversation",
        examples=["user-sess-1001"],
    )
    message: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="User query in Egyptian Arabic, MSA, English, or mixed",
        examples=["الغسالة بتنزل مية من تحت ومش بتعصر"],
    )
    language: Optional[str] = Field(
        "auto",
        description="Preferred response language ('ar', 'en', or 'auto')",
    )
    image_data: Optional[str] = Field(
        None,
        description="Optional base64-encoded image string or data URL (JPEG/PNG/WebP)",
    )
    image_mime_type: Optional[str] = Field(
        None,
        description="MIME type of the uploaded image (e.g. image/jpeg, image/png)",
    )
    user_role: UserRole = Field(
        default=UserRole.CUSTOMER,
        description="Operational role ('customer' or 'worker'). In production, this must be verified via trusted backend credentials.",
    )


class ChatResponse(BaseModel):
    """Structured response returned by Sana'a AI."""

    session_id: str = Field(..., description="Active session ID")
    reply: str = Field(..., description="Conversational reply in user's language and dialect")
    language: str = Field(..., description="Detected or matched language")
    suggested_actions: List[str] = Field(
        default_factory=list,
        description="Safe, preliminary troubleshooting bullet points",
    )
    safety_warning: Optional[str] = Field(
        None,
        description="Crucial safety warning if any risk is identified",
    )
    escalate_to_technician: bool = Field(
        False,
        description="True if problem requires certified technician intervention",
    )
    hazard_level: HazardLevel = Field(
        HazardLevel.LOW,
        description="Hazard evaluation: LOW, MEDIUM, HIGH, or CRITICAL",
    )
    escalation_details: Optional[EscalationDetails] = Field(
        None,
        description="Structured escalation payload for Sana'a booking integration",
    )
    sources: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Citations from manuals (empty until RAG is added in Milestone 3)",
    )
    visual_analysis: Optional[VisualAnalysis] = Field(
        None,
        description="Structured vision findings when an appliance photo is provided",
    )
    user_role: UserRole = Field(
        default=UserRole.CUSTOMER,
        description="Active role used for this response ('customer' or 'worker')",
    )
    repair_report: Optional[RepairReport] = Field(
        None,
        description="Structured repair report generated for worker role when relevant",
    )


class HealthResponse(BaseModel):
    """Service health status response."""

    status: str = "healthy"
    version: str = "0.2.0"
    llm_provider: str
    model: str
    api_key_configured: bool


class ResetSessionRequest(BaseModel):
    """Request to clear a conversation history."""

    session_id: str


class ResetSessionResponse(BaseModel):
    """Response after clearing conversation history."""

    session_id: str
    message: str = "Conversation history cleared successfully."


# ===========================================================================
# Knowledge Base & RAG Schemas (Milestone 3)
# ===========================================================================

class DocumentMetadata(BaseModel):
    """Metadata for an ingested technical manual."""

    doc_id: str = Field(..., description="Unique 12-character document identifier")
    filename: str = Field(..., description="Original filename without server path")
    category: Optional[str] = Field(None, description="Trade or appliance category")
    brand: Optional[str] = Field(None, description="Appliance brand")
    appliance_type: Optional[str] = Field(None, description="Appliance subtype (e.g. Top Load, Front Load, No-Frost)")
    model: Optional[str] = Field(None, description="Appliance model number or qualifier")
    page_count: int = Field(..., description="Total pages extracted from document")
    passage_count: int = Field(..., description="Number of indexed text chunks")
    ingested_at: str = Field(..., description="ISO 8601 UTC timestamp of ingestion")
    audience: DocumentAudience = Field(
        default=DocumentAudience.SHARED,
        description="Target audience: 'shared', 'customer', or 'worker'",
    )


class DocumentIngestResponse(BaseModel):
    """Result of document upload and ingestion."""

    success: bool = True
    doc_id: str = Field(..., description="Assigned unique document identifier")
    filename: str = Field(..., description="Original uploaded filename")
    page_count: int = Field(..., description="Extracted page count")
    passage_count: int = Field(..., description="Number of passages indexed")
    audience: DocumentAudience = Field(
        default=DocumentAudience.SHARED,
        description="Assigned target audience: 'shared', 'customer', or 'worker'",
    )
    message: str = Field(..., description="Status summary")


class DocumentListResponse(BaseModel):
    """List of all ingested documents in the knowledge base."""

    documents: List[DocumentMetadata] = Field(default_factory=list)
    total_count: int = Field(0, description="Total number of documents")
    total_passages: int = Field(0, description="Total number of passages indexed")


class DocumentDeleteResponse(BaseModel):
    """Result of document removal."""

    success: bool = True
    doc_id: str
    message: str


class KnowledgeSearchRequest(BaseModel):
    """Request schema for testing knowledge base retrieval directly."""

    query: str = Field(
        ...,
        min_length=2,
        max_length=1000,
        description="Search query or symptom description",
        examples=["فلتر الغسالة مسدود ومبتصرفش"],
    )
    top_k: int = Field(3, ge=1, le=10, description="Maximum number of passages to retrieve")
    brand: Optional[str] = Field(None, description="Optional brand filter or boost")
    model: Optional[str] = Field(None, description="Optional model filter or boost")
    audience: Optional[DocumentAudience] = Field(
        default=None,
        description="Optional audience filter: 'shared', 'customer', or 'worker'",
    )


class RetrievedPassageItem(BaseModel):
    """Single retrieved passage with metadata and lexical relevance score."""

    doc_id: str
    filename: str
    page: Optional[int] = None
    text: str
    relevance_score: float = Field(
        ...,
        description="TF-IDF cosine similarity score (0.0 to 1.0). Lexical overlap indicator; does not represent factual confidence.",
    )
    brand: Optional[str] = None
    category: Optional[str] = None
    audience: Optional[DocumentAudience] = None


class KnowledgeSearchResponse(BaseModel):
    """Response containing retrieved passages."""

    query: str
    passages: List[RetrievedPassageItem] = Field(default_factory=list)
    total_results: int
    note: str = "Relevance scores reflect TF-IDF lexical overlap, not factual certainty or diagnostic confirmation."


# ===========================================================================
# Technician Booking Schemas (Part 8)
# ===========================================================================

class BookingRequest(BaseModel):
    """Customer booking request for certified technician dispatch."""

    session_id: str = Field(..., description="Active session ID from the chat conversation")
    customer_name: str = Field(..., min_length=2, max_length=100, description="Customer full name")
    phone_number: str = Field(
        ...,
        min_length=8,
        max_length=20,
        description="Customer contact phone number (e.g. 01012345678 or +201012345678)",
    )
    governorate: str = Field("القاهرة", description="Customer governorate (e.g. القاهرة, الجيزة, الإسكندرية)")
    city_district: str = Field(..., min_length=2, max_length=100, description="City or district (e.g. المعادي, الدقي)")
    address_line: str = Field(..., min_length=5, max_length=250, description="Street address and building/apartment number")
    category: MaintenanceCategory = Field(
        MaintenanceCategory.GENERAL_MAINTENANCE,
        description="Trade domain required for the booking",
    )
    urgency: BookingPathway = Field(
        BookingPathway.STANDARD,
        description="Urgency tier: STANDARD or EMERGENCY_MAINTENANCE",
    )
    appliance_brand: Optional[str] = Field(None, description="Appliance brand identified during chat")
    appliance_model: Optional[str] = Field(None, description="Appliance model number or qualifier")
    problem_description: str = Field(
        ...,
        min_length=5,
        max_length=1000,
        description="Detailed diagnostic summary prepared by AI or confirmed by user",
    )
    preferred_date: Optional[str] = Field(None, description="Preferred appointment date (YYYY-MM-DD)")
    preferred_time_slot: Optional[str] = Field(
        None,
        description="Preferred time window (e.g. صباحاً 10-12, مساءً 4-6)",
    )


class BookingResponse(BaseModel):
    """Booking confirmation response with dispatch status and reference code."""

    booking_id: str = Field(..., description="Unique booking tracking ID (e.g. BK-2026-A1B2)")
    session_id: str = Field(..., description="Associated chat session ID")
    status: str = Field(
        "PENDING_CONFIRMATION",
        description="Booking status: PENDING_CONFIRMATION, CONFIRMED, or REJECTED_ACTIVE_HAZARD",
    )
    customer_name: str
    phone_number: str
    governorate: str
    city_district: str
    category: MaintenanceCategory
    urgency: BookingPathway
    assigned_specialist_type: str = Field(
        ...,
        description="Trade specialist title matched to request (e.g. فني صيانة غسالات معتمد)",
    )
    estimated_arrival_window: str = Field(
        ...,
        description="Estimated technician contact or arrival window",
    )
    safety_advisory: Optional[str] = Field(
        None,
        description="Crucial pre-arrival safety instruction (e.g. فصل الكهرباء وقفل محبس المياه)",
    )
    message: str = Field(..., description="User-facing status confirmation message in Arabic")
    created_at: str = Field(..., description="ISO 8601 creation timestamp")
    is_live_backend_confirmed: bool = Field(
        False,
        description="False indicates local adapter record pending external dispatch synchronization",
    )
    preferred_date: Optional[str] = Field(None, description="Customer's preferred visit date (YYYY-MM-DD)")
    preferred_time_slot: Optional[str] = Field(None, description="Customer's preferred time window")


class BookingListResponse(BaseModel):
    """List of bookings associated with a session or admin query."""

    bookings: List[BookingResponse] = Field(default_factory=list)
    total_count: int = 0


# ===========================================================================
# Free Multilingual Text-to-Speech Schema (Phase B)
# ===========================================================================

class TTSRequest(BaseModel):
    """Request payload for zero-cost neural text-to-speech synthesis."""

    text: str = Field(
        ...,
        min_length=1,
        max_length=2500,
        description="Assistant text to synthesize cleanly into speech",
    )
    language: Optional[str] = Field(
        "auto",
        description="Optional locale hint: auto, ar-EG, ar-SA, en-US, fr-FR, es-ES",
    )
    voice_gender: Optional[str] = Field(
        "female",
        description="Preferred voice gender ('female' or 'male')",
    )
    voice: Optional[str] = Field(
        None,
        description="Optional allowlisted voice short name (e.g. ar-EG-SalmaNeural, ar-EG-ShakirNeural)",
    )
