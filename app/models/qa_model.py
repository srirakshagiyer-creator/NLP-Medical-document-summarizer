import json
from app.utils.db import get_db_connection


def create_qa_session(patient_id, report_id, title):
    """Create a new Q&A conversation session for a patient and report."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO qa_sessions (patient_id, report_id, title)
            VALUES (%s, %s, %s)
            """,
            (patient_id, report_id, title[:200]),
        )
        session_id = cursor.lastrowid
        conn.commit()
        return session_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_qa_session_by_id(session_id):
    """Fetch a Q&A session record by ID."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT s.id, s.patient_id, s.report_id, s.title, s.created_at, s.updated_at,
               r.report_code, r.report_title
        FROM qa_sessions s
        INNER JOIN medical_reports r ON s.report_id = r.id
        WHERE s.id = %s
        """,
        (session_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    return row


def get_qa_sessions_for_patient(patient_id, report_id=None):
    """List Q&A conversation sessions belonging to a patient."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    sql = """
        SELECT s.id, s.patient_id, s.report_id, s.title, s.created_at, s.updated_at,
               r.report_code, r.report_title
        FROM qa_sessions s
        INNER JOIN medical_reports r ON s.report_id = r.id
        WHERE s.patient_id = %s
    """
    params = [patient_id]
    if report_id is not None:
        sql += " AND s.report_id = %s"
        params.append(report_id)
    sql += " ORDER BY s.updated_at DESC, s.id DESC"
    cursor.execute(sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def add_qa_message(session_id, role, message_text, citations=None, is_grounded=True):
    """Persist a user question or assistant response inside a Q&A session."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO qa_messages (session_id, role, message_text, citations, is_grounded)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                session_id,
                role,
                message_text,
                json.dumps(citations or [], ensure_ascii=False),
                1 if is_grounded else 0,
            ),
        )
        msg_id = cursor.lastrowid
        cursor.execute(
            "UPDATE qa_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = %s",
            (session_id,),
        )
        conn.commit()
        return msg_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_qa_messages(session_id):
    """Fetch chronological messages for a Q&A session."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT id, session_id, role, message_text, citations, is_grounded, created_at
        FROM qa_messages
        WHERE session_id = %s
        ORDER BY id ASC
        """,
        (session_id,),
    )
    rows = cursor.fetchall()
    cursor.close()
    for row in rows:
        try:
            row["citations"] = json.loads(row["citations"]) if row.get("citations") else []
        except (TypeError, ValueError):
            row["citations"] = []
    return rows
