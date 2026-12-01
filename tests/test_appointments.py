import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.appointment_model import (
    get_appointments_by_patient,
    get_reminders_by_hospital,
)
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.appointment_service import dispatch_due_appointment_reminders
from app.services.whatsapp_service import request_whatsapp_link, verify_whatsapp_otp
from app.utils.db import get_db_connection


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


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
            (role["id"], email, generate_password_hash(password), "Appt Staff", "+1-555-9000"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Administration", "Coordinator"),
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
            "phone": "+1-555-9191",
            "date_of_birth": "1992-05-05",
            "gender": "Male",
            "password": password,
            "confirm_password": password,
            "primary_hospital_id": str(hospital_id),
        },
    )
    with app.app_context():
        user = get_user_by_email(email)
        return get_patient_by_user_id(user["id"])


def _cleanup(app, emails):
    with app.app_context():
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


def test_appointments_reminders_dedup_cancellation_and_questions(app, client, monkeypatch):
    """Verify staff scheduling, patient isolation, 24h WhatsApp reminders, dedup, cancellation, and Q&A."""
    tag = secrets.token_hex(4)
    staff_email = f"apt.staff.{tag}@example.org"
    pat_a_email = f"apt.pata.{tag}@example.org"
    pat_b_email = f"apt.patb.{tag}@example.org"
    pw = f"AptPass!{tag}"
    phone_a = f"1557{secrets.randbelow(9000000) + 1000000}"
    sent_templates = []
    sent_texts = []

    app.config["WHATSAPP_APP_SECRET"] = "apt-wa-secret"

    def fake_send_template(to_phone, template_name, language_code="en_US", body_parameters=None):
        msg_id = f"wamid.apt.{secrets.token_hex(4)}"
        sent_templates.append({"to": to_phone, "template": template_name, "params": body_parameters, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    def fake_send_text(to_phone, body_text):
        msg_id = f"wamid.txt.{secrets.token_hex(4)}"
        sent_texts.append({"to": to_phone, "body": body_text, "id": msg_id})
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}

    monkeypatch.setattr("app.services.appointment_service.send_template_message", fake_send_template)
    monkeypatch.setattr("app.services.whatsapp_service.send_text_message", fake_send_text)

    try:
        hospital_id = _create_staff(app, staff_email, pw, f"EMP-AP-{tag}")
        patient_a = _register_patient(app, client, "Appt Patient A", pat_a_email, pw, hospital_id)
        patient_b = _register_patient(app, client, "Appt Patient B", pat_b_email, pw, hospital_id)

        # Link and verify Patient A's WhatsApp
        with app.app_context():
            _, link_info, _ = request_whatsapp_link(patient_a["id"], f"+{phone_a}", True)
            ok_v, _ = verify_whatsapp_otp(link_info["otp_code"], patient_id=patient_a["id"])
            assert ok_v is True

        # Staff signs in and creates two future appointments:
        # Appt 1: 12 hours from now (inside 24h reminder window)
        # Appt 2: 18 hours from now (to be cancelled -> must NOT generate reminder)
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})

        dt1 = datetime.now() + timedelta(hours=12)
        dt2 = datetime.now() + timedelta(hours=18)

        resp1 = client.post(
            "/staff/appointments/create",
            data={
                "patient_id": str(patient_a["id"]),
                "doctor_name": "Dr. Maya Patel",
                "department": "Endocrinology",
                "appointment_day": dt1.strftime("%Y-%m-%d"),
                "appointment_time": dt1.strftime("%H:%M"),
                "reason": "Thyroid & Glucose Review",
                "next": "/staff/appointments",
            },
            follow_redirects=False,
        )
        assert resp1.status_code == 302

        resp2 = client.post(
            "/staff/appointments/create",
            data={
                "patient_id": str(patient_a["id"]),
                "doctor_name": "Dr. Alan Brooks",
                "department": "Orthopedics",
                "appointment_day": dt2.strftime("%Y-%m-%d"),
                "appointment_time": dt2.strftime("%H:%M"),
                "reason": "Knee Evaluation",
                "next": "/staff/appointments",
            },
            follow_redirects=False,
        )
        assert resp2.status_code == 302

        with app.app_context():
            appts_a = get_appointments_by_patient(patient_a["id"])
            assert len(appts_a) == 2
            appt_active = next(a for a in appts_a if a["doctor_name"] == "Dr. Maya Patel")
            appt_to_cancel = next(a for a in appts_a if a["doctor_name"] == "Dr. Alan Brooks")

        # Cancel Appt 2 before reminder dispatch
        cancel_resp = client.post(f"/staff/appointments/{appt_to_cancel['id']}/cancel", follow_redirects=False)
        assert cancel_resp.status_code == 302

        # Clear sent_templates count from cancellation notice and run 24h reminder dispatch
        sent_templates.clear()
        with app.app_context():
            run1 = dispatch_due_appointment_reminders(hospital_id=hospital_id)
            assert run1["sent"] == 1  # Only Appt 1 sent; cancelled Appt 2 must NOT trigger a 24h reminder!
            assert len(sent_templates) == 1
            assert sent_templates[0]["to"] == phone_a
            assert "Dr. Maya Patel" in sent_templates[0]["params"]

            # Run dispatch a second time -> duplicate reminder MUST be prevented
            run2 = dispatch_due_appointment_reminders(hospital_id=hospital_id)
            assert run2["sent"] == 0
            assert len(sent_templates) == 1

        # Reschedule Appt 1 -> patient receives schedule update notice on WhatsApp
        dt1_new = dt1 + timedelta(days=2)
        edit_resp = client.post(
            f"/staff/appointments/{appt_active['id']}/edit",
            data={
                "doctor_name": "Dr. Maya Patel",
                "department": "Endocrinology",
                "appointment_day": dt1_new.strftime("%Y-%m-%d"),
                "appointment_time": dt1_new.strftime("%H:%M"),
                "status": "Scheduled",
                "reason": "Rescheduled follow-up",
            },
            follow_redirects=False,
        )
        assert edit_resp.status_code == 302
        assert any(t["template"] == "appointment_update" for t in sent_templates)

        with app.app_context():
            rem_logs = get_reminders_by_hospital(hospital_id, limit=20)
            assert any(r["delivery_status"] == "Sent" and r["reminder_type"] == "24h_reminder" for r in rem_logs)
            assert any(r["delivery_status"] == "Skipped" and r["appointment_id"] == appt_to_cancel["id"] for r in rem_logs)

        client.post("/auth/logout")

        # Patient A views upcoming appointments page and asks WhatsApp questions
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})
        pat_page = client.get("/patient/appointments")
        assert pat_page.status_code == 200
        assert b"Dr. Maya Patel" in pat_page.data
        assert b"Endocrinology" in pat_page.data

        assert client.get(f"/patient/appointments/{appt_active['id']}").status_code == 200
        client.post("/auth/logout")

        # Patient B CANNOT access Patient A's appointment details
        client.post("/auth/login", data={"email": pat_b_email, "password": pw})
        assert client.get(f"/patient/appointments/{appt_active['id']}").status_code == 403
        client.post("/auth/logout")

        # WhatsApp appointment questions answered directly from hospital MySQL database
        for q_idx, question in enumerate(
            [
                "When is my next appointment?",
                "Who is my doctor?",
                "Which department should I visit?",
            ],
            start=1,
        ):
            r = _signed_webhook(client, "apt-wa-secret", phone_a, question, f"wamid.q.{q_idx}")
            assert r.status_code == 200
            reply_body = sent_texts[-1]["body"]
            assert "Dr. Maya Patel" in reply_body
            assert "Endocrinology" in reply_body
            assert dt1_new.strftime("%Y-%m-%d") in reply_body
    finally:
        _cleanup(app, [staff_email, pat_a_email, pat_b_email])
