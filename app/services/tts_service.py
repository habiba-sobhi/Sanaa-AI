"""Zero-Cost Multilingual Text-to-Speech Service (Phase B).

Uses `edge-tts` (LGPL-3.0 / MIT, free, no API key or billing account required)
to synthesize natural neural speech for:
- Egyptian Arabic (ar-EG-SalmaNeural, ar-EG-ShakirNeural)
- Modern Standard Arabic (ar-SA-ZariyahNeural, ar-SA-HamedNeural)
- English (en-US-JennyNeural, en-US-GuyNeural)
- French (fr-FR-YvetteNeural, fr-FR-YvesNeural)
- Spanish (es-ES-ElviraNeural, es-ES-AlvaroNeural)

IMPORTANT LIMITATION:
`edge-tts` communicates with Microsoft Edge's unofficial online Read Aloud endpoint.
It carries no commercial SLA and may occasionally throttle or close WebSocket
connections. Callers must support automatic fallback to the browser Web Speech API
whenever this service raises `TTSUnavailableError`.
"""

import asyncio
import logging
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class TTSUnavailableError(Exception):
    """Raised when edge-tts is unavailable, timed out, or returns empty audio."""


# Voice fallback chains verified against live edge-tts voice catalog
VOICE_CHAINS: Dict[Tuple[str, str], List[str]] = {
    ("ar-EG", "female"): ["ar-EG-SalmaNeural"],
    ("ar-EG", "male"): ["ar-EG-ShakirNeural", "ar-EG-SalmaNeural", "ar-SA-HamedNeural"],
    ("ar-SA", "female"): ["ar-SA-ZariyahNeural", "ar-EG-SalmaNeural"],
    ("ar-SA", "male"): ["ar-SA-HamedNeural", "ar-EG-ShakirNeural", "ar-SA-ZariyahNeural"],
    ("en-US", "female"): ["en-US-GuyNeural", "en-US-JennyNeural", "en-US-AriaNeural"],
    ("en-US", "male"): ["en-US-GuyNeural", "en-US-AndrewNeural"],
    ("fr-FR", "female"): ["fr-FR-YvetteNeural", "fr-FR-VivienneMultilingualNeural"],
    ("fr-FR", "male"): ["fr-FR-YvesNeural", "fr-FR-YvetteNeural"],
    ("es-ES", "female"): ["es-ES-ElviraNeural", "es-ES-XimenaNeural", "es-ES-AlvaroNeural"],
    ("es-ES", "male"): ["es-ES-AlvaroNeural", "es-ES-ElviraNeural"],
}

ALLOWED_VOICES = {v for chain in VOICE_CHAINS.values() for v in chain}

# Language detection markers
_EGYPTIAN_MARKERS = (
    "مش ", "مفيش", "مافيش", "ازاي", "إزاي", "عشان", "علشان", "دلوقتي",
    "بتاع", "بتعمل", "بتنزل", "بتعصر", "بتسرب", "بتكهرب", "بتكتك", "بتزن",
    "بتفصل", "بتلف", "مبتعصرش", "مبتصرفش", "مبتسقعش", "حضرتك", "يا فندم",
    "يا هندسة", "يا أسطى", "كده", "حاجة", "مية", "ميه", "الفيشة", "بص ",
    "شامم", "ريحة ", "فوق أوتوماتيك", "خالص", "برضه", "تلاجة", "غسالتك",
    "ده ", "دي ", "دول ", "كمان", "أوي", "اوي", "اللي ", "معناه ", "خلي بالك",
    "لو سمحت", "ابعتلي", "قوللي", "شوفلي", "ممكن تكون", "ممكن يكون", "بنفسك",
    "كويس", "الطلمبة", "البريزة", "الحلة", "الكاوتشة", "الماتور", "فيها ",
    "منها ", "عندك", "متني", "فضلت", "طيب", "أيوة", "معلش", "تمام",
)
# General Egyptian colloquial negative circumfix pattern: مـ / ما + verb stem + ـش
_EGYPTIAN_NEG_VERB_RE = re.compile(r"(?:^|\s)(?:ما|م)[\u0621-\u064A]{2,}ش(?=$|[\s،.؟!])")
_MSA_EXPLICIT_MARKERS = (
    "يرجى", "يُرجى", "ينبغي", "الرجاء", "فضلاً", "فضلا", "تشير البيانات",
    "بواسطة", "عزيزي", "تجنباً", "حيث إن", "وذلك ل", "مضخة تصريف",
    "التيار الكهربائي", "سوف يتم", "نحيطكم علماً",
)

