import re

# Label constants matching MySQL ENUM values
RANGE_WITHIN = "Within reference range"
RANGE_BELOW = "Below reference range"
RANGE_ABOVE = "Above reference range"
RANGE_NOT_AVAILABLE = "Not available"

DISEASE_TERMS = [
    "type 2 diabetes",
    "type 1 diabetes",
    "diabetes mellitus",
    "diabetes",
    "hypertension",
    "hypotension",
    "anemia",
    "hyperlipidemia",
    "dyslipidemia",
    "hypothyroidism",
    "hyperthyroidism",
    "asthma",
    "pneumonia",
    "bronchitis",
    "chronic kidney disease",
    "coronary artery disease",
    "arthritis",
    "osteoarthritis",
    "rheumatoid arthritis",
    "gastritis",
    "hepatitis",
    "fatty liver",
    "urinary tract infection",
    "migraine",
    "osteoporosis",
    "tachycardia",
    "bradycardia",
    "arrhythmia",
    "atrial fibrillation",
    "heart failure",
    "hyperglycemia",
    "hypoglycemia",
    "covid-19",
    "sinusitis",
    "allergies",
]

SYMPTOM_TERMS = [
    "fever",
    "cough",
    "shortness of breath",
    "dyspnea",
    "chest pain",
    "fatigue",
    "weakness",
    "dizziness",
    "nausea",
    "vomiting",
    "headache",
    "abdominal pain",
    "joint pain",
    "back pain",
    "swelling",
    "edema",
    "palpitations",
    "weight loss",
    "weight gain",
    "blurred vision",
    "numbness",
    "tingling",
    "sore throat",
    "chills",
    "insomnia",
    "anxiety",
    "diarrhea",
    "constipation",
    "rash",
]

MEDICINE_TERMS = [
    "metformin",
    "atorvastatin",
    "rosuvastatin",
    "simvastatin",
    "lisinopril",
    "enalapril",
    "losartan",
    "valsartan",
    "amlodipine",
    "metoprolol",
    "atenolol",
    "propranolol",
    "omeprazole",
    "pantoprazole",
    "esomeprazole",
    "aspirin",
    "clopidogrel",
    "insulin",
    "glimepiride",
    "levothyroxine",
    "amoxicillin",
    "azithromycin",
    "ciprofloxacin",
    "doxycycline",
    "paracetamol",
    "acetaminophen",
    "ibuprofen",
    "naproxen",
    "prednisone",
    "salbutamol",
    "albuterol",
    "warfarin",
    "furosemide",
    "hydrochlorothiazide",
    "vitamin d",
    "vitamin b12",
    "folic acid",
    "ferrous sulfate",
]

KNOWN_UNITS = {
    "g/dl", "mg/dl", "mmol/l", "miu/l", "uiu/ml", "iu/l", "u/l", "u/ml",
    "ng/ml", "pg/ml", "ug/dl", "mcg/dl", "meq/l", "mmhg", "bpm", "%",
    "x10^9/l", "x10^12/l", "10^9/l", "10^3/ul", "10^6/ul", "k/ul", "m/ul",
    "cells/ul", "/ul", "fl", "pg", "g/l", "mg/l", "ml/min", "sec", "s",
    "kg", "cm", "mg", "mcg", "iu",
}

