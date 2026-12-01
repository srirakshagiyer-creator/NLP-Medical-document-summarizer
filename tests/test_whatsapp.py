import io
import secrets
import fitz
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.models.whatsapp_model import get_whatsapp_link_by_patient_id, get_whatsapp_logs_for_patient
from app.services.rag_service import delete_report_chunks
from app.services.report_service import resolve_safe_report_path
from app.services.whatsapp_client import compute_twilio_signature
from app.services.whatsapp_service import request_whatsapp_link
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
            (role["id"], email, generate_password_hash(password), "WA Staff", "+1-555-8000"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "General Medicine", "Clinician"),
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
            "phone": "+1-555-8181",
            "date_of_birth": "1990-03-25",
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


def _signed_twilio_post(client, auth_token, form_dict):
    headers = {}
    if auth_token:
        sig = compute_twilio_signature("http://localhost/whatsapp/webhook", form_dict, auth_token)
        headers["X-Twilio-Signature"] = sig
    return client.post("/whatsapp/webhook", data=form_dict, headers=headers)


def _twilio_text_form(phone, text, msg_sid):
    return {
        "From": f"whatsapp:+{phone}",
        "To": "whatsapp:+14155238886",
        "MessageSid": msg_sid,
        "Body": text,
        "NumMedia": "0",
    }


def test_webhook_verification_signature_and_error_handling(app, client):
    """Verify GET status, Twilio X-Twilio-Signature checks, and malformed payload handling."""
    app.config["TWILIO_AUTH_TOKEN"] = "test-twilio-token-xyz"

    ok_get = client.get("/whatsapp/webhook")
    assert ok_get.status_code == 200
    assert ok_get.get_json()["provider"] == "twilio_whatsapp"

    # Missing/invalid Twilio signature rejected
    sample_form = _twilio_text_form("15551234567", "HELP", "SMtest001")
    bad_sig = client.post(
        "/whatsapp/webhook",
        data=sample_form,
        headers={"X-Twilio-Signature": "invalid-signature"},
    )
    assert bad_sig.status_code == 403

    # Empty/missing sender payload with valid signature returns 400
    bad_form = {"UnknownField": "value"}
    sig_bad = compute_twilio_signature("http://localhost/whatsapp/webhook", bad_form, "test-twilio-token-xyz")
    bad_payload_resp = client.post(
        "/whatsapp/webhook",
        data=bad_form,
        headers={"X-Twilio-Signature": sig_bad},
    )
    assert bad_payload_resp.status_code == 400


