"""
================================================================================
MediGuide - Bilingual (English + Arabic) Paper & Prescription Schedule Parser
(prescription_parser.py)
================================================================================
Purpose:
    Extracts structured medication schedules directly from OCR lines read off a
    handwritten/printed paper, doctor's prescription, label, or phone screen:
      - Medication Name in English (`name`, formatted for box OCR matching)
      - Medication Name in Arabic  (`arabic_name`, formatted for Arabic voice)
      - Scheduled Time in 24h `HH:MM` + English (`8:30 PM`) & Arabic
        (`الساعة الثامنة والنصف مساءً`) phrasing
      - Optional meal / caregiver notes (`notes`)

    Supports:
      1. Bilingual papers (both English & Arabic written together)
      2. English-only papers (auto-generates Arabic spoken name)
      3. Arabic-only papers (auto-generates English box name for OCR matching)
      4. Single-line rows OR multi-line stacked cards, and multiple medications
         on the same sheet!
================================================================================
"""

import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from rapidfuzz import fuzz as _rf_fuzz
except ImportError:
    _rf_fuzz = None

import languages as lang

# ------------------------------------------------------------------------------
# 1. Digit Normalization (Eastern Arabic-Indic & Extended -> ASCII 0-9)
# ------------------------------------------------------------------------------
_ARABIC_DIGITS_MAP = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# ------------------------------------------------------------------------------
# 2. Bidirectional Medication & Dosage Lexicon (English <-> Arabic)
# ------------------------------------------------------------------------------
EN_TO_AR_LEXICON: Dict[str, str] = {
    "panadol": "بانادول",
    "advance": "أدفانس",
    "extra": "إكسترا",
    "actfast": "أكتيفاست",
    "migraine": "مايجرين",
    "sinus": "ساينس",
    "night": "نايت",
    "cold": "كولد",
    "flu": "فلو",
    "augmentin": "أوجمنتين",
    "hibiotic": "هاي بيوتك",
    "megamox": "ميجاموكس",
    "curam": "كيورام",
    "amoxicillin": "أموكسيسيلين",
    "concor": "كونكور",
    "cataflam": "كتافلام",
    "brufen": "بروفين",
    "ibuprofen": "إيبوبروفين",
    "voltaren": "فولتارين",
    "glucophage": "جلوكوفاج",
    "metformin": "ميتفورمين",
    "amaryl": "أماريل",
    "diamicron": "دياميكرون",
    "janumet": "جانوميت",
    "nexium": "نيكسيوم",
    "controloc": "كونترولوك",
    "antodine": "أنتودين",
    "omeprazole": "أوميبرازول",
    "antinal": "أنتينال",
    "flagyl": "فلاجيل",
    "congestal": "كونجستال",
    "comtrex": "كومتركس",
    "cetal": "سيتال",
    "abimol": "أبيمول",
    "paramol": "بارامول",
    "paracetamol": "باراسيتامول",
    "aspirin": "أسبرين",
    "protect": "بروتكت",
    "plavix": "بلافيكس",
    "lipitor": "ليبيتور",
    "crestor": "كريستور",
    "ator": "أتور",
    "ventolin": "فنتولين",
    "zyrtec": "زيرتك",
    "telfast": "تلفاست",
    "claritine": "كلاريتين",
    "eltroxin": "التروكسين",
    "euthyrox": "إيوثيروكس",
    "neurontin": "نيورونتين",
    "milga": "ميلجا",
    "neuroton": "نيوروتون",
    "omega": "أوميجا",
    "vitamin": "فيتامين",
    "panthophil": "بانثوفيل",
    "ciprofar": "سيبروفار",
    "zithromax": "زيثروماكس",
    "mg": "مجم",
    "mcg": "ميكروجرام",
    "g": "جم",
    "gm": "جم",
    "ml": "مل",
    "xr": "إكس آر",
    "sr": "إس آر",
    "plus": "بلس",
    "forte": "فورت",
}

# Build reverse Arabic -> English lexicon (normalized hamza/yaa forms)
def _norm_ar_key(word: str) -> str:
    w = re.sub(r"[\u064B-\u065F\u0640]", "", word.strip())
    w = re.sub(r"[أإآ]", "ا", w)
    w = w.replace("ى", "ي").replace("ة", "ه")
    return w


AR_TO_EN_LEXICON: Dict[str, str] = {}
for _en_k, _ar_v in EN_TO_AR_LEXICON.items():
    if _en_k in ("mg", "mcg", "g", "gm", "ml"):
        AR_TO_EN_LEXICON[_norm_ar_key(_ar_v)] = _en_k
    elif _en_k in ("xr", "sr"):
        AR_TO_EN_LEXICON[_norm_ar_key(_ar_v)] = _en_k.upper()
    else:
        AR_TO_EN_LEXICON[_norm_ar_key(_ar_v)] = _en_k.capitalize()