MEDICAL_GLOSSARY = {
    "hemoglobin": "A protein in red blood cells that carries oxygen from your lungs to the rest of your body.",
    "wbc": "White blood cell count; cells that help your body fight infections and inflammation.",
    "white blood cell": "Immune cells in the blood that help defend the body against infection.",
    "rbc": "Red blood cell count; cells responsible for carrying oxygen throughout the body.",
    "platelets": "Tiny blood cell fragments that help your blood clot and prevent excessive bleeding.",
    "glucose": "The main sugar found in your blood, which serves as a primary source of energy.",
    "fasting glucose": "Blood sugar level measured after not eating for at least 8 hours.",
    "hba1c": "A blood test showing average blood sugar levels over the past 2 to 3 months.",
    "cholesterol": "A waxy fat-like substance in the blood used to build cells; high levels can affect heart health.",
    "total cholesterol": "The overall amount of cholesterol in your blood, combining HDL, LDL, and related lipids.",
    "ldl": "Low-density lipoprotein, often called 'bad' cholesterol because excess amounts can build up in arteries.",
    "hdl": "High-density lipoprotein, often called 'good' cholesterol because it helps remove excess cholesterol.",
    "triglycerides": "A type of fat (lipid) found in the blood that stores unused energy from food.",
    "creatinine": "A waste product filtered by the kidneys; measured to check how well the kidneys are working.",
    "egfr": "Estimated glomerular filtration rate, a calculation estimating how efficiently kidneys filter blood.",
    "tsh": "Thyroid-stimulating hormone, which controls how actively your thyroid gland produces hormones.",
    "alt": "Alanine aminotransferase, an enzyme mostly found in the liver used to check liver health.",
    "ast": "Aspartate aminotransferase, an enzyme found in the liver and muscles used to evaluate organ health.",
    "bilirubin": "A yellow pigment produced when red blood cells break down, processed by the liver.",
    "hypertension": "High blood pressure, meaning the force of blood pushing against artery walls is elevated.",
    "hypotension": "Lower-than-typical blood pressure.",
    "hyperlipidemia": "Higher levels of fats (such as cholesterol or triglycerides) in the blood.",
    "dyslipidemia": "An imbalance in blood lipid levels such as cholesterol or triglycerides.",
    "anemia": "A condition where the body has fewer healthy red blood cells or less hemoglobin to carry oxygen.",
    "diabetes": "A condition affecting how the body regulates blood sugar (glucose).",
    "hypothyroidism": "An underactive thyroid gland that produces lower levels of thyroid hormones.",
    "hyperthyroidism": "An overactive thyroid gland that produces excess thyroid hormones.",
    "dyspnea": "Medical term for shortness of breath or difficulty breathing.",
    "edema": "Swelling caused by excess fluid trapped in body tissues.",
    "tachycardia": "A faster-than-usual resting heart rate.",
    "bradycardia": "A slower-than-usual resting heart rate.",
    "impression": "The clinician's or radiologist's main summary note based on the test findings.",
    "reference range": "The typical range of values observed in a healthy comparison group for a given lab method.",
}

DATE_PATTERN = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
    re.IGNORECASE,
)

# Matches lines like:
# "Hemoglobin: 14.2 g/dL (Reference Range: 13.0 - 17.0 g/dL)"
# "Fasting Glucose: 148 mg/dL [Ref: 70 - 99]"
# "Total Cholesterol: 225 mg/dL (< 200 mg/dL)"
# "White Blood Cell Count: 6.4 x10^9/L"
LAB_LINE_PATTERN = re.compile(
    r"^(?P<test>[A-Za-z][A-Za-z0-9\s/\-\(\),\.]{1,65}?)\s*[:=\-]\s*"
    r"(?P<value>\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s*"
    r"(?P<unit>(?:[A-Za-z%]+(?:\^\d+)?(?:/[A-Za-z0-9\^\*]+)*))?"
    r"(?:\s*[\(\[]\s*(?:Ref(?:erence)?(?:\s*Range)?\s*[:\-]?\s*)?(?P<ref>[^\)\]]+)[\)\]])?",
    re.IGNORECASE,
)

