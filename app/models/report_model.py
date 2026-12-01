import secrets
from app.utils.db import get_db_connection


def _generate_report_code(cursor):
    """Generate a unique medical report code such as RPT-1A2B3C4D."""
    for _ in range(10):
        candidate = f"RPT-{secrets.token_hex(4).upper()}"
        cursor.execute("SELECT id FROM medical_reports WHERE report_code = %s", (candidate,))
        if cursor.fetchone() is None:
            return candidate
    raise RuntimeError("Unable to generate unique report code.")


def create_medical_report(
    patient_id,
    hospital_id,
    uploaded_by_staff_id,
    report_title,
    report_type,
    file_path,
    original_filename,
    file_size_bytes,
    mime_type,
    document_source="Hospital",
    report_source="Hospital Upload",
    processing_status="Uploaded",
    notes=None,
):
    """Insert a medical report metadata record into MySQL."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        report_code = _generate_report_code(cursor)
        cursor.execute(
            """
            INSERT INTO medical_reports (
                report_code, patient_id, hospital_id, uploaded_by_staff_id,
                report_title, report_type, file_path, original_filename,
                file_size_bytes, mime_type, document_source, report_source,
                processing_status, notes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                report_code,
                patient_id,
                hospital_id,
                uploaded_by_staff_id,
                report_title,
                report_type,
                file_path,
                original_filename,
                file_size_bytes,
                mime_type,
                document_source,
                report_source,
                processing_status,
                notes,
            ),
        )
        report_id = cursor.lastrowid
        conn.commit()
        return {"report_id": report_id, "report_code": report_code}
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_report_by_id(report_id):
    """Fetch full medical report metadata joined with patient, hospital, and uploader info."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT mr.id, mr.report_code, mr.patient_id, mr.hospital_id, mr.uploaded_by_staff_id,
               mr.report_title, mr.report_type, mr.file_path, mr.original_filename,
               mr.file_size_bytes, mr.mime_type, mr.upload_date, mr.document_source,
               mr.report_source, mr.processing_status, mr.detected_doc_format,
               mr.extraction_method, mr.page_count, mr.ocr_applied,
               mr.extracted_text, mr.extracted_text_path, mr.processing_error,
               mr.processed_at, mr.notes, mr.updated_at,
               p.patient_code, p.primary_hospital_id AS patient_primary_hospital_id,
               pu.full_name AS patient_name, pu.email AS patient_email,
               h.name AS hospital_name, h.code AS hospital_code,
               su.full_name AS uploaded_by_name, hs.employee_id AS uploaded_by_employee_id
        FROM medical_reports mr
        INNER JOIN patients p ON mr.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        LEFT JOIN hospitals h ON mr.hospital_id = h.id
        LEFT JOIN hospital_staff hs ON mr.uploaded_by_staff_id = hs.id
        LEFT JOIN users su ON hs.user_id = su.id
        WHERE mr.id = %s
        """,
        (report_id,),
    )
    report = cursor.fetchone()
    cursor.close()
    return report


