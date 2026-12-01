import hashlib
import hmac
import io
import json
import logging
import secrets
from datetime import datetime, timedelta
import fitz
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.appointment_model import get_appointments_by_patient, get_reminders_by_hospital
from app.models.nlp_model import get_medical_entities_by_report_id, get_report_summary_by_report_id
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.appointment_service import dispatch_due_appointment_reminders
from app.services.rag_service import delete_report_chunks
from app.services.report_service import resolve_safe_report_path
from app.services.whatsapp_service import request_whatsapp_link, verify_whatsapp_otp
from app.utils.db import get_db_connection
from app.utils.logger import PrivacyRedactingFilter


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
            (role["id"], email, generate_password_hash(password), "E2E Staff", "+1-555-0001"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Internal Medicine", "Attending"),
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
            "phone": "+1-555-0002",
            "date_of_birth": "1987-04-18",
            "gender": "Female",
            "password": password,
            "confirm_password": password,
            "primary_hospital_id": str(hospital_id),
        },
    )
    with app.app_context():
        user = get_user_by_email(email)
        return get_patient_by_user_id(user["id"])


def _cleanup(app, emails, report_ids, rel_paths):
    with app.app_context():
        for rid in report_ids:
            delete_report_chunks(rid)
        for rel in rel_paths:
            if not rel:
                continue
            p = resolve_safe_report_path(rel)
            if p and p.exists():
                p.unlink(missing_ok=True)
            if p and p.suffix == ".txt":
                pages_file = p.with_name(f"{p.stem}_pages.json")
                if pages_file.exists():
                    pages_file.unlink(missing_ok=True)
        conn = get_db_connection()
        cursor = conn.cursor()
        for email in emails:
            cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        conn.commit()
        cursor.close()


def _signed_webhook(client, secret, phone, text, wa_id):
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": phone,
                                    "id": wa_id,
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/whatsapp/webhook",
        data=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )


def test_security_headers_log_redaction_and_path_traversal(app, client):
    """Verify HTTP security headers, privacy log redaction, and path traversal guard."""
    resp = client.get("/")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    redactor = PrivacyRedactingFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="password=MySecret99 token=abc123 Verification Code: 654321 user=alice@example.org",
        args=(),
        exc_info=None,
    )
    redactor.filter(record)
    assert "MySecret99" not in record.msg
    assert "abc123" not in record.msg
    assert "654321" not in record.msg
    assert "alice@example.org" not in record.msg

    with app.app_context():
        assert resolve_safe_report_path("../config.py") is None
        assert resolve_safe_report_path("../../.env") is None