# Common multi-token / alternate Arabic spellings
AR_TO_EN_LEXICON.update(
    {
        "بنادول": "Panadol",
        "بندول": "Panadol",
        "ادفانس": "Advance",
        "اكسترا": "Extra",
        "اوجمنتين": "Augmentin",
        "اوغمنتين": "Augmentin",
        "كونكور": "Concor",
        "كتافلام": "Cataflam",
        "كتفلام": "Cataflam",
        "بروفين": "Brufen",
        "فولتارين": "Voltaren",
        "جلوكوفاج": "Glucophage",
        "نيكسيوم": "Nexium",
        "نكسيوم": "Nexium",
        "انتينال": "Antinal",
        "فلاجيل": "Flagyl",
        "كونجستال": "Congestal",
        "سيتال": "Cetal",
        "اسبرين": "Aspirin",
        "زيرتك": "Zyrtec",
        "تلفاست": "Telfast",
        "ملجم": "mg",
        "مجم": "mg",
        "جم": "g",
        "جرام": "g",
        "مل": "ml",
    }
)

# Arabic word-based hour lookup
_AR_WORD_HOURS: List[Tuple[str, int]] = [
    ("الثانيه عشر", 12),
    ("الثانية عشر", 12),
    ("اتناشر", 12),
    ("اثنا عشر", 12),
    ("الحاديه عشر", 11),
    ("الحادية عشر", 11),
    ("حداشر", 11),
    ("احد عشر", 11),
    ("العاشره", 10),
    ("العاشرة", 10),
    ("عشره", 10),
    ("عشرة", 10),
    ("التاسعه", 9),
    ("التاسعة", 9),
    ("تسعه", 9),
    ("تسعة", 9),
    ("الثامنه", 8),
    ("الثامنة", 8),
    ("تمانيه", 8),
    ("ثمانيه", 8),
    ("ثمانية", 8),
    ("السابعه", 7),
    ("السابعة", 7),
    ("سبعه", 7),
    ("سبعة", 7),
    ("السادسه", 6),
    ("السادسة", 6),
    ("سته", 6),
    ("ستة", 6),
    ("الخامسه", 5),
    ("الخامسة", 5),
    ("خمسه", 5),
    ("خمسة", 5),
    ("الرابعه", 4),
    ("الرابعة", 4),
    ("اربعه", 4),
    ("أربعة", 4),
    ("الثالثه", 3),
    ("الثالثة", 3),
    ("تلاته", 3),
    ("ثلاثه", 3),
    ("ثلاثة", 3),
    ("الثانيه", 2),
    ("الثانية", 2),
    ("اتنين", 2),
    ("واحده", 1),
    ("الواحده", 1),
    ("الواحدة", 1),
    ("واحدة", 1),
]

_EN_STOPWORDS = {
    "medicine", "medication", "med", "drug", "name", "rx", "r", "tablet", "tablets",
    "tab", "tabs", "caps", "cap", "capsule", "capsules", "pill", "pills", "dose", "dosage",
    "syrup", "syr", "susp", "suspension", "drops", "amp", "ampoule", "vial", "sachet",
    "time", "schedule", "scheduled", "at", "every", "daily", "clock", "hour", "hours",
    "times", "once", "twice", "thrice", "day", "and", "or", "before", "after", "with",
    "am", "pm", "morning", "evening", "night", "noon", "afternoon", "bedtime", "sleep", "take",
}

_AR_STOPWORDS = {
    "الدواء", "دواء", "اسم", "علاج", "برشام", "اقراص", "أقراص", "قرص", "كبسول",
    "كبسولات", "شراب", "نقط", "امبول", "أمبول", "حقنه", "حقنة", "كيس",
    "جرعه", "جرعة", "الموعد", "موعد", "الوقت", "وقت", "الساعه", "الساعة",
    "ساعه", "ساعة", "ساعات", "في", "فى", "تمام", "كل", "يوميا", "يومياً",
    "مره", "مرة", "مرتين", "مرات", "ثلاث", "اربع", "أربع", "و", "او", "أو",
    "صباحا", "صباحاً", "مساء", "مساءً", "ليلا", "ليلاً", "ظهرا", "ظهراً", "عصرا", "عصراً", "فجرا", "فجراً",
    "النوم", "ص", "م", "تؤخذ", "يؤخذ",
}

_KNOWN_BRAND_WORDS = [
    k for k in EN_TO_AR_LEXICON.keys() if len(k) >= 5 and k not in ("mcg",)
]

