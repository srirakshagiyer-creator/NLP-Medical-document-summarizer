from flask import Blueprint, Response, abort, flash, redirect, render_template, request, send_file, session, url_for
from app.models.report_model import (
    get_report_by_id,
    get_reports_by_hospital_id,
    get_reports_by_patient_id,
)
from app.models.user_model import get_patient_by_id, search_patients
from app.services.document_processor import process_medical_report
from app.services.report_service import (
    DOCUMENT_SOURCES,
    PROCESSING_STATUSES,
    REPORT_SOURCES,
    REPORT_TYPES,
    edit_report_metadata,
    resolve_safe_report_path,
    upload_medical_report,
)
from app.services.summarizer_service import get_report_analysis, summarize_and_store_report
from app.services.rag_service import index_report_chunks
from app.services.whatsapp_service import send_report_to_patient_whatsapp
from app.utils.auth import login_required, roles_required

report_bp = Blueprint("reports", __name__, url_prefix="/reports")


def _can_access_report(report):
    """Check whether the current session user is authorized to view/download a report."""
    role = session.get("role")
    if role == "patient":
        return report["patient_id"] == session.get("patient_id")
    if role in ("hospital_staff", "hospital_admin"):
        staff_hospital_id = session.get("hospital_id")
        return (
            report["hospital_id"] == staff_hospital_id
            or (
                report.get("document_source") == "External"
                and report.get("patient_primary_hospital_id") == staff_hospital_id
            )
        )
    return False


@report_bp.route("/")
@roles_required("hospital_staff", "hospital_admin")
def index():
    """List medical reports uploaded at the staff member's hospital."""
    query = (request.args.get("q") or "").strip()
    hospital_id = session.get("hospital_id")
    reports = get_reports_by_hospital_id(hospital_id, search_query=query)
    return render_template("reports/index.html", reports=reports, query=query)


@report_bp.route("/upload", methods=["GET", "POST"])
@roles_required("hospital_staff", "hospital_admin")
def upload():
    """Upload a PDF or medical report image and assign it to a patient."""
    hospital_id = session.get("hospital_id")
    staff_id = session.get("staff_id")
    patients = search_patients()
    selected_patient_id = request.args.get("patient_id", "")
    errors = {}
    form_data = {"patient_id": selected_patient_id}

    if request.method == "POST":
        form_data = request.form.to_dict()
        file_storage = request.files.get("report_file")
        ok, created, errors = upload_medical_report(
            form_data=form_data,
            file_storage=file_storage,
            hospital_id=hospital_id,
            staff_id=staff_id,
        )
        if ok:
            proc_ok, proc_result = process_medical_report(created["report_id"])
            if proc_ok:
                summarize_and_store_report(created["report_id"])
                index_report_chunks(created["report_id"])
                flash(
                    f"Medical report {created['report_code']} uploaded, processed ({proc_result['extraction_method']}), and summarized.",
                    "success",
                )
            else:
                flash(
                    f"Medical report {created['report_code']} uploaded, but document processing failed: {proc_result.get('error')}",
                    "warning",
                )
            return redirect(url_for("reports.detail", report_id=created["report_id"]))
        flash("Report upload failed. Please check the errors below.", "danger")

    return render_template(
        "reports/upload.html",
        patients=patients,
        report_types=REPORT_TYPES,
        document_sources=DOCUMENT_SOURCES,
        report_sources=REPORT_SOURCES,
        errors=errors,
        form_data=form_data,
    )


@report_bp.route("/patient/<int:patient_id>")
@roles_required("hospital_staff", "hospital_admin")
def patient_history(patient_id):
    """Display report history for a specific patient within the hospital."""
    patient = get_patient_by_id(patient_id)
    if not patient:
        abort(404)

    hospital_id = session.get("hospital_id")
    reports = get_reports_by_patient_id(patient_id, hospital_id=hospital_id)
    return render_template(
        "reports/patient_history.html",
        patient=patient,
        reports=reports,
    )


@report_bp.route("/<int:report_id>")
@login_required
def detail(report_id):
    """View metadata and preview for a single medical report."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    is_pdf = report["mime_type"] == "application/pdf"
    is_image = report["mime_type"].startswith("image/")
    summary, grouped_entities = get_report_analysis(report_id)
    if report["processing_status"] == "Completed" and summary is None:
        ok, _ = summarize_and_store_report(report_id)
        if ok:
            summary, grouped_entities = get_report_analysis(report_id)

    return render_template(
        "reports/detail.html",
        report=report,
        is_pdf=is_pdf,
        is_image=is_image,
        summary=summary,
        grouped_entities=grouped_entities,
    )


@report_bp.route("/<int:report_id>/download")
@login_required
def download(report_id):
    """Securely stream or download an uploaded medical report file."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    file_path = resolve_safe_report_path(report["file_path"])
    if not file_path or not file_path.is_file():
        abort(404)

    inline = request.args.get("inline") == "1"
    return send_file(
        file_path,
        mimetype=report["mime_type"],
        as_attachment=not inline,
        download_name=report["original_filename"],
    )


