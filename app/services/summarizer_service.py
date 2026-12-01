import json
import re
from flask import current_app
from app.models.nlp_model import (
    get_medical_entities_by_report_id,
    get_report_summary_by_report_id,
    save_medical_entities,
    save_report_summary,
)
from app.models.report_model import get_report_by_id
from app.services.llm_client import generate_llm_response, strip_json_fences
from app.services.medical_nlp_service import (
    RANGE_ABOVE,
    RANGE_BELOW,
    RANGE_WITHIN,
    explain_medical_terms,
    extract_medical_entities,
)

NON_DIAGNOSTIC_DISCLAIMER = (
    "This summary is provided solely to help you understand the terms and values written in your "
    "medical document. It is not a medical diagnosis and does not recommend starting, stopping, or "
    "changing any medication. Always review your full report with a qualified healthcare professional."
)

DISALLOWED_DIAGNOSTIC_PATTERNS = (
    r"\byou (?:have|are diagnosed with|suffer from)\b",
    r"\bdiagnosis\s*:\s*",
    r"\b(?:start|stop|discontinue|increase|decrease|change)\s+(?:taking\s+)?(?:your\s+)?(?:medication|medicine|dose|dosage)\b",
)


def _passes_safety_guardrails(text):
    """Ensure generated narrative text avoids diagnosing or advising medication changes."""
    if not text:
        return True
    lower = text.lower()
    return not any(re.search(pat, lower) for pat in DISALLOWED_DIAGNOSTIC_PATTERNS)


def _detect_incomplete_report(extracted_text, extraction):
    """Determine if a report is incomplete or lacks structured clinical findings."""
    stripped = (extracted_text or "").strip()
    if len(stripped) < 40:
        return True
    has_any_signal = bool(
        extraction["test_results"]
        or extraction["observations"]
        or extraction["entities"]
    )
    return not has_any_signal


def _build_main_findings(report, extraction, is_incomplete):
    """Compile strictly grounded main findings from extracted tests, observations, and entities."""
    findings = []

    if is_incomplete:
        findings.append(
            "The extracted document text appears brief, partial, or lacks clearly labeled measurements or clinical notes."
        )

    for tr in extraction["test_results"]:
        unit_part = f" {tr['unit']}" if tr.get("unit") else ""
        if tr["range_status"] in (RANGE_ABOVE, RANGE_BELOW):
            findings.append(
                f"{tr['test_name']}: {tr['value']}{unit_part} — labeled {tr['range_status'].lower()} "
                f"(report reference range: {tr['reference_range']})."
            )
        elif tr["range_status"] == RANGE_WITHIN:
            findings.append(
                f"{tr['test_name']}: {tr['value']}{unit_part} — {tr['range_status'].lower()} "
                f"(report reference range: {tr['reference_range']})."
            )
        else:
            findings.append(
                f"{tr['test_name']}: {tr['value']}{unit_part} (reference range not provided in report)."
            )

    for obs in extraction["observations"][:4]:
        if obs not in findings:
            findings.append(obs)

    diseases = [e["entity_text"] for e in extraction["entities"] if e["entity_type"] == "Disease"]
    if diseases:
        findings.append(f"Conditions mentioned in the document: {', '.join(diseases)}.")

    medicines = [e["entity_text"] for e in extraction["entities"] if e["entity_type"] == "Medicine"]
    if medicines:
        findings.append(f"Medications listed in the document: {', '.join(medicines)}.")

    if not findings:
        findings.append(
            f"Document '{report['report_title']}' was processed, but no structured test values or specific findings were detected."
        )

    return findings[:10]


def _build_suggested_questions(extraction, is_incomplete):
    """Generate non-diagnostic patient-friendly questions grounded in the document."""
    questions = []
    abnormal_tests = [
        tr for tr in extraction["test_results"]
        if tr["range_status"] in (RANGE_ABOVE, RANGE_BELOW)
    ]
    missing_range_tests = [
        tr for tr in extraction["test_results"]
        if not tr.get("reference_range")
    ]
    medicines = [e["entity_text"] for e in extraction["entities"] if e["entity_type"] == "Medicine"]

    if abnormal_tests:
        names = ", ".join(t["test_name"] for t in abnormal_tests[:3])
        questions.append(
            f"What do the {names} result(s) mean in the context of my overall health and medical history?"
        )
    if missing_range_tests:
        questions.append(
            "Some measurements in this document do not list a reference range; what target range applies to me?"
        )
    if medicines:
        questions.append(
            "Are there any specific monitoring tests or follow-up steps needed while taking the medications listed in this report?"
        )
    if is_incomplete:
        questions.append(
            "This uploaded file appears incomplete or hard to read; can the clinic provide a complete copy of the report?"
        )

    questions.append("Do I need any follow-up tests or appointments based on these results?")
    return questions[:5]


