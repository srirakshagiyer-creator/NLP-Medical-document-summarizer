import io
import secrets
import fitz
import pytest
from PIL import Image, ImageDraw, ImageFont
from werkzeug.security import generate_password_hash
from app import create_app
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.document_processor import process_medical_report, resolve_tesseract_cmd
from app.services.report_service import resolve_safe_report_path
from app.utils.db import get_db_connection


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _create_staff(app, role_name, email, password, employee_id):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM roles WHERE name = %s", (role_name,))
        role = cursor.fetchone()
        cursor.execute("SELECT id FROM hospitals ORDER BY id ASC LIMIT 1")
        hospital = cursor.fetchone()
        cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role["id"], email, generate_password_hash(password), f"Test {role_name}", "+1-555-3333"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Pathology", "Lab Specialist"),
        )
        conn.commit()
        cursor.close()
        return hospital["id"]


def _register_patient(app, client, full_name, email, password, hospital_id=None):
    data = {
        "full_name": full_name,
        "email": email,
        "phone": "+1-555-4444",
        "date_of_birth": "1988-08-20",
        "gender": "Male",
        "password": password,
        "confirm_password": password,
    }
    if hospital_id:
        data["primary_hospital_id"] = str(hospital_id)
    client.post("/auth/register", data=data)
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


def _make_text_pdf_bytes(lines):
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=12)
        y += 20
    data = doc.tobytes()
    doc.close()
    return data


def _make_text_image_bytes(lines):
    img = Image.new("RGB", (1200, 500), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 36)
    except OSError:
        font = ImageFont.load_default(size=32) if hasattr(ImageFont, "load_default") else ImageFont.load_default()
    y = 50
    for line in lines:
        draw.text((50, y), line, fill="black", font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf_bytes(lines):
    img_bytes = _make_text_image_bytes(lines)
    doc = fitz.open()
    page = doc.new_page(width=612, height=300)
    page.insert_image(fitz.Rect(20, 20, 590, 270), stream=img_bytes)
    data = doc.tobytes()
    doc.close()
    return data


def test_text_pdf_extraction_and_secure_access(app, client):
    """Verify text-based PDF extraction via PyMuPDF and strict extracted-text access control."""
    tag = secrets.token_hex(4)
    staff_email = f"proc.staff.{tag}@example.org"
    pat_a_email = f"proc.pata.{tag}@example.org"
    pat_b_email = f"proc.patb.{tag}@example.org"
    pw = f"ProcPass!{tag}"
    rel_paths = []

    try:
        hospital_id = _create_staff(app, "hospital_staff", staff_email, pw, f"EMP-PR-{tag}")
        patient_a = _register_patient(app, client, "Text PDF Patient", pat_a_email, pw, hospital_id)
        patient_b = _register_patient(app, client, "Other Patient", pat_b_email, pw, hospital_id)

        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})

        pdf_bytes = _make_text_pdf_bytes([
            "HOSPITAL LABORATORY REPORT",
            "Hemoglobin: 14.2 g/dL",
            "White Blood Cell Count: 6.4 x10^9/L",
            "Impression: Normal hematology panel.",
        ])

        resp = client.post(
            "/reports/upload",
            data={
                "patient_id": str(patient_a["id"]),
                "report_title": "Hematology Lab Report",
                "report_type": "Lab Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "report_file": (io.BytesIO(pdf_bytes), "hematology.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert resp.status_code == 302

        with app.app_context():
            reports = get_reports_by_patient_id(patient_a["id"])
            assert len(reports) == 1
            rpt = get_report_by_id(reports[0]["id"])
            rel_paths.extend([rpt["file_path"], rpt["extracted_text_path"]])

            assert rpt["processing_status"] == "Completed"
            assert rpt["document_source"] == "Hospital"
            assert rpt["detected_doc_format"] == "text_pdf"
            assert rpt["extraction_method"] == "pymupdf"
            assert rpt["ocr_applied"] == 0
            assert "Hemoglobin: 14.2 g/dL" in rpt["extracted_text"]
            txt_file = resolve_safe_report_path(rpt["extracted_text_path"])
            assert txt_file.is_file()
            assert "Normal hematology panel" in txt_file.read_text(encoding="utf-8")

        # Staff can fetch extracted text
        staff_txt = client.get(f"/reports/{rpt['id']}/extracted-text")
        assert staff_txt.status_code == 200
        assert b"Hemoglobin: 14.2 g/dL" in staff_txt.data

        client.post("/auth/logout")

        # Patient A can access own extracted text
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})
        pat_a_txt = client.get(f"/reports/{rpt['id']}/extracted-text")
        assert pat_a_txt.status_code == 200
        assert b"Hemoglobin: 14.2 g/dL" in pat_a_txt.data

        client.post("/auth/logout")

        # Patient B CANNOT access Patient A's extracted text
        client.post("/auth/login", data={"email": pat_b_email, "password": pw})
        assert client.get(f"/reports/{rpt['id']}/extracted-text").status_code == 403
        assert client.post(f"/reports/{rpt['id']}/process").status_code == 403
    finally:
        _cleanup(app, [staff_email, pat_a_email, pat_b_email], rel_paths)


