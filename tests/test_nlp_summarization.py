import io
import secrets
import fitz
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.nlp_model import (
    get_medical_entities_by_report_id,
    get_report_summary_by_report_id,
)
from app.models.report_model import get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.medical_nlp_service import (
    RANGE_ABOVE,
    RANGE_BELOW,
    RANGE_NOT_AVAILABLE,
    RANGE_WITHIN,
    extract_medical_entities,
)
from app.services.report_service import resolve_safe_report_path
from app.utils.db import get_db_connection


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _make_pdf(lines):
    doc = fitz.open()
    page = doc.new_page()
    y = 60
    for line in lines:
        page.insert_text((60, y), line, fontsize=11)
        y += 18
    data = doc.tobytes()
    doc.close()
    return data


def _create_staff(app, email, password, employee_id):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM roles WHERE name = 'hospital_staff'")
        role = cursor.fetchone()
        cursor.execute("SELECT id FROM hospitals ORDER BY id ASC LIMIT 1")
        hospital = cursor.fetchone()
        cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role["id"], email, generate_password_hash(password), "NLP Staff", "+1-555-2020"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Internal Medicine", "Specialist"),
        )
        conn.commit()
        cursor.close()
        return hospital["id"]


def _register_patient(app, client, full_name, email, password, hospital_id):
    client.post(
        "/auth/register",
        data={
            "full_name": full_name,
            "email": email,
            "phone": "+1-555-2121",
            "date_of_birth": "1986-07-10",
            "gender": "Female",
            "password": password,
            "confirm_password": password,
            "primary_hospital_id": str(hospital_id),
        },
    )
    with app.app_context():
        user = get_user_by_email(email)
        return get_patient_by_user_id(user["id"])


def _cleanup(app, emails, rel_paths):
    with app.app_context():
        for rel in rel_paths:
            if not rel:
                continue
            p = resolve_safe_report_path(rel)
            if p and p.exists():
                p.unlink(missing_ok=True)
        conn = get_db_connection()
        cursor = conn.cursor()
        for email in emails:
            cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        conn.commit()
        cursor.close()


def test_medical_ner_and_reference_range_comparison():
    """Verify all 8 medical entity categories and strict non-invention of missing ranges."""
    sample_text = "\n".join([
        "Report Date: 2026-11-28",
        "History of Hypertension and Type 2 Diabetes.",
        "Symptoms reported: fatigue and mild dizziness.",
        "Current Medications: Metformin 500 mg, Atorvastatin 20 mg.",
        "Hemoglobin: 10.5 g/dL (Reference Range: 12.0 - 16.0 g/dL)",
        "Fasting Glucose: 148 mg/dL (70 - 99)",
        "Serum Creatinine: 1.0 mg/dL (0.7 - 1.3)",
        "Platelets: 245 x10^9/L",
        "Impression: Elevated fasting glucose and mild anemia noted; follow-up advised.",
    ])

    result = extract_medical_entities(sample_text)
    entity_types = {e["entity_type"] for e in result["entities"]}
    for expected in (
        "Disease",
        "Symptom",
        "Medicine",
        "Medical Test",
        "Test Value",
        "Unit",
        "Date",
        "Medical Observation",
    ):
        assert expected in entity_types, f"Missing entity type: {expected}"

    tests_by_name = {t["test_name"]: t for t in result["test_results"]}
    assert tests_by_name["Hemoglobin"]["range_status"] == RANGE_BELOW
    assert tests_by_name["Hemoglobin"]["reference_range"] == "12.0 - 16.0 g/dL"

    assert tests_by_name["Fasting Glucose"]["range_status"] == RANGE_ABOVE
    assert tests_by_name["Fasting Glucose"]["reference_range"] == "70 - 99"

    assert tests_by_name["Serum Creatinine"]["range_status"] == RANGE_WITHIN
    assert tests_by_name["Serum Creatinine"]["reference_range"] == "0.7 - 1.3"

    # Platelets has NO reference range in the report -> must NEVER be invented!
    assert tests_by_name["Platelets"]["reference_range"] is None
    assert tests_by_name["Platelets"]["range_status"] == RANGE_NOT_AVAILABLE


