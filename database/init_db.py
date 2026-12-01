"""Database initialization and sample data seeding script.

Run from the project root:
    python database/init_db.py
"""

import os
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path
import mysql.connector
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
    cursor.execute("SELECT COUNT(*) FROM appointments")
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
        (now + timedelta(days=2, hours=3), "Dr. Evelyn Carter", "Cardiology", "Routine ECG & Lab Review"),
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


def init_database():
    """Create database schema, seed roles/hospitals, and insert sample users."""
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
        print(f"Database '{db_name}' initialized successfully.")
        if created:
            print("Sample test users created:")
            for item in created:
                src = "generated" if item["generated"] else "from env"
                print(f"  - [{item['role']}] {item['email']} | password ({src}): {item['password']}")
        else:
            print("Sample test users already exist; skipped duplicate creation.")
    finally:
        conn.close()


if __name__ == "__main__":
    init_database()