RANGE_BETWEEN_PATTERN = re.compile(
    r"(?P<low>\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(?P<high>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RANGE_UPPER_PATTERN = re.compile(
    r"^(?:<|<=|up\s*to|less\s*than)\s*(?P<high>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RANGE_LOWER_PATTERN = re.compile(
    r"^(?:>|>=|greater\s*than|more\s*than)\s*(?P<low>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

OBSERVATION_PREFIXES = (
    "impression",
    "conclusion",
    "observation",
    "observations",
    "findings",
    "finding",
    "interpretation",
    "assessment",
    "summary",
    "clinical note",
    "note",
    "advice",
    "follow-up",
    "follow up",
)

OBSERVATION_KEYWORDS = (
    "normal",
    "elevated",
    "increased",
    "decreased",
    "reduced",
    "low",
    "high",
    "abnormal",
    "stable",
    "unremarkable",
    "within normal limits",
    "borderline",
    "mild",
    "moderate",
    "severe",
    "follow-up",
    "follow up",
    "recommended",
    "clear",
    "no acute",
)

NON_TEST_LABELS = {
    "patient",
    "patient name",
    "patient id",
    "name",
    "age",
    "sex",
    "gender",
    "dob",
    "date of birth",
    "date",
    "report date",
    "collected",
    "phone",
    "email",
    "address",
    "hospital",
    "doctor",
    "physician",
    "referred by",
    "mrn",
    "id",
}


def compare_value_with_reference_range(raw_value, raw_ref_range):
    """Compare a numeric test value against an explicitly stated reference range.

    Never invents reference ranges when missing.
    """
    if not raw_ref_range:
        return None, RANGE_NOT_AVAILABLE

    ref_clean = raw_ref_range.strip()
    if "/" in str(raw_value):
        # Composite readings such as blood pressure 120/80
        return ref_clean, RANGE_NOT_AVAILABLE

    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        return ref_clean, RANGE_NOT_AVAILABLE

    between_match = RANGE_BETWEEN_PATTERN.search(ref_clean)
    if between_match:
        low = float(between_match.group("low"))
        high = float(between_match.group("high"))
        if low <= high:
            if val < low:
                return ref_clean, RANGE_BELOW
            if val > high:
                return ref_clean, RANGE_ABOVE
            return ref_clean, RANGE_WITHIN

    upper_match = RANGE_UPPER_PATTERN.search(ref_clean)
    if upper_match:
        high = float(upper_match.group("high"))
        strict = ref_clean.lstrip().startswith("<") and not ref_clean.lstrip().startswith("<=")
        if (val >= high) if strict else (val > high):
            return ref_clean, RANGE_ABOVE
        return ref_clean, RANGE_WITHIN

    lower_match = RANGE_LOWER_PATTERN.search(ref_clean)
    if lower_match:
        low = float(lower_match.group("low"))
        strict = ref_clean.lstrip().startswith(">") and not ref_clean.lstrip().startswith(">=")
        if (val <= low) if strict else (val < low):
            return ref_clean, RANGE_BELOW
        return ref_clean, RANGE_WITHIN

    return ref_clean, RANGE_NOT_AVAILABLE


def _find_dictionary_matches(text, terms, entity_type):
    """Find unique case-insensitive word-boundary matches from a clinical vocabulary."""
    found = []
    seen = set()
    for term in sorted(terms, key=len, reverse=True):
        pattern = re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE)
        for match in pattern.finditer(text):
            matched_text = match.group(0).strip()
            norm = matched_text.lower()
            if norm not in seen:
                seen.add(norm)
                # Capture containing line as source context
                line_start = text.rfind("\n", 0, match.start()) + 1
                line_end = text.find("\n", match.end())
                if line_end == -1:
                    line_end = len(text)
                context = text[line_start:line_end].strip()
                found.append(
                    {
                        "entity_type": entity_type,
                        "entity_text": matched_text,
                        "normalized_value": norm,
                        "reference_range": None,
                        "range_status": RANGE_NOT_AVAILABLE,
                        "source_context": context,
                    }
                )
    return found


