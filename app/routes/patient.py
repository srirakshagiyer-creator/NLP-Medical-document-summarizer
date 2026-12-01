from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from app.models.appointment_model import get_appointment_by_id, get_appointments_by_patient
from app.models.report_model import get_reports_by_patient_id, get_upcoming_appointments
from app.models.user_model import get_patient_by_id, get_patient_by_user_id
from app.models.whatsapp_model import (
    delete_whatsapp_link,
    get_whatsapp_logs_for_patient,
    get_whatsapp_link_by_patient_id,
)
from app.services.document_processor import process_medical_report
from app.services.rag_service import index_report_chunks
from app.services.report_service import (
    REPORT_SOURCES,
    REPORT_TYPES,
    delete_external_patient_report,
    upload_external_patient_document,
)
from app.services.summarizer_service import summarize_and_store_report
from app.services.whatsapp_service import request_whatsapp_link, verify_whatsapp_otp
from app.utils.auth import roles_required

patient_bp = Blueprint("patient", __name__, url_prefix="/patient")


@patient_bp.route("/dashboard")
@roles_required("patient")
def dashboard():
    """Render the authenticated patient's dashboard with profile, reports, and appointments."""
    patient = get_patient_by_user_id(session["user_id"])
    if not patient:
        abort(404)

    all_reports = get_reports_by_patient_id(patient["id"])
    hospital_reports = [r for r in all_reports if r.get("document_source") == "Hospital"]
    external_reports = [r for r in all_reports if r.get("document_source") == "External"]
    recent_processed = [r for r in all_reports if r.get("processing_status") == "Completed"][:5]
    appointments = get_upcoming_appointments(patient_id=patient["id"], limit=6)

    return render_template(
        "patient/dashboard.html",
        patient=patient,
        reports=all_reports[:6],
        hospital_reports=hospital_reports,
        external_reports=external_reports,
        recent_processed=recent_processed,
        total_reports=len(all_reports),
        appointments=appointments,
        retention_policy_note=current_app.config.get("RETENTION_POLICY_NOTE", ""),
    )


@patient_bp.route("/profile/<int:patient_id>")
@roles_required("patient")
def profile(patient_id):
    """Render a patient's profile, strictly restricted to the owning patient."""
    if patient_id != session.get("patient_id"):
        abort(403)

    patient = get_patient_by_id(patient_id)
    if not patient or patient["user_id"] != session.get("user_id"):
        abort(403)

    return render_template("patient/profile.html", patient=patient)


@patient_bp.route("/reports")
@roles_required("patient")
def reports():
    """Render the logged-in patient's own medical report history with source filtering."""
    patient = get_patient_by_user_id(session["user_id"])
    if not patient:
        abort(404)

    source_filter = (request.args.get("source") or "all").strip()
    all_reports = get_reports_by_patient_id(patient["id"])

    if source_filter in ("Hospital", "External"):
        filtered = [r for r in all_reports if r.get("document_source") == source_filter]
    else:
        source_filter = "all"
        filtered = all_reports

    return render_template(
        "patient/reports.html",
        patient=patient,
        reports=filtered,
        source_filter=source_filter,
        total_count=len(all_reports),
        hospital_count=sum(1 for r in all_reports if r.get("document_source") == "Hospital"),
        external_count=sum(1 for r in all_reports if r.get("document_source") == "External"),
        retention_policy_note=current_app.config.get("RETENTION_POLICY_NOTE", ""),
    )


@patient_bp.route("/upload", methods=["GET", "POST"])
@roles_required("patient")
def upload_external():
    """Allow an authenticated patient to upload an external medical document."""
    patient = get_patient_by_user_id(session["user_id"])
    if not patient:
        abort(404)

    external_sources = ["Patient External Upload", "External Laboratory", "Other Hospital"]
    errors = {}
    form_data = {"report_source": "Patient External Upload"}
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if request.method == "POST":
        form_data = request.form.to_dict()
        file_storage = request.files.get("report_file")
        ok, created, errors = upload_external_patient_document(
            form_data=form_data,
            file_storage=file_storage,
            patient=patient,
        )
        if ok:
            proc_ok, proc_result = process_medical_report(created["report_id"])
            if proc_ok:
                summarize_and_store_report(created["report_id"])
                index_report_chunks(created["report_id"])
                msg = (
                    f"External document {created['report_code']} uploaded, processed "
                    f"({proc_result['extraction_method']}), and summarized."
                )
                if wants_json:
                    return jsonify(
                        {
                            "success": True,
                            "report_id": created["report_id"],
                            "report_code": created["report_code"],
                            "processing_status": "Completed",
                            "message": msg,
                            "redirect_url": url_for("reports.summary", report_id=created["report_id"]),
                        }
                    )
                flash(msg, "success")
            else:
                msg = (
                    f"External document {created['report_code']} uploaded, but processing failed: "
                    f"{proc_result.get('error')}"
                )
                if wants_json:
                    return jsonify(
                        {
                            "success": True,
                            "report_id": created["report_id"],
                            "report_code": created["report_code"],
                            "processing_status": "Failed",
                            "message": msg,
                            "redirect_url": url_for("reports.detail", report_id=created["report_id"]),
                        }
                    )
                flash(msg, "warning")
            return redirect(url_for("reports.summary", report_id=created["report_id"]))

        if wants_json:
            return jsonify({"success": False, "errors": errors}), 400
        flash("Document upload failed. Please review the highlighted fields.", "danger")

    return render_template(
        "patient/upload.html",
        patient=patient,
        report_types=REPORT_TYPES,
        report_sources=external_sources if all(s in REPORT_SOURCES for s in external_sources) else REPORT_SOURCES,
        errors=errors,
        form_data=form_data,
    )