def _build_local_summary(report, extracted_text, extraction):
    """Build a deterministic, strictly grounded patient-friendly summary."""
    is_incomplete = _detect_incomplete_report(extracted_text, extraction)
    main_findings = _build_main_findings(report, extraction, is_incomplete)
    terms_explained = explain_medical_terms(extracted_text, extraction["entities"])
    observations = list(dict.fromkeys(extraction["observations"]))[:6]
    if not observations and is_incomplete:
        observations = ["Document text is limited or incomplete; verify the original scan or request a full report copy."]

    suggested_questions = _build_suggested_questions(extraction, is_incomplete)

    if is_incomplete:
        overview = (
            f"This {report['report_type']} ({report['report_title']}) was processed, but the extracted text is "
            f"incomplete or unclear. Only details directly observed in the document are listed below."
        )
    else:
        test_count = len(extraction["test_results"])
        out_of_range = sum(
            1 for tr in extraction["test_results"] if tr["range_status"] in (RANGE_ABOVE, RANGE_BELOW)
        )
        overview = (
            f"This {report['report_type']} titled '{report['report_title']}' contains "
            f"{test_count} extracted measurement(s)"
            + (f", of which {out_of_range} fall outside the reference range stated in the report." if test_count else ".")
            + " Review the breakdown below and discuss any questions with your healthcare provider."
        )

    return {
        "report_type": report["report_type"],
        "main_findings": main_findings,
        "important_test_values": extraction["test_results"],
        "medical_terms_explained": terms_explained,
        "important_observations": observations,
        "suggested_questions": suggested_questions,
        "patient_friendly_overview": overview,
        "summarizer_engine": "structured_clinical_nlp",
        "is_incomplete_report": is_incomplete,
        "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
    }


def _try_llm_grounded_summary(report, extracted_text, extraction, base_summary):
    """Optionally refine narrative overview, observations, and questions via configured LLM API.

    Strictly preserves verified test_results/reference ranges and enforces non-diagnostic guardrails.
    """
    provider = (current_app.config.get("LLM_PROVIDER") or "").strip().lower()
    api_key = (current_app.config.get("LLM_API_KEY") or "").strip()
    if not provider or not api_key:
        return base_summary

    prompt_payload = {
        "report_type": report["report_type"],
        "report_title": report["report_title"],
        "extracted_text": extracted_text[:6000],
        "verified_test_values": extraction["test_results"],
        "extracted_observations": extraction["observations"][:8],
    }
    system_instruction = (
        "You are a careful healthcare document explainer. Summarize ONLY what is explicitly present "
        "in the provided document text and verified_test_values. Do NOT invent missing reference ranges, "
        "values, or findings. Do NOT make medical diagnoses or recommend medication changes. "
        "Return valid JSON with keys: patient_friendly_overview (string), main_findings (list of strings), "
        "important_observations (list of strings), suggested_questions (list of strings)."
    )

    raw_text = generate_llm_response(
        system_instruction,
        f"INPUT:\n{json.dumps(prompt_payload)}",
        json_mode=True,
        timeout=15,
    )
    if not raw_text:
        return base_summary

    try:
        parsed = json.loads(strip_json_fences(raw_text))
        overview = (parsed.get("patient_friendly_overview") or "").strip()
        findings = parsed.get("main_findings")
        observations = parsed.get("important_observations")
        questions = parsed.get("suggested_questions")

        all_text = " ".join(
            [overview]
            + (findings if isinstance(findings, list) else [])
            + (observations if isinstance(observations, list) else [])
            + (questions if isinstance(questions, list) else [])
        )
        if not overview or not _passes_safety_guardrails(all_text):
            return base_summary

        refined = dict(base_summary)
        refined["patient_friendly_overview"] = overview
        if isinstance(findings, list) and findings:
            refined["main_findings"] = [str(item) for item in findings[:10]]
        if isinstance(observations, list) and observations:
            refined["important_observations"] = [str(item) for item in observations[:8]]
        if isinstance(questions, list) and questions:
            refined["suggested_questions"] = [str(item) for item in questions[:5]]
        refined["summarizer_engine"] = f"llm_{provider}"
        return refined
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
        return base_summary


def summarize_and_store_report(report_id):
    """Run Medical NER, range comparison, and summarization for a processed report."""
    report = get_report_by_id(report_id)
    if not report:
        return False, {"error": f"Report {report_id} not found."}

    if report["processing_status"] != "Completed" or not (report.get("extracted_text") or "").strip():
        return False, {
            "error": "Report text extraction must be Completed before running medical NLP summarization."
        }

    extracted_text = report["extracted_text"]
    extraction = extract_medical_entities(extracted_text)
    save_medical_entities(report_id, extraction["entities"])

    summary_data = _build_local_summary(report, extracted_text, extraction)
    summary_data = _try_llm_grounded_summary(report, extracted_text, extraction, summary_data)
    save_report_summary(report_id, summary_data)

    return True, {
        "entity_count": len(extraction["entities"]),
        "test_count": len(extraction["test_results"]),
        "summarizer_engine": summary_data["summarizer_engine"],
        "is_incomplete_report": summary_data["is_incomplete_report"],
    }


def get_report_analysis(report_id):
    """Return stored summary and grouped medical entities for a report."""
    summary = get_report_summary_by_report_id(report_id)
    entities = get_medical_entities_by_report_id(report_id)

    grouped_entities = {
        "Disease": [],
        "Symptom": [],
        "Medicine": [],
        "Medical Test": [],
        "Test Value": [],
        "Unit": [],
        "Date": [],
        "Medical Observation": [],
    }
    for ent in entities:
        grouped_entities.setdefault(ent["entity_type"], []).append(ent)

    return summary, grouped_entities
