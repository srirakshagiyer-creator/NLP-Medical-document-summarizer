"""Database initialization and sample data seeding script.

Run from the project root:
    python database/init_db.py
"""

import io
import os
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path
import fitz
import mysql.connector
from werkzeug.datastructures import FileStorage
from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402

SCHEMA_PATH = BASE_DIR / "database" / "schema.sql"

DEFAULT_ROLES = [
    ("patient", "Registered patient with access to personal medical records"),
    ("hospital_admin", "Hospital administrator managing hospital operations and staff"),
    ("hospital_staff", "Authorized clinical or administrative hospital staff"),
]

DEFAULT_HOSPITALS = [
    (
        "City General Hospital",
        "CGH-001",
        "100 Healthcare Blvd, Medical District",
        "+1-555-0100",
        "contact@citygeneral.example.org",
    ),
    (
        "St. Jude Memorial Medical Center",
        "SJMC-002",
        "250 Wellness Ave, Suite 400",
        "+1-555-0200",
        "info@stjudemedical.example.org",
    ),
]


def execute_schema(cursor, db_name):
    """Execute schema.sql statements against MySQL server."""
    sql_text = SCHEMA_PATH.read_text(encoding="utf-8")
    # Replace default database name if DB_NAME differs in .env
    sql_text = sql_text.replace("healthcare_doc_db", db_name)
    for statement in sql_text.split(";"):
        stmt = statement.strip()
        if stmt:
            cursor.execute(stmt)


def seed_roles(cursor):
    """Insert default RBAC roles if they do not exist."""
    for name, description in DEFAULT_ROLES:
        cursor.execute(
            """
            INSERT INTO roles (name, description)
            VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE description = VALUES(description)
            """,
            (name, description),
        )


def seed_hospitals(cursor):
    """Insert sample hospitals if they do not exist."""
    for name, code, address, phone, email in DEFAULT_HOSPITALS:
        cursor.execute(
            """
            INSERT INTO hospitals (name, code, address, phone, email)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE name = VALUES(name)
            """,
            (name, code, address, phone, email),
        )


def _resolve_seed_password(env_key):
    """Read seed password from environment or generate a one-time random password."""
    env_pw = os.getenv(env_key)
    if env_pw:
        return env_pw, False
    return secrets.token_urlsafe(12), True