_METADATA_LINE_PATTERNS = [
    r"^\s*(?:dr\.?|doctor|prof\.?|clinic|hospital|medical\s+center|pharmacy)\b",
    r"^\s*(?:دكتور|د\.|د/|أ\.?\s*د|عياد[ةه]|مستشف[ىي]|مركز\s+طبي|صيدلي[ةه])",
    r"^\s*(?:patient(?:\s*name)?\b|name\s*:|age\b|sex\b|gender\b|date\b|tel\b|phone\b|mobile\b|address\b|diagnosis\b|signature\b)",
    r"^\s*(?:اسم\s*المريض|المريض|السن|العمر|التاريخ|تليفون|هاتف|موبايل|العنوان|التشخيص|التوقيع)",
    r"\b\d{1,2}\s*[/\-]\s*\d{1,2}\s*[/\-]\s*\d{2,4}\b",
    r"^\s*(?:\+?\d[\d\s\-]{7,})\s*$",
]


def _is_prescription_metadata_line(line: str) -> bool:
    """Returns True if `line` is a doctor/clinic/patient/date/phone header rather than a drug."""
    norm = normalize_digits_and_ocr_typos(line).strip()
    if not norm:
        return True
    # Never discard a line that explicitly contains a pharmaceutical dosage unit or known drug brand
    if re.search(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|gm|ml|مجم|ملجم|جم|جرام|مل)\b", norm, flags=re.I):
        return False
    low = norm.lower()
    for brand in EN_TO_AR_LEXICON:
        if len(brand) >= 4 and re.search(rf"\b{re.escape(brand)}\b", low):
            return False
    for ar_k in AR_TO_EN_LEXICON:
        if len(ar_k) >= 4 and ar_k in _norm_ar_key(norm):
            return False
    for pat in _METADATA_LINE_PATTERNS:
        if re.search(pat, norm, flags=re.IGNORECASE):
            return True
    return False


def _snap_en_brand_token(token: str) -> str:
    """Snaps minor webcam OCR typos (e.g. 'Augmcntin', 'Panad0l') to exact known pharmaceutical brands."""
    clean = token.replace("0", "o").replace("1", "l") if not re.match(r"^\d", token) else token
    low = clean.lower()
    if low in EN_TO_AR_LEXICON and len(low) >= 4:
        return low.capitalize()
    if _rf_fuzz is not None and len(low) >= 5 and low.isalpha():
        best_w = None
        best_s = 0.0
        for cand in _KNOWN_BRAND_WORDS:
            if abs(len(cand) - len(low)) > 2:
                continue
            sc = _rf_fuzz.ratio(low, cand)
            if sc > best_s:
                best_s = sc
                best_w = cand
        if best_w is not None and best_s >= 83.0:
            return best_w.capitalize()
    return token


def extract_all_times_and_strip(line: str) -> Tuple[List[str], str]:
    """
    Extracts ALL explicit clock times from `line` (or infers schedule times from
    doctor frequency phrases such as 'every 12 hours', 'twice daily', '3 times daily',
    'before sleep', 'once daily') and returns `(times_24h, stripped_line)`.
    """
    times: List[str] = []
    work = line
    for _ in range(4):
        hhmm, next_work = extract_time_and_strip(work)
        if not hhmm:
            break
        if hhmm not in times:
            times.append(hhmm)
        work = next_work

    if times:
        return times, work

    # Fallback: Doctor prescription frequency / time-of-day phrases
    norm = normalize_digits_and_ocr_typos(work)
    freq_rules: List[Tuple[str, List[str]]] = [
        (r"\b(?:every\s*6\s*h(?:ours?|rs?)?|q\s*6\s*h|4\s*times\s*(?:daily|a\s*day)|1\s*[x×]\s*4|4\s*[x×]\s*1)\b|(?:كل\s*6\s*ساعات|4\s*مرات|اربع\s*مرات|أربع\s*مرات)", ["06:00", "12:00", "18:00", "00:00"]),
        (r"\b(?:every\s*8\s*h(?:ours?|rs?)?|q\s*8\s*h|t\.?i\.?d\.?|3\s*times\s*(?:daily|a\s*day)|thrice\s*daily|1\s*[x×]\s*3|3\s*[x×]\s*1)\b|(?:كل\s*8\s*ساعات|3\s*مرات|ثلاث\s*مرات)", ["08:00", "16:00", "22:00"]),
        (r"\b(?:every\s*12\s*h(?:ours?|rs?)?|q\s*12\s*h|b\.?i\.?d\.?|twice\s*(?:daily|a\s*day)|2\s*times\s*(?:daily|a\s*day)|1\s*[x×]\s*2|2\s*[x×]\s*1|morning\s*(?:and|&)\s*(?:evening|night))\b|(?:كل\s*12\s*ساع[ةه]|مرتين(?:\s*يوميا)?|صباحا?\s*ومساء)", ["09:00", "21:00"]),
        (r"\b(?:before\s*sleep|at\s*bedtime|bedtime|at\s*night|every\s*night|every\s*evening|once\s*(?:at\s*)?(?:night|evening)|h\.?s\.?)\b|(?:قبل\s*النوم|عند\s*النوم|كل\s*مساء|مساءً?|ليلاً?)", ["21:00"]),
        (r"\b(?:at\s*noon|(?:after|before)\s*lunch)\b|(?:ظهراً?)", ["14:00"]),
        (r"\b(?:once\s*(?:daily|a\s*day)|every\s*morning|1\s*[x×]\s*1|o\.?d\.?)\b|(?:مر[ةه]\s*يوميا|كل\s*صباح|صباحاً?)", ["09:00"]),
    ]
    for pat, mapped_times in freq_rules:
        m = re.search(pat, norm, flags=re.IGNORECASE)
        if m:
            # Preserve meal notes like "after lunch" in work, else strip frequency phrase ("before sleep", etc.)
            if not re.search(r"(?:after|before|with)\s+(?:food|meal|meals|breakfast|lunch|dinner)|(?:بعد|قبل|مع)\s+(?:الأكل|الاكل|الطعام|الإفطار|الافطار|الغداء|العشاء)", m.group(0), flags=re.IGNORECASE):
                norm = (norm[: m.start()] + " " + norm[m.end() :]).strip()
            return list(mapped_times), norm

    return [], norm

