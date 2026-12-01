import re
from app.utils.db import get_db_connection


def normalize_phone_number(raw_phone):
    """Normalize a phone number into E.164 digit string (8-15 digits)."""
    digits = re.sub(r"\D+", "", (raw_phone or "").strip())
    if len(digits) < 8 or len(digits) > 15:
        return None
    return digits


def upsert_whatsapp_link_request(patient_id, phone_number, opt_in_consent, code_hash, expires_at):
    """Create or update a patient's pending WhatsApp link and verification OTP hash."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO whatsapp_links (
                patient_id, phone_number, is_verified, opt_in_consent,
                verification_code_hash, verification_expires_at
            )
            VALUES (%s, %s, 0, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                phone_number = VALUES(phone_number),
                is_verified = 0,
                opt_in_consent = VALUES(opt_in_consent),
                verification_code_hash = VALUES(verification_code_hash),
                verification_expires_at = VALUES(verification_expires_at),
                verified_at = NULL
            """,
            (patient_id, phone_number, 1 if opt_in_consent else 0, code_hash, expires_at),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_whatsapp_link_by_patient_id(patient_id):
    """Fetch WhatsApp link record for a patient."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT wl.*, p.patient_code, u.full_name AS patient_name
        FROM whatsapp_links wl
        INNER JOIN patients p ON wl.patient_id = p.id
        INNER JOIN users u ON p.user_id = u.id
        WHERE wl.patient_id = %s
        """,
        (patient_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    return row


def get_whatsapp_link_by_phone(phone_number):
    """Fetch WhatsApp link record by normalized phone number."""
    normalized = normalize_phone_number(phone_number)
    if not normalized:
        return None
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT wl.*, p.patient_code, p.primary_hospital_id, u.full_name AS patient_name
        FROM whatsapp_links wl
        INNER JOIN patients p ON wl.patient_id = p.id
        INNER JOIN users u ON p.user_id = u.id
        WHERE wl.phone_number = %s
        """,
        (normalized,),
    )
    row = cursor.fetchone()
    cursor.close()
    return row


def mark_whatsapp_verified(link_id):
    """Mark a WhatsApp link as verified and clear used OTP hash."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE whatsapp_links
            SET is_verified = 1,
                verification_code_hash = NULL,
                verification_expires_at = NULL,
                verified_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (link_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def set_active_whatsapp_report(patient_id, report_id, qa_session_id=None):
    """Persist the patient's active report and Q&A session for WhatsApp multi-turn chats."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE whatsapp_links
            SET active_report_id = %s,
                active_qa_session_id = %s
            WHERE patient_id = %s
            """,
            (report_id, qa_session_id, patient_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def delete_whatsapp_link(patient_id):
    """Unlink and revoke WhatsApp consent for a patient."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM whatsapp_links WHERE patient_id = %s", (patient_id,))
        deleted = cursor.rowcount > 0
        conn.commit()
        return deleted
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def log_whatsapp_message(
    phone_number,
    direction,
    message_type,
    message_body=None,
    patient_id=None,
    wa_message_id=None,
    report_id=None,
    delivery_status="received",
    error_detail=None,
):
    """Insert an inbound or outbound WhatsApp audit log row."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO whatsapp_message_logs (
                patient_id, phone_number, direction, message_type,
                wa_message_id, report_id, message_body, delivery_status, error_detail
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                patient_id,
                phone_number[:30],
                direction,
                message_type[:40],
                wa_message_id[:150] if wa_message_id else None,
                report_id,
                message_body,
                delivery_status[:40],
                error_detail,
            ),
        )
        log_id = cursor.lastrowid
        conn.commit()
        return log_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def update_whatsapp_message_status(wa_message_id, delivery_status, error_detail=None):
    """Update delivery status from WhatsApp webhook status callbacks."""
    if not wa_message_id:
        return
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE whatsapp_message_logs
            SET delivery_status = %s,
                error_detail = COALESCE(%s, error_detail)
            WHERE wa_message_id = %s
            """,
            (delivery_status[:40], error_detail, wa_message_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_whatsapp_logs_for_patient(patient_id, limit=25):
    """Fetch recent WhatsApp message logs for a patient."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT id, phone_number, direction, message_type, wa_message_id,
               report_id, message_body, delivery_status, error_detail, created_at
        FROM whatsapp_message_logs
        WHERE patient_id = %s
        ORDER BY id DESC
        LIMIT %s
        """,
        (patient_id, int(limit)),
    )
    rows = cursor.fetchall()
    cursor.close()
    return rows