def test_whatsapp_end_to_end_verification_delivery_commands_media_and_rag(app, client, monkeypatch):
    """Verify Twilio linking, OTP verification, hospital delivery, commands, media upload, and RAG Q&A."""
    tag = secrets.token_hex(4)
    staff_email = f"wa.staff.{tag}@example.org"
    pat_a_email = f"wa.pata.{tag}@example.org"
    pat_b_email = f"wa.patb.{tag}@example.org"
    pw = f"WaPass!{tag}"
    phone_a = f"1555{secrets.randbelow(9000000) + 1000000}"
    phone_b = f"1556{secrets.randbelow(9000000) + 1000000}"
    report_ids = []
    rel_paths = []
    sent_messages = []

    app.config["TWILIO_AUTH_TOKEN"] = "twilio-secret-key"

    # Mock outbound Twilio API calls so tests verify exact payloads & delivery without live credentials
    def fake_send_text(to_phone, body_text):
        msg_id = f"SMtxt{secrets.token_hex(6)}"
        sent_messages.append({"kind": "text", "to": to_phone, "body": body_text, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    def fake_send_template(
        to_phone, template_name, language_code="en_US", body_parameters=None, fallback_body=None
    ):
        msg_id = f"SMtpl{secrets.token_hex(6)}"
        sent_messages.append({
            "kind": "template",
            "to": to_phone,
            "template": template_name,
            "params": body_parameters,
            "body": fallback_body,
            "id": msg_id,
        })
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    def fake_upload_send_doc(to_phone, file_path, mime_type, filename, caption=None, report_id=None):
        msg_id = f"SMdoc{secrets.token_hex(6)}"
        sent_messages.append({
            "kind": "document",
            "to": to_phone,
            "filename": filename,
            "caption": caption,
            "report_id": report_id,
            "id": msg_id,
        })
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    incoming_pdf_bytes = _make_pdf([
        "EXTERNAL LAB REPORT VIA WHATSAPP",
        "Total Cholesterol: 235 mg/dL (< 200 mg/dL)",
        "Impression: Elevated total cholesterol noted.",
    ])
    fake_media_store = {
        "https://api.twilio.com/media/valid.pdf": {"bytes": incoming_pdf_bytes, "mime_type": "application/pdf"},
        "https://api.twilio.com/media/virus.exe": {"bytes": b"MZ_NOT_A_PDF", "mime_type": "application/octet-stream"},
    }

    def fake_download_media(media_url):
        if media_url in fake_media_store:
            return True, fake_media_store[media_url], None
        return False, None, "Media not found."

    monkeypatch.setattr("app.services.whatsapp_service.send_text_message", fake_send_text)
    monkeypatch.setattr("app.services.whatsapp_service.send_template_message", fake_send_template)
    monkeypatch.setattr("app.services.whatsapp_service.upload_and_send_document", fake_upload_send_doc)
    monkeypatch.setattr("app.services.whatsapp_service.download_media", fake_download_media)

    try:
        hospital_id = _create_staff(app, staff_email, pw, f"EMP-WA-{tag}")
        patient_a = _register_patient(app, client, "WhatsApp Patient A", pat_a_email, pw, hospital_id)
        patient_b = _register_patient(app, client, "WhatsApp Patient B", pat_b_email, pw, hospital_id)

        # Staff uploads a hospital report for Patient A
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})
        hosp_pdf = _make_pdf([
            "HOSPITAL LABORATORY REPORT",
            "Hemoglobin: 10.9 g/dL (Reference Range: 12.0 - 15.5 g/dL)",
            "Impression: Mild anemia observed.",
        ])
        client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Hospital Blood Panel",
                "report_type": "Lab Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(hosp_pdf), "hosp_blood.pdf"),
            },
            content_type="multipart/form-data",
        )

        with app.app_context():
            a_reports = get_reports_by_patient_id(patient_a["id"])
            hosp_rpt = get_report_by_id(a_reports[0]["id"])
            report_ids.append(hosp_rpt["id"])
            rel_paths.extend([hosp_rpt["file_path"], hosp_rpt["extracted_text_path"]])

        # 1. Cannot send report before Patient A links & verifies WhatsApp consent
        pre_send = client.post(f"/reports/{hosp_rpt['id']}/send-whatsapp", follow_redirects=False)
        assert pre_send.status_code == 302
        assert len([m for m in sent_messages if m["kind"] == "template"]) == 0

        # 2. Unlinked / unverified phone cannot access reports via webhook
        unlinked_resp = _signed_twilio_post(
            client, "twilio-secret-key", _twilio_text_form(phone_b, "MY REPORTS", "SM.in.1")
        )
        assert unlinked_resp.status_code == 200
        assert "<Response></Response>" in unlinked_resp.text
        assert "not linked and verified" in sent_messages[-1]["body"].lower()

        # 3. Link Patient A without consent fails; with consent generates OTP
        with app.app_context():
            ok_no_consent, _, err_nc = request_whatsapp_link(patient_a["id"], phone_a, False)
            assert ok_no_consent is False
            assert "consent" in err_nc.lower()

            ok_link, link_info, _ = request_whatsapp_link(patient_a["id"], f"+{phone_a}", True)
            assert ok_link is True
            otp_code = link_info["otp_code"]

        # Verify via Twilio WhatsApp message "VERIFY <otp>"
        verify_resp = _signed_twilio_post(
            client, "twilio-secret-key", _twilio_text_form(phone_a, f"VERIFY {otp_code}", "SM.in.2")
        )
        assert verify_resp.status_code == 200
        assert "verified successfully" in sent_messages[-1]["body"].lower()

        with app.app_context():
            link_row = get_whatsapp_link_by_patient_id(patient_a["id"])
            assert link_row["is_verified"] == 1
            assert link_row["opt_in_consent"] == 1

        # 4. Staff sends hospital report via WhatsApp -> notification + document delivered to Patient A
        send_resp = client.post(f"/reports/{hosp_rpt['id']}/send-whatsapp", follow_redirects=False)
        assert send_resp.status_code == 302
        tpl_msgs = [m for m in sent_messages if m["kind"] == "template"]
        doc_msgs = [m for m in sent_messages if m["kind"] == "document"]
        assert len(tpl_msgs) == 1
        assert tpl_msgs[0]["to"] == phone_a
        assert len(doc_msgs) == 1
        assert doc_msgs[0]["filename"] == "hosp_blood.pdf"

        # 5. Commands: HELP, MY REPORTS, APPOINTMENTS, SUMMARY
        _signed_twilio_post(client, "twilio-secret-key", _twilio_text_form(phone_a, "HELP", "SM.in.3"))
        assert "MY REPORTS" in sent_messages[-1]["body"]

        _signed_twilio_post(client, "twilio-secret-key", _twilio_text_form(phone_a, "MY REPORTS", "SM.in.4"))
        assert hosp_rpt["report_code"] in sent_messages[-1]["body"]

        _signed_twilio_post(client, "twilio-secret-key", _twilio_text_form(phone_a, "APPOINTMENTS", "SM.in.5"))
        assert sent_messages[-1]["to"] == phone_a

        _signed_twilio_post(
            client,
            "twilio-secret-key",
            _twilio_text_form(phone_a, f"SUMMARY {hosp_rpt['report_code']}", "SM.in.6"),
        )
        assert "10.9" in sent_messages[-1]["body"]
        assert "below reference range" in sent_messages[-1]["body"].lower()

        # 6. Multi-turn RAG questions via WhatsApp on the active report
        _signed_twilio_post(
            client, "twilio-secret-key", _twilio_text_form(phone_a, "What is my Hemoglobin level?", "SM.in.7")
        )
        assert "10.9" in sent_messages[-1]["body"]

        _signed_twilio_post(
            client, "twilio-secret-key", _twilio_text_form(phone_a, "What does Hemoglobin mean?", "SM.in.8")
        )
        assert "red blood cells" in sent_messages[-1]["body"].lower()

        # 7. Incoming invalid document rejected safely
        bad_media_form = {
            "From": f"whatsapp:+{phone_a}",
            "To": "whatsapp:+14155238886",
            "MessageSid": "SM.in.9",
            "NumMedia": "1",
            "MediaUrl0": "https://api.twilio.com/media/virus.exe",
            "MediaContentType0": "application/octet-stream",
            "Body": "",
        }
        _signed_twilio_post(client, "twilio-secret-key", bad_media_form)
        assert "could not accept this file" in sent_messages[-1]["body"].lower()

        # 8. Incoming valid PDF document processed, summarized, and indexed for Patient A
        good_media_form = {
            "From": f"whatsapp:+{phone_a}",
            "To": "whatsapp:+14155238886",
            "MessageSid": "SM.in.10",
            "NumMedia": "1",
            "MediaUrl0": "https://api.twilio.com/media/valid.pdf",
            "MediaContentType0": "application/pdf",
            "Body": "External Cholesterol Test",
        }
        _signed_twilio_post(client, "twilio-secret-key", good_media_form)
        assert "235" in sent_messages[-1]["body"]
        assert "above reference range" in sent_messages[-1]["body"].lower()

        # 9. Unsupported message type (e.g., sticker with no Body/MediaUrl) handled gracefully
        unsupported_form = {
            "From": f"whatsapp:+{phone_a}",
            "To": "whatsapp:+14155238886",
            "MessageSid": "SM.in.11",
            "MessageType": "sticker",
            "NumMedia": "0",
            "Body": "",
        }
        _signed_twilio_post(client, "twilio-secret-key", unsupported_form)
        assert "unsupported message type" in sent_messages[-1]["body"].lower()

        # 10. Signed Twilio MediaUrl download endpoint works for valid tokens & rejects tampered tokens
        with app.app_context():
            from app.services.whatsapp_client import create_signed_media_token
            tok = create_signed_media_token(hosp_rpt["id"])
        assert client.get(f"/whatsapp/media/{tok}").status_code == 200
        assert client.get("/whatsapp/media/999.9999999999.tampered").status_code == 403

        # 11. Twilio outbound delivery status callback updates logged status
        status_cb = {
            "MessageSid": tpl_msgs[0]["id"],
            "MessageStatus": "delivered",
            "From": "whatsapp:+14155238886",
            "To": f"whatsapp:+{phone_a}",
        }
        assert _signed_twilio_post(client, "twilio-secret-key", status_cb).status_code == 200

        # Verify logs persisted and external PDF saved for Patient A
        with app.app_context():
            all_a = get_reports_by_patient_id(patient_a["id"])
            assert len(all_a) == 2
            ext_rpt = next(r for r in all_a if r["document_source"] == "External")
            full_ext = get_report_by_id(ext_rpt["id"])
            report_ids.append(full_ext["id"])
            rel_paths.extend([full_ext["file_path"], full_ext["extracted_text_path"]])

            logs = get_whatsapp_logs_for_patient(patient_a["id"], limit=50)
            assert len(logs) >= 10
            assert any(l["wa_message_id"] == tpl_msgs[0]["id"] and l["delivery_status"] == "delivered" for l in logs)
    finally:
        _cleanup(app, [staff_email, pat_a_email, pat_b_email], report_ids, rel_paths)
