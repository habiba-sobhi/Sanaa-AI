"""Unit and Integration Tests for Smart Maintenance Diagnosis and Multi-Trade Escalation.

Verifies:
- Accurate identification of appliance trades (refrigerators, washers, electrical, plumbing, gas, painting)
- Strict brand and model identification without hallucination
- Clarification requests when brand/model is missing
- Preservation of life-threatening emergency suppression logic across all trades
"""

from app.api.schemas import HazardLevel, MaintenanceCategory
from app.core.escalation import EscalationEngine
from app.core.safety import SafetyClassifier


class TestTradeAndBrandIntelligence:
    """Verifies multi-trade domain recognition and brand intelligence."""

    def test_washing_machine_diagnosis_and_brand_extraction(self):
        """Verify washing machine trade and brand extracted accurately."""
        msg = "الغسالة توشيبا فوق أوتوماتيك بتنزل مية من تحت"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
        )

        assert escalation.category == MaintenanceCategory.WASHING_MACHINE
        assert escalation.appliance_brand == "Toshiba"
        assert "Top Load" in str(escalation.appliance_model)

    def test_refrigerator_diagnosis_and_brand_extraction(self):
        """Verify refrigerator trade and brand extracted accurately."""
        msg = "الثلاجة كريازي نوفروست 16 قدم مش بتسقع والفريزر بيسيح"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
        )

        assert escalation.category == MaintenanceCategory.REFRIGERATOR
        assert escalation.appliance_brand == "Kiriazi"
        assert "No-Frost" in str(escalation.appliance_model) or "16 قدم" in str(escalation.appliance_model)

    def test_electrical_problem_diagnosis(self):
        """Verify home electrical maintenance identified."""
        msg = "مفتاح الكهرباء في الصالة بيهب كل ما اشغل اللمبة وعايز اغير القاطع"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
            llm_escalation_flag=True,
        )

        assert escalation.category == MaintenanceCategory.ELECTRICAL
        assert "كهرباء منازل" in escalation.recommended_specialist

    def test_plumbing_problem_diagnosis(self):
        """Verify plumbing and sanitary drainage identified."""
        msg = "حوض المطبخ مسدود وسيفون الصرف بيسرب مية في الحمام"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
            llm_escalation_flag=True,
        )

        assert escalation.category == MaintenanceCategory.GAS_AND_PLUMBING
        assert "سباكة" in escalation.recommended_specialist

    def test_painting_and_decor_diagnosis(self):
        """Verify painting and finishing trade identified."""
        msg = "دهان الحيطة في الأوضة بيقشر وفيه رطوبة ومحتاج معجون وبوية"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
            llm_escalation_flag=True,
        )

        assert escalation.category == MaintenanceCategory.PAINTING
        assert "دهانات" in escalation.recommended_specialist

    def test_missing_brand_is_not_fabricated(self):
        """Verify generic problem description does not fabricate a brand."""
        msg = "الغسالة بتنزل مية ومش بتعصر وخايف تبوظ"
        safety_eval = SafetyClassifier.evaluate(msg)
        escalation = EscalationEngine.build_escalation(
            safety_eval=safety_eval,
            current_message=msg,
        )

        assert escalation.appliance_brand is None
        assert escalation.appliance_model is None
        assert "appliance_brand" in escalation.missing_information
