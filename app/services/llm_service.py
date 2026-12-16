"""LLM Service Provider Layer.

Defines an abstract BaseLLMService interface and provides a production-ready
adapter for Google Gemini using the official unified google-genai SDK.
"""

import json
import logging
import threading
from abc import ABC, abstractmethod
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Base exception for LLM provider errors."""

    pass


class RateLimitExceededError(LLMError):
    """Raised when the free-tier rate limit or daily quota is exceeded (HTTP 429)."""

    pass


class ServiceUnavailableError(LLMError):
    """Raised when the upstream AI model is temporarily unavailable or timed out."""

    pass


class BaseLLMService(ABC):
    """Abstract interface for LLM providers."""

    @abstractmethod
    def generate_chat_response(
        self,
        messages: List[Dict[str, str]],
        system_instruction: str,
        image_bytes: Optional[bytes] = None,
        image_mime_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate a structured response for a multi-turn conversation.

        Args:
            messages: List of turns [{"role": "user"|"model", "content": "..."}]
            system_instruction: The core prompt guiding persona and rules.
            image_bytes: Optional raw bytes of user-uploaded appliance image.
            image_mime_type: MIME type of the uploaded image (e.g. image/jpeg, image/png).

        Returns:
            Parsed dictionary matching ChatResponse fields.
        """
        pass

    def generate_chat_response_stream(
        self,
        messages: List[Dict[str, str]],
        system_instruction: str,
        image_bytes: Optional[bytes] = None,
        image_mime_type: Optional[str] = None,
    ) -> Iterator[Tuple[str, Any]]:
        """Stream response events as ('delta', str) followed by ('done', dict).

        Default implementation wraps generate_chat_response for mock/non-streaming providers.
        """
        result = self.generate_chat_response(
            messages=messages,
            system_instruction=system_instruction,
            image_bytes=image_bytes,
            image_mime_type=image_mime_type,
        )
        reply = result.get("reply") or ""
        if reply:
            yield ("delta", reply)
        yield ("done", result)