def get_reports_by_patient_id(patient_id, hospital_id=None):
    """Return chronological report history for a patient."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT mr.id, mr.report_code, mr.patient_id, mr.hospital_id,
               mr.report_title, mr.report_type, mr.file_path, mr.original_filename,
               mr.file_size_bytes, mr.mime_type, mr.upload_date, mr.document_source,
               mr.report_source, mr.processing_status, mr.detected_doc_format,
               mr.extraction_method, mr.ocr_applied, mr.notes,
               COALESCE(h.name, 'External Document') AS hospital_name,
               su.full_name AS uploaded_by_name
        FROM medical_reports mr
        LEFT JOIN hospitals h ON mr.hospital_id = h.id
        LEFT JOIN hospital_staff hs ON mr.uploaded_by_staff_id = hs.id
        LEFT JOIN users su ON hs.user_id = su.id
        WHERE mr.patient_id = %s
    """
    params = [patient_id]
    if hospital_id is not None:
        sql += " AND (mr.hospital_id = %s OR mr.document_source = 'External')"
        params.append(hospital_id)

    sql += " ORDER BY mr.upload_date DESC, mr.id DESC"
    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def get_reports_by_hospital_id(hospital_id, limit=None, search_query=None):
    """Return reports belonging to a hospital (or external docs of its primary patients)."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT mr.id, mr.report_code, mr.patient_id, mr.hospital_id,
               mr.report_title, mr.report_type, mr.original_filename,
               mr.file_size_bytes, mr.mime_type, mr.upload_date, mr.document_source,
               mr.report_source, mr.processing_status, mr.ocr_applied,
               p.patient_code, pu.full_name AS patient_name,
               su.full_name AS uploaded_by_name
        FROM medical_reports mr
        INNER JOIN patients p ON mr.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        LEFT JOIN hospital_staff hs ON mr.uploaded_by_staff_id = hs.id
        LEFT JOIN users su ON hs.user_id = su.id
        WHERE (mr.hospital_id = %s OR (mr.document_source = 'External' AND p.primary_hospital_id = %s))
    """
    params = [hospital_id, hospital_id]
    cleaned_q = (search_query or "").strip()
    if cleaned_q:
        like_term = f"%{cleaned_q}%"
        sql += (
            " AND (mr.report_code LIKE %s OR mr.report_title LIKE %s"
            " OR mr.report_type LIKE %s OR p.patient_code LIKE %s OR pu.full_name LIKE %s)"
        )
        params.extend([like_term, like_term, like_term, like_term, like_term])

    sql += " ORDER BY mr.upload_date DESC, mr.id DESC"
    if limit is not None:
        sql += " LIMIT %s"
        params.append(int(limit))

    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def count_reports_by_hospital(hospital_id):
    """Return total number of medical reports uploaded for a hospital."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM medical_reports WHERE hospital_id = %s", (hospital_id,))
    total = cursor.fetchone()[0]
    cursor.close()
    return total


def update_report_metadata(
    report_id,
    hospital_id,
    report_title,
    report_type,
    report_source,
    processing_status,
    notes=None,
):
    """Update editable metadata fields on a medical report within a hospital."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE medical_reports
            SET report_title = %s,
                report_type = %s,
                report_source = %s,
                processing_status = %s,
                notes = %s
            WHERE id = %s AND hospital_id = %s
            """,
            (
                report_title,
                report_type,
                report_source,
                processing_status,
                notes,
                report_id,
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


def update_report_processing_result(
    report_id,
    processing_status,
    detected_doc_format=None,
    extraction_method=None,
    page_count=None,
    ocr_applied=None,
    extracted_text=None,
    extracted_text_path=None,
    processing_error=None,
):
    """Update document processing status and extracted text results in MySQL."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if processing_status == "Processing":
            cursor.execute(
                """
                UPDATE medical_reports
                SET processing_status = %s,
                    processing_error = NULL
                WHERE id = %s
                """,
                (processing_status, report_id),
            )
        elif processing_status == "Completed":
            cursor.execute(
                """
                UPDATE medical_reports
                SET processing_status = %s,
                    detected_doc_format = %s,
                    extraction_method = %s,
                    page_count = %s,
                    ocr_applied = %s,
                    extracted_text = %s,
                    extracted_text_path = %s,
                    processing_error = NULL,
                    processed_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    processing_status,
                    detected_doc_format,
                    extraction_method,
                    page_count,
                    1 if ocr_applied else 0,
                    extracted_text,
                    extracted_text_path,
                    report_id,
                ),
            )
        else:
            cursor.execute(
                """
                UPDATE medical_reports
                SET processing_status = %s,
                    processing_error = %s,
                    processed_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (processing_status, processing_error, report_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_upcoming_appointments(hospital_id=None, patient_id=None, limit=10):
    """Fetch upcoming scheduled or rescheduled appointments."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT a.id, a.appointment_code, a.patient_id, a.hospital_id,
               a.doctor_name, a.appointment_date, a.appointment_day, a.appointment_time,
               a.department, a.reason, a.status,
               p.patient_code, pu.full_name AS patient_name,
               h.name AS hospital_name,
               su.full_name AS staff_name
        FROM appointments a
        INNER JOIN patients p ON a.patient_id = p.id
        INNER JOIN users pu ON p.user_id = pu.id
        INNER JOIN hospitals h ON a.hospital_id = h.id
        LEFT JOIN hospital_staff hs ON a.staff_id = hs.id
        LEFT JOIN users su ON hs.user_id = su.id
        WHERE a.status IN ('Scheduled', 'Rescheduled') AND a.appointment_date >= NOW()
    """
    params = []
    if hospital_id is not None:
        sql += " AND a.hospital_id = %s"
        params.append(hospital_id)
    if patient_id is not None:
        sql += " AND a.patient_id = %s"
        params.append(patient_id)

    sql += " ORDER BY a.appointment_date ASC LIMIT %s"
    params.append(int(limit))
    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def create_appointment(patient_id, hospital_id, staff_id, appointment_date, department, reason):
    """Schedule a new upcoming appointment."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO appointments (patient_id, hospital_id, staff_id, appointment_date, department, reason, status)
            VALUES (%s, %s, %s, %s, %s, %s, 'Scheduled')
            """,
            (patient_id, hospital_id, staff_id, appointment_date, department or None, reason or None),
        )
        appt_id = cursor.lastrowid
        conn.commit()
        return appt_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def delete_report_by_id(report_id):
    """Delete a medical report record by ID (cascading entities, summaries, and Q&A history)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM medical_reports WHERE id = %s", (report_id,))
        deleted = cursor.rowcount > 0
        conn.commit()
        return deleted
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
