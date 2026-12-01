from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from app.models.appointment_model import (
    get_appointment_by_id,
    get_appointments_by_hospital,
    get_reminders_by_hospital,
)
from app.models.report_model import (
    count_reports_by_hospital,
    get_reports_by_hospital_id,
    get_upcoming_appointments,
)
from app.models.user_model import (
    count_patients,
    get_all_hospitals,
    get_patient_by_id,
    get_staff_by_user_id,
    search_patients,
    update_patient_details,
)
from app.services.appointment_service import (
    VALID_APPOINTMENT_STATUSES,
    cancel_hospital_appointment,
    dispatch_due_appointment_reminders,
    schedule_hospital_appointment,
    update_hospital_appointment,
)
from app.utils.auth import roles_required

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")


@staff_bp.route("/dashboard")
@roles_required("hospital_staff", "hospital_admin")
def dashboard():
    """Render the Hospital Staff portal dashboard."""
    staff_profile = get_staff_by_user_id(session["user_id"])
    if not staff_profile:
        abort(404)

    hospital_id = staff_profile["hospital_id"]
    total_patients = count_patients()
    total_reports = count_reports_by_hospital(hospital_id)
    recent_reports = get_reports_by_hospital_id(hospital_id, limit=8)
    upcoming_appointments = get_upcoming_appointments(hospital_id=hospital_id, limit=8)
    patients = search_patients()

    return render_template(
        "staff/dashboard.html",
        staff_profile=staff_profile,
        patients=patients,
        total_patients=total_patients,
        total_reports=total_reports,
        recent_reports=recent_reports,
        upcoming_appointments=upcoming_appointments,
    )


@staff_bp.route("/patients")
@roles_required("hospital_staff", "hospital_admin")
def patients():
    """Search and manage registered patients by Patient ID, code, name, email, or phone."""
    query = (request.args.get("q") or "").strip()
    scope = request.args.get("scope", "all")
    hospital_id = session.get("hospital_id") if scope == "hospital" else None

    patient_list = search_patients(query=query, hospital_id=hospital_id)
    return render_template(
        "staff/patients.html",
        patients=patient_list,
        query=query,
        scope=scope,
    )


@staff_bp.route("/patients/<int:patient_id>", methods=["GET", "POST"])
@roles_required("hospital_staff", "hospital_admin")
def patient_detail(patient_id):
    """View and update patient contact/care details."""
    patient = get_patient_by_id(patient_id)
    if not patient:
        abort(404)

    hospitals = get_all_hospitals()
    if request.method == "POST":
        phone = (request.form.get("phone") or "").strip()
        blood_group = (request.form.get("blood_group") or "").strip()
        address = (request.form.get("address") or "").strip()
        emergency_contact = (request.form.get("emergency_contact") or "").strip()
        hospital_raw = (request.form.get("primary_hospital_id") or "").strip()
        primary_hospital_id = int(hospital_raw) if hospital_raw.isdigit() else None

        update_patient_details(
            patient_id=patient_id,
            phone=phone,
            blood_group=blood_group,
            address=address,
            emergency_contact=emergency_contact,
            primary_hospital_id=primary_hospital_id,
        )
        flash("Patient details updated successfully.", "success")
        return redirect(url_for("staff.patient_detail", patient_id=patient_id))

    return render_template("staff/patient_detail.html", patient=patient, hospitals=hospitals)


@staff_bp.route("/appointments")
@roles_required("hospital_staff", "hospital_admin")
def appointments():
    """Render hospital appointment management and WhatsApp reminder tracking page."""
    hospital_id = session.get("hospital_id")
    status_filter = (request.args.get("status") or "all").strip()
    appt_list = get_appointments_by_hospital(hospital_id, status_filter=status_filter)
    patients = search_patients()
    reminders = get_reminders_by_hospital(hospital_id, limit=40)

    return render_template(
        "staff/appointments.html",
        appointments=appt_list,
        patients=patients,
        reminders=reminders,
        status_filter=status_filter,
        statuses=VALID_APPOINTMENT_STATUSES,
    )


@staff_bp.route("/appointments/create", methods=["POST"])
@roles_required("hospital_staff", "hospital_admin")
def schedule_appointment():
    """Schedule an upcoming patient appointment for the hospital and register its 24h reminder."""
    next_url = request.form.get("next") or (
        url_for("staff.appointments")
        if request.referrer and "/staff/appointments" in request.referrer
        else (
            url_for("admin.dashboard")
            if session.get("role") == "hospital_admin"
            else url_for("staff.dashboard")
        )
    )

    ok, created, errors = schedule_hospital_appointment(
        form_data=request.form.to_dict(),
        hospital_id=session.get("hospital_id"),
        staff_id=session.get("staff_id"),
    )
    if not ok:
        flash(" ".join(errors.values()), "danger")
        return redirect(next_url)

    flash(
        f"Appointment {created['appointment_code']} scheduled and 24-hour reminder queued.",
        "success",
    )
    return redirect(next_url)


@staff_bp.route("/appointments/<int:appointment_id>/edit", methods=["GET", "POST"])
@roles_required("hospital_staff", "hospital_admin")
def edit_appointment(appointment_id):
    """Update appointment schedule, doctor, department, or status and notify patient."""
    appt = get_appointment_by_id(appointment_id)
    if not appt:
        abort(404)
    if int(appt["hospital_id"]) != int(session.get("hospital_id")):
        abort(403)

    errors = {}
    if request.method == "POST":
        ok, status_code, errors = update_hospital_appointment(
            appointment_id=appointment_id,
            hospital_id=session.get("hospital_id"),
            form_data=request.form.to_dict(),
        )
        if ok:
            flash(f"Appointment {appt['appointment_code']} updated.", "success")
            return redirect(url_for("staff.appointments"))
        if status_code == 403:
            abort(403)
        flash(" ".join(errors.values()), "danger")

    return render_template(
        "staff/edit_appointment.html",
        appointment=appt,
        statuses=VALID_APPOINTMENT_STATUSES,
        errors=errors,
    )


@staff_bp.route("/appointments/<int:appointment_id>/cancel", methods=["POST"])
@roles_required("hospital_staff", "hospital_admin")
def cancel_appointment(appointment_id):
    """Cancel an appointment and prevent any pending 24h reminders."""
    ok, status_code, message = cancel_hospital_appointment(
        appointment_id=appointment_id,
        hospital_id=session.get("hospital_id"),
    )
    if not ok:
        if status_code == 404:
            abort(404)
        abort(403)
    flash(message, "info")
    return redirect(url_for("staff.appointments"))


@staff_bp.route("/appointments/reminders/dispatch", methods=["POST"])
@roles_required("hospital_staff", "hospital_admin")
def dispatch_reminders():
    """Trigger due 24-hour WhatsApp appointment reminders for this hospital."""
    summary = dispatch_due_appointment_reminders(hospital_id=session.get("hospital_id"))
    flash(
        f"Reminder run finished: checked {summary['checked']}, sent {summary['sent']}, "
        f"dry-run {summary['dry_run']}, skipped {summary['skipped']}, failed {summary['failed']}.",
        "success",
    )
    return redirect(url_for("staff.appointments"))