class StreamingJSONReplyExtractor:
    """Incrementally extracts decoded `"reply"` string deltas from a streaming JSON object."""

    _SEEK_START = 0
    _SEEK_KEY = 1
    _READ_KEY = 2
    _SEEK_COLON = 3
    _SEEK_REPLY_QUOTE = 4
    _IN_REPLY = 5
    _SKIP_VALUE = 6
    _FINISHED = 7

    _SIMPLE_ESCAPES = {
        '"': '"',
        "\\": "\\",
        "/": "/",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
    }

    def __init__(self) -> None:
        self._state = self._SEEK_START
        self._depth = 0
        self._key_buf: List[str] = []
        self._is_reply_key = False
        self._escape = False
        self._unicode_buf: Optional[str] = None
        self._high_surrogate: Optional[int] = None
        self._skip_in_str = False
        self._skip_escape = False

    def _flush_surrogate(self) -> str:
        if self._high_surrogate is not None:
            ch = chr(self._high_surrogate)
            self._high_surrogate = None
            return ch
        return ""

    def _decode_string_char(self, ch: str) -> Tuple[Optional[str], bool]:
        """Process one char inside a JSON string. Returns (decoded_text_or_None, string_closed)."""
        if self._unicode_buf is not None:
            if ch in "0123456789abcdefABCDEF":
                self._unicode_buf += ch
                if len(self._unicode_buf) == 4:
                    code = int(self._unicode_buf, 16)
                    self._unicode_buf = None
                    if 0xD800 <= code <= 0xDBFF:
                        prefix = self._flush_surrogate()
                        self._high_surrogate = code
                        return prefix or None, False
                    if 0xDC00 <= code <= 0xDFFF and self._high_surrogate is not None:
                        hi = self._high_surrogate
                        self._high_surrogate = None
                        combined = 0x10000 + ((hi - 0xD800) << 10) + (code - 0xDC00)
                        return chr(combined), False
                    prefix = self._flush_surrogate()
                    return prefix + chr(code), False
                return None, False
            # Malformed \u escape fallback
            bad = "\\u" + self._unicode_buf + ch
            self._unicode_buf = None
            return self._flush_surrogate() + bad, False

        if self._escape:
            self._escape = False
            if ch == "u":
                self._unicode_buf = ""
                return None, False
            prefix = self._flush_surrogate()
            mapped = self._SIMPLE_ESCAPES.get(ch)
            return prefix + (mapped if mapped is not None else ch), False

        if ch == "\\":
            self._escape = True
            return None, False

        if ch == '"':
            return self._flush_surrogate() or None, True

        prefix = self._flush_surrogate()
        return prefix + ch, False

    def feed(self, chunk: str) -> str:
        """Consume a raw JSON text chunk and return any newly decoded `reply` delta."""
        if not chunk or self._state == self._FINISHED:
            return ""

        out: List[str] = []
        for ch in chunk:
            st = self._state
            if st == self._FINISHED:
                break
            if st == self._SEEK_START:
                if ch == "{":
                    self._depth = 1
                    self._state = self._SEEK_KEY
            elif st == self._SEEK_KEY:
                if ch.isspace() or ch == ",":
                    continue
                if ch == '"':
                    self._key_buf.clear()
                    self._escape = False
                    self._unicode_buf = None
                    self._high_surrogate = None
                    self._state = self._READ_KEY
                elif ch == "}":
                    self._state = self._FINISHED
            elif st == self._READ_KEY:
                decoded, closed = self._decode_string_char(ch)
                if decoded:
                    self._key_buf.append(decoded)
                if closed:
                    self._is_reply_key = "".join(self._key_buf) == "reply"
                    self._key_buf.clear()
                    self._state = self._SEEK_COLON
            elif st == self._SEEK_COLON:
                if ch.isspace():
                    continue
                if ch == ":":
                    self._state = self._SEEK_REPLY_QUOTE if self._is_reply_key else self._SKIP_VALUE
            elif st == self._SEEK_REPLY_QUOTE:
                if ch.isspace():
                    continue
                if ch == '"':
                    self._escape = False
                    self._unicode_buf = None
                    self._high_surrogate = None
                    self._state = self._IN_REPLY
                else:
                    # reply value is null or non-string; skip until next key
                    self._state = self._SKIP_VALUE
                    if ch == "{":
                        self._depth += 1
                    elif ch == "[":
                        self._depth += 1
                    elif ch == ",":
                        self._state = self._SEEK_KEY
                    elif ch == "}":
                        self._state = self._FINISHED
            elif st == self._IN_REPLY:
                decoded, closed = self._decode_string_char(ch)
                if decoded:
                    out.append(decoded)
                if closed:
                    self._state = self._FINISHED
            elif st == self._SKIP_VALUE:
                if self._skip_in_str:
                    if self._skip_escape:
                        self._skip_escape = False
                    elif ch == "\\":
                        self._skip_escape = True
                    elif ch == '"':
                        self._skip_in_str = False
                else:
                    if ch == '"':
                        self._skip_in_str = True
                    elif ch in "{[":
                        self._depth += 1
                    elif ch in "}]":
                        self._depth -= 1
                        if self._depth <= 0:
                            self._state = self._FINISHED
                    elif ch == "," and self._depth == 1:
                        self._state = self._SEEK_KEY

        return "".join(out)