def test_end_to_end_workflows_1_2_3(app, client, monkeypatch):
    """Execute and verify Phase 10 end-to-end Workflows 1, 2, and 3."""
    tag = secrets.token_hex(4)
    staff_email = f"e2e.staff.{tag}@example.org"
    pat_email = f"e2e.pat.{tag}@example.org"
    pw = f"E2ePass!{tag}"
    phone = f"1558{secrets.randbelow(9000000) + 1000000}"
    report_ids = []
    rel_paths = []
    wa_events = []

    app.config["WHATSAPP_APP_SECRET"] = "e2e-wa-secret"

    def fake_send_text(to_phone, body_text):
        msg_id = f"wamid.e2e.txt.{secrets.token_hex(4)}"
        wa_events.append({"kind": "text", "to": to_phone, "body": body_text, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    def fake_send_template(to_phone, template_name, language_code="en_US", body_parameters=None):
        msg_id = f"wamid.e2e.tpl.{secrets.token_hex(4)}"
        wa_events.append({"kind": "template", "to": to_phone, "template": template_name, "params": body_parameters, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    def fake_upload_send_doc(to_phone, file_path, mime_type, filename, caption=None):
        msg_id = f"wamid.e2e.doc.{secrets.token_hex(4)}"
        wa_events.append({"kind": "document", "to": to_phone, "filename": filename, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    monkeypatch.setattr("app.services.whatsapp_service.send_text_message", fake_send_text)
    monkeypatch.setattr("app.services.whatsapp_service.send_template_message", fake_send_template)
    monkeypatch.setattr("app.services.whatsapp_service.upload_and_send_document", fake_upload_send_doc)
    monkeypatch.setattr("app.services.appointment_service.send_template_message", fake_send_template)

    try:
        hospital_id = _create_staff(app, staff_email, pw, f"EMP-E2-{tag}")
        patient = _register_patient(app, client, "E2E Patient", pat_email, pw, hospital_id)

        with app.app_context():
            _, link_info, _ = request_whatsapp_link(patient["id"], f"+{phone}", True)
            ok_v, _ = verify_whatsapp_otp(link_info["otp_code"], patient_id=patient["id"])
            assert ok_v is True

        # --- WORKFLOW 1: Hospital uploads report -> WhatsApp notification -> Patient requests SUMMARY ---
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})
        hosp_pdf = _make_pdf([
            "HOSPITAL BIOCHEMISTRY PANEL",
            "HbA1c: 7.1 % (Reference Range: 4.0 - 5.6 %)",
            "Impression: Above reference range HbA1c; follow-up advised.",
        ])
        client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient["id"]),
                "report_title": "Hospital HbA1c Report",
                "report_type": "Lab Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(hosp_pdf), "e2e_hba1c.pdf"),
            },
            content_type="multipart/form-data",
        )

        with app.app_context():
            rpts = get_reports_by_patient_id(patient["id"])
            hosp_rpt = get_report_by_id(rpts[0]["id"])
            report_ids.append(hosp_rpt["id"])
            rel_paths.extend([hosp_rpt["file_path"], hosp_rpt["extracted_text_path"]])

        send_res = client.post(f"/reports/{hosp_rpt['id']}/send-whatsapp", follow_redirects=False)
        assert send_res.status_code == 302
        assert any(e["kind"] == "template" and e["template"] == "medical_report_ready" for e in wa_events)
        assert any(e["kind"] == "document" and e["filename"] == "e2e_hba1c.pdf" for e in wa_events)

        wa_sum_resp = _signed_webhook(
            client, "e2e-wa-secret", phone, f"SUMMARY {hosp_rpt['report_code']}", "wamid.e2e.1"
        )
        assert wa_sum_resp.status_code == 200
        assert "7.1" in wa_events[-1]["body"]
        assert "above reference range" in wa_events[-1]["body"].lower()

        # --- WORKFLOW 3: Hospital creates appointment -> 24h reminder scheduled -> WhatsApp reminder sent ---
        dt_appt = datetime.now() + timedelta(hours=10)
        client.post(
            "/staff/appointments/create",
            data={
                "patient_id": str(patient["id"]),
                "doctor_name": "Dr. Priya Sharma",
                "department": "Endocrinology",
                "appointment_day": dt_appt.strftime("%Y-%m-%d"),
                "appointment_time": dt_appt.strftime("%H:%M"),
                "reason": "HbA1c Review",
                "next": "/staff/appointments",
            },
        )
        with app.app_context():
            rem_run = dispatch_due_appointment_reminders(hospital_id=hospital_id)
            assert rem_run["sent"] == 1
            assert any(e["kind"] == "template" and e["template"] == "appointment_reminder" for e in wa_events)
            # Duplicate check
            rem_run2 = dispatch_due_appointment_reminders(hospital_id=hospital_id)
            assert rem_run2["sent"] == 0
            assert len(get_appointments_by_patient(patient["id"])) == 1
            assert len(get_reminders_by_hospital(hospital_id)) >= 1

        client.post("/auth/logout")

        # --- WORKFLOW 2: Patient uploads external report -> Text extraction -> NLP & Summary -> RAG Q&A ---
        client.post("/auth/login", data={"email": pat_email, "password": pw})
        ext_pdf = _make_pdf([
            "EXTERNAL DIAGNOSTIC REPORT",
            "Serum Creatinine: 0.95 mg/dL (0.7 - 1.3)",
            "Hemoglobin: 13.5 g/dL (12.0 - 15.5)",
            "Impression: Kidney function and hemoglobin within reference limits.",
        ])
        up_ext = client.post(
            "/patient/upload",
            headers={"X-Requested-With": "XMLHttpRequest"},
            data={
                "report_title": "External Kidney & Blood Check",
                "report_type": "External Laboratory Report",
                "report_source": "External Laboratory",
                "report_file": (io.BytesIO(ext_pdf), "ext_kidney.pdf"),
            },
            content_type="multipart/form-data",
        )
        assert up_ext.status_code == 200
        ext_id = up_ext.get_json()["report_id"]

        with app.app_context():
            ext_rpt = get_report_by_id(ext_id)
            report_ids.append(ext_rpt["id"])
            rel_paths.extend([ext_rpt["file_path"], ext_rpt["extracted_text_path"]])
            assert ext_rpt["processing_status"] == "Completed"
            assert len(get_medical_entities_by_report_id(ext_id)) > 0
            assert get_report_summary_by_report_id(ext_id) is not None

        # Verify Cache-Control security header on sensitive patient route
        dash_resp = client.get("/patient/dashboard")
        assert dash_resp.status_code == 200
        assert "no-store" in dash_resp.headers.get("Cache-Control", "")

        # Multi-turn RAG questions
        qa1 = client.post("/qa/ask", json={"report_id": ext_id, "question": "What is my Serum Creatinine?"})
        assert qa1.status_code == 200
        assert "0.95" in qa1.get_json()["answer"]
        sid = qa1.get_json()["session_id"]

        qa2 = client.post(
            "/qa/ask",
            json={"report_id": ext_id, "session_id": sid, "question": "What does Creatinine mean?"},
        )
        assert qa2.status_code == 200
        assert "kidneys" in qa2.get_json()["answer"].lower()
    finally:
        _cleanup(app, [staff_email, pat_email], report_ids, rel_paths)