@patient_bp.route("/reports/<int:patient_id>")
@roles_required("patient")
def reports_for_patient(patient_id):
    """Render a patient's report history only if it matches the authenticated patient."""
    if patient_id != session.get("patient_id"):
        abort(403)

    patient = get_patient_by_id(patient_id)
    if not patient or patient["user_id"] != session.get("user_id"):
        abort(403)

    all_reports = get_reports_by_patient_id(patient["id"])
    return render_template(
        "patient/reports.html",
        patient=patient,
        reports=all_reports,
        source_filter="all",
        total_count=len(all_reports),
        hospital_count=sum(1 for r in all_reports if r.get("document_source") == "Hospital"),
        external_count=sum(1 for r in all_reports if r.get("document_source") == "External"),
        retention_policy_note=current_app.config.get("RETENTION_POLICY_NOTE", ""),
    )


@patient_bp.route("/reports/<int:report_id>/delete", methods=["POST"])
@roles_required("patient")
def delete_external_report(report_id):
    """Delete an authenticated patient's external document under retention policy."""
    ok, status_code, message = delete_external_patient_report(
        report_id=report_id,
        patient_id=session.get("patient_id"),
    )
    if not ok:
        if status_code == 404:
            abort(404)
        flash(message, "danger")
        abort(403)

    flash(message, "success")
    return redirect(url_for("patient.reports", source="External"))


@patient_bp.route("/whatsapp")
@roles_required("patient")
def whatsapp_settings():
    """Render WhatsApp linking, consent, verification, and message history page."""
    patient = get_patient_by_user_id(session["user_id"])
    if not patient:
        abort(404)

    link = get_whatsapp_link_by_patient_id(patient["id"])
    logs = get_whatsapp_logs_for_patient(patient["id"])
    return render_template("patient/whatsapp.html", patient=patient, link=link, logs=logs)


@patient_bp.route("/whatsapp/link", methods=["POST"])
@roles_required("patient")
def whatsapp_link():
    """Initiate WhatsApp number linking with opt-in consent and OTP verification."""
    patient_id = session["patient_id"]
    raw_phone = request.form.get("phone_number") or ""
    opt_in = request.form.get("opt_in_consent") in ("1", "true", "on", "yes")

    ok, info, err = request_whatsapp_link(patient_id, raw_phone, opt_in)
    if not ok:
        flash(err, "danger")
        return redirect(url_for("patient.whatsapp_settings"))

    if info["send_result"].get("status") == "dry_run" and current_app.config.get("DEBUG"):
        flash(
            f"Verification code generated for +{info['phone_number']} (dev mode code: {info['otp_code']}).",
            "info",
        )
    else:
        flash(f"Verification code sent to WhatsApp +{info['phone_number']}.", "success")
    return redirect(url_for("patient.whatsapp_settings"))


@patient_bp.route("/whatsapp/verify", methods=["POST"])
@roles_required("patient")
def whatsapp_verify():
    """Verify the 6-digit OTP to activate the patient's WhatsApp link."""
    otp_code = request.form.get("otp_code") or ""
    ok, message = verify_whatsapp_otp(otp_code, patient_id=session["patient_id"])
    flash(message, "success" if ok else "danger")
    return redirect(url_for("patient.whatsapp_settings"))


@patient_bp.route("/whatsapp/unlink", methods=["POST"])
@roles_required("patient")
def whatsapp_unlink():
    """Unlink WhatsApp number and revoke patient messaging consent."""
    delete_whatsapp_link(session["patient_id"])
    flash("WhatsApp number unlinked and messaging consent revoked.", "info")
    return redirect(url_for("patient.whatsapp_settings"))


@patient_bp.route("/appointments")
@roles_required("patient")
def appointments():
    """Render the authenticated patient's upcoming and past consultations."""
    patient = get_patient_by_user_id(session["user_id"])
    if not patient:
        abort(404)

    upcoming = get_appointments_by_patient(patient["id"], include_past=False)
    all_appts = get_appointments_by_patient(patient["id"], include_past=True)
    return render_template(
        "patient/appointments.html",
        patient=patient,
        upcoming_appointments=upcoming,
        all_appointments=all_appts,
    )


@patient_bp.route("/appointments/<int:appointment_id>")
@roles_required("patient")
def appointment_detail(appointment_id):
    """Fetch a single appointment detail only if it belongs to the authenticated patient."""
    appt = get_appointment_by_id(appointment_id)
    if not appt:
        abort(404)
    if int(appt["patient_id"]) != int(session.get("patient_id", -1)):
        abort(403)
    return render_template("patient/appointment_detail.html", appointment=appt)