def seed_sample_users(cursor):
    """Create sample test accounts for Patient, Hospital Admin, and Hospital Staff."""
    cursor.execute("SELECT id, name FROM roles")
    role_map = {name: role_id for role_id, name in cursor.fetchall()}

    cursor.execute("SELECT id FROM hospitals WHERE code = %s", ("CGH-001",))
    hospital_row = cursor.fetchone()
    hospital_id = hospital_row[0] if hospital_row else None

    created_credentials = []

    sample_accounts = [
        {
            "role": "hospital_admin",
            "email": "admin@citygeneral.example.org",
            "full_name": "Dr. Evelyn Carter",
            "phone": "+1-555-0110",
            "env_pw_key": "SEED_ADMIN_PASSWORD",
            "staff": {
                "employee_id": "EMP-ADMIN-001",
                "department": "Administration",
                "designation": "Chief Medical Information Officer",
            },
        },
        {
            "role": "hospital_staff",
            "email": "staff@citygeneral.example.org",
            "full_name": "Marcus Reed",
            "phone": "+1-555-0115",
            "env_pw_key": "SEED_STAFF_PASSWORD",
            "staff": {
                "employee_id": "EMP-STAFF-001",
                "department": "Health Information Management",
                "designation": "Clinical Records Specialist",
            },
        },
        {
            "role": "patient",
            "email": "patient.one@example.org",
            "full_name": "Alice Morgan",
            "phone": "+1-555-0191",
            "env_pw_key": "SEED_PATIENT_PASSWORD",
            "patient": {
                "patient_code": "PAT-1001",
                "date_of_birth": "1990-05-14",
                "gender": "Female",
                "blood_group": "O+",
                "address": "42 Maple Street",
                "emergency_contact": "John Morgan (+1-555-0192)",
            },
        },
        {
            "role": "patient",
            "email": "patient.two@example.org",
            "full_name": "David Chen",
            "phone": "+1-555-0193",
            "env_pw_key": "SEED_PATIENT_TWO_PASSWORD",
            "patient": {
                "patient_code": "PAT-1002",
                "date_of_birth": "1985-11-22",
                "gender": "Male",
                "blood_group": "A+",
                "address": "88 Oak Avenue",
                "emergency_contact": "Mei Chen (+1-555-0194)",
            },
        },
    ]

    for account in sample_accounts:
        cursor.execute("SELECT id FROM users WHERE email = %s", (account["email"],))
        if cursor.fetchone():
            continue

        raw_password, generated = _resolve_seed_password(account["env_pw_key"])
        password_hash = generate_password_hash(raw_password)
        role_id = role_map[account["role"]]

        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role_id, account["email"], password_hash, account["full_name"], account["phone"]),
        )
        user_id = cursor.lastrowid

        if account["role"] == "patient":
            p = account["patient"]
            cursor.execute(
                """
                INSERT INTO patients (
                    user_id, patient_code, date_of_birth, gender,
                    blood_group, address, emergency_contact, primary_hospital_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    p["patient_code"],
                    p["date_of_birth"],
                    p["gender"],
                    p["blood_group"],
                    p["address"],
                    p["emergency_contact"],
                    hospital_id,
                ),
            )
        else:
            s = account["staff"]
            cursor.execute(
                """
                INSERT INTO hospital_staff (
                    user_id, hospital_id, employee_id, department, designation
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_id, hospital_id, s["employee_id"], s["department"], s["designation"]),
            )

        created_credentials.append(
            {
                "role": account["role"],
                "email": account["email"],
                "password": raw_password,
                "generated": generated,
            }
        )

    return created_credentials


def seed_sample_appointments(cursor):
    """Insert sample upcoming appointments if none exist yet."""
    cursor.execute("SELECT COUNT(*) FROM appointments WHERE appointment_code LIKE 'APT-SEED-%'")
    if cursor.fetchone()[0] > 0:
        return

    cursor.execute("SELECT id FROM hospitals WHERE code = %s", ("CGH-001",))
    hospital = cursor.fetchone()
    if not hospital:
        return
    hospital_id = hospital[0]

    cursor.execute("SELECT id FROM hospital_staff WHERE hospital_id = %s LIMIT 1", (hospital_id,))
    staff = cursor.fetchone()
    staff_id = staff[0] if staff else None

    cursor.execute("SELECT id FROM patients ORDER BY id ASC LIMIT 2")
    patients = cursor.fetchall()
    now = datetime.now()

    sample_appts = [
        (now + timedelta(hours=18), "Dr. Evelyn Carter", "Cardiology", "Routine ECG & Lab Review"),
        (now + timedelta(days=5, hours=1), "Dr. Rajesh Nair", "Radiology", "Follow-up Chest X-Ray Consultation"),
    ]
    for idx, patient_row in enumerate(patients):
        appt_dt, doctor_name, dept, reason = sample_appts[idx % len(sample_appts)]
        appt_code = f"APT-SEED-{idx + 1:03d}"
        cursor.execute(
            """
            INSERT INTO appointments (
                appointment_code, patient_id, hospital_id, staff_id, doctor_name,
                department, appointment_date, appointment_day, appointment_time, reason, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Scheduled')
            """,
            (
                appt_code,
                patient_row[0],
                hospital_id,
                staff_id,
                doctor_name,
                dept,
                appt_dt.strftime("%Y-%m-%d %H:%M:00"),
                appt_dt.strftime("%Y-%m-%d"),
                appt_dt.strftime("%H:%M:00"),
                reason,
            ),
        )
        appt_id = cursor.lastrowid
        scheduled_for = appt_dt - timedelta(hours=Config.APPOINTMENT_REMINDER_HOURS)
        rem_key = f"apt_{appt_id}_24h_{appt_dt.strftime('%Y%m%d%H%M')}"
        cursor.execute(
            """
            INSERT IGNORE INTO appointment_reminders (
                appointment_id, patient_id, hospital_id, reminder_type, reminder_key,
                scheduled_for, delivery_status
            )
            VALUES (%s, %s, %s, '24h_reminder', %s, %s, 'Pending')
            """,
            (appt_id, patient_row[0], hospital_id, rem_key, scheduled_for.strftime("%Y-%m-%d %H:%M:00")),
        )