def test_full_summarization_pipeline_db_persistence_and_isolation(app, client):
    """Verify end-to-end NLP summarization, MySQL storage, summary UI, and patient isolation."""
    tag = secrets.token_hex(4)
    staff_email = f"nlp.staff.{tag}@example.org"
    pat_a_email = f"nlp.pata.{tag}@example.org"
    pat_b_email = f"nlp.patb.{tag}@example.org"
    pw = f"NlpPass!{tag}"
    rel_paths = []

    try:
        hospital_id = _create_staff(app, staff_email, pw, f"EMP-NL-{tag}")
        patient_a = _register_patient(app, client, "NLP Patient A", pat_a_email, pw, hospital_id)
        patient_b = _register_patient(app, client, "NLP Patient B", pat_b_email, pw, hospital_id)

        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})

        report_pdf = _make_pdf([
            "CLINICAL LABORATORY REPORT",
            "Date: 2026-12-01",
            "Clinical Notes: Patient reports fatigue; history of hypertension. Taking Lisinopril 10 mg.",
            "Hemoglobin: 11.0 g/dL (12.0 - 15.5)",
            "HbA1c: 6.9 % (4.0 - 5.6)",
            "Total Cholesterol: 185 mg/dL (< 200)",
            "Serum Potassium: 4.3 mEq/L",
            "Impression: Slightly elevated HbA1c; cholesterol within target limits.",
        ])

        up_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Annual Metabolic & Hematology Panel",
                "report_type": "Lab Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(report_pdf), "annual_panel.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert up_resp.status_code == 302

        with app.app_context():
            reports = get_reports_by_patient_id(patient_a["id"])
            assert len(reports) == 1
            rpt = reports[0]
            # Reload full paths for cleanup
            from app.models.report_model import get_report_by_id
            full_rpt = get_report_by_id(rpt["id"])
            rel_paths.extend([full_rpt["file_path"], full_rpt["extracted_text_path"]])

            entities = get_medical_entities_by_report_id(rpt["id"])
            summary = get_report_summary_by_report_id(rpt["id"])

            assert len(entities) > 0
            assert summary is not None
            assert summary["report_type"] == "Lab Report"
            assert summary["is_incomplete_report"] == 0
            assert len(summary["main_findings"]) > 0
            assert len(summary["important_test_values"]) == 4
            assert len(summary["medical_terms_explained"]) > 0
            assert len(summary["important_observations"]) > 0
            assert len(summary["suggested_questions"]) > 0
            assert "not a medical diagnosis" in summary["disclaimer"].lower()

            # Verify no reference range was invented for Serum Potassium
            potassium = next(
                tv for tv in summary["important_test_values"] if tv["test_name"] == "Serum Potassium"
            )
            assert potassium["reference_range"] is None
            assert potassium["range_status"] == RANGE_NOT_AVAILABLE

        # Staff can view summary page
        staff_summary_page = client.get(f"/reports/{rpt['id']}/summary")
        assert staff_summary_page.status_code == 200
        assert b"Annual Metabolic &amp; Hematology Panel" in staff_summary_page.data
        assert b"Below reference range" in staff_summary_page.data
        assert b"Above reference range" in staff_summary_page.data
        assert b"Within reference range" in staff_summary_page.data
        assert b"Not provided in report" in staff_summary_page.data

        client.post("/auth/logout")

        # Patient A can view their own summary page
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})
        assert client.get(f"/reports/{rpt['id']}/summary").status_code == 200
        client.post("/auth/logout")

        # Patient B CANNOT view or refresh Patient A's summary
        client.post("/auth/login", data={"email": pat_b_email, "password": pw})
        assert client.get(f"/reports/{rpt['id']}/summary").status_code == 403
        assert client.post(f"/reports/{rpt['id']}/summarize").status_code == 403
    finally:
        _cleanup(app, [staff_email, pat_a_email, pat_b_email], rel_paths)


