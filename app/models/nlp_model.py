import json
from app.utils.db import get_db_connection


def save_medical_entities(report_id, entities):
    """Replace and store extracted medical entities for a report in MySQL."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM medical_entities WHERE report_id = %s", (report_id,))
        for ent in entities:
            cursor.execute(
                """
                INSERT INTO medical_entities (
                    report_id, entity_type, entity_text, normalized_value,
                    reference_range, range_status, source_context
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    report_id,
                    ent["entity_type"],
                    ent["entity_text"][:255],
                    (ent.get("normalized_value") or "")[:255] or None,
                    (ent.get("reference_range") or "")[:120] or None,
                    ent.get("range_status", "Not available"),
                    ent.get("source_context"),
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_medical_entities_by_report_id(report_id):
    """Fetch all extracted medical entities for a report."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT id, report_id, entity_type, entity_text, normalized_value,
               reference_range, range_status, source_context, created_at
        FROM medical_entities
        WHERE report_id = %s
        ORDER BY entity_type ASC, id ASC
        """,
        (report_id,),
    )
    rows = cursor.fetchall()
    cursor.close()
    return rows


def save_report_summary(report_id, summary_data):
    """Insert or update a structured patient-friendly summary for a report."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO report_summaries (
                report_id, report_type, main_findings, important_test_values,
                medical_terms_explained, important_observations, suggested_questions,
                patient_friendly_overview, summarizer_engine, is_incomplete_report, disclaimer
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                report_type = VALUES(report_type),
                main_findings = VALUES(main_findings),
                important_test_values = VALUES(important_test_values),
                medical_terms_explained = VALUES(medical_terms_explained),
                important_observations = VALUES(important_observations),
                suggested_questions = VALUES(suggested_questions),
                patient_friendly_overview = VALUES(patient_friendly_overview),
                summarizer_engine = VALUES(summarizer_engine),
                is_incomplete_report = VALUES(is_incomplete_report),
                disclaimer = VALUES(disclaimer)
            """,
            (
                report_id,
                summary_data["report_type"][:100],
                json.dumps(summary_data["main_findings"], ensure_ascii=False),
                json.dumps(summary_data["important_test_values"], ensure_ascii=False),
                json.dumps(summary_data["medical_terms_explained"], ensure_ascii=False),
                json.dumps(summary_data["important_observations"], ensure_ascii=False),
                json.dumps(summary_data["suggested_questions"], ensure_ascii=False),
                summary_data["patient_friendly_overview"],
                summary_data.get("summarizer_engine", "structured_clinical_nlp"),
                1 if summary_data.get("is_incomplete_report") else 0,
                summary_data["disclaimer"],
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_report_summary_by_report_id(report_id):
    """Fetch and deserialize a report summary record from MySQL."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT id, report_id, report_type, main_findings, important_test_values,
               medical_terms_explained, important_observations, suggested_questions,
               patient_friendly_overview, summarizer_engine, is_incomplete_report,
               disclaimer, created_at, updated_at
        FROM report_summaries
        WHERE report_id = %s
        """,
        (report_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    if not row:
        return None

    for json_field in (
        "main_findings",
        "important_test_values",
        "medical_terms_explained",
        "important_observations",
        "suggested_questions",
    ):
        raw_val = row.get(json_field)
        try:
            row[json_field] = json.loads(raw_val) if raw_val else []
        except (TypeError, ValueError):
            row[json_field] = []

    return row
