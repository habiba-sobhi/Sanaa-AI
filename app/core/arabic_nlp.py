"""Arabic Natural Language Processing and Dialect Normalization Module for Sana'a AI.

Provides specialized text normalization, Egyptian Arabic dialect expansion,
technical synonym mapping, and error-code extraction for home maintenance.
"""

import re
from typing import Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Diacritics and Character Sets
# ---------------------------------------------------------------------------

ARABIC_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640]")  # Tashkeel + Tatweel
ALEF_VARIANTS = re.compile(r"[أإآٱ]")
YAA_VARIANTS = re.compile(r"[ىي]")
TAA_MARBUTA = re.compile(r"[ةه]")

# Punctuation to clean
PUNCTUATION_PATTERN = re.compile(r"[\.,!؟\?،;:\"'—\-_/\\\|\(\)\[\]\{\}]")

# ---------------------------------------------------------------------------
# Egyptian Colloquial Maintenance Expression Map
# Maps dialect terms to standard maintenance and technical terminology
# ---------------------------------------------------------------------------

EGYPTIAN_DIALECT_SYNONYMS: Dict[str, List[str]] = {
    # Water leakage
    "بتسرب": ["تسريب", "تسرب مياه", "leak", "خرطوم المياه"],
    "بتخر": ["تسريب مياه", "تنقيط", "تسرب"],
    "بتنقط": ["تنقيط", "تسريب صنبور", "حنفية"],
    "بتنزل مية": ["تسريب مياه", "طرد مياه", "خرطوم الصرف"],
    "غرقانة": ["تسريب مياه حاد", "صرف مياه"],

    # Spinning / Draining issues
    "مش بتعصر": ["طرد الماء", "العصر", "طلمبة الطرد", "spin", "drain pump", "فلتر الطرد"],
    "مبتعصرش": ["طرد الماء", "العصر", "طلمبة الطرد", "فلتر"],
    "مش بتصرف": ["انسداد طلمبة الصرف", "فلتر الطرد", "خرطوم الصرف", "drain"],
    "مبتصرفش": ["طلمبة الصرف", "فلتر الغسالة", "drain error"],
    "المية مش بتنزل": ["طرد المياه", "انسداد خرطوم الصرف"],

    # Cooling & Defrost
    "مش بتسقع": ["تبريد", "دورة التبريد", "الفريزر", "الثرموستات", "cooling", "defrost"],
    "مبتسقعش": ["تبريد الثلاجة", "مروحة الفريزر", "شحن الفريون", "تراكم الثلج"],
    "مش بتبّرد": ["ضعف التبريد", "المكثف", "المروحة"],
    "مبتبردش": ["ضعف التبريد", "مروحة الفريزر"],
    "الفريزر بيسيح": ["توقف التبريد", "إذابة الثلج", "هيتر النوفروست"],
    "الفريزر مش بيجمد": ["تبريد الفريزر", "دورة التبريد", "مروحة"],
    "الثلاجة بتعمل تلج": ["تراكم الثلج", "نوفروست", "سخانات إذابة الثلج", "defrost heater"],

    # Noise & Vibration
    "بتخبط": ["اهتزاز", "عدم اتزان", "مساعدين الغسالة", "رمان بلي", "vibration", "noise"],
    "صوت عالي": ["ضوضاء غير طبيعية", "اهتزاز", "طلمبة", "سير الموتور"],
    "بتكتك": ["صوت تكتكة", "ريلاي الكمبروسر", "الثرموستات", "click sound"],
    "بتزن": ["صوت زنين", "مكثف التشغيل", "طلمبة المياه", "محرك"],

    # Drum rotation & Motors
    "مش بتلف": ["حلة الغسالة", "سير الموتور", "ماتور الغسالة", "drum belt"],
    "الحلة واقفة": ["توقف الحلة", "سير الموتور", "مكثف المحرك"],
    "الحلة تقيلة": ["رمان بلي", "محور الحلة", "bearing"],

    # Electrical & Power
    "مش شغالة خالص": ["قاطع التيار", "فيشة الكهرباء", "الباور", "power supply"],
    "قاطعة باور": ["فيشة الكهرباء", "اللوحة الإلكترونية", "مصدر التيار"],
    "الشاشة مطفية": ["لوحة التحكم", "كارتة الغسالة", "power control board"],
    "بتفصل لوحدها": ["حماية حرارية", "ثرموستات", "ارتفاع حرارة الموتور", "thermal overload"],

    # Odors & Burning
    "ريحة شياط": ["رائحة احتراق", "سخونة مفرطة", "سلك محروق", "burning smell"],
    "ريحة وحشة": ["رائحة كريهة", "تنظيف الحلة", "رواسب الصابون", "بكتيريا الفلتر"],

    # Components & Gaskets
    "الكاوتشة": ["جوان الباب", "مانع التسرب المطاطي", "door seal", "gasket"],
    "الجوان": ["جوان الباب", "مانع التسرب", "door gasket"],
    "الفلتر": ["مرشح الشوائب", "فلتر الطرد", "filter"],
    "الخرطوم": ["خرطوم السحب", "خرطوم الطرد", "hose"],
    "الطلمبة": ["مضخة الطرد", "مضخة المياه", "drain pump"],
    "الماتور": ["المحرك الكهربائي", "motor"],
    "الكومبروسر": ["ضاغط التبريد", "compressor"],
    "المكثف": ["مكثف التبريد", "مكثف التشغيل", "capacitor"],
}