def test_incomplete_or_unclear_report_handling(app, client):
    """Verify brief/unclear reports are flagged incomplete without inventing findings."""
    tag = secrets.token_hex(4)
    pat_email = f"inc.pat.{tag}@example.org"
    pw = f"IncPass!{tag}"
    rel_paths = []

    try:
        with app.app_context():
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT id FROM hospitals ORDER BY id ASC LIMIT 1")
            hospital = cursor.fetchone()
            cursor.close()

        patient = _register_patient(app, client, "Incomplete Doc Patient", pat_email, pw, hospital["id"])
        client.post("/auth/login", data={"email": pat_email, "password": pw})

        short_pdf = _make_pdf(["Sample received."])
        up_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "Incomplete External Slip",
                "report_type": "Other",
                "report_source": "Patient External Upload",
                "report_file": (io.BytesIO(short_pdf), "incomplete.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert up_resp.status_code == 302

        with app.app_context():
            from app.models.report_model import get_report_by_id
            reports = get_reports_by_patient_id(patient["id"])
            assert len(reports) == 1
            rpt = get_report_by_id(reports[0]["id"])
            rel_paths.extend([rpt["file_path"], rpt["extracted_text_path"]])

            summary = get_report_summary_by_report_id(rpt["id"])
            assert summary is not None
            assert summary["is_incomplete_report"] == 1
            assert summary["important_test_values"] == []
            assert "incomplete" in summary["patient_friendly_overview"].lower()

        page = client.get(f"/reports/{rpt['id']}/summary")
        assert page.status_code == 200
        assert b"Incomplete or Unclear Document" in page.data
    finally:
        _cleanup(app, [pat_email], rel_paths)


def test_llm_client_gemini_default_fallback_and_groq(app, monkeypatch):
    """Verify updated Gemini defaults, model fallback on HTTP error, and Groq support."""
    import json as py_json
    import urllib.error
    from app.services.llm_client import generate_llm_response

    called_urls = []
    called_bodies = []

    class _FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return py_json.dumps(self._payload).encode("utf-8")

    def _fake_urlopen(req, timeout=15):
        called_urls.append(req.full_url)
        called_bodies.append(py_json.loads(req.data.decode("utf-8")))
        if "gemini-3.8-flash" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 429, "Quota exceeded", {}, None)
        if "gemini-3.5-flash-lite" in req.full_url:
            return _FakeResp(
                {"candidates": [{"content": {"parts": [{"text": '{"patient_friendly_overview": "OK"}'}]}}]}
            )
        return _FakeResp({"choices": [{"message": {"content": "Grounded answer [Report RPT-1, Page 1]"}}]})

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    with app.app_context():
        app.config["LLM_PROVIDER"] = "gemini"
        app.config["LLM_API_KEY"] = "test-key"
        app.config["LLM_MODEL"] = ""
        app.config["LLM_FALLBACK_MODELS"] = ""
        app.config["LLM_BASE_URL"] = ""

        out = generate_llm_response("system", "user", json_mode=True)
        assert out == '{"patient_friendly_overview": "OK"}'
        assert any("gemini-3.8-flash:generateContent" in u for u in called_urls)
        assert any("gemini-3.5-flash-lite:generateContent" in u for u in called_urls)

        called_urls.clear()
        called_bodies.clear()
        app.config["LLM_PROVIDER"] = "groq"
        out_groq = generate_llm_response("system", "user", json_mode=False)
        assert out_groq == "Grounded answer [Report RPT-1, Page 1]"
        assert called_urls[0] == "https://api.groq.com/openai/v1/chat/completions"
        assert called_bodies[0]["model"] == "llama-3.3-70b-versatile"

        # Reset test app config
        app.config["LLM_PROVIDER"] = ""
        app.config["LLM_API_KEY"] = ""

