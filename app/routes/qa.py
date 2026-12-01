from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for
from app.models.qa_model import (
    add_qa_message,
    create_qa_session,
    get_qa_messages,
    get_qa_session_by_id,
    get_qa_sessions_for_patient,
)
from app.models.report_model import get_report_by_id, get_reports_by_patient_id
from app.services.appointment_service import answer_appointment_question, is_appointment_question
from app.services.rag_service import answer_report_question
from app.utils.auth import roles_required

qa_bp = Blueprint("qa", __name__, url_prefix="/qa")


def _get_authorized_patient_report(report_id):
    """Fetch a report and ensure it belongs to the currently authenticated patient."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if int(report["patient_id"]) != int(session.get("patient_id", -1)):
        abort(403)
    return report


@qa_bp.route("/")
@roles_required("patient")
def chat():
    """Render the RAG Report Question Answering workspace for the authenticated patient."""
    patient_id = session["patient_id"]
    all_reports = get_reports_by_patient_id(patient_id)
    processed_reports = [r for r in all_reports if r["processing_status"] == "Completed"]

    selected_report = None
    report_id_raw = (request.args.get("report_id") or "").strip()
    if report_id_raw.isdigit():
        selected_report = _get_authorized_patient_report(int(report_id_raw))
    elif processed_reports:
        selected_report = get_report_by_id(processed_reports[0]["id"])

    sessions_list = []
    active_session = None
    messages = []

    if selected_report:
        sessions_list = get_qa_sessions_for_patient(patient_id, report_id=selected_report["id"])
        session_id_raw = (request.args.get("session_id") or "").strip()
        if session_id_raw.isdigit():
            candidate = get_qa_session_by_id(int(session_id_raw))
            if not candidate or int(candidate["patient_id"]) != int(patient_id):
                abort(403)
            if int(candidate["report_id"]) == int(selected_report["id"]):
                active_session = candidate
        elif sessions_list:
            active_session = sessions_list[0]

        if active_session:
            messages = get_qa_messages(active_session["id"])

    return render_template(
        "qa/chat.html",
        processed_reports=processed_reports,
        selected_report=selected_report,
        sessions_list=sessions_list,
        active_session=active_session,
        messages=messages,
    )


@qa_bp.route("/session/new", methods=["POST"])
@roles_required("patient")
def new_session():
    """Start a fresh Q&A session for the patient's selected report."""
    patient_id = session["patient_id"]
    report_id_raw = (request.form.get("report_id") or "").strip()
    if not report_id_raw.isdigit():
        flash("Please select a report first.", "warning")
        return redirect(url_for("qa.chat"))

    report = _get_authorized_patient_report(int(report_id_raw))
    existing_count = len(get_qa_sessions_for_patient(patient_id, report_id=report["id"]))
    session_id = create_qa_session(
        patient_id=patient_id,
        report_id=report["id"],
        title=f"{report['report_title']} - Session {existing_count + 1}",
    )
    return redirect(url_for("qa.chat", report_id=report["id"], session_id=session_id))


@qa_bp.route("/ask", methods=["POST"])
@roles_required("patient")
def ask():
    """Answer a patient's question using RAG grounded strictly in their selected report."""
    patient_id = session["patient_id"]
    payload = request.get_json(silent=True) if request.is_json else request.form

    report_id_raw = str(payload.get("report_id") or "").strip()
    session_id_raw = str(payload.get("session_id") or "").strip()
    question = (payload.get("question") or "").strip()
    wants_json = request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if not report_id_raw.isdigit():
        if wants_json:
            return jsonify({"error": "Please select a valid medical report."}), 400
        flash("Please select a valid medical report.", "warning")
        return redirect(url_for("qa.chat"))

    report = _get_authorized_patient_report(int(report_id_raw))

    if not question:
        if wants_json:
            return jsonify({"error": "Please enter a question."}), 400
        flash("Please enter a question.", "warning")
        return redirect(url_for("qa.chat", report_id=report["id"]))

    qa_session = None
    if session_id_raw.isdigit():
        candidate = get_qa_session_by_id(int(session_id_raw))
        if not candidate or int(candidate["patient_id"]) != int(patient_id):
            abort(403)
        if int(candidate["report_id"]) == int(report["id"]):
            qa_session = candidate

    if not qa_session:
        existing_count = len(get_qa_sessions_for_patient(patient_id, report_id=report["id"]))
        new_sid = create_qa_session(
            patient_id=patient_id,
            report_id=report["id"],
            title=f"{report['report_title']} - Session {existing_count + 1}",
        )
        qa_session = get_qa_session_by_id(new_sid)

    history = get_qa_messages(qa_session["id"])
    if is_appointment_question(question):
        result = {
            "answer": answer_appointment_question(patient_id, question),
            "citations": [],
            "is_grounded": True,
        }
    else:
        result = answer_report_question(
            patient_id=patient_id,
            report_id=report["id"],
            question=question,
            conversation_history=history,
        )

    add_qa_message(qa_session["id"], "user", question, citations=[], is_grounded=True)
    add_qa_message(
        qa_session["id"],
        "assistant",
        result["answer"],
        citations=result["citations"],
        is_grounded=result["is_grounded"],
    )

    if wants_json:
        return jsonify(
            {
                "session_id": qa_session["id"],
                "report_id": report["id"],
                "report_code": report["report_code"],
                "question": question,
                "answer": result["answer"],
                "citations": result["citations"],
                "is_grounded": result["is_grounded"],
            }
        )

    return redirect(url_for("qa.chat", report_id=report["id"], session_id=qa_session["id"]))