# Egyptian speech-only pronunciation hints (never alters displayed chat text)
_EGYPTIAN_PRONUNCIATION_MAP: Dict[str, str] = {
    "بص": "بُصّ",
    "الميه": "الْمَيَّة",
    "ميه": "مَيَّة",
    "بتصرف": "بِتِصْرِف",
    "بتطرد": "بِتُطْرُد",
    "بتنزل": "بِتْنَزِّل",
    "بتعصر": "بِتِعْصِر",
    "فضلت": "فِضْلِت",
    "متفتحش": "مَتِفْتَحْش",
    "متلمسش": "مَتِلْمِسْش",
    "متشغلش": "مَتْشَغَّلْش",
    "متحاولش": "مَتْحَاوِلْش",
    "متني": "مَتْنِي",
    "كويس": "كْوَيِّس",
    "عشان": "عَشَان",
    "علشان": "عَلَشَان",
    "واضح": "وَاضِح",
    "ممكن": "مُمْكِن",
    "الغسالة": "الْغَسَّالَة",
    "الثلاجة": "التَّلَّاجَة",
    "التلاجة": "التَّلَّاجَة",
    "الطلمبة": "الطُّلُمْبَة",
    "الفيشة": "الْفِيشَة",
    "بنفسك": "بِنَفْسَك",
    "ابعتلي": "ابْعَتْلِي",
    "لو سمحت": "لَوْ سَمَحْت",
    "يا فندم": "يَا فَنْدَم",
    "يا هندسة": "يَا هَنْدَسَة",
    "جرب": "جَرَّب",
    "الأول": "الْأَوَّل",
    "تفصل": "تِفْصِل",
    "وبعدين": "وَبَعْدِين",
    "اللي": "اللِّي",
    "تحت": "تَحْت",
    "نضفه": "نَضَّفُه",
    "تحجز": "تِحْجِز",
    # Common Egyptian colloquial function words & connectors
    "مش": "مِش",
    "مفيش": "مَفِيش",
    "مافيش": "مَافِيش",
    "كده": "كِدَه",
    "أوي": "أَوِي",
    "لسه": "لِسَّه",
    "دلوقتي": "دِلْوَقْتِي",
    "يعني": "يَعْنِي",
    "إيه": "إِيه",
    "فين": "فِين",
    "إزاي": "إِزَّاي",
    "برضو": "بَرْضُو",
    "خلاص": "خَلَاص",
    "تاني": "تَانِي",
    "هنا": "هِنَا",
    "عندي": "عَنْدِي",
    "عندك": "عَنْدَك",
    "معاك": "مَعَاك",
    "فيها": "فِيهَا",
    "منها": "مِنْهَا",
    # Common Egyptian troubleshooting verbs & appliances
    "بتنقط": "بِتْنَقَّط",
    "بينقط": "بِيْنَقَّط",
    "بتسخن": "بِتِسْخَن",
    "بيسخن": "بِيِسْخَن",
    "بتفصل": "بِتِفْصِل",
    "بيفصل": "بِيِفْصِل",
    "بتعمل": "بِتِعْمِل",
    "بيعمل": "بِيِعْمِل",
    "بتقف": "بِتُقَف",
    "بيقف": "بِيُقَف",
    "هتحتاج": "هَتِحْتَاج",
    "مبتشتغلش": "مَبْتِشْتَغَلْش",
    "مبيشتغلش": "مَبْيِشْتَغَلْش",
    "مبتبردش": "مَبْتِبْرَدْش",
    "مبيبردش": "مَبْيِبْرَدْش",
    "التكييف": "التَّكْيِيف",
    "السخان": "السَّخَّان",
    "البوتاجاز": "الْبُوتَاجَاز",
    "الكهربا": "الْكَهْرَبَا",
    "الموتور": "الْمُوتُور",
    "الخرطوم": "الْخَرْطُوم",
}
_EGYPTIAN_PRONUNCIATION_PATTERNS = [
    (re.compile(rf"(?<![\u0621-\u064A]){re.escape(src)}(?![\u0621-\u064A])"), dst)
    for src, dst in sorted(_EGYPTIAN_PRONUNCIATION_MAP.items(), key=lambda x: -len(x[0]))
]
_ARABIC_TATWEEL_BEFORE_LATIN_RE = re.compile(r"\bالـ\s+(?=[A-Za-z])")
_ENGLISH_WORDS_RE = re.compile(
    r"\b(the|and|for|with|please|check|unplug|clean|cleaning|washing|machine|drain|pump|filter|error|turn|off|before|after|your|you|is|are|carefully|inspect|hello|thanks)\b",
    re.IGNORECASE,
)
_FRENCH_CHARS_RE = re.compile(r"[àâçéèêëîïôùûüÿœæ]", re.IGNORECASE)
_FRENCH_WORDS_RE = re.compile(
    r"\b(le|la|les|des|une|est|pour|avec|veuillez|vérifier|verifier|laver|eau|filtre|problème|pas|dans|sur|débrancher|debrancher|bonjour|merci|vidange|votre|vous)\b",
    re.IGNORECASE,
)
_SPANISH_CHARS_RE = re.compile(r"[ñ¿¡áíóú]", re.IGNORECASE)
_SPANISH_WORDS_RE = re.compile(
    r"\b(el|los|las|una|para|por|con|favor|verificar|revise|lavadora|agua|filtro|problema|está|esta|desenchufe|hola|gracias|desagüe|desague|su|por favor)\b",
    re.IGNORECASE,
)