@report_bp.route("/<int:report_id>/extracted-text")
@login_required
def extracted_text(report_id):
    """Serve extracted text securely only to the authorized patient or medical staff."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    text_content = report.get("extracted_text") or ""
    if not text_content and report.get("extracted_text_path"):
        safe_txt = resolve_safe_report_path(report["extracted_text_path"])
        if safe_txt and safe_txt.is_file():
            text_content = safe_txt.read_text(encoding="utf-8")

    return Response(
        text_content,
        mimetype="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'inline; filename="{report["report_code"]}.txt"'},
    )


@report_bp.route("/<int:report_id>/process", methods=["POST"])
@login_required
def process(report_id):
    """Trigger or retry document text extraction / OCR for an authorized report."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    proc_ok, proc_result = process_medical_report(report_id)
    if proc_ok:
        summarize_and_store_report(report_id)
        index_report_chunks(report_id)
        flash(
            f"Document processing and medical summarization completed ({proc_result['detected_doc_format']}, {proc_result['extraction_method']}).",
            "success",
        )
    else:
        flash(f"Document processing failed: {proc_result.get('error')}", "danger")
    return redirect(url_for("reports.detail", report_id=report_id))


@report_bp.route("/<int:report_id>/summary")
@login_required
def summary(report_id):
    """Display extracted medical entities and patient-friendly summary for a processed report."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    report_summary, grouped_entities = get_report_analysis(report_id)
    if report["processing_status"] == "Completed" and report_summary is None:
        ok, _ = summarize_and_store_report(report_id)
        if ok:
            report_summary, grouped_entities = get_report_analysis(report_id)

    return render_template(
        "reports/summary.html",
        report=report,
        summary=report_summary,
        grouped_entities=grouped_entities,
    )


@report_bp.route("/<int:report_id>/summarize", methods=["POST"])
@login_required
def summarize(report_id):
    """Run or refresh Medical NER and summarization for a processed report."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if not _can_access_report(report):
        abort(403)

    ok, result = summarize_and_store_report(report_id)
    if ok:
        flash(
            f"Medical NLP summary updated ({result['entity_count']} entities, {result['test_count']} lab measurements).",
            "success",
        )
    else:
        flash(result.get("error", "Unable to generate medical summary."), "warning")
    return redirect(url_for("reports.summary", report_id=report_id))


@report_bp.route("/<int:report_id>/send-whatsapp", methods=["POST"])
@roles_required("hospital_staff", "hospital_admin")
def send_whatsapp(report_id):
    """Allow authorized hospital staff to send a medical report notification & file via WhatsApp."""
    ok, status_code, message = send_report_to_patient_whatsapp(
        report_id=report_id,
        staff_hospital_id=session.get("hospital_id"),
    )
    if not ok:
        if status_code == 404:
            abort(404)
        if status_code == 403:
            abort(403)
        flash(message, "warning")
    else:
        flash(message, "success")
    return redirect(url_for("reports.detail", report_id=report_id))


@report_bp.route("/<int:report_id>/edit", methods=["GET", "POST"])
@roles_required("hospital_staff", "hospital_admin")
def edit(report_id):
    """Allow authorized hospital staff to update report metadata."""
    report = get_report_by_id(report_id)
    if not report:
        abort(404)
    if report["hospital_id"] != session.get("hospital_id"):
        abort(403)

    errors = {}
    form_data = {
        "report_title": report["report_title"],
        "report_type": report["report_type"],
        "report_source": report["report_source"],
        "processing_status": report["processing_status"],
        "notes": report["notes"] or "",
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        ok, errors = edit_report_metadata(
            report_id=report_id,
            hospital_id=session.get("hospital_id"),
            form_data=form_data,
        )
        if ok:
            flash("Report metadata updated successfully.", "success")
            return redirect(url_for("reports.detail", report_id=report_id))
        flash("Please fix the validation errors below.", "danger")

    return render_template(
        "reports/edit.html",
        report=report,
        report_types=REPORT_TYPES,
        report_sources=REPORT_SOURCES,
        processing_statuses=PROCESSING_STATUSES,
        errors=errors,
        form_data=form_data,
    )
