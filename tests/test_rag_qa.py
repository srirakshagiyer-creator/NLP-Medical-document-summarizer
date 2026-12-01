import io
import secrets
import fitz
import pytest
from app import create_app
from app.models.qa_model import get_qa_messages, get_qa_sessions_for_patient
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.chunking_service import chunk_report_document
from app.services.rag_service import delete_report_chunks, retrieve_relevant_chunks
from app.services.report_service import resolve_safe_report_path
from app.utils.db import get_db_connection


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _make_multipage_pdf(pages_lines):
    doc = fitz.open()
    for lines in pages_lines:
        page = doc.new_page()
        y = 60
        for line in lines:
            page.insert_text((60, y), line, fontsize=11)
            y += 18
    data = doc.tobytes()
    doc.close()
    return data


def _register_patient(app, client, full_name, email, password):
    client.post(
        "/auth/register",
        data={
            "full_name": full_name,
            "email": email,
            "phone": "+1-555-6060",
            "date_of_birth": "1989-02-14",
            "gender": "Female",
            "password": password,
            "confirm_password": password,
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
            # Also remove companion _pages.json if present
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


def test_rag_chunking_multiturn_qa_grounding_and_isolation(app, client):
    """Verify chunking metadata, ChromaDB retrieval, multi-turn Q&A, unsupported handling, and patient isolation."""
    tag = secrets.token_hex(4)
    pat_a_email = f"rag.pata.{tag}@example.org"
    pat_b_email = f"rag.patb.{tag}@example.org"
    pw = f"RagPass!{tag}"
    report_ids = []
    rel_paths = []

    try:
        patient_a = _register_patient(app, client, "RAG Patient A", pat_a_email, pw)
        patient_b = _register_patient(app, client, "RAG Patient B", pat_b_email, pw)

        # Patient A logs in and uploads a 2-page medical report
        client.post("/auth/login", data={"email": pat_a_email, "password": pw})

        pdf_a = _make_multipage_pdf([
            [
                "PAGE 1: HEMATOLOGY & LIPID REPORT",
                "Hemoglobin: 11.4 g/dL (Reference Range: 12.0 - 15.5 g/dL)",
                "Total Cholesterol: 228 mg/dL (< 200 mg/dL)",
                "Diagnosis history note: Hyperlipidemia noted in prior visit.",
            ],
            [
                "PAGE 2: METABOLIC PANEL & MEDICATIONS",
                "Fasting Glucose: 142 mg/dL (Reference Range: 70 - 99 mg/dL)",
                "Current Medication: Atorvastatin 20 mg once daily.",
                "Observation: Elevated fasting glucose; repeat test recommended in 3 months.",
            ],
        ])

        up_resp = client.post(
            "/patient/upload",
            data={
                "report_title": "Comprehensive Lab Panel",
                "report_type": "Lab Report",
                "report_source": "External Laboratory",
                "report_file": (io.BytesIO(pdf_a), "comp_lab.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert up_resp.status_code == 302

        with app.app_context():
            a_reports = get_reports_by_patient_id(patient_a["id"])
            assert len(a_reports) == 1
            rpt_a = get_report_by_id(a_reports[0]["id"])
            report_ids.append(rpt_a["id"])
            rel_paths.extend([rpt_a["file_path"], rpt_a["extracted_text_path"]])

            # 1. Verify chunk metadata preserves patient_id, report_id, document_source, and page_number
            chunks = chunk_report_document(rpt_a, chunk_size=250, overlap=40)
            assert len(chunks) >= 2
            pages_seen = {c["metadata"]["page_number"] for c in chunks}
            assert pages_seen == {1, 2}
            for c in chunks:
                assert c["metadata"]["patient_id"] == patient_a["id"]
                assert c["metadata"]["report_id"] == rpt_a["id"]
                assert c["metadata"]["document_source"] == "External"

            # 2. Verify semantic retrieval returns relevant chunks for Patient A
            retrieved = retrieve_relevant_chunks(
                patient_id=patient_a["id"],
                report_id=rpt_a["id"],
                query_text="What is my Fasting Glucose level?",
            )
            assert len(retrieved) > 0
            assert any("142" in item["text"] for item in retrieved)

            # 3. Verify Patient B retrieval against Patient A's report returns NO chunks
            cross_patient = retrieve_relevant_chunks(
                patient_id=patient_b["id"],
                report_id=rpt_a["id"],
                query_text="Hemoglobin",
            )
            assert cross_patient == []

        # 4. Ask Question 1 (test value) via JSON endpoint
        q1 = client.post(
            "/qa/ask",
            json={"report_id": rpt_a["id"], "question": "What is my Hemoglobin level?"},
        )
        assert q1.status_code == 200
        d1 = q1.get_json()
        assert d1["is_grounded"] is True
        assert "11.4" in d1["answer"]
        assert "below reference range" in d1["answer"].lower()
        assert any(c["page_number"] == 1 for c in d1["citations"])
        session_id = d1["session_id"]

        # 5. Ask Question 2 (medical term) in the SAME session
        q2 = client.post(
            "/qa/ask",
            json={
                "report_id": rpt_a["id"],
                "session_id": session_id,
                "question": "What does Hyperlipidemia mean?",
            },
        )
        assert q2.status_code == 200
        d2 = q2.get_json()
        assert d2["session_id"] == session_id
        assert d2["is_grounded"] is True
        assert "lipid" in d2["answer"].lower() or "cholesterol" in d2["answer"].lower()

        # 6. Ask Question 3 (page 2 test value + follow-up) in the SAME session
        q3 = client.post(
            "/qa/ask",
            json={
                "report_id": rpt_a["id"],
                "session_id": session_id,
                "question": "What is my Fasting Glucose?",
            },
        )
        assert q3.status_code == 200
        d3 = q3.get_json()
        assert "142" in d3["answer"]
        assert any(c["page_number"] == 2 for c in d3["citations"])

        q4 = client.post(
            "/qa/ask",
            json={
                "report_id": rpt_a["id"],
                "session_id": session_id,
                "question": "Is it within the reference range?",
            },
        )
        assert q4.status_code == 200
        d4 = q4.get_json()
        assert d4["is_grounded"] is True
        assert "above reference range" in d4["answer"].lower()

        # 7. Ask an unsupported question not in the report
        q5 = client.post(
            "/qa/ask",
            json={
                "report_id": rpt_a["id"],
                "session_id": session_id,
                "question": "What did my brain MRI scan show?",
            },
        )
        assert q5.status_code == 200
        d5 = q5.get_json()
        assert d5["is_grounded"] is False
        assert "does not contain sufficient information" in d5["answer"].lower()

        # 8. Ask medication change advice -> safe refusal
        q6 = client.post(
            "/qa/ask",
            json={
                "report_id": rpt_a["id"],
                "session_id": session_id,
                "question": "Should I stop taking Atorvastatin?",
            },
        )
        assert q6.status_code == 200
        d6 = q6.get_json()
        assert "cannot provide medical diagnoses or recommend" in d6["answer"].lower()

        # Verify multi-turn history saved in MySQL
        with app.app_context():
            sessions = get_qa_sessions_for_patient(patient_a["id"], report_id=rpt_a["id"])
            assert len(sessions) == 1
            msgs = get_qa_messages(session_id)
            assert len(msgs) == 12  # 6 user + 6 assistant turns

        # Verify /qa/ page renders conversation history
        chat_page = client.get(f"/qa/?report_id={rpt_a['id']}&session_id={session_id}")
        assert chat_page.status_code == 200
        assert b"Comprehensive Lab Panel" in chat_page.data
        assert b"What is my Hemoglobin level?" in chat_page.data

        client.post("/auth/logout")

        # 9. Patient B CANNOT access Patient A's report Q&A or session
        client.post("/auth/login", data={"email": pat_b_email, "password": pw})
        assert client.get(f"/qa/?report_id={rpt_a['id']}").status_code == 403
        assert (
            client.post(
                "/qa/ask",
                json={"report_id": rpt_a["id"], "question": "What is my Hemoglobin level?"},
            ).status_code
            == 403
        )
    finally:
        _cleanup(app, [pat_a_email, pat_b_email], report_ids, rel_paths)