_MEAL_NOTES_PATTERNS = [
    r"(?:after|before|with)\s+(?:food|meal|meals|breakfast|lunch|dinner)",
    r"(?:بعد|قبل|مع)\s+(?:الأكل|الاكل|الطعام|الإفطار|الافطار|الغداء|العشاء)",
    r"عند\s+اللزوم",
]


def normalize_digits_and_ocr_typos(text: str) -> str:
    """Normalizes Arabic-Indic digits to 0-9 and repairs OCR 'O'/'l' digit typos."""
    s = text.translate(_ARABIC_DIGITS_MAP)
    # Fix e.g. '5OOmg' -> '500mg', 'O8:30' -> '08:30', '1O:OO' -> '10:00'
    s = re.sub(r"(?<=\d)[Oo]+(?=(?:\d|\s*(?:mg|mcg|g|gm|ml)\b|:))", lambda m: "0" * len(m.group(0)), s)
    s = re.sub(r"\b[Oo](\d[:.]\d{2})\b", r"0\1", s)
    s = re.sub(r"(:|\.)[Oo]{2}\b", r"\g<1>00", s)
    s = re.sub(r":(\d)[Oo]\b", r":\g<1>0", s)
    s = re.sub(r":[Oo](\d)\b", r":0\1", s)
    s = re.sub(r"\b[lI](\d\s*(?:mg|mcg|g|gm|ml)\b)", r"1\1", s)
    return s


def _detect_period(text: str) -> Optional[str]:
    """Detects 'PM' or 'AM' from English or Arabic period markers in `text`."""
    low = text.lower()
    if re.search(r"\b(?:p\.?m\.?|evening|night|afternoon)\b", low) or re.search(
        r"(?:مساءً?|ليلاً?|عصراً?|مغرب|عشاء|(?:^|[\s\d])م(?=$|\s|[،.]))", low
    ):
        return "PM"
    if re.search(r"\b(?:a\.?m\.?|morning)\b", low) or re.search(
        r"(?:صباحاً?|فجراً?|(?:^|[\s\d])ص(?=$|\s|[،.]))", low
    ):
        return "AM"
    if re.search(r"(?:ظهراً?|ظهر)", low):
        return "NOON"
    return None


def _to_24h(hour: int, minute: int, period: Optional[str]) -> Optional[str]:
    if not (0 <= minute <= 59) or not (0 <= hour <= 23):
        return None
    h = hour
    if period == "PM" and 1 <= h < 12:
        h += 12
    elif period == "AM" and h == 12:
        h = 0
    elif period == "NOON" and 1 <= h <= 4:
        h += 12
    return f"{h:02d}:{minute:02d}"


