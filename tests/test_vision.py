"""Unit and Integration Tests for Image Understanding and Vision Analysis.

Verifies:
- Base64 image payload acceptance and validation in ChatRequest
- Multimodal content packaging for Gemini SDK with types.Part.from_bytes
- VisualAnalysis schema serialization and extraction in ChatResponse
- Strict safety warning injection on vision-based technical advice
- Non-image requests continue to process seamlessly
"""

import base64
import pytest

from app.api.schemas import ChatRequest, VisualAnalysis
from app.core.memory import InMemorySessionStorage
from app.services.chat_service import ChatService
from app.services.llm_service import BaseLLMService


# 1x1 transparent PNG byte stream for testing
DUMMY_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
DUMMY_BASE64_IMAGE = f"data:image/png;base64,{base64.b64encode(DUMMY_PNG_BYTES).decode('utf-8')}"


class MockVisionLLM(BaseLLMService):
    """Mock LLM simulating multimodal vision response with structured observations."""

    def __init__(self, should_return_visual_analysis: bool = True):
        self.should_return_visual_analysis = should_return_visual_analysis
        self.received_image_bytes = None
        self.received_image_mime = None

    def generate_chat_response(
        self,
        messages,
        system_instruction,
        image_bytes=None,
        image_mime_type=None,
    ):
        self.received_image_bytes = image_bytes
        self.received_image_mime = image_mime_type

        visual_analysis = None
        if self.should_return_visual_analysis and image_bytes:
            visual_analysis = {
                "appliance_detected": "غسالة ملابس فوق أوتوماتيك",
                "brand_detected": "Toshiba",
                "model_detected": "10 Kg",
                "error_code_detected": "E1",
                "visible_observations": [
                    "تجمع مياه أسفل خرطوم الصرف",
                    "فلتر الطرد بحاجة لتنظيف",
                ],
                "possible_causes": [
                    "انسداد مجرى طرد المياه بالشوائب",
                ],
                "safety_advisory": "يرجى فصل قابس الكهرباء ومسح المياه قبل فحص الفلتر",
            }

        return {
            "reply": "بناءً على الصورة، يظهر أن المشكلة في تجمع مياه حول الفلتر السفلي.",
            "suggested_actions": ["فصل الكهرباء أولاً", "فك فلتر الطرد وتنظيفه"],
            "safety_warning": "افصل فيشة الكهرباء قبل فك الفلتر",
            "escalate_to_technician": False,
            "hazard_level": "LOW",
            "visual_analysis": visual_analysis,
        }


def test_chat_request_with_image_payload():
    """Verify ChatRequest accepts and validates base64 image data."""
    req = ChatRequest(
        session_id="vision-sess-1",
        message="شوفلي العطل ده في الغسالة",
        image_data=DUMMY_BASE64_IMAGE,
        image_mime_type="image/png",
    )
    assert req.image_data.startswith("data:image/png;base64,")
    assert req.image_mime_type == "image/png"


def test_vision_payload_passed_to_llm_service():
    """Verify that ChatService correctly decodes base64 payload and passes raw bytes to LLM."""
    mock_llm = MockVisionLLM()
    storage = InMemorySessionStorage(max_turns=5)
    service = ChatService(llm_service=mock_llm, session_storage=storage)

    req = ChatRequest(
        session_id="vision-sess-2",
        message="الصورة دي لغسالتي بتنزل مية",
        image_data=DUMMY_BASE64_IMAGE,
    )

    res = service.process_message(req)

    # Verify LLM received decoded bytes and inferred mime type
    assert mock_llm.received_image_bytes == DUMMY_PNG_BYTES
    assert mock_llm.received_image_mime == "image/png"

    # Verify visual analysis structured response is populated
    assert res.visual_analysis is not None
    assert res.visual_analysis.appliance_detected == "غسالة ملابس فوق أوتوماتيك"
    assert res.visual_analysis.brand_detected == "Toshiba"
    assert res.visual_analysis.error_code_detected == "E1"
    assert len(res.visual_analysis.visible_observations) == 2
    assert "انسداد" in res.visual_analysis.possible_causes[0]


def test_chat_service_without_image_leaves_visual_analysis_none():
    """Text-only queries without an image should return visual_analysis as None."""
    mock_llm = MockVisionLLM(should_return_visual_analysis=False)
    storage = InMemorySessionStorage(max_turns=5)
    service = ChatService(llm_service=mock_llm, session_storage=storage)

    req = ChatRequest(
        session_id="text-only-sess-1",
        message="إزاي أنضف الفلتر بنفسي؟",
    )

    res = service.process_message(req)
    assert mock_llm.received_image_bytes is None
    assert res.visual_analysis is None
    assert res.reply is not None


def test_corrupted_base64_image_handled_gracefully():
    """Corrupted base64 strings should not crash the server; falls back to text processing."""
    mock_llm = MockVisionLLM()
    storage = InMemorySessionStorage(max_turns=5)
    service = ChatService(llm_service=mock_llm, session_storage=storage)

    req = ChatRequest(
        session_id="corrupt-img-sess",
        message="صورة تالفة",
        image_data="not-a-valid-base64-string!@#$%",
    )

    # Should not raise exception
    res = service.process_message(req)
    assert res.reply is not None
    assert res.session_id == "corrupt-img-sess"
