"""Unit and Integration Tests for Advanced RAG, Arabic NLP, and Dialect Expansion.

Verifies:
- Arabic text normalization (Alef, Yaa, Taa Marbuta, Tashkeel, Tatweel)
- Egyptian colloquial dialect term expansion into technical terminology
- Error code extraction from queries (e.g. E1, H2O, dE)
- TF-IDF retrieval accuracy with Egyptian dialect queries against formal manuals
- Error code boosting in retrieval results
"""

import io
import os
import tempfile
import pytest
from fastapi import UploadFile

from app.api.routes import ingest_document, search_knowledge
from app.api.schemas import KnowledgeSearchRequest
from app.core.arabic_nlp import (
    expand_maintenance_query,
    extract_error_codes,
    normalize_arabic_text,
)
from app.core.rag import KnowledgeRetriever


@pytest.fixture
def isolated_retriever():
    """Provides an isolated KnowledgeRetriever backed by a temporary directory."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_docs = os.path.join(temp_dir, "documents")
        temp_index = os.path.join(temp_dir, "index")
        yield KnowledgeRetriever(index_dir=temp_index, documents_dir=temp_docs)


class TestArabicNLPNormalization:
    """Tests for Arabic text normalization utilities."""

    def test_alef_variants_normalized(self):
        """Verify أ, إ, آ, ٱ all normalize to bare ا."""
        assert normalize_arabic_text("أحمد") == "احمد"
        assert normalize_arabic_text("إصلاح") == "اصلاح"
        assert normalize_arabic_text("آمن") == "امن"

    def test_yaa_variants_normalized(self):
        """Verify ى and ي normalize consistently to ي."""
        assert normalize_arabic_text("كريازى") == "كريازي"
        assert normalize_arabic_text("علي") == "علي"

    def test_taa_marbuta_normalized(self):
        """Verify ة and ه normalize consistently."""
        assert normalize_arabic_text("غسالة") == "غساله"
        assert normalize_arabic_text("صيانة") == "صيانه"

    def test_tashkeel_and_tatweel_removed(self):
        """Verify Arabic diacritics and elongation marks are stripped."""
        vocalized = "غَسَّالَةٌ كَهْرَبَائِيَّـةٌ"
        normalized = normalize_arabic_text(vocalized)
        assert "َ" not in normalized
        assert "ّ" not in normalized
        assert "ـ" not in normalized
        assert normalized == "غساله كهربائيه"

    def test_punctuation_stripped(self):
        """Verify commas, question marks, and symbols are replaced with space."""
        text = "الغسالة بتنزل مية، ومش بتعصر؟!"
        normalized = normalize_arabic_text(text)
        assert "،" not in normalized
        assert "؟" not in normalized
        assert "!" not in normalized


class TestDialectExpansionAndErrorCodes:
    """Tests for Egyptian Arabic dialect expansion and error code detection."""

    def test_egyptian_leak_expansion(self):
        """Verify 'بتسرب' and 'بتنزل مية' expand to include formal terms."""
        expanded = expand_maintenance_query("الغسالة بتسرب مية من تحت")
        assert "تسريب" in expanded
        assert "خرطوم" in expanded

    def test_egyptian_drain_spin_expansion(self):
        """Verify 'مش بتعصر' expands to drain, pump, and spin terminology."""
        expanded = expand_maintenance_query("الغسالة مش بتعصر وطلمبة الطرد")
        assert "طرد" in expanded
        assert "spin" in expanded or "drain" in expanded

    def test_egyptian_cooling_expansion(self):
        """Verify 'مش بتسقع' expands to cooling and defrost terminology."""
        expanded = expand_maintenance_query("الثلاجة مش بتسقع والفريزر بيسيح")
        assert "تبريد" in expanded
        assert "defrost" in expanded or "نوفروست" in expanded

    def test_bilingual_brand_expansion(self):
        """Verify Arabic brand names expand to canonical English names."""
        expanded_toshiba = expand_maintenance_query("غسالة توشيبا فوق أوتوماتيك")
        assert "Toshiba" in expanded_toshiba

        expanded_zanussi = expand_maintenance_query("zanussi front load washer")
        assert "زانوسي" in expanded_zanussi

    def test_error_code_extraction(self):
        """Verify common diagnostic error codes are extracted accurately."""
        assert extract_error_codes("بيظهر كود E1 على الشاشة") == ["E1"]
        assert extract_error_codes("عطل رمز H2O و IE في الغسالة") == ["H2O", "IE"]
        assert extract_error_codes("الرمز dE بعد قفل الباب") == ["DE"]
        assert extract_error_codes("لا يوجد رمز عطل ظاهر") == []


class TestAdvancedRetrievalAccuracy:
    """Integration tests verifying TF-IDF retrieval with colloquial queries."""

    def test_egyptian_query_retrieves_formal_manual_passage(self, isolated_retriever):
        """A user asking in Egyptian dialect should match formal manual text."""
        manual_content = (
            b"Toshiba Washing Machine Technical Guide. "
            b"Chapter 4: Water Drainage and Pump Filter Maintenance. "
            b"In case of drain failure (Error E1), inspect the drain pump filter "
            b"and clear all lint or obstructions from the impeller chamber."
        )
        up = UploadFile(filename="toshiba_guide.txt", file=io.BytesIO(manual_content))
        ingest_document(
            file=up,
            category="WASHING_MACHINE",
            brand="Toshiba",
            model="Top Load",
            appliance_type="Top Load",
            retriever=isolated_retriever,
        )

        # Query using colloquial Egyptian phrasing + error code
        req = KnowledgeSearchRequest(
            query="الغسالة مش بتصرف مية وكود E1",
            top_k=2,
            brand="توشيبا",
        )
        res = search_knowledge(request=req, retriever=isolated_retriever)

        assert res.total_results >= 1
        top = res.passages[0]
        assert top.filename == "toshiba_guide.txt"
        assert "E1" in top.text
        assert top.relevance_score > 0.15

    def test_error_code_boosts_matching_passage(self, isolated_retriever):
        """Passages with the query's specific error code should receive boosted relevance."""
        p1 = b"Section A: Error E1 indicates a drain pump blockage or obstructed hose."
        p2 = b"Section B: General installation guide and leveling feet adjustment."
        up1 = UploadFile(filename="manual_e1.txt", file=io.BytesIO(p1))
        up2 = UploadFile(filename="manual_level.txt", file=io.BytesIO(p2))

        ingest_document(file=up1, category="WASHING_MACHINE", brand=None, model=None, appliance_type=None, retriever=isolated_retriever)
        ingest_document(file=up2, category="WASHING_MACHINE", brand=None, model=None, appliance_type=None, retriever=isolated_retriever)

        req = KnowledgeSearchRequest(query="عندي كود عطل E1 في الغسالة", top_k=2)
        res = search_knowledge(request=req, retriever=isolated_retriever)

        assert res.total_results >= 1
        assert res.passages[0].filename == "manual_e1.txt"
        assert "E1" in res.passages[0].text