def migrate_medical_reports_columns(cursor, db_name):
    """Apply Phase 4 column additions/alterations idempotently on existing databases."""
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'medical_reports'
        """,
        (db_name,),
    )
    existing_cols = {row[0] for row in cursor.fetchall()}

    # Ensure hospital_id is nullable for patient external uploads without primary hospital
    cursor.execute("ALTER TABLE medical_reports MODIFY COLUMN hospital_id INT NULL")
    cursor.execute(
        "UPDATE medical_reports SET processing_status = 'Uploaded' WHERE processing_status = 'Pending'"
    )
    cursor.execute(
        "UPDATE medical_reports SET processing_status = 'Completed' WHERE processing_status IN ('Verified', 'Archived')"
    )
    cursor.execute(
        """
        ALTER TABLE medical_reports
        MODIFY COLUMN processing_status ENUM('Uploaded', 'Processing', 'Completed', 'Failed')
        NOT NULL DEFAULT 'Uploaded'
        """
    )

    additions = [
        ("document_source", "ENUM('Hospital', 'External') NOT NULL DEFAULT 'Hospital' AFTER upload_date"),
        ("detected_doc_format", "VARCHAR(40) NULL AFTER processing_status"),
        ("extraction_method", "VARCHAR(40) NULL AFTER detected_doc_format"),
        ("page_count", "INT NULL AFTER extraction_method"),
        ("ocr_applied", "TINYINT(1) NOT NULL DEFAULT 0 AFTER page_count"),
        ("extracted_text", "LONGTEXT NULL AFTER ocr_applied"),
        ("extracted_text_path", "VARCHAR(500) NULL AFTER extracted_text"),
        ("processing_error", "TEXT NULL AFTER extracted_text_path"),
        ("processed_at", "TIMESTAMP NULL AFTER processing_error"),
    ]
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            cursor.execute(f"ALTER TABLE medical_reports ADD COLUMN {col_name} {col_def}")


def migrate_appointments_columns(cursor, db_name):
    """Apply Phase 9 column additions/alterations idempotently on existing appointments table."""
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'appointments'
        """,
        (db_name,),
    )
    existing_cols = {row[0] for row in cursor.fetchall()}

    cursor.execute(
        """
        ALTER TABLE appointments
        MODIFY COLUMN status ENUM('Scheduled', 'Rescheduled', 'Completed', 'Cancelled')
        NOT NULL DEFAULT 'Scheduled'
        """
    )

    additions = [
        ("appointment_code", "VARCHAR(40) NULL UNIQUE AFTER id"),
        ("doctor_name", "VARCHAR(150) NOT NULL DEFAULT 'Assigned Physician' AFTER staff_id"),
        ("appointment_day", "DATE NULL AFTER appointment_date"),
        ("appointment_time", "TIME NULL AFTER appointment_day"),
        ("updated_at", "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER created_at"),
    ]
    for col_name, col_def in additions:
        if col_name not in existing_cols:
            cursor.execute(f"ALTER TABLE appointments ADD COLUMN {col_name} {col_def}")

    cursor.execute(
        """
        UPDATE appointments
        SET appointment_day = DATE(appointment_date),
            appointment_time = TIME(appointment_date),
            appointment_code = COALESCE(appointment_code, CONCAT('APT-', LPAD(id, 5, '0')))
        WHERE appointment_day IS NULL OR appointment_time IS NULL OR appointment_code IS NULL
        """
    )


