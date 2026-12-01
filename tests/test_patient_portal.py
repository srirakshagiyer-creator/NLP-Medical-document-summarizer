import io
import secrets
import fitz
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.rag_service import delete_report_chunks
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
            (role["id"], email, generate_password_hash(password), "Portal Staff", "+1-555-7000"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Cardiology", "Specialist"),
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
            "phone": "+1-555-7171",
            "date_of_birth": "1993-09-12",
            "gender": "Male",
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


def test_patient_pages_require_authentication(client):
    """Ensure all patient portal pages redirect unauthenticated users to login."""
    for path in ["/patient/dashboard", "/patient/reports", "/patient/upload", "/qa/"]:
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]


def test_patient_dashboard_details_ajax_upload_and_retention_policy(app, client):
    """Verify patient dashboard, report details, AJAX upload, and external document deletion policy."""
    tag = secrets.token_hex(4)
    staff_email = f"portal.staff.{tag}@example.org"
    pat_a_email = f"portal.pata.{tag}@example.org"
    pat_b_email = f"portal.patb.{tag}@example.org"
    pw = f"Portal!{tag}"
    report_ids = []
    rel_paths = []

    try:
        hospital_id = _create_staff(app, staff_email, pw, f"EMP-PT-{tag}")
        patient_a = _register_patient(app, client, "Portal Patient A", pat_a_email, pw, hospital_id)
        patient_b = _register_patient(app, client, "Portal Patient B", pat_b_email, pw, hospital_id)

        # Staff uploads a Hospital report for Patient A
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})
        hosp_pdf = _make_pdf([
            "HOSPITAL CARDIOLOGY REPORT",
            "Hemoglobin: 13.8 g/dL (13.0 - 17.0)",
            "Impression: Normal sinus rhythm and stable findings.",
        ])
        client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Hospital Cardiology Check",
                "report_type": "Cardiology Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(hosp_pdf), "hosp_cardio.pdf"),
            },
            content_type="multipart/form-data",
        )
        client.post("/auth/logout")

        # Patient A logs in
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})

        # Patient A uploads an External document via AJAX (simulating progress UI)
        ext_pdf = _make_pdf([
            "EXTERNAL DIAGNOSTIC LAB",
            "Fasting Glucose: 135 mg/dL (70 - 99)",
            "Impression: Mildly elevated fasting glucose.",
        ])
        ajax_resp = client.post(
            "/patient/upload",
            headers={"X-Requested-With": "XMLHttpRequest"},
            data={
                "report_title": "External Glucose Check",
                "report_type": "External Laboratory Report",
                "report_source": "External Laboratory",
                "report_file": (io.BytesIO(ext_pdf), "ext_glucose.pdf"),
            },
            content_type="multipart/form-data",
        )
        assert ajax_resp.status_code == 200
        ajax_json = ajax_resp.get_json()
        assert ajax_json["success"] is True
        assert ajax_json["processing_status"] == "Completed"

        with app.app_context():
            a_reports = get_reports_by_patient_id(patient_a["id"])
            assert len(a_reports) == 2
            hosp_rpt = next(r for r in a_reports if r["document_source"] == "Hospital")
            ext_rpt = next(r for r in a_reports if r["document_source"] == "External")

            full_hosp = get_report_by_id(hosp_rpt["id"])
            full_ext = get_report_by_id(ext_rpt["id"])
            report_ids.extend([full_hosp["id"], full_ext["id"]])
            rel_paths.extend([
                full_hosp["file_path"],
                full_hosp["extracted_text_path"],
                full_ext["file_path"],
                full_ext["extracted_text_path"],
            ])

        # Verify Patient Dashboard sections
        dash = client.get("/patient/dashboard")
        assert dash.status_code == 200
        assert b"Patient Profile" in dash.data
        assert b"Hospital Reports (1)" in dash.data
        assert b"External Reports (1)" in dash.data
        assert b"Recently Processed Documents" in dash.data
        assert b"Upcoming Appointments" in dash.data
        assert b"Hospital Cardiology Check" in dash.data
        assert b"External Glucose Check" in dash.data

        # Verify Report History filtering
        hosp_tab = client.get("/patient/reports?source=Hospital")
        assert hosp_tab.status_code == 200
        assert b"Hospital Cardiology Check" in hosp_tab.data
        assert b"External Glucose Check" not in hosp_tab.data

        ext_tab = client.get("/patient/reports?source=External")
        assert ext_tab.status_code == 200
        assert b"External Glucose Check" in ext_tab.data
        assert b"Hospital Cardiology Check" not in ext_tab.data

        # Verify Report Details page shows summary AND extracted medical information
        detail_page = client.get(f"/reports/{full_ext['id']}")
        assert detail_page.status_code == 200
        assert b"AI-Generated Report Summary" in detail_page.data
        assert b"Extracted Medical Information" in detail_page.data
        assert b"Fasting Glucose" in detail_page.data

        # Retention Policy: Patient CANNOT delete Hospital report (403)
        del_hosp = client.post(f"/patient/reports/{full_hosp['id']}/delete")
        assert del_hosp.status_code == 403

        # Patient B CANNOT delete Patient A's External report (403)
        client.post("/auth/logout")
        client.post("/auth/login", data={"email": pat_b_email, "password": pw})
        assert client.post(f"/patient/reports/{full_ext['id']}/delete").status_code == 403
        assert client.get(f"/reports/{full_ext['id']}").status_code == 403
        client.post("/auth/logout")

        # Patient A CAN delete their own External report
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})
        del_ext = client.post(f"/patient/reports/{full_ext['id']}/delete", follow_redirects=False)
        assert del_ext.status_code == 302

        with app.app_context():
            assert get_report_by_id(full_ext["id"]) is None
            assert not resolve_safe_report_path(full_ext["file_path"]).exists()
            assert get_report_by_id(full_hosp["id"]) is not None
    finally:
        _cleanup(app, [staff_email, pat_a_email, pat_b_email], report_ids, rel_paths)
