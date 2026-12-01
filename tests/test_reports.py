import io
import secrets
from pathlib import Path
import pytest
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.report_service import resolve_safe_report_path
from app.utils.db import get_db_connection

SAMPLE_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
SAMPLE_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _create_staff_user(app, role_name, email, password, employee_id):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM roles WHERE name = %s", (role_name,))
        role = cursor.fetchone()
        cursor.execute("SELECT id FROM hospitals LIMIT 1")
        hospital = cursor.fetchone()
        cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role["id"], email, generate_password_hash(password), f"Test {role_name}", "+1-555-8888"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Radiology", "Technician"),
        )
        conn.commit()
        cursor.close()


def _register_test_patient(app, client, full_name, email, password):
    client.post(
        "/auth/register",
        data={
            "full_name": full_name,
            "email": email,
            "phone": "+1-555-7777",
            "date_of_birth": "1991-06-15",
            "gender": "Female",
            "password": password,
            "confirm_password": password,
        },
    )
    with app.app_context():
        user = get_user_by_email(email)
        return get_patient_by_user_id(user["id"])


def _cleanup_users_and_files(app, emails, stored_rel_paths):
    with app.app_context():
        for rel_path in stored_rel_paths:
            full_path = resolve_safe_report_path(rel_path)
            if full_path and full_path.exists():
                full_path.unlink(missing_ok=True)

        conn = get_db_connection()
        cursor = conn.cursor()
        for email in emails:
            cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        conn.commit()
        cursor.close()


def test_admin_dashboard_sections_and_patient_search(app, client):
    """Verify admin dashboard renders all sections and staff patient search works."""
    tag = secrets.token_hex(4)
    admin_email = f"rpt.admin.{tag}@example.org"
    patient_email = f"rpt.pat.{tag}@example.org"
    pw = f"Secret!{tag}"
    created_paths = []

    try:
        _create_staff_user(app, "hospital_admin", admin_email, pw, f"EMP-RA-{tag}")
        patient = _register_test_patient(app, client, f"Searchable Patient {tag}", patient_email, pw)

        login_resp = client.post(
            "/auth/admin-login",
            data={"email": admin_email, "password": pw},
            follow_redirects=False,
        )
        assert login_resp.status_code == 302

        dash = client.get("/admin/dashboard")
        assert dash.status_code == 200
        assert b"Total Patients" in dash.data
        assert b"Total Reports" in dash.data
        assert b"Recently Uploaded Reports" in dash.data
        assert b"Upcoming Appointments" in dash.data

        # Search by patient_code and by full_name
        search_by_code = client.get(f"/staff/patients?q={patient['patient_code']}")
        assert search_by_code.status_code == 200
        assert patient["patient_code"].encode() in search_by_code.data

        search_by_name = client.get(f"/staff/patients?q=Searchable+Patient+{tag}")
        assert search_by_name.status_code == 200
        assert patient_email.encode() in search_by_name.data
    finally:
        _cleanup_users_and_files(app, [admin_email, patient_email], created_paths)