def extract_time_and_strip(line: str) -> Tuple[Optional[str], str]:
    """
    Extracts a 24-hour `HH:MM` scheduled time from `line` (supporting English &
    Arabic digits, AM/PM, ص/م, صباحاً/مساءً, and Arabic hour words), returning
    `(hhmm_or_none, remaining_line_without_time)`.
    """
    norm = normalize_digits_and_ocr_typos(line)
    period = _detect_period(norm)

    # 1. Explicit HH:MM / H:MM / HH.MM / HH,MM / HH-MM (not followed by dosage units)
    m_colon = re.search(
        r"(?<!\d)(\d{1,2})\s*[:：.;,\-]\s*(\d{2})(?!\s*(?:mg|mcg|g|gm|ml|مجم|جم|مل)\b)"
        r"(?:\s*(?:a\.?m\.?|p\.?m\.?|صباحاً?|مساءً?|ليلاً?|ظهراً?|عصراً?|ص|م))?",
        norm,
        flags=re.IGNORECASE,
    )
    if m_colon:
        hh, mm = int(m_colon.group(1)), int(m_colon.group(2))
        local_p = _detect_period(m_colon.group(0)) or period
        hhmm = _to_24h(hh, mm, local_p)
        if hhmm:
            cleaned = (norm[: m_colon.start()] + " " + norm[m_colon.end() :]).strip()
            return hhmm, cleaned

    # 1b. Colon-dropped OCR time: e.g. "08 30 PM", "20 30", "0830", "2115" (never inside dates like 19/12/2026)
    m_dropped = re.search(
        r"(?<![\d/\-])(?:([01]\d|2[0-3])\s+([0-5]\d)|([01]\d|2[0-3])([0-5]\d))(?![\d/\-]|\s*(?:mg|mcg|g|gm|ml|مجم|جم|مل)\b)"
        r"(?:\s*(?:a\.?m\.?|p\.?m\.?|صباحاً?|مساءً?|ليلاً?|ظهراً?|عصراً?|ص|م))?",
        norm,
        flags=re.IGNORECASE,
    )
    if m_dropped:
        raw_token = m_dropped.group(0).strip()
        # Avoid mistaking common round dosages like 1000 or 1500 without AM/PM for military time
        if not re.match(r"^(?:1000|1500|2000)$", raw_token):
            hh = int(m_dropped.group(1) or m_dropped.group(3))
            mm = int(m_dropped.group(2) or m_dropped.group(4))
            local_p = _detect_period(raw_token) or period
            hhmm = _to_24h(hh, mm, local_p)
            if hhmm:
                cleaned = (norm[: m_dropped.start()] + " " + norm[m_dropped.end() :]).strip()
                return hhmm, cleaned

    # 2. Hour integer with explicit AM/PM or Arabic time keyword ("9 PM", "الساعة 8 مساءً", "8 ص")
    m_hour_p = re.search(
        r"(?:(?:\b(?:at|time|schedule)\b|الساع[ةه]|موعد|وقت)\s*[:\-]?\s*(\d{1,2})(?!\s*(?:mg|mcg|g|gm|ml|مجم|جم|مل)\b)"
        r"(?:\s*(?:و\s*)?(?:النصف|ونصف|ونص|الربع|وربع))?"
        r"(?:\s*(?:a\.?m\.?|p\.?m\.?|صباحاً?|مساءً?|ليلاً?|ظهراً?|عصراً?|ص|م))?"
        r"|(?<![A-Za-z\d])(\d{1,2})\s*(?:(?:a\.?m\.?|p\.?m\.?)\b|صباحاً?|مساءً?|ليلاً?|ظهراً?|عصراً?|(?:ص|م)(?=$|\s)))",
        norm,
        flags=re.IGNORECASE,
    )
    if m_hour_p:
        h_str = m_hour_p.group(1) or m_hour_p.group(2)
        hh = int(h_str)
        seg = m_hour_p.group(0)
        mm = 30 if re.search(r"(?:نصف|نص)", seg) else (15 if "ربع" in seg else 0)
        local_p = _detect_period(seg) or period
        hhmm = _to_24h(hh, mm, local_p)
        if hhmm:
            cleaned = (norm[: m_hour_p.start()] + " " + norm[m_hour_p.end() :]).strip()
            return hhmm, cleaned

    # 3. Written Arabic hour words ("الساعة الثامنة والنصف مساءً")
    for word_pat, h_val in _AR_WORD_HOURS:
        m_w = re.search(
            rf"(?:الساع[ةه]\s+)?{word_pat}(?:\s*(?:و\s*)?(?:النصف|نصف|نص|الربع|ربع|إلا\s*ربع|الا\s*ربع))?"
            r"(?:\s*(?:صباحاً?|مساءً?|ليلاً?|ظهراً?|عصراً?))?",
            norm,
        )
        if m_w:
            seg = m_w.group(0)
            mm = 0
            adj_h = h_val
            if re.search(r"(?:إلا|الا)\s*ربع", seg):
                adj_h = 12 if h_val == 1 else h_val - 1
                mm = 45
            elif re.search(r"(?:نصف|نص)", seg):
                mm = 30
            elif "ربع" in seg:
                mm = 15
            hhmm = _to_24h(adj_h, mm, _detect_period(seg) or period)
            if hhmm:
                cleaned = (norm[: m_w.start()] + " " + norm[m_w.end() :]).strip()
                return hhmm, cleaned

    return None, norm


