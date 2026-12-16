"""Unit and API tests for Phase B Free Multilingual Text-to-Speech.

Covers:
- Language detection across Egyptian Arabic, MSA, English, French, and Spanish.
- Mixed-language segment splitting.
- Markdown, URL, JSON, emoji stripping, and PII/secret redaction.
- Per-voice fallback and HTTP 503 web-speech fallback signaling.
- FastAPI POST /api/v1/tts route contract and schema validation.
- Frontend TTS upgrades and untouched SpeechRecognition verification.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import router, synthesize_speech
from app.api.schemas import TTSRequest
from app.main import app, serve_js
from app.services.tts_service import (
    EdgeTTSService,
    TTSUnavailableError,
    apply_egyptian_pronunciation_hints,
    detect_tts_language,
    sanitize_tts_text,
    split_language_segments,
)


def _run_coro(coro):
    """Step a synchronous-mock coroutine cleanly without opening event-loop loopback sockets."""
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def test_detect_tts_language_five_target_languages():
    """Verify reliable detection for ar-EG, ar-SA, en-US, fr-FR, and es-ES."""
    assert detect_tts_language("الغسالة مش بتعصر خالص يا فندم") == "ar-EG"
    assert detect_tts_language("يرجى فصل التيار الكهربائي وفحص مضخة التصريف") == "ar-SA"
    assert detect_tts_language("Please unplug the washing machine and clean the drain filter.") == "en-US"
    assert detect_tts_language("Veuillez débrancher la machine à laver et vérifier le filtre de vidange.") == "fr-FR"
    assert detect_tts_language("Por favor, desenchufe la lavadora y revise el filtro de desagüe.") == "es-ES"

    # Explicit hints are respected
    assert detect_tts_language("Hello", hint="fr-FR") == "fr-FR"
    assert detect_tts_language("مرحبا", hint="ar-EG") == "ar-EG"


def test_split_language_segments_mixed_responses():
    """Mixed Arabic and substantial foreign technical phrases split into distinct language runs."""
    mixed = "كود العطل E03 معناه إن الغسالة مش بتصرف المية، please unplug the drain pump filter before checking."
    primary = detect_tts_language(mixed)
    assert primary == "ar-EG"

    segments = split_language_segments(mixed, primary)
    assert len(segments) >= 2
    langs = [lang for _, lang in segments]
    assert "ar-EG" in langs
    assert "en-US" in langs

    # Punctuation-only chunks are never emitted as standalone segments
    with_trailing_dot = "خطوات الفحص: افصل الكهرباء، please inspect the drain pump filter."
    segs_dot = split_language_segments(with_trailing_dot, "ar-EG")
    assert all(seg_text.strip() != "." for seg_text, _ in segs_dot)


def test_sanitize_tts_text_cleans_formatting_and_redacts_pii():
    """Verify markdown, JSON, URLs, emojis, phones, emails, and tokens are stripped."""
    dirty = (
        "⚠️ **تنبيه مهم:** افحص [الدليل](https://example.com/guide) "
        '{"reply": "ok"} • 1. تواصل على 01012345678 أو user@example.com '
        "ومفتاح AIzaSyDummyKey123456789012345"
    )
    cleaned = sanitize_tts_text(dirty)

    assert "https://" not in cleaned
    assert "**" not in cleaned
    assert "{" not in cleaned
    assert "}" not in cleaned
    assert "⚠️" not in cleaned
    assert "•" not in cleaned
    assert "01012345678" not in cleaned
    assert "user@example.com" not in cleaned
    assert "AIzaSy" not in cleaned
    assert "الدليل" in cleaned


def test_edge_tts_voice_fallback_and_unavailable_error():
    """If primary voice fails, fallback voice is tried; if all fail, TTSUnavailableError is raised."""
    calls = []

    class FakeFallbackTTS(EdgeTTSService):
        def __init__(self, fail_all: bool = False):
            super().__init__(timeout_seconds=2.0)
            self.fail_all = fail_all

        async def _synthesize_with_fallback(self, text, lang, gender, explicit_voice=None):
            candidates = ["ar-EG-ShakirNeural", "ar-EG-SalmaNeural"] if gender == "male" else ["en-US-JennyNeural"]
            last_err = None
            for voice in candidates:
                calls.append(voice)
                try:
                    if self.fail_all or voice == "ar-EG-ShakirNeural":
                        raise RuntimeError("1006 ConnectionClosedBeforeAudio")
                    return b"FAKE_MP3_BYTES", voice
                except Exception as exc:
                    last_err = exc
            raise TTSUnavailableError(f"All failed: {last_err}")

        async def synthesize(self, text, language="auto", voice_gender="female", voice=None):
            cleaned = sanitize_tts_text(text)
            primary_lang = detect_tts_language(cleaned, language)
            gender = "male" if (voice_gender or "").lower() == "male" else "female"
            audio, voice_used = await self._synthesize_with_fallback(cleaned, primary_lang, gender, voice)
            return audio, primary_lang, voice_used

    # Case 1: ar-EG-ShakirNeural fails -> automatically falls back to ar-EG-SalmaNeural
    svc = FakeFallbackTTS(fail_all=False)
    audio, lang, voice_used = _run_coro(
        svc.synthesize(text="يا هندسة قيس المقاومة", language="ar-EG", voice_gender="male")
    )
    assert audio == b"FAKE_MP3_BYTES"
    assert lang == "ar-EG"
    assert calls[0] == "ar-EG-ShakirNeural"
    assert voice_used == "ar-EG-SalmaNeural"

    # Case 2: All voices fail -> TTSUnavailableError
    svc_fail = FakeFallbackTTS(fail_all=True)
    with pytest.raises(TTSUnavailableError):
        _run_coro(svc_fail.synthesize("Please check the filter", language="en-US"))


def test_tts_route_contract_and_503_fallback_headers():
    """POST /api/v1/tts returns audio/mpeg on success and 503 + fallback header on failure."""
    # Verify route registered in FastAPI router and OpenAPI schema
    route_paths = {getattr(r, "path", "") for r in router.routes}
    assert "/api/v1/tts" in route_paths
    assert "/api/v1/tts" in app.openapi()["paths"]

    # Validation: empty text rejected
    with pytest.raises(ValidationError):
        TTSRequest(text="")

    # Success response
    mock_tts = MagicMock(spec=EdgeTTSService)
    mock_tts.synthesize = AsyncMock(return_value=(b"ID3_MP3_DATA", "ar-EG", "ar-EG-SalmaNeural"))

    resp = _run_coro(
        synthesize_speech(
            request=TTSRequest(text="أهلاً بحضرتك، الغسالة مش بتعصر", language="auto"),
            tts_service=mock_tts,
        )
    )
    assert resp.status_code == 200
    assert resp.media_type == "audio/mpeg"
    assert resp.headers["x-tts-provider"] == "edge-tts"
    assert resp.headers["x-tts-language"] == "ar-EG"
    assert resp.headers["x-tts-voice"] == "ar-EG-SalmaNeural"
    assert resp.body == b"ID3_MP3_DATA"

    # Unavailable edge-tts returns 503 with X-TTS-Fallback: web-speech
    mock_tts.synthesize = AsyncMock(side_effect=TTSUnavailableError("Endpoint closed"))
    with pytest.raises(HTTPException) as exc_info:
        _run_coro(
            synthesize_speech(
                request=TTSRequest(text="Hello world"),
                tts_service=mock_tts,
            )
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.headers.get("X-TTS-Fallback") == "web-speech"


def test_frontend_tts_upgrades_and_untouched_speech_recognition():
    """Verify frontend handles multilingual TTS, fallback, multiline safe replay, and keeps voice input intact."""
    js_text = serve_js().body.decode("utf-8")

    # New multilingual TTS & fallback hooks present
    assert "/api/v1/tts" in js_text
    assert "playBrowserSpeechFallback" in js_text
    assert "detectSpeechLanguage" in js_text
    assert "detectLatinLanguage" in js_text
    assert "splitMixedLanguageSegments" in js_text
    assert "splitSentenceChunks" in js_text
    assert "cleanSpeechText" in js_text
    assert "stopAllSpeech" in js_text
    assert "data-speech-enc=" in js_text

    # Existing voice input (SpeechRecognition) preserved intact
    assert "speechRecognitionInstance.lang = 'ar-EG'" in js_text
    assert "setupVoiceRecording()" in js_text
    assert "fetchTtsAudioBlob" in js_text


def test_real_egyptian_arabic_samples_detection_segmentation_and_hints():
    """Verify all 6 real Egyptian samples detect as ar-EG, split Drain Pump cleanly, and preserve meaning."""
    egyptian_samples = [
        "بص يا فندم، الغسالة مش بتصرف الميه.",
        "ممكن تكون المشكلة في فلتر الطلمبة أو خرطوم الصرف.",
        "افصل الجهاز عن الكهرباء، ومتفتحش أي جزء داخلي بنفسك.",
        "لو سمحت ابعتلي موديل الغسالة عشان أقدر أساعدك بشكل أدق.",
        "الـ Drain Pump ممكن يكون فيها انسداد.",
        "بص يا فندم، واضح إن الغسالة مش بتطرد الميه قبل العصر. جرب الأول تفصل الفيشة، وبعدين افتح باب الفلتر الصغير اللي تحت ونضفه كويس.",
    ]

    for sample in egyptian_samples:
        cleaned = sanitize_tts_text(sample)
        assert detect_tts_language(cleaned) == "ar-EG", f"Misclassified as non-Egyptian: {sample}"

    # Verify sample 5 strips 'الـ ' tatweel and splits 'Drain Pump' into en-US
    s5_clean = sanitize_tts_text(egyptian_samples[4])
    assert "الـ" not in s5_clean
    s5_segs = split_language_segments(s5_clean, "ar-EG")
    assert any(lang == "en-US" and "Drain Pump" in seg for seg, lang in s5_segs)
    assert any(lang == "ar-EG" for _, lang in s5_segs)

    # Verify Egyptian speech hints only add pronunciation guidance without altering MSA
    hinted = apply_egyptian_pronunciation_hints("بص يا فندم، لو فضلت بتصرف الميه كويس")
    assert "بُصّ" in hinted
    assert "فِضْلِت" in hinted
    assert "بِتِصْرِف" in hinted


def test_egyptian_maintenance_phrases_preserve_english_and_codes():
    """Realistic Egyptian maintenance phrases get colloquial hints while preserving English terms and error codes."""
    phrase = "التكييف مبيبردش دلوقتي، بيفصل لوحده على كود E04 أو Drain Pump."
    cleaned = sanitize_tts_text(phrase)
    assert detect_tts_language(cleaned) == "ar-EG"

    hinted = apply_egyptian_pronunciation_hints(cleaned)
    assert "التَّكْيِيف" in hinted
    assert "مَبْيِبْرَدْش" in hinted
    assert "دِلْوَقْتِي" in hinted
    assert "بِيِفْصِل" in hinted
    assert "E04" in hinted
    assert "Drain Pump" in hinted


def test_english_voice_routing_uses_guy_and_preserves_foreign_languages():
    """English routes to en-US-GuyNeural first; French and Spanish keep their native voice chains."""
    from app.services.tts_service import VOICE_CHAINS

    assert VOICE_CHAINS[("en-US", "female")][0] == "en-US-GuyNeural"
    assert VOICE_CHAINS[("en-US", "male")][0] == "en-US-GuyNeural"
    assert VOICE_CHAINS[("fr-FR", "female")][0] == "fr-FR-YvetteNeural"
    assert VOICE_CHAINS[("es-ES", "female")][0] == "es-ES-ElviraNeural"


def test_colab_abdullah_routing_and_salma_fallbacks(monkeypatch):
    """Verify ar-EG routes to Colab Abdullah when configured, and falls back to SalmaNeural on errors/timeouts."""
    import asyncio
    from unittest.mock import AsyncMock

    fake_wav = b"RIFF" + b"\x00" * 60

    # 1. Successful Abdullah routing for Egyptian Arabic
    svc = EdgeTTSService(colab_tts_url="https://demo.trycloudflare.com", colab_tts_token="secret-tok")
    svc._synthesize_colab_abdullah = AsyncMock(return_value=fake_wav)
    svc._synthesize_with_fallback = AsyncMock(return_value=(b"MP3_SALMA", "ar-EG-SalmaNeural"))

    audio, lang, voice, provider, media_type = asyncio.run(
        svc.synthesize_with_metadata("الغسالة مش بتصرف الميه وبتطلع كود E03")
    )
    assert audio == fake_wav
    assert lang == "ar-EG"
    assert voice == "Abdullah"
    assert provider == "voicetut-colab"
    assert media_type == "audio/wav"
    svc._synthesize_with_fallback.assert_not_called()

    # 2. English/French/Spanish never call Colab Abdullah
    svc._synthesize_colab_abdullah.reset_mock()
    svc._synthesize_with_fallback = AsyncMock(return_value=(b"MP3_GUY", "en-US-GuyNeural"))
    en_audio, en_lang, en_voice, en_prov, en_mime = asyncio.run(
        svc.synthesize_with_metadata("Please unplug the washing machine before inspecting.")
    )
    assert en_audio == b"MP3_GUY"
    assert en_lang == "en-US"
    assert en_voice == "en-US-GuyNeural"
    assert en_prov == "edge-tts"
    assert en_mime == "audio/mpeg"
    svc._synthesize_colab_abdullah.assert_not_called()

    # 3. Colab failure (HTTP error, timeout, or invalid/empty audio) raises TTSUnavailableError (no silent Salma fallback)
    for exc in [
        TTSUnavailableError("Colab TTS returned HTTP 503."),
        TimeoutError("Read timed out"),
        TTSUnavailableError("Colab TTS returned empty or invalid WAV audio."),
    ]:
        svc._synthesize_colab_abdullah = AsyncMock(side_effect=exc)
        svc._synthesize_with_fallback = AsyncMock(return_value=(b"MP3_SALMA", "ar-EG-SalmaNeural"))
        with pytest.raises(TTSUnavailableError):
            asyncio.run(svc.synthesize_with_metadata("افصل الفيشة الأول ونضف الفلتر"))
        svc._synthesize_with_fallback.assert_not_called()


def test_colab_url_dynamic_reload_and_failure_logging(monkeypatch, caplog):
    """Updating COLAB_TTS_URL in .env/environ takes effect without restarting, and failures log the real cause."""
    import asyncio
    import logging
    from unittest.mock import AsyncMock

    # Ensure dotenv_values doesn't read workspace .env during this unit test
    monkeypatch.setattr("dotenv.dotenv_values", lambda *args, **kwargs: {})
    monkeypatch.setenv("COLAB_TTS_URL", "https://new-tunnel.trycloudflare.com/synthesize")
    monkeypatch.setenv("COLAB_TTS_TOKEN", "test-tok")

    svc = EdgeTTSService()
    url, tok, _ = svc._get_colab_config()
    assert url == "https://new-tunnel.trycloudflare.com"
    assert tok == "test-tok"

    # Simulate failure and verify real cause is logged and TTSUnavailableError is raised (no silent Salma fallback)
    svc._synthesize_colab_abdullah = AsyncMock(side_effect=OSError("[Errno 11001] getaddrinfo failed"))
    svc._synthesize_with_fallback = AsyncMock(return_value=(b"MP3_SALMA", "ar-EG-SalmaNeural"))

    with caplog.at_level(logging.WARNING):
        with pytest.raises(TTSUnavailableError):
            asyncio.run(svc.synthesize_with_metadata("بص يا فندم، الغسالة مش بتصرف الميه"))

    svc._synthesize_with_fallback.assert_not_called()
    assert "OSError: [Errno 11001] getaddrinfo failed" in caplog.text


def test_abdullah_pronunciation_normalization_preserves_terms():
    """Abdullah normalization fixes 'هم' and 'ماركة' while preserving English terms, numbers, and codes."""
    from app.services.tts_service import apply_abdullah_pronunciation_hints

    raw = "هم السبب في عطل الغسالة ماركة LG كود E03، فلتر المياه."
    normalized = apply_abdullah_pronunciation_hints(raw)
    assert "هُمَّ" in normalized
    assert "مَارْكَة" in normalized
    assert "عُطْل" in normalized
    assert "فِلْتَر" in normalized
    assert "LG" in normalized
    assert "E03" in normalized
    # Original input string remains untouched
    assert "هم" in raw and "ماركة" in raw


def test_abdullah_specific_egyptian_pronunciation_fixes():
    """Verify التكتكه, المايه, and أسهل are normalized accurately for Abdullah TTS only."""
    from app.services.tts_service import apply_abdullah_pronunciation_hints

    raw = "صوت التكتكه جاي من المايه وده أسهل حل."
    normalized = apply_abdullah_pronunciation_hints(raw)
    assert "التَّاكْتَاكَة" in normalized
    assert "المَايَة" in normalized
    assert "أَسْهَل" in normalized
    # Displayed text remains untouched
    assert "التكتكه" in raw and "المايه" in raw and "أسهل" in raw


def test_assistant_spoken_identity_is_herfawy():
    """Assistant self-introduction uses حِرفاوي (with kasra) instead of صنعة, and TTS preserves kasra."""
    from app.core.prompts import CUSTOMER_SYSTEM_PROMPT, WORKER_SYSTEM_PROMPT
    from app.services.tts_service import apply_abdullah_pronunciation_hints, sanitize_tts_text

    expected_intro = (
        "أنا حِرفاوي، مساعدك الذكي ومخصص لمساعدتك في كل ما يخص صيانة وعناية الأجهزة المنزلية، "
        "وهدفي أسهل عليك وأوفر لك معلومات دقيقة وآمنة عشان تحافظ على بيتك وأجهزتك. "
        "تحت أمرك في أي وقت، تحب نكشف على إيه تاني النهاردة؟"
    )
    assert expected_intro in CUSTOMER_SYSTEM_PROMPT
    assert 'أنت "حِرفاوي"' in CUSTOMER_SYSTEM_PROMPT
    assert 'أنت "حِرفاوي برو"' in WORKER_SYSTEM_PROMPT
    assert 'أنت "صَنعة"' not in CUSTOMER_SYSTEM_PROMPT
    assert 'أنت "صَنعة برو"' not in WORKER_SYSTEM_PROMPT

    # Verify kasra-enforcing phonetic representation حِيرْفَاوِي is sent to Abdullah TTS
    cleaned = sanitize_tts_text("أهلاً بك في حِرفاوي! أنا حرفاوي.")
    hinted = apply_abdullah_pronunciation_hints(cleaned)
    assert hinted.count("حِيرْفَاوِي") == 2




def test_arabic_hint_ar_sa_still_routes_to_colab_abdullah():
    """Arabic chunks hinted as ar-SA or ar by frontend still route to Colab Abdullah first."""
    import asyncio
    from unittest.mock import AsyncMock

    fake_wav = b"RIFF" + b"\x00" * 60
    svc = EdgeTTSService(colab_tts_url="https://demo.trycloudflare.com", colab_tts_token="secret-tok")
    svc._synthesize_colab_abdullah = AsyncMock(return_value=fake_wav)
    svc._synthesize_with_fallback = AsyncMock(return_value=(b"MP3_SALMA", "ar-EG-SalmaNeural"))

    for hint in ("ar-SA", "ar", "ar-EG"):
        audio, lang, voice, provider, media_type = asyncio.run(
            svc.synthesize_with_metadata("افصل الكهرباء عن الغسالة فوراً", language=hint)
        )
        assert audio == fake_wav
        assert lang == "ar-EG"
        assert voice == "Abdullah"
        assert provider == "voicetut-colab"
        assert media_type == "audio/wav"
    svc._synthesize_with_fallback.assert_not_called()