# ---------------------------------------------------------------------------
# Brand Dictionary (Arabic <-> English Bilingual Mapping)
# ---------------------------------------------------------------------------

BRAND_SYNONYMS: Dict[str, str] = {
    "توشيبا": "Toshiba",
    "toshiba": "Toshiba",
    "زانوسي": "Zanussi",
    "زانوسى": "Zanussi",
    "zanussi": "Zanussi",
    "كريازي": "Kiriazi",
    "كريازى": "Kiriazi",
    "kiriazi": "Kiriazi",
    "إل جي": "LG",
    "ال جي": "LG",
    "lg": "LG",
    "سامسونج": "Samsung",
    "samsung": "Samsung",
    "شارب": "Sharp",
    "sharp": "Sharp",
    "بيكو": "Beko",
    "beko": "Beko",
    "كارير": "Carrier",
    "كاريير": "Carrier",
    "carrier": "Carrier",
    "فريش": "Fresh",
    "fresh": "Fresh",
    "تورنيدو": "Tornado",
    "tornado": "Tornado",
    "أريستون": "Ariston",
    "اريستون": "Ariston",
    "ariston": "Ariston",
    "إيديال": "Ideal",
    "ايديال": "Ideal",
    "ideal": "Ideal",
    "وايت ويل": "White Whale",
    "white whale": "White Whale",
    "يونيون اير": "Unionaire",
    "يونيونير": "Unionaire",
    "unionaire": "Unionaire",
    "بوش": "Bosch",
    "bosch": "Bosch",
    "دايو": "Daewoo",
    "daewoo": "Daewoo",
    "هاير": "Haier",
    "haier": "Haier",
    "إندست": "Indesit",
    "اندست": "Indesit",
    "indesit": "Indesit",
}

# ---------------------------------------------------------------------------
# Error Code Pattern
# Matches common diagnostic error codes: E1, E2, IE, OE, dE, F01, H2O, etc.
# ---------------------------------------------------------------------------

ERROR_CODE_REGEX = re.compile(
    r"\b(E\d{1,2}|F\d{1,2}|IE|OE|UE|dE|LE|tE|PE|FE|TE|H2O|CL|SE|PF|A0\d|AL\d)\b",
    re.IGNORECASE,
)


def normalize_arabic_text(text: str) -> str:
    """Standardize Arabic characters for deterministic search and comparison.

    Transformations:
    - Removes Tashkeel and Tatweel
    - Unifies Alef forms (أ, إ, آ, ٱ -> ا)
    - Unifies Yaa / Alef Maqsura (ى, ي -> ي)
    - Unifies Taa Marbuta / Haa (ة, ه -> ه)
    - Normalizes punctuation and multiple spaces
    """
    if not text:
        return ""

    # Remove diacritics & tatweel
    text = ARABIC_DIACRITICS.sub("", text)

    # Normalize letter variants
    text = ALEF_VARIANTS.sub("ا", text)
    text = YAA_VARIANTS.sub("ي", text)
    text = TAA_MARBUTA.sub("ه", text)

    # Clean punctuation
    text = PUNCTUATION_PATTERN.sub(" ", text)

    # Clean whitespace
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def extract_error_codes(text: str) -> List[str]:
    """Extract diagnostic error codes (e.g. 'E1', 'H2O', 'dE') from query."""
    matches = ERROR_CODE_REGEX.findall(text)
    # Deduplicate while preserving uppercase representation
    seen = set()
    results = []
    for m in matches:
        upper = m.upper()
        if upper not in seen:
            seen.add(upper)
            results.append(upper)
    return results


def expand_maintenance_query(query: str) -> str:
    """Expand user query with technical synonyms, Egyptian dialect mapping, and brand terms.

    This ensures colloquial phrases like 'الغسالة بتنزل مية ومش بتعصر' match
    technical manual phrases like 'تسريب مياه' and 'طرد الماء والعصر'.
    """
    query_clean = query.strip()
    if not query_clean:
        return ""

    expanded_terms: List[str] = [query_clean]
    query_lower = query_clean.lower()

    # 1. Match Egyptian colloquial idioms
    for dialect_phrase, synonyms in EGYPTIAN_DIALECT_SYNONYMS.items():
        if dialect_phrase in query_clean or dialect_phrase in query_lower:
            expanded_terms.extend(synonyms)

    # 2. Extract and expand Brand names (Bilingual)
    for brand_key, canonical in BRAND_SYNONYMS.items():
        if brand_key in query_lower:
            expanded_terms.append(canonical)
            # Add English if Arabic matched, or Arabic if English matched
            for k, c in BRAND_SYNONYMS.items():
                if c == canonical and k != brand_key:
                    expanded_terms.append(k)

    # 3. Extract Error Codes
    error_codes = extract_error_codes(query_clean)
    if error_codes:
        for ec in error_codes:
            expanded_terms.append(f"كود عطل {ec}")
            expanded_terms.append(f"Error {ec}")

    # Combine unique terms
    seen: Set[str] = set()
    final_tokens: List[str] = []
    for term in expanded_terms:
        norm = term.strip()
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            final_tokens.append(norm)

    return " ".join(final_tokens)