def _phonetic_en_to_ar(word: str) -> str:
    """Lightweight English -> Arabic phonetic transliterator for unknown brand names."""
    low = word.lower()
    if low in EN_TO_AR_LEXICON:
        return EN_TO_AR_LEXICON[low]
    # Check number + unit (e.g. "500mg" -> "500 مجم")
    m_num = re.match(r"^(\d+(?:\.\d+)?)\s*(mg|mcg|g|gm|ml)$", low)
    if m_num:
        return f"{m_num.group(1)} {EN_TO_AR_LEXICON.get(m_num.group(2), m_num.group(2))}"
    if low.isdigit():
        return low

    s = low
    for dg, ar in (
        ("ph", "ف"), ("sh", "ش"), ("ch", "تش"), ("th", "ث"), ("kh", "خ"),
        ("gh", "غ"), ("tion", "شن"), ("oo", "و"), ("ee", "ي"), ("ea", "ي"),
        ("ou", "و"), ("ck", "ك"), ("qu", "كو"),
    ):
        s = s.replace(dg, ar)

    char_map = {
        "a": "ا", "b": "ب", "c": "ك", "d": "د", "e": "ي", "f": "ف",
        "g": "ج", "h": "ه", "i": "ي", "j": "ج", "k": "ك", "l": "ل",
        "m": "م", "n": "ن", "o": "و", "p": "ب", "q": "ك", "r": "ر",
        "s": "س", "t": "ت", "u": "و", "v": "ف", "w": "و", "x": "كس",
        "y": "ي", "z": "ز",
    }
    out = []
    for idx, ch in enumerate(s):
        if idx == 0 and ch in ("a", "e", "i", "o", "u"):
            out.append("أ" if ch in ("a", "o", "u") else "إ")
        else:
            out.append(char_map.get(ch, ch))
    return re.sub(r"(.)\1+", r"\1", "".join(out))


def _phonetic_ar_to_en(word: str) -> str:
    """Maps or phonetically transliterates an Arabic medication token to English."""
    key = _norm_ar_key(word)
    if key in AR_TO_EN_LEXICON:
        return AR_TO_EN_LEXICON[key]
    m_num = re.match(r"^(\d+(?:\.\d+)?)\s*(مجم|ملجم|جم|جرام|مل)$", key)
    if m_num:
        unit_en = AR_TO_EN_LEXICON.get(m_num.group(2), "mg")
        return f"{m_num.group(1)}{unit_en}"
    if key.isdigit():
        return key

    ar_map = {
        "ا": "a", "أ": "a", "إ": "e", "آ": "a", "ب": "b", "ت": "t", "ث": "th",
        "ج": "g", "ح": "h", "خ": "kh", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
        "س": "s", "ش": "sh", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a",
        "غ": "gh", "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
        "ه": "h", "ة": "a", "و": "o", "ي": "i", "ى": "a", "ئ": "e", "ؤ": "o",
    }
    raw = "".join(ar_map.get(ch, ch) for ch in word)
    return raw.capitalize() if raw else word


def convert_med_en_to_ar(en_name: str) -> str:
    """Converts an English medication string (e.g. 'Panadol Advance 500mg') to Arabic."""
    tokens = re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?(?:mg|mcg|g|gm|ml)?", en_name, flags=re.IGNORECASE)
    ar_parts = [_phonetic_en_to_ar(tok) for tok in tokens if tok.strip()]
    return " ".join(ar_parts).strip()


def convert_med_ar_to_en(ar_name: str) -> str:
    """Converts an Arabic medication string (e.g. 'بانادول أدفانس 500 مجم') to English."""
    tokens = ar_name.split()
    en_parts: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        # Combine number + following Arabic unit ("500" + "مجم" -> "500mg")
        if re.match(r"^\d+(?:\.\d+)?$", tok) and i + 1 < len(tokens):
            nxt_key = _norm_ar_key(tokens[i + 1])
            if nxt_key in ("مجم", "ملجم", "جم", "جرام", "مل"):
                en_parts.append(f"{tok}{AR_TO_EN_LEXICON[nxt_key]}")
                i += 2
                continue
        en_parts.append(_phonetic_ar_to_en(tok))
        i += 1
    return " ".join(en_parts).strip()