def test_report_upload_validation_metadata_and_patient_isolation(app, client):
    """Verify staff upload, invalid file rejection, metadata updates, and strict patient isolation."""
    tag = secrets.token_hex(4)
    staff_email = f"rpt.staff.{tag}@example.org"
    pat_a_email = f"rpt.pata.{tag}@example.org"
    pat_b_email = f"rpt.patb.{tag}@example.org"
    pw = f"Secret!{tag}"
    created_paths = []

    try:
        _create_staff_user(app, "hospital_staff", staff_email, pw, f"EMP-RS-{tag}")
        patient_a = _register_test_patient(app, client, f"Patient One {tag}", pat_a_email, pw)
        patient_b = _register_test_patient(app, client, f"Patient Two {tag}", pat_b_email, pw)

        # Sign in as hospital staff
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})

        # 1. Reject invalid file extension
        bad_ext_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Invalid Script Upload",
                "report_type": "Lab Report",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(b"print('hello')"), "malware.py"),
            },
            content_type="multipart/form-data",
        )
        assert bad_ext_resp.status_code == 200
        assert b"Unsupported file type" in bad_ext_resp.data

        # 2. Reject spoofed PDF extension with non-PDF bytes
        spoofed_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Spoofed PDF Upload",
                "report_type": "Lab Report",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(b"Not a real PDF file"), "fake.pdf"),
            },
            content_type="multipart/form-data",
        )
        assert spoofed_resp.status_code == 200
        assert b"does not match a valid .pdf" in spoofed_resp.data

        # 3. Reject empty file
        empty_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Empty File Upload",
                "report_type": "Lab Report",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(b""), "empty.pdf"),
            },
            content_type="multipart/form-data",
        )
        assert empty_resp.status_code == 200
        assert b"Uploaded file is empty" in empty_resp.data

        # 4. Reject oversized file (temporarily lower limit for test)
        original_max = app.config["MAX_REPORT_FILE_SIZE_BYTES"]
        app.config["MAX_REPORT_FILE_SIZE_BYTES"] = 32
        try:
            oversized_resp = client.post(
                "/reports/upload",
                data={
                    "patient_id": str(patient_a["id"]),
                    "report_title": "Oversized PDF",
                    "report_type": "Lab Report",
                    "report_source": "Hospital Upload",
                    "report_file": (io.BytesIO(SAMPLE_PDF_BYTES), "large.pdf"),
                },
                content_type="multipart/form-data",
            )
            assert oversized_resp.status_code == 200
            assert b"exceeds the maximum allowed size" in oversized_resp.data
        finally:
            app.config["MAX_REPORT_FILE_SIZE_BYTES"] = original_max

        # 5. Valid PDF upload for Patient A
        pdf_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Complete Blood Count",
                "report_type": "Lab Report",
                "report_source": "Diagnostic Lab",
                "notes": "Fasting morning sample",
                "report_file": (io.BytesIO(SAMPLE_PDF_BYTES), "cbc_original_name.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert pdf_resp.status_code == 302

        # 6. Valid PNG image upload for Patient B
        png_resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_b["id"]),
                "report_title": "Chest X-Ray",
                "report_type": "Radiology / Imaging",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(SAMPLE_PNG_BYTES), "chest_xray.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert png_resp.status_code == 302

        # Verify MySQL metadata, unique filename, and disk storage
        with app.app_context():
            a_reports = get_reports_by_patient_id(patient_a["id"])
            b_reports = get_reports_by_patient_id(patient_b["id"])
            assert len(a_reports) == 1
            assert len(b_reports) == 1

            report_a = a_reports[0]
            report_b = b_reports[0]
            created_paths.extend([report_a["file_path"], report_b["file_path"]])

            assert report_a["report_title"] == "Complete Blood Count"
            assert report_a["processing_status"] in ("Uploaded", "Completed", "Failed")
            assert Path(report_a["file_path"]).name != "cbc_original_name.pdf"
            assert resolve_safe_report_path(report_a["file_path"]).is_file()
            assert resolve_safe_report_path(report_b["file_path"]).is_file()

        # Staff can view patient history and update metadata
        hist_resp = client.get(f"/reports/patient/{patient_a['id']}")
        assert hist_resp.status_code == 200
        assert b"Complete Blood Count" in hist_resp.data

        edit_resp = client.post(
            f"/reports/{report_a['id']}/edit",
            data={
                "report_title": "Complete Blood Count (Updated)",
                "report_type": "Lab Report",
                "report_source": "Hospital Upload",
                "processing_status": "Completed",
                "notes": "Verified by lab supervisor",
            },
            follow_redirects=False,
        )
        assert edit_resp.status_code == 302

        with app.app_context():
            updated_a = get_report_by_id(report_a["id"])
            assert updated_a["report_title"] == "Complete Blood Count (Updated)"
            assert updated_a["processing_status"] == "Completed"

        client.post("/auth/logout")

        # Sign in as Patient A
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})

        # Patient A cannot upload reports or edit metadata
        assert client.get("/reports/upload").status_code == 403
        assert client.post("/reports/upload", data={}).status_code == 403
        assert client.post(f"/reports/{report_a['id']}/edit", data={}).status_code == 403

        # Patient A can view own report history, detail, and download own report
        my_reports_resp = client.get("/patient/reports")
        assert my_reports_resp.status_code == 200
        assert b"Complete Blood Count (Updated)" in my_reports_resp.data
        assert b"Chest X-Ray" not in my_reports_resp.data

        assert client.get(f"/reports/{report_a['id']}").status_code == 200
        with client.get(f"/reports/{report_a['id']}/download") as dl_resp:
            assert dl_resp.status_code == 200
            assert dl_resp.data.startswith(b"%PDF-")

        # Patient A CANNOT access Patient B's report detail, download, or report history
        assert client.get(f"/reports/{report_b['id']}").status_code == 403
        assert client.get(f"/reports/{report_b['id']}/download").status_code == 403
        assert client.get(f"/patient/reports/{patient_b['id']}").status_code == 403
    finally:
        _cleanup_users_and_files(app, [staff_email, pat_a_email, pat_b_email], created_paths)