class GeminiLLMService(BaseLLMService):
    """Google Gemini adapter using the official google-genai SDK.

    Primary Model: gemini-flash-lite-latest (fast, multimodal, Arabic dialect-aware)
    Free Tier Limits: 15 RPM, 1,000,000 TPM, 1,500 RPD.
    """

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-flash-lite-latest",
        timeout_ms: int = 12000,
        retry_attempts: int = 2,
        max_output_tokens: int = 1200,
        fallback_model: Optional[str] = "gemini-3.1-flash-lite",
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.fallback_model = fallback_model
        self.timeout_ms = timeout_ms
        self.retry_attempts = max(1, retry_attempts)
        self.max_output_tokens = max_output_tokens
        self._client = None

        if self.api_key and self.api_key != "your_gemini_api_key_here":
            try:
                from google import genai
                from google.genai import types

                http_options = types.HttpOptions(
                    timeout=self.timeout_ms,
                    retry_options=types.HttpRetryOptions(
                        attempts=self.retry_attempts,
                        initial_delay=1.0,
                        max_delay=4.0,
                        exp_base=2.0,
                        jitter=0.5,
                        # Retry transient server/timeout errors; never waste latency retrying 429 quota
                        http_status_codes=[408, 500, 502, 503, 504],
                    ),
                )
                self._client = genai.Client(api_key=self.api_key, http_options=http_options)
            except Exception as e:
                logger.error(f"Failed to initialize Google GenAI client: {e}")

    @property
    def is_configured(self) -> bool:
        """Check if a valid API key is present."""
        return bool(self._client is not None and self.api_key and self.api_key != "your_gemini_api_key_here")

    @staticmethod
    def _unconfigured_response() -> Dict[str, Any]:
        return {
            "reply": "مرحباً بك في خدمة حِرفاوي! لم يتم ضبط مفتاح Gemini API Key في ملف .env بعد. يرجى إضافة المفتاح لبدء المحادثة.",
            "suggested_actions": ["إضافة GEMINI_API_KEY في ملف .env", "إعادة تشغيل الخادم"],
            "safety_warning": None,
            "escalate_to_technician": False,
            "hazard_level": "SAFE",
            "visual_analysis": None,
        }

    def _build_contents_and_config(
        self,
        messages: List[Dict[str, str]],
        system_instruction: str,
        image_bytes: Optional[bytes] = None,
        image_mime_type: Optional[str] = None,
    ) -> Tuple[List[Any], Any]:
        from google.genai import types

        contents = []
        total_msgs = len(messages)
        for i, msg in enumerate(messages):
            role = "user" if msg["role"] == "user" else "model"
            parts = [types.Part.from_text(text=msg["content"])]

            if role == "user" and i == total_msgs - 1 and image_bytes and image_mime_type:
                parts.append(
                    types.Part.from_bytes(
                        data=image_bytes,
                        mime_type=image_mime_type,
                    )
                )

            contents.append(types.Content(role=role, parts=parts))

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.3,
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
        )
        return contents, config

    @staticmethod
    def _build_fallback_config(system_instruction: str, max_output_tokens: int) -> Any:
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.3,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json",
            http_options=types.HttpOptions(
                timeout=10000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    @staticmethod
    def _should_try_fallback(exc: Exception, self_model: str, fallback_model: Optional[str]) -> bool:
        err = str(exc)
        is_quota = "429" in err or "RESOURCE_EXHAUSTED" in err
        is_transient = any(
            tok in err.upper()
            for tok in ("503", "502", "504", "500", "UNAVAILABLE", "TIMEOUT", "TIMED OUT", "CONNECTION", "RESET")
        )
        return bool(
            not is_quota
            and is_transient
            and fallback_model
            and fallback_model != self_model
        )

    @staticmethod
    def _parse_json_response(raw_text: str) -> Dict[str, Any]:
        try:
            parsed = json.loads(raw_text)
            return {
                "reply": parsed.get("reply", raw_text),
                "suggested_actions": parsed.get("suggested_actions", []),
                "safety_warning": parsed.get("safety_warning"),
                "escalate_to_technician": bool(parsed.get("escalate_to_technician", False)),
                "hazard_level": parsed.get("hazard_level", "SAFE"),
                "visual_analysis": parsed.get("visual_analysis"),
                "repair_report": parsed.get("repair_report"),
            }
        except json.JSONDecodeError:
            return {
                "reply": raw_text,
                "suggested_actions": [],
                "safety_warning": None,
                "escalate_to_technician": False,
                "hazard_level": "SAFE",
                "visual_analysis": None,
                "repair_report": None,
            }

    @staticmethod
    def _raise_classified_error(exc: Exception) -> None:
        err_msg = str(exc)
        logger.error(f"Gemini API invocation error: {err_msg}")

        if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
            raise RateLimitExceededError("AI quota temporarily reached.")
        if any(
            tok in err_msg.upper()
            for tok in ("503", "502", "504", "500", "UNAVAILABLE", "TIMEOUT", "TIMED OUT", "CONNECTION", "RESET")
        ):
            raise ServiceUnavailableError("AI service temporarily unavailable.")
        raise LLMError("AI service error.")

    def generate_chat_response(
        self,
        messages: List[Dict[str, str]],
        system_instruction: str,
        image_bytes: Optional[bytes] = None,
        image_mime_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate response from Gemini with JSON output format and optional image analysis."""
        if not self.is_configured:
            return self._unconfigured_response()

        try:
            contents, config = self._build_contents_and_config(
                messages=messages,
                system_instruction=system_instruction,
                image_bytes=image_bytes,
                image_mime_type=image_mime_type,
            )

            try:
                response = self._client.models.generate_content(
                    model=self.model_name,
                    contents=contents,
                    config=config,
                )
            except Exception as primary_exc:
                if self._should_try_fallback(primary_exc, self.model_name, self.fallback_model):
                    logger.warning(
                        f"Primary Gemini model '{self.model_name}' transiently failed ({str(primary_exc)[:120]}); "
                        f"attempting single Free Tier fallback '{self.fallback_model}'."
                    )
                    fallback_config = self._build_fallback_config(system_instruction, self.max_output_tokens)
                    response = self._client.models.generate_content(
                        model=self.fallback_model,
                        contents=contents,
                        config=fallback_config,
                    )
                else:
                    raise

            raw_text = response.text or "{}"
            return self._parse_json_response(raw_text)

        except Exception as e:
            self._raise_classified_error(e)

    def generate_chat_response_stream(
        self,
        messages: List[Dict[str, str]],
        system_instruction: str,
        image_bytes: Optional[bytes] = None,
        image_mime_type: Optional[str] = None,
    ) -> Iterator[Tuple[str, Any]]:
        """Stream structured JSON reply deltas followed by the final parsed response dictionary."""
        if not self.is_configured:
            unconfigured = self._unconfigured_response()
            yield ("delta", unconfigured["reply"])
            yield ("done", unconfigured)
            return

        try:
            contents, config = self._build_contents_and_config(
                messages=messages,
                system_instruction=system_instruction,
                image_bytes=image_bytes,
                image_mime_type=image_mime_type,
            )

            raw_chunks: List[str] = []
            extractor = StreamingJSONReplyExtractor()
            emitted_any_delta = False

            def _stream_model(target_model: str, target_config: Any) -> Iterator[Tuple[str, Any]]:
                nonlocal emitted_any_delta
                stream_iter = self._client.models.generate_content_stream(
                    model=target_model,
                    contents=contents,
                    config=target_config,
                )
                for chunk in stream_iter:
                    chunk_text = getattr(chunk, "text", None) or ""
                    if not chunk_text:
                        continue
                    raw_chunks.append(chunk_text)
                    delta = extractor.feed(chunk_text)
                    if delta:
                        emitted_any_delta = True
                        yield ("delta", delta)

            try:
                yield from _stream_model(self.model_name, config)
            except Exception as primary_exc:
                # Only try fallback if no delta was streamed yet so partial replies never mix
                if not emitted_any_delta and self._should_try_fallback(
                    primary_exc, self.model_name, self.fallback_model
                ):
                    logger.warning(
                        f"Primary Gemini stream '{self.model_name}' transiently failed ({str(primary_exc)[:120]}); "
                        f"attempting single Free Tier fallback '{self.fallback_model}'."
                    )
                    raw_chunks.clear()
                    extractor = StreamingJSONReplyExtractor()
                    fallback_config = self._build_fallback_config(system_instruction, self.max_output_tokens)
                    yield from _stream_model(self.fallback_model, fallback_config)
                else:
                    raise

            raw_text = "".join(raw_chunks) or "{}"
            parsed = self._parse_json_response(raw_text)
            if not emitted_any_delta and parsed.get("reply"):
                yield ("delta", parsed["reply"])
            yield ("done", parsed)

        except Exception as e:
            self._raise_classified_error(e)


_llm_service_lock = threading.Lock()
_llm_service_cache: Dict[Tuple[str, str, str, str, int, int, int], BaseLLMService] = {}


def clear_llm_service_cache() -> None:
    """Clear cached LLM service instances (useful for isolated tests)."""
    with _llm_service_lock:
        _llm_service_cache.clear()


def get_llm_service(settings: Optional[Settings] = None) -> BaseLLMService:
    """Factory returning a cached LLM service singleton per configuration key."""
    cfg = settings or get_settings()
    provider = cfg.LLM_PROVIDER.lower()

    if provider != "gemini":
        # Future providers (e.g. OpenAI, Groq) can be plugged in here
        raise ValueError(f"Unsupported LLM provider: {cfg.LLM_PROVIDER}")

    timeout_ms = getattr(cfg, "GEMINI_TIMEOUT_MS", 12000)
    retry_attempts = getattr(cfg, "GEMINI_RETRY_ATTEMPTS", 2)
    max_tokens = getattr(cfg, "GEMINI_MAX_OUTPUT_TOKENS", 1200)
    fallback_model = getattr(cfg, "GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite")

    cache_key = (
        provider,
        cfg.GEMINI_API_KEY,
        cfg.GEMINI_MODEL,
        fallback_model or "",
        timeout_ms,
        retry_attempts,
        max_tokens,
    )

    with _llm_service_lock:
        service = _llm_service_cache.get(cache_key)
        if service is None:
            service = GeminiLLMService(
                api_key=cfg.GEMINI_API_KEY,
                model_name=cfg.GEMINI_MODEL,
                timeout_ms=timeout_ms,
                retry_attempts=retry_attempts,
                max_output_tokens=max_tokens,
                fallback_model=fallback_model,
            )
            _llm_service_cache[cache_key] = service
        return service