def _extract_names_and_notes(cleaned_line: str) -> Tuple[str, str, str]:
    """Splits a time-stripped line into `(english_name, arabic_name, notes)`."""
    notes_found: List[str] = []
    work = cleaned_line
    for pat in _MEAL_NOTES_PATTERNS:
        for m in re.finditer(pat, work, flags=re.IGNORECASE):
            notes_found.append(m.group(0).strip())
        work = re.sub(pat, " ", work, flags=re.IGNORECASE)

    # Remove leading Rx/, R/, or bullet numbers like "1." or "2)" or "-"
    work = re.sub(r"^\s*(?:r[x/]\s*[:.\-]?\s*)?(?:\d+\s*[.)\-:]\s*)?", " ", work, flags=re.IGNORECASE)

    # Extract English tokens (including attached/adjacent dosage like "500mg" or "500 mg")
    en_raw_tokens = re.findall(
        r"\d+(?:\.\d+)?\s*(?:mg|mcg|g|gm|ml)\b|[A-Za-z][A-Za-z0-9\-]*|\b\d+(?:\.\d+)?\b",
        work,
        flags=re.IGNORECASE,
    )
    # Extract Arabic words (plus numbers adjacent to Arabic words/units)
    ar_raw_tokens = re.findall(
        r"\d+(?:\.\d+)?\s*(?:مجم|ملجم|جم|جرام|مل)|[\u0600-\u06FF]+|\b\d+(?:\.\d+)?\b",
        work,
    )

    has_latin_letters = bool(re.search(r"[A-Za-z]{2,}", work))
    has_arabic_letters = bool(re.search(r"[\u0600-\u06FF]{2,}", work))

    en_clean: List[str] = []
    if has_latin_letters:
        for tok in en_raw_tokens:
            t = re.sub(r"\s+", "", tok) if re.search(r"(?:mg|mcg|g|gm|ml)$", tok, re.I) else tok.strip()
            low = t.lower().strip("-")
            if not low or low in _EN_STOPWORDS:
                continue
            # Keep standalone numbers only if we already started a drug name
            if low.isdigit() and not en_clean:
                continue
            # Title-case & snap-correct brand words while keeping dosage units lowercase
            if re.match(r"^\d", t):
                en_clean.append(t.lower())
            elif len(t) <= 3 and t.isupper():
                en_clean.append(t)
            else:
                snapped = _snap_en_brand_token(t)
                en_clean.append(snapped[0].upper() + snapped[1:])

    ar_clean: List[str] = []
    if has_arabic_letters:
        for tok in ar_raw_tokens:
            t = tok.strip()
            norm_k = _norm_ar_key(t)
            if not t or t in _AR_STOPWORDS or norm_k in {_norm_ar_key(w) for w in _AR_STOPWORDS}:
                continue
            if t.isdigit() and not ar_clean:
                continue
            # Skip numbers that actually belonged strictly to an English "500mg" token when Arabic has no unit
            if t.isdigit() and has_latin_letters and re.search(rf"\b{re.escape(t)}\s*(?:mg|mcg|g|gm|ml)\b", work, re.I):
                continue
            ar_clean.append(t)

    en_str = " ".join(en_clean).strip()
    ar_str = " ".join(ar_clean).strip()
    notes_str = " | ".join(notes_found).strip()
    return en_str, ar_str, notes_str


def _finalize_entry(en_name: str, ar_name: str, hhmm: Optional[str], notes: str) -> Optional[Dict[str, Any]]:
    en_final = en_name.strip()
    ar_final = ar_name.strip()
    if not en_final and not ar_final:
        return None
    if en_final and not ar_final:
        ar_final = convert_med_en_to_ar(en_final)
    elif ar_final and not en_final:
        en_final = convert_med_ar_to_en(ar_final)

    time_en = ""
    time_ar = ""
    if hhmm:
        hm = lang.parse_hhmm(hhmm)
        if hm:
            time_en = lang.en_fmt_time(*hm)
            time_ar = lang.ar_fmt_time(*hm)

    return {
        "name": en_final,
        "arabic_name": ar_final,
        "scheduled_time": hhmm or "",
        "time_en": time_en,
        "time_ar": time_ar,
        "notes": notes.strip(),
    }


def parse_schedule_lines(lines: List[str]) -> List[Dict[str, Any]]:
    """
    Parses OCR text lines from a scanned doctor prescription or schedule paper
    into structured bilingual medication schedule entries (supporting single-line
    rows, multi-line stacked entries, and multi-dose frequencies like every 12h).
    """
    entries: List[Dict[str, Any]] = []
    pending_en = ""
    pending_ar = ""
    pending_times: List[str] = []
    pending_notes = ""

    def _emit_entries(en_val: str, ar_val: str, times_list: List[str], notes_val: str) -> None:
        if not times_list:
            item = _finalize_entry(en_val, ar_val, None, notes_val)
            if item is not None:
                entries.append(item)
            return
        for t_hhmm in times_list:
            item = _finalize_entry(en_val, ar_val, t_hhmm, notes_val)
            if item is not None:
                entries.append(item)

    def _flush_pending() -> None:
        nonlocal pending_en, pending_ar, pending_times, pending_notes
        _emit_entries(pending_en, pending_ar, pending_times, pending_notes)
        pending_en = ""
        pending_ar = ""
        pending_times = []
        pending_notes = ""

    for raw_line in lines:
        line = raw_line.strip()
        if not line or _is_prescription_metadata_line(line):
            continue

        times_found, stripped = extract_all_times_and_strip(line)
        en_part, ar_part, note_part = _extract_names_and_notes(stripped)
        has_name = bool(en_part or ar_part)

        if has_name and times_found:
            # If previous line had only the other language's name without time, merge them!
            if (pending_en or pending_ar) and not pending_times:
                if not en_part and pending_en:
                    en_part = pending_en
                    pending_en = ""
                elif not ar_part and pending_ar:
                    ar_part = pending_ar
                    pending_ar = ""
                else:
                    _flush_pending()
            elif pending_en or pending_ar:
                _flush_pending()

            merged_notes = " | ".join(p for p in (pending_notes, note_part) if p)
            pending_notes = ""
            _emit_entries(en_part, ar_part, times_found, merged_notes)
            continue

        if times_found and not has_name:
            # Time/frequency-only line right below or above a drug name (e.g. "Every 12 hours" / "8:30 PM")
            if pending_en or pending_ar:
                pending_times = times_found
                if note_part:
                    pending_notes = " | ".join(p for p in (pending_notes, note_part) if p)
                _flush_pending()
            else:
                pending_times = times_found
                if note_part:
                    pending_notes = note_part
            continue

        if has_name and not times_found:
            if (en_part and pending_en) or (ar_part and pending_ar):
                _flush_pending()
            if en_part:
                pending_en = en_part
            if ar_part:
                pending_ar = ar_part
            if note_part:
                pending_notes = " | ".join(p for p in (pending_notes, note_part) if p)
            if pending_times and (pending_en or pending_ar):
                _flush_pending()
            continue

        if note_part:
            if entries and not (pending_en or pending_ar):
                prev_n = entries[-1].get("notes", "")
                entries[-1]["notes"] = " | ".join(p for p in (prev_n, note_part) if p)
            else:
                pending_notes = " | ".join(p for p in (pending_notes, note_part) if p)

    if pending_en or pending_ar:
        _flush_pending()

    return entries