def _build_seed_pdf_bytes(lines):
    """Render a multi-line synthetic clinical PDF document in memory."""
    doc = fitz.open()
    page = doc.new_page()
    y = 56
    for line in lines:
        page.insert_text((52, y), line, fontsize=11)
        y += 18
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def seed_sample_reports_and_qa():
    """Populate realistic sample hospital/external reports, NLP summaries, and RAG Q&A if none exist."""
    from app import create_app
    from app.models.qa_model import add_qa_message, create_qa_session
    from app.models.user_model import get_patient_by_user_id, get_staff_by_user_id, get_user_by_email
    from app.services.document_processor import process_medical_report
    from app.services.rag_service import answer_report_question, index_report_chunks
    from app.services.report_service import upload_external_patient_document, upload_medical_report
    from app.services.summarizer_service import summarize_and_store_report
    from app.utils.db import get_db_connection

    flask_app = create_app("development")
    with flask_app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM medical_reports WHERE notes LIKE 'Seeded %'")
        existing_count = cursor.fetchone()[0]
        cursor.close()
        if existing_count > 0:
            return 0

        staff_user = get_user_by_email("staff@citygeneral.example.org")
        p1_user = get_user_by_email("patient.one@example.org")
        p2_user = get_user_by_email("patient.two@example.org")
        if not staff_user or not p1_user:
            return 0

        staff = get_staff_by_user_id(staff_user["id"])
        patient1 = get_patient_by_user_id(p1_user["id"])
        patient2 = get_patient_by_user_id(p2_user["id"]) if p2_user else None

        created_reports = []

        # 1. Patient 1 Hospital Lab Report
        p1_hosp_pdf = _build_seed_pdf_bytes([
            "CITY GENERAL HOSPITAL - DIAGNOSTIC LABORATORY REPORT",
            "Patient: Alice Morgan (PAT-1001) | Date: 2026-11-28",
            "Condition Noted: Mild Anemia and Type 2 Diabetes Follow-up",
            "Symptoms Reported: Mild fatigue",
            "Current Medication: Metformin 500 mg daily",
            "Hemoglobin: 10.8 g/dL (Reference Range: 12.0 - 15.5 g/dL)",
            "HbA1c: 6.4 % (Reference Range: 4.0 - 5.6 %)",
            "Fasting Blood Glucose: 94 mg/dL (Reference Range: 70 - 99 mg/dL)",
            "Serum Potassium: 4.2 mEq/L",
            "Observation: Hemoglobin is slightly below the stated reference range; HbA1c is mildly elevated.",
        ])
        ok1, rep1, _ = upload_medical_report(
            form_data={
                "patient_id": str(patient1["id"]),
                "report_title": "Complete Blood Count & HbA1c Metabolic Panel",
                "report_type": "Lab Report",
                "document_source": "Hospital",
                "report_source": "Hospital Upload",
                "notes": "Seeded hospital laboratory panel for demo walkthrough.",
            },
            file_storage=FileStorage(
                stream=io.BytesIO(p1_hosp_pdf),
                filename="alice_cbc_hba1c_panel.pdf",
                content_type="application/pdf",
            ),
            hospital_id=staff["hospital_id"],
            staff_id=staff["id"],
        )
        if ok1:
            created_reports.append((rep1["report_id"], patient1["id"], True))

        # 2. Patient 1 External Diagnostic Report
        p1_ext_pdf = _build_seed_pdf_bytes([
            "WELLNESS DIAGNOSTICS - EXTERNAL LIPID & THYROID PANEL",
            "Patient: Alice Morgan | Collection Date: 2026-11-25",
            "Total Cholesterol: 228 mg/dL (< 200 mg/dL)",
            "HDL Cholesterol: 54 mg/dL (Reference Range: 40 - 80 mg/dL)",
            "TSH: 2.3 mIU/L (Reference Range: 0.4 - 4.0 mIU/L)",
            "Observation: Total cholesterol is above the reference limit; thyroid function appears stable.",
        ])
        ok2, rep2, _ = upload_external_patient_document(
            form_data={
                "report_title": "External Lipid Profile & Thyroid Check",
                "report_type": "External Laboratory Report",
                "report_source": "Patient External Upload",
                "notes": "Seeded external diagnostic lab report.",
            },
            file_storage=FileStorage(
                stream=io.BytesIO(p1_ext_pdf),
                filename="alice_external_lipid_tsh.pdf",
                content_type="application/pdf",
            ),
            patient=patient1,
        )
        if ok2:
            created_reports.append((rep2["report_id"], patient1["id"], False))

        # 3. Patient 2 Hospital Report
        if patient2:
            p2_hosp_pdf = _build_seed_pdf_bytes([
                "CITY GENERAL HOSPITAL - CARDIAC LIPID & RENAL PANEL",
                "Patient: David Chen (PAT-1002) | Date: 2026-11-29",
                "Current Medication: Atorvastatin 20 mg once daily",
                "LDL Cholesterol: 145 mg/dL (< 100 mg/dL)",
                "Serum Creatinine: 1.0 mg/dL (Reference Range: 0.7 - 1.3 mg/dL)",
                "Observation: Renal creatinine is within the reference range; LDL remains elevated.",
            ])
            ok3, rep3, _ = upload_medical_report(
                form_data={
                    "patient_id": str(patient2["id"]),
                    "report_title": "Cardiac Lipid & Renal Function Panel",
                    "report_type": "Lab Report",
                    "document_source": "Hospital",
                    "report_source": "Hospital Upload",
                    "notes": "Seeded cardiac/renal report for Patient 2.",
                },
                file_storage=FileStorage(
                    stream=io.BytesIO(p2_hosp_pdf),
                    filename="david_cardiac_renal_panel.pdf",
                    content_type="application/pdf",
                ),
                hospital_id=staff["hospital_id"],
                staff_id=staff["id"],
            )
            if ok3:
                created_reports.append((rep3["report_id"], patient2["id"], False))

        # Process, summarize, index ChromaDB chunks, and seed one sample Q&A thread
        for rpt_id, pat_id, add_demo_qa in created_reports:
            proc_ok, _ = process_medical_report(rpt_id)
            if proc_ok:
                summarize_and_store_report(rpt_id)
                index_report_chunks(rpt_id)
                if add_demo_qa:
                    sid = create_qa_session(
                        patient_id=pat_id,
                        report_id=rpt_id,
                        title="Seeded Consultation Questions",
                    )
                    demo_q = "What is my Hemoglobin level and what does Hemoglobin mean?"
                    ans = answer_report_question(
                        patient_id=pat_id,
                        report_id=rpt_id,
                        question=demo_q,
                        conversation_history=[],
                    )
                    add_qa_message(sid, "user", demo_q, citations=[], is_grounded=True)
                    add_qa_message(
                        sid,
                        "assistant",
                        ans["answer"],
                        citations=ans["citations"],
                        is_grounded=ans["is_grounded"],
                    )

        return len(created_reports)


def init_database():
    """Create database schema, seed roles/hospitals, and insert sample users and reports."""
    db_name = Config.DB_NAME or "healthcare_doc_db"
    conn = mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
    )
    try:
        cursor = conn.cursor()
        execute_schema(cursor, db_name)
        migrate_medical_reports_columns(cursor, db_name)
        migrate_appointments_columns(cursor, db_name)
        seed_roles(cursor)
        seed_hospitals(cursor)
        created = seed_sample_users(cursor)
        seed_sample_appointments(cursor)
        conn.commit()
        cursor.close()
        seeded_reports = seed_sample_reports_and_qa()
        print(f"Database '{db_name}' initialized successfully.")
        if created:
            print("Sample test users created:")
            for item in created:
                src = "generated" if item["generated"] else "from env"
                print(f"  - [{item['role']}] {item['email']} | password ({src}): {item['password']}")
        else:
            print("Sample test users already exist; skipped duplicate creation.")
        if seeded_reports:
            print(f"Seeded {seeded_reports} sample medical report(s) with OCR, NER, summaries, and ChromaDB RAG index.")
    finally:
        conn.close()


if __name__ == "__main__":
    init_database()