def test_external_upload_image_ocr_and_scanned_pdf_ocr(app, client):
    """Verify patient external document upload, image OCR, and scanned PDF OCR."""
    with app.app_context():
        assert resolve_tesseract_cmd() is not None, "Tesseract OCR must be installed for OCR tests"

    tag = secrets.token_hex(4)
    staff_email = f"ocr.staff.{tag}@example.org"
    pat_email = f"ocr.pat.{tag}@example.org"
    pw = f"OcrPass!{tag}"
    rel_paths = []

    try:
        hospital_id = _create_staff(app, "hospital_staff", staff_email, pw, f"EMP-OC-{tag}")
        patient = _register_patient(app, client, "External OCR Patient", pat_email, pw, hospital_id)

        client.post("/auth/login", data={"email": pat_email, "password": pw})
        assert client.get("/patient/upload").status_code == 200

        # 1. Image OCR via patient external upload
        img_bytes = _make_text_image_bytes([
            "EXTERNAL LAB REPORT",
            "FASTING GLUCOSE 95 MG/DL",
            "TOTAL CHOLESTEROL 180 MG/DL",
        ])
        img_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "External Lipid & Glucose Panel",
                "report_type": "External Laboratory Report",
                "report_source": "External Laboratory",
                "report_file": (io.BytesIO(img_bytes), "external_lab.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert img_resp.status_code == 302

        # 2. Scanned PDF (image-only, no selectable text) OCR via patient external upload
        scanned_pdf_bytes = _make_scanned_pdf_bytes([
            "DISCHARGE SUMMARY",
            "PATIENT STABLE ON DISCHARGE",
            "FOLLOW UP IN TWO WEEKS",
        ])
        scanned_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "Scanned Discharge Summary",
                "report_type": "Discharge Summary",
                "report_source": "Other Hospital",
                "report_file": (io.BytesIO(scanned_pdf_bytes), "scanned_discharge.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert scanned_resp.status_code == 302

        with app.app_context():
            reports = get_reports_by_patient_id(patient["id"])
            assert len(reports) == 2

            by_title = {r["report_title"]: get_report_by_id(r["id"]) for r in reports}
            img_rpt = by_title["External Lipid & Glucose Panel"]
            pdf_rpt = by_title["Scanned Discharge Summary"]
            rel_paths.extend([
                img_rpt["file_path"],
                img_rpt["extracted_text_path"],
                pdf_rpt["file_path"],
                pdf_rpt["extracted_text_path"],
            ])

            assert img_rpt["patient_id"] == patient["id"]
            assert img_rpt["document_source"] == "External"
            assert img_rpt["processing_status"] == "Completed"
            assert img_rpt["detected_doc_format"] == "image"
            assert img_rpt["extraction_method"] == "tesseract_ocr"
            assert img_rpt["ocr_applied"] == 1
            assert "GLUCOSE" in img_rpt["extracted_text"].upper()

            assert pdf_rpt["patient_id"] == patient["id"]
            assert pdf_rpt["document_source"] == "External"
            assert pdf_rpt["processing_status"] == "Completed"
            assert pdf_rpt["detected_doc_format"] == "scanned_pdf"
            assert pdf_rpt["extraction_method"] == "tesseract_ocr"
            assert pdf_rpt["ocr_applied"] == 1
            assert "DISCHARGE" in pdf_rpt["extracted_text"].upper()

        client.post("/auth/logout")

        # Authorized primary-hospital staff can also access the patient's external extracted text
        client.post("/auth/admin-login", data={"email": staff_email, "password": pw})
        assert client.get(f"/reports/{img_rpt['id']}/extracted-text").status_code == 200
    finally:
        _cleanup(app, [staff_email, pat_email], rel_paths)


def test_corrupted_and_blank_document_error_handling(app, client):
    """Verify corrupted files, blank documents, and OCR failures transition cleanly to Failed."""
    tag = secrets.token_hex(4)
    pat_email = f"err.pat.{tag}@example.org"
    pw = f"ErrPass!{tag}"
    rel_paths = []

    try:
        patient = _register_patient(app, client, "Error Handling Patient", pat_email, pw)
        client.post("/auth/login", data={"email": pat_email, "password": pw})

        # 1. Corrupted PDF (valid %PDF- header so upload accepts it, invalid body so PyMuPDF fails)
        corrupt_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "Corrupted PDF Report",
                "report_type": "Prescription",
                "report_source": "Patient External Upload",
                "report_file": (io.BytesIO(b"%PDF-1.4\nCORRUPTED_UNREADABLE_CONTENT"), "corrupt.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert corrupt_resp.status_code == 302

        # 2. Blank PNG image (contains no readable text)
        blank_img = Image.new("RGB", (400, 200), color="white")
        blank_buf = io.BytesIO()
        blank_img.save(blank_buf, format="PNG")
        blank_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "Blank Scanned Image",
                "report_type": "Scanned Medical Document",
                "report_source": "Patient External Upload",
                "report_file": (io.BytesIO(blank_buf.getvalue()), "blank.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert blank_resp.status_code == 302

        with app.app_context():
            reports = get_reports_by_patient_id(patient["id"])
            by_title = {r["report_title"]: get_report_by_id(r["id"]) for r in reports}
            corrupt_rpt = by_title["Corrupted PDF Report"]
            blank_rpt = by_title["Blank Scanned Image"]
            rel_paths.extend([corrupt_rpt["file_path"], blank_rpt["file_path"]])

            assert corrupt_rpt["processing_status"] == "Failed"
            assert corrupt_rpt["processing_error"]

            assert blank_rpt["processing_status"] == "Failed"
            assert blank_rpt["processing_error"]
    finally:
        _cleanup(app, [pat_email], rel_paths)