# Sanitization & PII redaction regexes (never transmit secrets/PII externally)
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_EG_PHONE_RE = re.compile(r"(?:\+?20[\s-]?|0)1[0125][\d\s-]{8,10}\b")
_SECRET_TOKEN_RE = re.compile(r"\b(?:AIza[0-9A-Za-z_-]{15,}|sk-[0-9A-Za-z]{12,}|Bearer\s+\S+)\b")
_LONG_DIGIT_ID_RE = re.compile(r"\b\d{10,}\b")
_EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]"
)
_MD_SYNTAX_RE = re.compile(r"[#*`_~>{}\[\]|\\]")
_JSON_KEY_RE = re.compile(r'"([a-zA-Z0-9_]+)"\s*:')
_MULTI_SPACE_RE = re.compile(r"\s+")

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-zÀ-ÿ]")
_SCRIPT_RUN_RE = re.compile(r"([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+)*|[A-Za-zÀ-ÿ0-9]+(?:\s+[A-Za-zÀ-ÿ0-9]+)*)")


def sanitize_tts_text(text: str) -> str:
    """Strip Markdown, JSON syntax, URLs, emojis, and sensitive PII prior to TTS."""
    if not text:
        return ""

    cleaned = _CODE_FENCE_RE.sub(" ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)

    # Redact sensitive user PII or keys so they are never sent externally
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    cleaned = _EG_PHONE_RE.sub(" ", cleaned)
    cleaned = _SECRET_TOKEN_RE.sub(" ", cleaned)
    cleaned = _LONG_DIGIT_ID_RE.sub(" ", cleaned)

    # Remove Arabic tatweel definite-article prefix directly before foreign technical terms
    cleaned = _ARABIC_TATWEEL_BEFORE_LATIN_RE.sub("", cleaned)

    # Remove JSON formatting, emojis, markdown syntax, bullets
    cleaned = _JSON_KEY_RE.sub(" ", cleaned)
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = _MD_SYNTAX_RE.sub(" ", cleaned)
    cleaned = cleaned.replace('"', " ").replace("•", " ").replace("—", ", ")
    # Convert leading numbered list markers like "1. " into cleaner pause
    cleaned = re.sub(r"(?m)^\s*\d+[\.\)]\s*", "", cleaned)

    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def apply_egyptian_pronunciation_hints(text: str) -> str:
    """Apply lightweight Egyptian vowel hints for speech synthesis only."""
    if not text:
        return text
    hinted = text
    for pattern, replacement in _EGYPTIAN_PRONUNCIATION_PATTERNS:
        hinted = pattern.sub(replacement, hinted)
    return hinted


_ABDULLAH_PRONUNCIATION_MAP: Dict[str, str] = {
    "هم": "هُمَّ",
    "ماركة": "مَارْكَة",
    "عطل": "عُطْل",
    "فلتر": "فِلْتَر",
    "مشكلة": "مُشْكِلَة",
    "جهاز": "جِهَاز",
    "كهرباء": "كَهْرَبَا",
    "المياه": "الْمَيَّة",
    "صيانة": "صِيَانَة",
    "طلمبة": "طُلُمْبَة",
    "التكتكه": "التَّاكْتَاكَة",
    "التكتكة": "التَّاكْتَاكَة",
    "المايه": "المَايَة",
    "أسهل": "أَسْهَل",
    "حرفاوي": "حِيرْفَاوِي",
    "حِرفاوي": "حِيرْفَاوِي",
}
_ABDULLAH_PRONUNCIATION_PATTERNS = [
    (re.compile(rf"(?<![\u0621-\u064A]){re.escape(src)}(?![\u0621-\u064A])"), dst)
    for src, dst in sorted(_ABDULLAH_PRONUNCIATION_MAP.items(), key=lambda x: -len(x[0]))
]


def apply_abdullah_pronunciation_hints(text: str) -> str:
    """Apply targeted Egyptian pronunciation normalization for VoiceTut-TTS (Abdullah) input only."""
    if not text:
        return text
    hinted = text
    for pattern, replacement in _ABDULLAH_PRONUNCIATION_PATTERNS:
        hinted = pattern.sub(replacement, hinted)
    return hinted


def _normalize_lang_hint(hint: Optional[str]) -> Optional[str]:
    if not hint:
        return None
    h = hint.strip().lower()
    if h in ("auto", ""):
        return None
    if h in ("ar-eg", "egy", "ar_eg"):
        return "ar-EG"
    if h in ("ar", "ar-sa", "ar-xa", "msa", "ar_sa"):
        return "ar-SA"
    if h.startswith("en"):
        return "en-US"
    if h.startswith("fr"):
        return "fr-FR"
    if h.startswith("es"):
        return "es-ES"
    return None


def _detect_latin_language(text: str) -> str:
    """Distinguish English, French, and Spanish for Latin-script text."""
    en_score = len(_ENGLISH_WORDS_RE.findall(text)) * 3
    fr_score = len(_FRENCH_CHARS_RE.findall(text)) * 2 + len(_FRENCH_WORDS_RE.findall(text)) * 3
    es_score = len(_SPANISH_CHARS_RE.findall(text)) * 2 + len(_SPANISH_WORDS_RE.findall(text)) * 3
    # Spanish upside-down punctuation or ñ is definitive
    if "ñ" in text.lower() or "¿" in text or "¡" in text:
        es_score += 5
    # French cedilla or oe/è/ê/à is strong indicator
    if any(ch in text.lower() for ch in ("ç", "œ", "è", "ê", "à", "ù", "û", "î")):
        fr_score += 4

    if fr_score > es_score and fr_score > en_score and fr_score >= 3:
        return "fr-FR"
    if es_score > fr_score and es_score > en_score and es_score >= 3:
        return "es-ES"
    return "en-US"


def detect_tts_language(text: str, hint: Optional[str] = None) -> str:
    """Reliably detect primary target language across ar-EG, ar-SA, en-US, fr-FR, es-ES."""
    explicit = _normalize_lang_hint(hint)
    if explicit:
        return explicit

    ar_count = len(_ARABIC_CHAR_RE.findall(text))
    latin_count = len(_LATIN_CHAR_RE.findall(text))

    if ar_count > 0 and ar_count >= latin_count * 0.4:
        lowered = text.lower()
        if _EGYPTIAN_NEG_VERB_RE.search(lowered) or any(marker in lowered for marker in _EGYPTIAN_MARKERS):
            return "ar-EG"
        if any(marker in lowered for marker in _MSA_EXPLICIT_MARKERS):
            return "ar-SA"
        # Default neutral Arabic home-maintenance responses to Egyptian Arabic
        return "ar-EG"

    if latin_count > 0:
        return _detect_latin_language(text)

    return "ar-EG"


_SPEAKABLE_CHAR_RE = re.compile(r"[\u0600-\u06FFA-Za-zÀ-ÿ0-9]")


def split_language_segments(text: str, primary_lang: str) -> List[Tuple[str, str]]:
    """Split mixed-language text into contiguous (segment_text, lang_code) chunks.

    Tiny inline alphanumeric tokens (e.g. error code E03) inside Arabic stay grouped
    with the Arabic segment unless a substantial Latin phrase appears, keeping
    network latency low (max 4 segments). Punctuation-only fragments are skipped.
    """
    if not text:
        return []

    is_primary_arabic = primary_lang.startswith("ar")
    latin_target = "en-US" if is_primary_arabic else primary_lang

    raw_parts = re.split(r"([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9\s,'\-]{4,}[A-Za-zÀ-ÿ0-9])", text)
    segments: List[Tuple[str, str]] = []

    for part in raw_parts:
        chunk = part.strip()
        if not chunk or not _SPEAKABLE_CHAR_RE.search(chunk):
            continue
        ar_chars = len(_ARABIC_CHAR_RE.findall(chunk))
        lat_chars = len(_LATIN_CHAR_RE.findall(chunk))

        if ar_chars == 0 and (len(chunk.split()) >= 2 or lat_chars >= 6):
            seg_lang = _detect_latin_language(chunk) if is_primary_arabic else latin_target
        elif is_primary_arabic:
            seg_lang = primary_lang
        else:
            seg_lang = "ar-EG" if ar_chars > lat_chars else latin_target

        if segments and segments[-1][1] == seg_lang:
            segments[-1] = (f"{segments[-1][0]} {chunk}", seg_lang)
        else:
            segments.append((chunk, seg_lang))

    # Cap at 4 segments by merging tail if needed to keep synthesis responsive
    while len(segments) > 4:
        last_text, _ = segments.pop()
        prev_text, prev_lang = segments[-1]
        segments[-1] = (f"{prev_text} {last_text}", prev_lang)

    return segments or [(text, primary_lang)]


class EdgeTTSService:
    """Zero-cost neural TTS adapter powered by Python `edge-tts` with optional Colab Abdullah routing."""

    def __init__(
        self,
        timeout_seconds: float = 4.0,
        colab_tts_url: Optional[str] = None,
        colab_tts_token: Optional[str] = None,
        colab_timeout_seconds: Optional[float] = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._explicit_colab_url = self._normalize_colab_url(colab_tts_url)
        self._explicit_colab_token = (colab_tts_token or "").strip() or None
        self._explicit_colab_timeout = colab_timeout_seconds

    @staticmethod
    def _normalize_colab_url(url: Optional[str]) -> Optional[str]:
        cleaned = (url or "").strip().rstrip("/")
        for suffix in ("/synthesize", "/health"):
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].rstrip("/")
        return cleaned or None

    def _get_colab_config(self) -> Tuple[Optional[str], Optional[str], float]:
        """Resolve Colab TTS URL, token, and timeout dynamically from .env/environ unless explicitly set."""
        if self._explicit_colab_url is not None:
            return (
                self._explicit_colab_url,
                self._explicit_colab_token,
                self._explicit_colab_timeout if self._explicit_colab_timeout is not None else 8.0,
            )

        import os
        url: Optional[str] = None
        token: Optional[str] = None
        timeout_val: Optional[float] = None

        try:
            from dotenv import dotenv_values

            env_vals = dotenv_values(".env")
            url = env_vals.get("COLAB_TTS_URL")
            token = env_vals.get("COLAB_TTS_TOKEN")
            raw_to = env_vals.get("COLAB_TTS_TIMEOUT_SECONDS")
            if raw_to:
                timeout_val = float(raw_to)
        except Exception:
            pass

        url = self._normalize_colab_url(url or os.environ.get("COLAB_TTS_URL"))
        token = (token or os.environ.get("COLAB_TTS_TOKEN") or "").strip() or None
        if timeout_val is None:
            try:
                timeout_val = float(os.environ.get("COLAB_TTS_TIMEOUT_SECONDS", "8.0"))
            except ValueError:
                timeout_val = 8.0
        return url, token, timeout_val

    async def _synthesize_colab_abdullah(
        self,
        text: str,
        colab_url: Optional[str] = None,
        colab_token: Optional[str] = None,
        colab_timeout: Optional[float] = None,
    ) -> bytes:
        """Call the optional remote Colab VoiceTut-TTS endpoint for Egyptian Arabic (Abdullah)."""
        if colab_url is None:
            colab_url, colab_token, colab_timeout = self._get_colab_config()
        if not colab_url:
            raise TTSUnavailableError("Colab TTS URL is not configured.")

        import httpx

        headers = {"Content-Type": "application/json"}
        if colab_token:
            headers["X-Colab-TTS-Token"] = colab_token

        timeout_sec = colab_timeout if colab_timeout is not None else 8.0
        timeout = httpx.Timeout(connect=3.0, read=timeout_sec, write=3.0, pool=3.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{colab_url}/synthesize",
                json={"text": text, "speaker": "Abdullah"},
                headers=headers,
            )

        if resp.status_code != 200:
            raise TTSUnavailableError(f"Colab TTS returned HTTP {resp.status_code}.")
        audio_bytes = resp.content
        if not audio_bytes or len(audio_bytes) < 44 or not audio_bytes.startswith(b"RIFF"):
            raise TTSUnavailableError("Colab TTS returned empty or invalid WAV audio.")
        return audio_bytes

    async def _synthesize_single(self, text: str, voice: str) -> bytes:
        import edge_tts

        communicate = edge_tts.Communicate(text=text, voice=voice)
        audio_buffer = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                audio_buffer.extend(chunk["data"])
        if not audio_buffer:
            raise TTSUnavailableError(f"Empty audio stream returned for voice '{voice}'.")
        return bytes(audio_buffer)

    async def _synthesize_with_fallback(
        self,
        text: str,
        lang: str,
        gender: str,
        explicit_voice: Optional[str] = None,
    ) -> Tuple[bytes, str]:
        candidates = list(VOICE_CHAINS.get((lang, gender), VOICE_CHAINS[("ar-EG", "female")]))
        if explicit_voice and explicit_voice in ALLOWED_VOICES:
            if explicit_voice in candidates:
                candidates.remove(explicit_voice)
            candidates.insert(0, explicit_voice)

        last_err: Optional[Exception] = None
        for voice in candidates:
            try:
                audio = await asyncio.wait_for(
                    self._synthesize_single(text, voice),
                    timeout=self.timeout_seconds,
                )
                return audio, voice
            except Exception as exc:
                last_err = exc
                logger.warning(f"edge-tts voice '{voice}' failed, trying fallback: {exc}")

        raise TTSUnavailableError(f"All edge-tts voices failed for lang={lang}: {last_err}")

    async def synthesize_with_metadata(
        self,
        text: str,
        language: Optional[str] = "auto",
        voice_gender: Optional[str] = "female",
        voice: Optional[str] = None,
    ) -> Tuple[bytes, str, str, str, str]:
        """Synthesize sanitized multilingual text, returning (audio_bytes, lang, voice, provider, media_type)."""
        cleaned = sanitize_tts_text(text)
        if not cleaned:
            raise TTSUnavailableError("No speakable text remained after sanitization.")

        gender = "male" if (voice_gender or "").strip().lower() == "male" else "female"
        primary_lang = detect_tts_language(cleaned, language)

        # Try remote Colab VoiceTut-TTS (Abdullah) for Arabic (ar-EG / ar-SA) when configured.
        # Do not silently fall back to SalmaNeural when Colab is configured; raise TTSUnavailableError.
        colab_url, colab_token, colab_timeout = self._get_colab_config()
        if primary_lang in ("ar-EG", "ar-SA") and colab_url and not voice:
            try:
                logger.info(f"TTS routing Arabic request (lang={primary_lang}) to provider=voicetut-colab voice=Abdullah")
                abdullah_text = apply_abdullah_pronunciation_hints(cleaned)
                wav_bytes = await self._synthesize_colab_abdullah(
                    abdullah_text,
                    colab_url=colab_url,
                    colab_token=colab_token,
                    colab_timeout=colab_timeout,
                )
                return wav_bytes, "ar-EG", "Abdullah", "voicetut-colab", "audio/wav"
            except Exception as exc:
                logger.warning(
                    f"Colab VoiceTut-TTS (Abdullah) failed ({type(exc).__name__}: {exc}); no silent Salma fallback."
                )
                raise TTSUnavailableError(f"Colab VoiceTut-TTS (Abdullah) unavailable: {type(exc).__name__}")

        segments = split_language_segments(cleaned, primary_lang)

        # Apply Egyptian pronunciation hints solely on ar-EG speech segments
        prepared_segments = [
            (apply_egyptian_pronunciation_hints(seg_text) if seg_lang == "ar-EG" else seg_text, seg_lang)
            for seg_text, seg_lang in segments
        ]

        # Synthesize all segments concurrently so mixed responses stay fast
        tasks = [
            self._synthesize_with_fallback(
                seg_text,
                seg_lang,
                gender,
                explicit_voice=voice if idx == 0 else None,
            )
            for idx, (seg_text, seg_lang) in enumerate(prepared_segments)
        ]
        results = await asyncio.gather(*tasks)

        combined_mp3 = b"".join(audio for audio, _ in results)
        primary_voice = results[0][1]
        return combined_mp3, primary_lang, primary_voice, "edge-tts", "audio/mpeg"

    async def synthesize(
        self,
        text: str,
        language: Optional[str] = "auto",
        voice_gender: Optional[str] = "female",
        voice: Optional[str] = None,
    ) -> Tuple[bytes, str, str]:
        """Synthesize sanitized multilingual text into audio bytes."""
        audio_bytes, primary_lang, primary_voice, _, _ = await self.synthesize_with_metadata(
            text=text,
            language=language,
            voice_gender=voice_gender,
            voice=voice,
        )
        return audio_bytes, primary_lang, primary_voice


_tts_service_instance: Optional[EdgeTTSService] = None


def get_tts_service() -> EdgeTTSService:
    """Return singleton EdgeTTSService instance configured from Settings."""
    global _tts_service_instance
    if _tts_service_instance is None:
        from app.config import get_settings

        settings = get_settings()
        _tts_service_instance = EdgeTTSService(
            colab_tts_url=settings.COLAB_TTS_URL,
            colab_tts_token=settings.COLAB_TTS_TOKEN,
            colab_timeout_seconds=settings.COLAB_TTS_TIMEOUT_SECONDS,
        )
    return _tts_service_instance
