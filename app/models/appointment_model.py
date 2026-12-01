import secrets
from app.utils.db import get_db_connection


def _generate_appointment_code(cursor):
    """Generate a unique appointment code such as APT-1A2B3C."""
    for _ in range(10):
        candidate = f"APT-{secrets.token_hex(3).upper()}"
        cursor.execute("SELECT id FROM appointments WHERE appointment_code = %s", (candidate,))
        if cursor.fetchone() is None:
            return candidate
    raise RuntimeError("Unable to generate unique appointment code.")


def create_hospital_appointment_record(
    patient_id,
    hospital_id,
    staff_id,
    doctor_name,
    department,
    appointment_dt_str,
    appointment_day_str,
    appointment_time_str,
    reason=None,
    status="Scheduled",
):
    """Create a hospital appointment record in MySQL."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        appt_code = _generate_appointment_code(cursor)
        cursor.execute(
            """
            INSERT INTO appointments (
                appointment_code, patient_id, hospital_id, staff_id,
                doctor_name, department, appointment_date,
                appointment_day, appointment_time, reason, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                appt_code,
                patient_id,
                hospital_id,
                staff_id,
                doctor_name,
                department,
                appointment_dt_str,
                appointment_day_str,
                appointment_time_str,
                reason,
                status,
            ),
        )
        appt_id = cursor.lastrowid
        conn.commit()
        return {"appointment_id": appt_id, "appointment_code": appt_code}
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_appointment_by_id(appointment_id):
    """Fetch a single appointment joined with patient and hospital details."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id, a.staff_id,
               a.doctor_name, a.department, a.appointment_date, a.appointment_day,
               a.appointment_time, a.reason, a.status, a.created_at, a.updated_at,
               p.patient_code, pu.full_name AS patient_name, pu.email AS patient_email,
               h.name AS hospital_name, h.code AS hospital_code
        FROM appointments a
        INNER JOIN patients p ON a.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        INNER JOIN hospitals h ON a.hospital_id = h.id
        WHERE a.id = %s
        """,
        (appointment_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    return row


def get_appointments_by_hospital(hospital_id, status_filter=None):
    """List hospital appointments, optionally filtered by status."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id,
               a.doctor_name, a.department, a.appointment_date, a.appointment_day,
               a.appointment_time, a.reason, a.status,
               p.patient_code, pu.full_name AS patient_name
        FROM appointments a
        INNER JOIN patients p ON a.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        WHERE a.hospital_id = %s
    """
    params = [hospital_id]
    if status_filter and status_filter != "all":
        sql += " AND a.status = %s"
        params.append(status_filter)

    sql += " ORDER BY a.appointment_date ASC"
    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def get_appointments_by_patient(patient_id, include_past=True):
    """List appointments strictly belonging to a patient."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id,
               a.doctor_name, a.department, a.appointment_date, a.appointment_day,
               a.appointment_time, a.reason, a.status,
               h.name AS hospital_name, h.code AS hospital_code
        FROM appointments a
        INNER JOIN hospitals h ON a.hospital_id = h.id
        WHERE a.patient_id = %s
    """
    if not include_past:
        sql += " AND a.status IN ('Scheduled', 'Rescheduled') AND a.appointment_date >= NOW()"

    sql += " ORDER BY a.appointment_date ASC"
    cursor.execute(sql, (patient_id,))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def get_next_upcoming_appointment_for_patient(patient_id):
    """Return the soonest active future appointment for a patient from the hospital database."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id,
               a.doctor_name, a.department, a.appointment_date, a.appointment_day,
               a.appointment_time, a.reason, a.status,
               h.name AS hospital_name, h.code AS hospital_code
        FROM appointments a
        INNER JOIN hospitals h ON a.hospital_id = h.id
        WHERE a.patient_id = %s
          AND a.status IN ('Scheduled', 'Rescheduled')
          AND a.appointment_date >= NOW()
        ORDER BY a.appointment_date ASC
        LIMIT 1
        """,
        (patient_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    return row


def update_appointment_record(
    appointment_id,
    hospital_id,
    doctor_name,
    department,
    appointment_dt_str,
    appointment_day_str,
    appointment_time_str,
    status,
    reason=None,
):
    """Update an existing hospital appointment."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE appointments
            SET doctor_name = %s,
                department = %s,
                appointment_date = %s,
                appointment_day = %s,
                appointment_time = %s,
                status = %s,
                reason = %s
            WHERE id = %s AND hospital_id = %s
            """,
            (
                doctor_name,
                department,
                appointment_dt_str,
                appointment_day_str,
                appointment_time_str,
                status,
                reason,
                appointment_id,
                hospital_id,
            ),
        )
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_reminder_by_key(reminder_key):
    """Check if a reminder with the unique key already exists."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM appointment_reminders WHERE reminder_key = %s", (reminder_key,))
    row = cursor.fetchone()
    cursor.close()
    return row


def upsert_pending_24h_reminder(appointment_id, patient_id, hospital_id, reminder_key, scheduled_for_str):
    """Register a pending 24h reminder for an active appointment if not already created."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        # Cancel stale pending 24h reminders if appointment was rescheduled
        cursor.execute(
            """
            UPDATE appointment_reminders
            SET delivery_status = 'Skipped',
                error_detail = 'Superseded by updated appointment schedule'
            WHERE appointment_id = %s
              AND reminder_type = '24h_reminder'
              AND delivery_status = 'Pending'
              AND reminder_key != %s
            """,
            (appointment_id, reminder_key),
        )
        cursor.execute(
            """
            INSERT IGNORE INTO appointment_reminders (
                appointment_id, patient_id, hospital_id, reminder_type,
                reminder_key, scheduled_for, delivery_status
            )
            VALUES (%s, %s, %s, '24h_reminder', %s, %s, 'Pending')
            """,
            (appointment_id, patient_id, hospital_id, reminder_key, scheduled_for_str),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def skip_pending_reminders_for_appointment(appointment_id, reason_text):
    """Mark all pending reminders for a cancelled/completed appointment as Skipped."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE appointment_reminders
            SET delivery_status = 'Skipped',
                error_detail = %s
            WHERE appointment_id = %s AND delivery_status = 'Pending'
            """,
            (reason_text, appointment_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def create_reminder_log(
    appointment_id,
    patient_id,
    hospital_id,
    reminder_type,
    reminder_key,
    scheduled_for_str,
    delivery_status,
    wa_message_id=None,
    error_detail=None,
):
    """Insert an immediate reminder or update notification log entry."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        sent_sql = "CURRENT_TIMESTAMP" if delivery_status in ("Sent", "DryRun") else "NULL"
        cursor.execute(
            f"""
            INSERT IGNORE INTO appointment_reminders (
                appointment_id, patient_id, hospital_id, reminder_type,
                reminder_key, scheduled_for, delivery_status, wa_message_id, error_detail, sent_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, {sent_sql})
            """,
            (
                appointment_id,
                patient_id,
                hospital_id,
                reminder_type,
                reminder_key,
                scheduled_for_str,
                delivery_status,
                wa_message_id,
                error_detail,
            ),
        )
        inserted = cursor.rowcount > 0
        conn.commit()
        return inserted
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def update_reminder_status(reminder_id, delivery_status, wa_message_id=None, error_detail=None):
    """Update delivery status of an existing reminder record."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE appointment_reminders
            SET delivery_status = %s,
                wa_message_id = COALESCE(%s, wa_message_id),
                error_detail = %s,
                sent_at = CASE WHEN %s IN ('Sent', 'DryRun') THEN CURRENT_TIMESTAMP ELSE sent_at END
            WHERE id = %s
            """,
            (delivery_status, wa_message_id, error_detail, delivery_status, reminder_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_due_active_appointments(now_str, window_end_str, hospital_id=None):
    """Return active future appointments falling within the reminder dispatch window."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id,
               a.doctor_name, a.department, a.appointment_date,
               a.appointment_day, a.appointment_time, a.status,
               p.patient_code, pu.full_name AS patient_name,
               h.name AS hospital_name
        FROM appointments a
        INNER JOIN patients p ON a.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        INNER JOIN hospitals h ON a.hospital_id = h.id
        WHERE a.status IN ('Scheduled', 'Rescheduled')
          AND a.appointment_date > %s
          AND a.appointment_date <= %s
    """
    params = [now_str, window_end_str]
    if hospital_id is not None:
        sql += " AND a.hospital_id = %s"
        params.append(hospital_id)

    sql += " ORDER BY a.appointment_date ASC"
    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def get_reminders_by_hospital(hospital_id, limit=50):
    """Fetch reminder logs and delivery statuses for a hospital."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT ar.id, ar.appointment_id, ar.reminder_type, ar.reminder_key,
               ar.scheduled_for, ar.delivery_status, ar.wa_message_id,
               ar.error_detail, ar.sent_at, ar.created_at,
               a.appointment_code, a.doctor_name, a.department, a.appointment_date, a.status AS appointment_status,
               p.patient_code, pu.full_name AS patient_name
        FROM appointment_reminders ar
        INNER JOIN appointments a ON ar.appointment_id = a.id
        INNER JOIN patients p ON ar.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        WHERE ar.hospital_id = %s
        ORDER BY ar.id DESC
        LIMIT %s
        """,
        (hospital_id, int(limit)),
    )
    rows = cursor.fetchall()
    cursor.close()
    return rows