_PHARMA_CUE_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*(?:mg|mcg|g|gm|ml|iu)|tablets?|capsules?|caplets?|syrup|suspension|drops|cream|gel|ointment|sachets?|effervescent|film[\s\-]*coated|oral|pharma)\b",
    flags=re.IGNORECASE,
)

_NON_DRUG_GENERIC_WORDS = {
    "tablets", "tablet", "capsules", "capsule", "caplets", "syrup", "suspension",
    "drops", "cream", "gel", "ointment", "sachets", "sachet", "effervescent",
    "coated", "film", "oral", "pharma", "care", "medical", "medicine", "medication",
    "extra", "advance", "plus", "forte", "night", "cold", "flu", "sinus", "protect",
    "relief", "fast", "rapid", "action", "original", "adult", "children", "kids",
    "pack", "box", "dose", "daily", "only", "keep", "store", "warning", "hello",
}


def detect_unregistered_medication(ocr_text: str) -> Optional[Dict[str, str]]:
    """
    Determines whether OCR text extracted from an unmatched camera frame looks
    like a REAL medication box (not a person, wall, or random text).

    Returns `{"name": ..., "arabic_name": ...}` if a real medication name is
    confidently detected, or `None` otherwise (so non-medicine frames still
    trigger the standard retry prompt).
    """
    raw = (ocr_text or "").strip()
    if not raw or len(raw) < 3:
        return None

    norm = normalize_digits_and_ocr_typos(raw)
    en_tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", norm)

    # 1. High-confidence match against known pharmaceutical brand lexicon
    best_brand: Optional[str] = None
    best_score: float = 0.0
    for tok in en_tokens:
        low = tok.lower()
        if low in _NON_DRUG_GENERIC_WORDS or low in _EN_STOPWORDS:
            continue
        if low in EN_TO_AR_LEXICON and len(low) >= 4:
            best_brand = low.capitalize()
            best_score = 100.0
            break
        if _rf_fuzz is not None and len(low) >= 5 and low.isalpha():
            for cand in _KNOWN_BRAND_WORDS:
                if cand in _NON_DRUG_GENERIC_WORDS or abs(len(cand) - len(low)) > 2:
                    continue
                sc = _rf_fuzz.ratio(low, cand)
                if sc > best_score:
                    best_score = sc
                    best_brand = cand.capitalize()

    if best_brand and best_score >= 84.0:
        # Optionally attach dosage (e.g. "500mg") if printed right next to it
        m_dose = re.search(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|g|gm|ml))\b", norm, flags=re.IGNORECASE)
        dose_clean = re.sub(r"\s+", "", m_dose.group(1)).lower() if m_dose else ""
        full_en = f"{best_brand} {dose_clean}".strip() if dose_clean else best_brand
        return {
            "name": full_en,
            "arabic_name": convert_med_en_to_ar(full_en) or best_brand,
        }

    # 2. Unknown brand name ONLY IF accompanied by an explicit pharmaceutical cue (e.g. "500mg", "Tablets")
    if _PHARMA_CUE_RE.search(norm):
        for tok in en_tokens:
            low = tok.lower()
            if (
                len(low) >= 4
                and low.isalpha()
                and low not in _NON_DRUG_GENERIC_WORDS
                and low not in _EN_STOPWORDS
            ):
                brand = tok.capitalize()
                m_dose = re.search(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|g|gm|ml))\b", norm, flags=re.IGNORECASE)
                dose_clean = re.sub(r"\s+", "", m_dose.group(1)).lower() if m_dose else ""
                full_en = f"{brand} {dose_clean}".strip() if dose_clean else brand
                return {
                    "name": full_en,
                    "arabic_name": convert_med_en_to_ar(full_en) or brand,
                }

    return None
