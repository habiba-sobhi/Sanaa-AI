"""Chat Orchestration Service.

Coordinates conversation memory, context-aware safety evaluation,
LLM generation, output sanitization, and structured technician escalation.
"""

import inspect
import json
import logging
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from app.api.schemas import (
    BookingPathway,
    ChatRequest,
    ChatResponse,
    HazardLevel,
    MaintenanceCategory,
    RepairReport,
    UserRole,
)
from app.config import Settings, get_settings
from app.core.arabic_nlp import extract_error_codes
from app.core.escalation import EscalationEngine
from app.core.memory import BaseSessionStorage, get_session_storage
from app.core.prompts import SYSTEM_PROMPT, get_system_prompt
from app.core.rag import (
    KnowledgeRetriever,
    build_rag_context_string,
    get_retriever,
)
from app.core.safety import SafetyClassifier, SafetySanitizer
from app.services.llm_service import (
    BaseLLMService,
    RateLimitExceededError,
    ServiceUnavailableError,
    get_llm_service,
)

logger = logging.getLogger(__name__)


class ChatService:
    """Orchestrator for multi-turn conversational troubleshooting and trade support."""

    def __init__(
        self,
        llm_service: Optional[BaseLLMService] = None,
        session_storage: Optional[BaseSessionStorage] = None,
        settings: Optional[Settings] = None,
        retriever: Optional[KnowledgeRetriever] = None,
    ):
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service(self.settings)
        self.session_storage = session_storage or get_session_storage(self.settings.MAX_HISTORY_TURNS)
        self.retriever = retriever if retriever is not None else get_retriever()
        try:
            sig = inspect.signature(self.llm_service.generate_chat_response)
            self._supports_image_kwargs = "image_bytes" in sig.parameters
        except (TypeError, ValueError):
            self._supports_image_kwargs = False
        try:
            stream_sig = inspect.signature(self.llm_service.generate_chat_response_stream)
            self._supports_stream_image_kwargs = "image_bytes" in stream_sig.parameters
        except (AttributeError, TypeError, ValueError):
            self._supports_stream_image_kwargs = False

    @staticmethod
    def _format_sse(event: str, payload: Dict[str, Any]) -> str:
        """Format an SSE frame cleanly with UTF-8 JSON."""
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    @staticmethod
    def _resolve_role(raw_role: Any) -> UserRole:
        if isinstance(raw_role, UserRole):
            return raw_role
        try:
            return UserRole(raw_role or "customer")
        except ValueError:
            return UserRole.CUSTOMER

    def _build_emergency_response(
        self,
        request: ChatRequest,
        session_id: str,
        user_text: str,
        effective_role: UserRole,
        safety_eval: Any,
        history: List[Dict[str, str]],
    ) -> ChatResponse:
        logger.warning(f"Immediate safety emergency triggered for session {session_id}")

        escalation_details = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=user_text,
            history=history,
            llm_escalation_flag=False,
        )

        self.session_storage.add_turn(
            session_id=session_id,
            user_message=user_text,
            assistant_reply=safety_eval.override_reply,
        )

        return ChatResponse(
            session_id=session_id,
            reply=safety_eval.override_reply,
            language=request.language or "ar",
            suggested_actions=[
                "الابتعاد عن مكان الخطر فوراً وإخلاء المنطقة إذا لزم الأمر",
                "عدم لمس أي أجهزة أو مفاتيح كهربائية في منطقة الخطر",
                "التواصل مع خدمات الطوارئ الرسمية المعتمدة من مكان آمن",
            ],
            safety_warning=safety_eval.safety_warning,
            escalate_to_technician=False,
            hazard_level=safety_eval.hazard_level,
            escalation_details=escalation_details,
            sources=[],
            user_role=effective_role,
            repair_report=None,
        )

    def _prepare_rag_and_prompt(
        self,
        user_text: str,
        effective_role: UserRole,
        safety_eval: Any,
        history: List[Dict[str, str]],
    ) -> Tuple[List[Any], List[Dict[str, Any]], str]:
        retrieved_passages = []
        if self.retriever and self.retriever.has_documents():
            all_convo_text = EscalationEngine._combine_conversation_text(user_text, history)
            brand_hint = EscalationEngine._extract_brand(all_convo_text)
            model_hint = EscalationEngine._extract_model(all_convo_text)
            has_error_code = bool(extract_error_codes(all_convo_text))
            convo_category = (
                safety_eval.category
                if not history
                else SafetyClassifier._detect_category(all_convo_text.lower())
            )

            if (
                convo_category != MaintenanceCategory.GENERAL_CONVERSATION
                or brand_hint
                or model_hint
                or has_error_code
            ):
                retrieved_passages = self.retriever.retrieve(
                    query=user_text,
                    top_k=3,
                    brand_filter=brand_hint,
                    model_filter=model_hint,
                    audience_filter=effective_role.value,
                )

        base_system_prompt = get_system_prompt(effective_role)
        sources: List[Dict[str, Any]] = []
        if retrieved_passages:
            rag_context_str = build_rag_context_string(retrieved_passages)
            effective_system_instruction = f"{base_system_prompt}\n\n{rag_context_str}"

            seen_sources = set()
            for p in retrieved_passages:
                source_key = (p.filename, p.page)
                if source_key not in seen_sources:
                    seen_sources.add(source_key)
                    sources.append({
                        "document": p.filename,
                        "page": p.page,
                        "section": p.category or None,
                    })
        else:
            effective_system_instruction = base_system_prompt

        return retrieved_passages, sources, effective_system_instruction

    @staticmethod
    def _decode_image_attachment(request: ChatRequest) -> Tuple[Optional[bytes], Optional[str]]:
        image_bytes: Optional[bytes] = None
        image_mime_type: Optional[str] = request.image_mime_type or "image/jpeg"
        if request.image_data:
            import base64

            raw_b64 = request.image_data.strip()
            if "," in raw_b64:
                header, raw_b64 = raw_b64.split(",", 1)
                if "image/png" in header:
                    image_mime_type = "image/png"
                elif "image/webp" in header:
                    image_mime_type = "image/webp"
                elif "image/jpeg" in header or "image/jpg" in header:
                    image_mime_type = "image/jpeg"
            try:
                decoded = base64.b64decode(raw_b64)
                if len(decoded) <= 10 * 1024 * 1024:
                    image_bytes = decoded
                else:
                    logger.warning("Uploaded image exceeds 10MB limit; skipping vision attachment.")
            except Exception as e:
                logger.warning(f"Failed to base64 decode image payload: {e}")
                image_bytes = None
        return image_bytes, image_mime_type

    def _finalize_llm_response(
        self,
        request: ChatRequest,
        session_id: str,
        user_text: str,
        effective_role: UserRole,
        safety_eval: Any,
        history: List[Dict[str, str]],
        sources: List[Dict[str, Any]],
        llm_result: Dict[str, Any],
    ) -> ChatResponse:
        raw_reply = llm_result.get("reply", "")
        raw_actions = llm_result.get("suggested_actions", [])
        raw_escalate = (
            llm_result.get("escalate_to_technician", False)
            or safety_eval.escalate_to_technician
        )

        sanitized_reply, sanitized_actions, final_escalate, auto_warning = SafetySanitizer.sanitize(
            reply=raw_reply,
            suggested_actions=raw_actions,
            escalate_to_technician=raw_escalate,
        )

        final_warning = (
            safety_eval.safety_warning
            or auto_warning
            or llm_result.get("safety_warning")
        )

        raw_hazard_str = str(llm_result.get("hazard_level", "LOW")).upper()
        if safety_eval.hazard_level != HazardLevel.LOW:
            final_hazard = safety_eval.hazard_level
        else:
            try:
                final_hazard = HazardLevel(raw_hazard_str)
            except ValueError:
                final_hazard = HazardLevel.LOW

        visual_analysis = None
        raw_va = llm_result.get("visual_analysis")
        if isinstance(raw_va, dict):
            try:
                from app.api.schemas import VisualAnalysis

                visual_analysis = VisualAnalysis(
                    appliance_detected=raw_va.get("appliance_detected"),
                    brand_detected=raw_va.get("brand_detected"),
                    model_detected=raw_va.get("model_detected"),
                    error_code_detected=raw_va.get("error_code_detected"),
                    visible_observations=raw_va.get("visible_observations") or [],
                    possible_causes=raw_va.get("possible_causes") or [],
                    safety_advisory=raw_va.get("safety_advisory"),
                )
            except Exception as e:
                logger.debug(f"Error parsing visual_analysis payload: {e}")

        repair_report = None
        if effective_role == UserRole.WORKER:
            raw_rr = llm_result.get("repair_report")
            if isinstance(raw_rr, dict) and any(raw_rr.values()):
                try:
                    repair_report = RepairReport(
                        symptoms=raw_rr.get("symptoms") or [],
                        inspection_steps=raw_rr.get("inspection_steps") or [],
                        findings=raw_rr.get("findings") or [],
                        actions_taken=raw_rr.get("actions_taken") or [],
                        replaced_parts=raw_rr.get("replaced_parts") or [],
                        outcome=raw_rr.get("outcome"),
                        technician_notes=raw_rr.get("technician_notes"),
                    )
                except Exception as e:
                    logger.debug(f"Error parsing repair_report payload: {e}")

        escalation_details = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=user_text,
            history=history,
            llm_escalation_flag=final_escalate,
        )

        commercial_escalate = (
            escalation_details.booking_pathway in [
                BookingPathway.STANDARD,
                BookingPathway.EMERGENCY_MAINTENANCE,
            ]
            if escalation_details
            else False
        )

        self.session_storage.add_turn(
            session_id=session_id,
            user_message=user_text,
            assistant_reply=sanitized_reply,
        )

        return ChatResponse(
            session_id=session_id,
            reply=sanitized_reply,
            language=request.language or "ar",
            suggested_actions=sanitized_actions,
            safety_warning=final_warning,
            escalate_to_technician=commercial_escalate,
            hazard_level=final_hazard,
            escalation_details=escalation_details,
            sources=sources,
            visual_analysis=visual_analysis,
            user_role=effective_role,
            repair_report=repair_report,
        )

    def process_message(self, request: ChatRequest) -> ChatResponse:
        """Process an incoming user message through the verified execution order."""
        user_text = request.message.strip()
        session_id = request.session_id
        effective_role = self._resolve_role(request.user_role)

        history = self.session_storage.get_history(session_id)
        safety_eval = SafetyClassifier.evaluate(
            current_message=user_text,
            history=history,
        )

        if safety_eval.is_emergency and safety_eval.override_reply:
            return self._build_emergency_response(
                request=request,
                session_id=session_id,
                user_text=user_text,
                effective_role=effective_role,
                safety_eval=safety_eval,
                history=history,
            )

        retrieved_passages, sources, effective_system_instruction = self._prepare_rag_and_prompt(
            user_text=user_text,
            effective_role=effective_role,
            safety_eval=safety_eval,
            history=history,
        )

        current_context = list(history)
        current_context.append({"role": "user", "content": user_text})
        image_bytes, image_mime_type = self._decode_image_attachment(request)

        try:
            extra_kwargs = {}
            if image_bytes and self._supports_image_kwargs:
                extra_kwargs["image_bytes"] = image_bytes
                extra_kwargs["image_mime_type"] = image_mime_type

            llm_result = self.llm_service.generate_chat_response(
                messages=current_context,
                system_instruction=effective_system_instruction,
                **extra_kwargs,
            )
        except (RateLimitExceededError, ServiceUnavailableError, Exception) as e:
            logger.warning(f"LLM unavailable during chat turn (session={session_id}): {type(e).__name__}")
            return self._build_unavailable_fallback_response(
                session_id=session_id,
                user_text=user_text,
                request_language=request.language,
                effective_role=effective_role,
                safety_eval=safety_eval,
                history=history,
                retrieved_passages=retrieved_passages,
                sources=sources,
            )

        return self._finalize_llm_response(
            request=request,
            session_id=session_id,
            user_text=user_text,
            effective_role=effective_role,
            safety_eval=safety_eval,
            history=history,
            sources=sources,
            llm_result=llm_result,
        )

    def stream_message(
        self,
        request: ChatRequest,
        should_abort: Optional[Callable[[], bool]] = None,
    ) -> Iterator[str]:
        """Stream SSE events (`delta`, `done`, `error`) while preserving all safety, RAG, and memory guarantees."""
        user_text = request.message.strip()
        session_id = request.session_id
        effective_role = self._resolve_role(request.user_role)

        history = self.session_storage.get_history(session_id)
        safety_eval = SafetyClassifier.evaluate(
            current_message=user_text,
            history=history,
        )

        if safety_eval.is_emergency and safety_eval.override_reply:
            emergency_resp = self._build_emergency_response(
                request=request,
                session_id=session_id,
                user_text=user_text,
                effective_role=effective_role,
                safety_eval=safety_eval,
                history=history,
            )
            yield self._format_sse("delta", {"text": emergency_resp.reply})
            yield self._format_sse("done", emergency_resp.model_dump(mode="json"))
            return

        retrieved_passages, sources, effective_system_instruction = self._prepare_rag_and_prompt(
            user_text=user_text,
            effective_role=effective_role,
            safety_eval=safety_eval,
            history=history,
        )

        current_context = list(history)
        current_context.append({"role": "user", "content": user_text})
        image_bytes, image_mime_type = self._decode_image_attachment(request)

        if should_abort and should_abort():
            logger.info(f"Streaming chat aborted before LLM start (session={session_id})")
            return

        emitted_delta = False
        final_llm_result: Optional[Dict[str, Any]] = None

        try:
            supports_stream = callable(getattr(type(self.llm_service), "generate_chat_response_stream", None))
            if supports_stream:
                extra_kwargs = {}
                if image_bytes and self._supports_stream_image_kwargs:
                    extra_kwargs["image_bytes"] = image_bytes
                    extra_kwargs["image_mime_type"] = image_mime_type

                stream_iter = self.llm_service.generate_chat_response_stream(
                    messages=current_context,
                    system_instruction=effective_system_instruction,
                    **extra_kwargs,
                )
            else:
                extra_kwargs = {}
                if image_bytes and self._supports_image_kwargs:
                    extra_kwargs["image_bytes"] = image_bytes
                    extra_kwargs["image_mime_type"] = image_mime_type

                blocking_result = self.llm_service.generate_chat_response(
                    messages=current_context,
                    system_instruction=effective_system_instruction,
                    **extra_kwargs,
                )
                stream_iter = iter([("done", blocking_result)])

            for event_type, payload in stream_iter:
                if should_abort and should_abort():
                    logger.info(f"Streaming chat cancelled mid-stream (session={session_id}); history untouched.")
                    return

                if event_type == "delta" and payload:
                    emitted_delta = True
                    yield self._format_sse("delta", {"text": payload})
                elif event_type == "done":
                    final_llm_result = payload

        except GeneratorExit:
            logger.info(f"Client closed SSE connection early (session={session_id}); history untouched.")
            return
        except (RateLimitExceededError, ServiceUnavailableError, Exception) as e:
            logger.warning(f"LLM stream error (session={session_id}, partial={emitted_delta}): {type(e).__name__}")
            if not emitted_delta:
                fallback_resp = self._build_unavailable_fallback_response(
                    session_id=session_id,
                    user_text=user_text,
                    request_language=request.language,
                    effective_role=effective_role,
                    safety_eval=safety_eval,
                    history=history,
                    retrieved_passages=retrieved_passages,
                    sources=sources,
                )
                yield self._format_sse("delta", {"text": fallback_resp.reply})
                yield self._format_sse("done", fallback_resp.model_dump(mode="json"))
                return

            # Partial stream failed mid-flight: never persist partial turn to history
            import re

            is_en = bool(re.findall(r"[A-Za-zÀ-ÿ]", user_text)) and not re.findall(r"[\u0600-\u06FF]", user_text)
            err_msg = (
                "Connection was interrupted while receiving the reply. Please resend your question."
                if is_en
                else "انقطع الاتصال أثناء استلام الرد. من فضلك أعد إرسال سؤالك لإكمال المساعدة."
            )
            yield self._format_sse("error", {"message": err_msg, "partial": True})
            return

        if should_abort and should_abort():
            logger.info(f"Streaming chat cancelled before history persist (session={session_id})")
            return

        if final_llm_result is None:
            fallback_resp = self._build_unavailable_fallback_response(
                session_id=session_id,
                user_text=user_text,
                request_language=request.language,
                effective_role=effective_role,
                safety_eval=safety_eval,
                history=history,
                retrieved_passages=retrieved_passages,
                sources=sources,
            )
            yield self._format_sse("delta", {"text": fallback_resp.reply})
            yield self._format_sse("done", fallback_resp.model_dump(mode="json"))
            return

        final_resp = self._finalize_llm_response(
            request=request,
            session_id=session_id,
            user_text=user_text,
            effective_role=effective_role,
            safety_eval=safety_eval,
            history=history,
            sources=sources,
            llm_result=final_llm_result,
        )
        yield self._format_sse("done", final_resp.model_dump(mode="json"))

    def _build_unavailable_fallback_response(
        self,
        session_id: str,
        user_text: str,
        request_language: Optional[str],
        effective_role: UserRole,
        safety_eval: Any,
        history: List[Dict[str, str]],
        retrieved_passages: List[Any],
        sources: List[Dict[str, Any]],
    ) -> ChatResponse:
        """Provide a safe, honest RAG-backed or polite fallback when Gemini is unavailable.

        Never exposes raw status codes, exception names, stack traces, or
        internal provider details, and never fabricates diagnoses.
        """
        import re

        ar_chars = len(re.findall(r"[\u0600-\u06FF]", user_text))
        lat_chars = len(re.findall(r"[A-Za-zÀ-ÿ]", user_text))
        is_english_query = lat_chars > ar_chars and ar_chars == 0

        # Filter to reliable retrieved passages (already role-filtered by KnowledgeRetriever)
        reliable_passages = [p for p in (retrieved_passages or []) if getattr(p, "score", 0.0) >= 0.12]

        escalation_details = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=user_text,
            history=history,
            llm_escalation_flag=bool(safety_eval.escalate_to_technician),
        )
        commercial_escalate = (
            escalation_details.booking_pathway in [
                BookingPathway.STANDARD,
                BookingPathway.EMERGENCY_MAINTENANCE,
            ]
            if escalation_details
            else False
        )

        if reliable_passages:
            top_passages = reliable_passages[:2]
            excerpt_lines = []
            for p in top_passages:
                snippet = " ".join(p.text.strip().split())
                if len(snippet) > 320:
                    snippet = snippet[:317].rsplit(" ", 1)[0] + "..."
                page_suffix = f" (ص. {p.page})" if getattr(p, "page", None) else ""
                excerpt_lines.append(f"• **{p.filename}{page_suffix}:** {snippet}")

            if is_english_query:
                raw_reply = (
                    "The live diagnostic assistant is busy right now, so I pulled the closest verified "
                    "details directly from our maintenance manuals:\n\n"
                    + "\n".join(excerpt_lines)
                    + "\n\nPlease try again shortly for a full interactive reply."
                )
                suggested_actions = (
                    ["Disconnect power before any external check", "Try sending your question again shortly"]
                    if effective_role == UserRole.CUSTOMER
                    else ["Review the documented manual reference above", "Try sending your query again shortly"]
                )
            else:
                intro = (
                    "تعذر إتمام التحليل التفاعلي في هذه اللحظة، لكن هذه أقرب المعلومات الموثقة المتوفرة مباشرة في أدلة الصيانة لدينا:"
                    if effective_role == UserRole.CUSTOMER
                    else "يا هندسة، المساعد التفاعلي مشغول لحظياً حالياً، وهذه أقرب البيانات الموثقة من أدلة الصيانة:"
                )
                raw_reply = intro + "\n\n" + "\n".join(excerpt_lines)
                suggested_actions = (
                    ["فصل الكهرباء عن الجهاز قبل أي فحص خارجي آمن", "إعادة إرسال السؤال بعد لحظات للمتابعة"]
                    if effective_role == UserRole.CUSTOMER
                    else ["مراجعة المرجع الفني الموثق أعلاه", "إعادة المحاولة بعد لحظات لاستكمال التشخيص"]
                )

            # Enforce SafetySanitizer on fallback text too
            sanitized_reply, sanitized_actions, final_escalate, auto_warning = SafetySanitizer.sanitize(
                reply=raw_reply,
                suggested_actions=suggested_actions,
                escalate_to_technician=commercial_escalate or safety_eval.escalate_to_technician,
            )
            final_warning = safety_eval.safety_warning or auto_warning

            if final_escalate != commercial_escalate:
                escalation_details = EscalationEngine.build_escalation(
                    safety_eval=safety_eval,
                    current_message=user_text,
                    history=history,
                    llm_escalation_flag=final_escalate,
                )
                commercial_escalate = (
                    escalation_details.booking_pathway in [
                        BookingPathway.STANDARD,
                        BookingPathway.EMERGENCY_MAINTENANCE,
                    ]
                    if escalation_details
                    else False
                )

            self.session_storage.add_turn(
                session_id=session_id,
                user_message=user_text,
                assistant_reply=sanitized_reply,
            )
            return ChatResponse(
                session_id=session_id,
                reply=sanitized_reply,
                language=request_language or ("en" if is_english_query else "ar"),
                suggested_actions=sanitized_actions,
                safety_warning=final_warning,
                escalate_to_technician=commercial_escalate,
                hazard_level=safety_eval.hazard_level,
                escalation_details=escalation_details,
                sources=sources,
                user_role=effective_role,
                repair_report=None,
            )

        # No relevant local manual match: clean, honest, non-technical retry guidance
        if is_english_query:
            clean_reply = (
                "I'm having a brief delay connecting to the assistant right now. "
                "Please resend your message in a moment, or request a certified technician if the issue is urgent."
            )
            fallback_actions = ["Send your question again in a moment"]
        else:
            clean_reply = (
                "عذراً، أواجه بطئاً مؤقتاً في التحليل الآن. "
                "من فضلك أعد إرسال سؤالك بعد لحظات قليلة، وإذا كانت المشكلة عاجلة يمكنك طلب فني صيانة معتمد عبر حِرفاوي."
            )
            fallback_actions = ["إعادة إرسال السؤال بعد لحظات", "طلب فني صيانة معتمد عند الحاجة"]

        return ChatResponse(
            session_id=session_id,
            reply=clean_reply,
            language=request_language or ("en" if is_english_query else "ar"),
            suggested_actions=fallback_actions,
            safety_warning=safety_eval.safety_warning,
            escalate_to_technician=commercial_escalate,
            hazard_level=safety_eval.hazard_level,
            escalation_details=escalation_details,
            sources=[],
            user_role=effective_role,
            repair_report=None,
        )