def extract_medical_entities(text):
    """Extract medical NER entities, lab values, reference ranges, and observations."""
    if not text or not text.strip():
        return {"entities": [], "test_results": [], "observations": []}

    entities = []
    test_results = []
    observations = []
    seen_entity_keys = set()

    def _add_entity(item):
        key = (item["entity_type"], item["entity_text"].lower(), item.get("source_context") or "")
        if key not in seen_entity_keys:
            seen_entity_keys.add(key)
            entities.append(item)

    # 1. Diseases, Symptoms, Medicines
    for item in _find_dictionary_matches(text, DISEASE_TERMS, "Disease"):
        _add_entity(item)
    for item in _find_dictionary_matches(text, SYMPTOM_TERMS, "Symptom"):
        _add_entity(item)
    for item in _find_dictionary_matches(text, MEDICINE_TERMS, "Medicine"):
        _add_entity(item)

    # 2. Dates
    for match in DATE_PATTERN.finditer(text):
        date_text = match.group(0).strip()
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        context = text[line_start : (len(text) if line_end == -1 else line_end)].strip()
        _add_entity(
            {
                "entity_type": "Date",
                "entity_text": date_text,
                "normalized_value": date_text,
                "reference_range": None,
                "range_status": RANGE_NOT_AVAILABLE,
                "source_context": context,
            }
        )

    # 3. Line-by-line Lab Tests, Values, Units, Reference Ranges & Medical Observations
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # Check explicit observation prefixes first
        lower_line = line.lower()
        is_prefixed_obs = any(
            lower_line.startswith(f"{prefix}:") or lower_line.startswith(f"{prefix} -")
            for prefix in OBSERVATION_PREFIXES
        )
        if is_prefixed_obs:
            observations.append(line)
            _add_entity(
                {
                    "entity_type": "Medical Observation",
                    "entity_text": line[:255],
                    "normalized_value": None,
                    "reference_range": None,
                    "range_status": RANGE_NOT_AVAILABLE,
                    "source_context": line,
                }
            )
            continue

        lab_match = LAB_LINE_PATTERN.match(line)
        if lab_match:
            test_name = lab_match.group("test").strip(" :-")
            if test_name.lower() in NON_TEST_LABELS or len(test_name) < 2:
                continue

            raw_value = lab_match.group("value").strip()
            raw_unit = (lab_match.group("unit") or "").strip()
            if raw_unit and raw_unit.lower() not in KNOWN_UNITS and len(raw_unit) > 15:
                raw_unit = ""

            raw_ref = (lab_match.group("ref") or "").strip() or None
            ref_range, range_status = compare_value_with_reference_range(raw_value, raw_ref)

            test_results.append(
                {
                    "test_name": test_name,
                    "value": raw_value,
                    "unit": raw_unit or None,
                    "reference_range": ref_range,
                    "range_status": range_status,
                    "raw_line": line,
                }
            )

            _add_entity(
                {
                    "entity_type": "Medical Test",
                    "entity_text": test_name,
                    "normalized_value": test_name.lower(),
                    "reference_range": ref_range,
                    "range_status": range_status,
                    "source_context": line,
                }
            )
            _add_entity(
                {
                    "entity_type": "Test Value",
                    "entity_text": f"{test_name}: {raw_value}" + (f" {raw_unit}" if raw_unit else ""),
                    "normalized_value": raw_value,
                    "reference_range": ref_range,
                    "range_status": range_status,
                    "source_context": line,
                }
            )
            if raw_unit:
                _add_entity(
                    {
                        "entity_type": "Unit",
                        "entity_text": raw_unit,
                        "normalized_value": raw_unit.lower(),
                        "reference_range": None,
                        "range_status": RANGE_NOT_AVAILABLE,
                        "source_context": line,
                    }
                )
            continue

        # General clinical observation sentence check
        if len(line) >= 15 and any(re.search(rf"\b{re.escape(kw)}\b", lower_line) for kw in OBSERVATION_KEYWORDS):
            observations.append(line)
            _add_entity(
                {
                    "entity_type": "Medical Observation",
                    "entity_text": line[:255],
                    "normalized_value": None,
                    "reference_range": None,
                    "range_status": RANGE_NOT_AVAILABLE,
                    "source_context": line,
                }
            )

    return {
        "entities": entities,
        "test_results": test_results,
        "observations": observations,
    }


def explain_medical_terms(text, entities=None):
    """Explain medical terms actually present in the report in simple patient-friendly language."""
    if not text:
        return []

    lower_text = text.lower()
    explained = []
    seen = set()

    for term, explanation in MEDICAL_GLOSSARY.items():
        if re.search(rf"\b{re.escape(term)}\b", lower_text):
            if term not in seen:
                seen.add(term)
                explained.append({"term": term.title() if term.islower() else term, "simple_explanation": explanation})

    return explained[:12]
