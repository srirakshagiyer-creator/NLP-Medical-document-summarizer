import re
import secrets
from datetime import datetime, timedelta
from flask import current_app
from app.models.appointment_model import (
    create_hospital_appointment_record,
    create_reminder_log,
    get_appointment_by_id,
    get_appointments_by_patient,
    get_due_active_appointments,
    get_next_upcoming_appointment_for_patient,
    get_reminder_by_key,
    skip_pending_reminders_for_appointment,
    update_appointment_record,
    update_reminder_status,
    upsert_pending_24h_reminder,
)
from app.models.user_model import get_patient_by_id
from app.models.whatsapp_model import get_whatsapp_link_by_patient_id, log_whatsapp_message
from app.services.whatsapp_client import send_template_message

VALID_APPOINTMENT_STATUSES = ("Scheduled", "Rescheduled", "Completed", "Cancelled")

APPOINTMENT_QUESTION_PATTERNS = (
    r"\bnext\s+appointment\b",
    r"\bwhen\s+is\s+my\s+appointment\b",
    r"\bupcoming\s+appointment\b",
    r"\bwho\s+is\s+my\s+doctor\b",
    r"\bwhich\s+doctor\b",
    r"\bmy\s+doctor\b",
    r"\bwhich\s+department\b",
    r"\bwhat\s+department\b",
    r"\bdepartment\s+(?:should|do)\s+i\s+visit\b",
)


def _parse_appointment_datetime(form_data):
    """Parse appointment date/time from either combined datetime-local or separate date + time."""
    combined_raw = (form_data.get("appointment_date") or "").strip()
    date_part = (form_data.get("appointment_day") or "").strip()
    time_part = (form_data.get("appointment_time") or "").strip()

    if date_part and time_part:
        return datetime.fromisoformat(f"{date_part} {time_part}")
    if combined_raw:
        return datetime.fromisoformat(combined_raw)
    raise ValueError("Appointment date and time are required.")


def build_24h_reminder_key(appointment_id, appt_dt):
    """Build deterministic unique key per appointment and scheduled timestamp."""
    if isinstance(appt_dt, datetime):
        ts_tag = appt_dt.strftime("%Y%m%d%H%M")
    else:
        ts_tag = str(appt_dt).replace("-", "").replace(":", "").replace(" ", "")[:12]
    return f"apt_{appointment_id}_24h_{ts_tag}"


def schedule_hospital_appointment(form_data, hospital_id, staff_id, require_future=True):
    """Validate inputs, create appointment, and schedule 24h WhatsApp reminder."""
    errors = {}
    patient_id_raw = str(form_data.get("patient_id") or "").strip()
    doctor_name = (form_data.get("doctor_name") or "").strip() or "Assigned Physician"
    department = (form_data.get("department") or "").strip()
    reason = (form_data.get("reason") or "").strip()

    if not patient_id_raw.isdigit() or not get_patient_by_id(int(patient_id_raw)):
        errors["patient_id"] = "Please select a valid patient."

    if len(department) < 2:
        errors["department"] = "Department is required."

    appt_dt = None
    try:
        appt_dt = _parse_appointment_datetime(form_data)
        if require_future and appt_dt <= datetime.now():
            errors["appointment_date"] = "Appointment date and time must be in the future."
    except ValueError:
        errors["appointment_date"] = "Please provide a valid appointment date and time."

    if errors:
        return False, None, errors

    created = create_hospital_appointment_record(
        patient_id=int(patient_id_raw),
        hospital_id=hospital_id,
        staff_id=staff_id,
        doctor_name=doctor_name,
        department=department,
        appointment_dt_str=appt_dt.strftime("%Y-%m-%d %H:%M:%S"),
        appointment_day_str=appt_dt.strftime("%Y-%m-%d"),
        appointment_time_str=appt_dt.strftime("%H:%M:%S"),
        reason=reason or None,
        status="Scheduled",
    )

    lead_hours = current_app.config.get("APPOINTMENT_REMINDER_HOURS", 24)
    scheduled_for = appt_dt - timedelta(hours=lead_hours)
    reminder_key = build_24h_reminder_key(created["appointment_id"], appt_dt)
    upsert_pending_24h_reminder(
        appointment_id=created["appointment_id"],
        patient_id=int(patient_id_raw),
        hospital_id=hospital_id,
        reminder_key=reminder_key,
        scheduled_for_str=scheduled_for.strftime("%Y-%m-%d %H:%M:%S"),
    )

    return True, created, {}


def _send_appointment_template_notice(appointment, reminder_type, template_name, body_params, log_text):
    """Send a template-based WhatsApp appointment reminder or schedule update notification."""
    link = get_whatsapp_link_by_patient_id(appointment["patient_id"])
    if not link or not link.get("is_verified") or not link.get("opt_in_consent"):
        return "Skipped", None, "Patient has not verified and opted in to WhatsApp."

    phone = link["phone_number"]
    lang = current_app.config.get("WHATSAPP_TEMPLATE_LANGUAGE", "en_US")
    res = send_template_message(
        to_phone=phone,
        template_name=template_name,
        language_code=lang,
        body_parameters=body_params,
    )
    status_label = (
        "Sent" if res.get("status") == "sent"
        else ("DryRun" if res.get("status") == "dry_run" else "Failed")
    )

    log_whatsapp_message(
        phone_number=phone,
        direction="outbound",
        message_type="template",
        message_body=log_text,
        patient_id=appointment["patient_id"],
        wa_message_id=res.get("wa_message_id"),
        delivery_status=res.get("status", "failed"),
        error_detail=res.get("detail"),
    )
    return status_label, res.get("wa_message_id"), res.get("detail")


def update_hospital_appointment(appointment_id, hospital_id, form_data):
    """Update an appointment, manage reminder schedule, and notify patient of schedule changes."""
    existing = get_appointment_by_id(appointment_id)
    if not existing:
        return False, 404, {"general": "Appointment not found."}
    if int(existing["hospital_id"]) != int(hospital_id):
        return False, 403, {"general": "You cannot modify appointments from another hospital."}

    errors = {}
    doctor_name = (form_data.get("doctor_name") or existing["doctor_name"]).strip()
    department = (form_data.get("department") or existing["department"] or "").strip()
    reason = (form_data.get("reason") or "").strip()
    status = (form_data.get("status") or existing["status"]).strip()

    if len(doctor_name) < 2:
        errors["doctor_name"] = "Doctor name is required."
    if len(department) < 2:
        errors["department"] = "Department is required."
    if status not in VALID_APPOINTMENT_STATUSES:
        errors["status"] = "Invalid appointment status."

    try:
        appt_dt = _parse_appointment_datetime(form_data)
    except ValueError:
        errors["appointment_date"] = "Invalid appointment date and time."
        appt_dt = None

    if errors:
        return False, 400, errors

    schedule_changed = (
        appt_dt.strftime("%Y-%m-%d %H:%M:%S") != existing["appointment_date"].strftime("%Y-%m-%d %H:%M:%S")
        or doctor_name != existing["doctor_name"]
        or department != existing["department"]
    )
    if schedule_changed and status == "Scheduled":
        status = "Rescheduled"

    update_appointment_record(
        appointment_id=appointment_id,
        hospital_id=hospital_id,
        doctor_name=doctor_name,
        department=department,
        appointment_dt_str=appt_dt.strftime("%Y-%m-%d %H:%M:%S"),
        appointment_day_str=appt_dt.strftime("%Y-%m-%d"),
        appointment_time_str=appt_dt.strftime("%H:%M:%S"),
        status=status,
        reason=reason or None,
    )

    updated_appt = get_appointment_by_id(appointment_id)

    if status in ("Cancelled", "Completed"):
        skip_pending_reminders_for_appointment(
            appointment_id,
            f"Appointment marked as {status}.",
        )
        if status == "Cancelled" and existing["status"] != "Cancelled":
            _notify_appointment_change(updated_appt, "cancellation_notice")
    else:
        lead_hours = current_app.config.get("APPOINTMENT_REMINDER_HOURS", 24)
        scheduled_for = appt_dt - timedelta(hours=lead_hours)
        reminder_key = build_24h_reminder_key(appointment_id, appt_dt)
        upsert_pending_24h_reminder(
            appointment_id=appointment_id,
            patient_id=updated_appt["patient_id"],
            hospital_id=hospital_id,
            reminder_key=reminder_key,
            scheduled_for_str=scheduled_for.strftime("%Y-%m-%d %H:%M:%S"),
        )
        if schedule_changed or status == "Rescheduled":
            _notify_appointment_change(updated_appt, "schedule_update")

    return True, 200, {}


def cancel_hospital_appointment(appointment_id, hospital_id):
    """Cancel an appointment, prevent reminders, and notify the patient if opted in."""
    existing = get_appointment_by_id(appointment_id)
    if not existing:
        return False, 404, "Appointment not found."
    if int(existing["hospital_id"]) != int(hospital_id):
        return False, 403, "Unauthorized."

    update_appointment_record(
        appointment_id=appointment_id,
        hospital_id=hospital_id,
        doctor_name=existing["doctor_name"],
        department=existing["department"],
        appointment_dt_str=existing["appointment_date"].strftime("%Y-%m-%d %H:%M:%S"),
        appointment_day_str=existing["appointment_date"].strftime("%Y-%m-%d"),
        appointment_time_str=existing["appointment_date"].strftime("%H:%M:%S"),
        status="Cancelled",
        reason=existing.get("reason"),
    )
    skip_pending_reminders_for_appointment(appointment_id, "Appointment cancelled.")
    updated_appt = get_appointment_by_id(appointment_id)
    _notify_appointment_change(updated_appt, "cancellation_notice")
    return True, 200, f"Appointment {existing['appointment_code']} cancelled."


def _notify_appointment_change(appointment, reminder_type):
    """Send WhatsApp template notification when hospital changes or cancels an appointment."""
    template_name = current_app.config.get(
        "WHATSAPP_APPOINTMENT_UPDATE_TEMPLATE_NAME", "appointment_update"
    )
    appt_dt_str = appointment["appointment_date"].strftime("%Y-%m-%d %H:%M")
    log_text = (
        f"Appointment {appointment['appointment_code']} update ({appointment['status']}): "
        f"{appointment['department']} with {appointment['doctor_name']} on {appt_dt_str} "
        f"at {appointment['hospital_name']}."
    )
    delivery_status, wa_msg_id, err_detail = _send_appointment_template_notice(
        appointment=appointment,
        reminder_type=reminder_type,
        template_name=template_name,
        body_params=[
            appointment["patient_name"],
            appointment["appointment_code"],
            appointment["status"],
            appointment["doctor_name"],
            appointment["department"],
            appt_dt_str,
        ],
        log_text=log_text,
    )
    update_key = f"apt_{appointment['id']}_{reminder_type}_{secrets.token_hex(4)}"
    create_reminder_log(
        appointment_id=appointment["id"],
        patient_id=appointment["patient_id"],
        hospital_id=appointment["hospital_id"],
        reminder_type=reminder_type,
        reminder_key=update_key,
        scheduled_for_str=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        delivery_status=delivery_status,
        wa_message_id=wa_msg_id,
        error_detail=err_detail,
    )


def dispatch_due_appointment_reminders(reference_time=None, hospital_id=None):
    """Send due 24-hour WhatsApp reminders for active appointments without duplicates."""
    now = reference_time or datetime.now()
    lead_hours = current_app.config.get("APPOINTMENT_REMINDER_HOURS", 24)
    window_end = now + timedelta(hours=lead_hours)

    due_appointments = get_due_active_appointments(
        now_str=now.strftime("%Y-%m-%d %H:%M:%S"),
        window_end_str=window_end.strftime("%Y-%m-%d %H:%M:%S"),
        hospital_id=hospital_id,
    )

    template_name = current_app.config.get("WHATSAPP_APPOINTMENT_TEMPLATE_NAME", "appointment_reminder")
    summary = {"checked": len(due_appointments), "sent": 0, "dry_run": 0, "skipped": 0, "failed": 0}

    for appt in due_appointments:
        reminder_key = build_24h_reminder_key(appt["id"], appt["appointment_date"])
        existing_rem = get_reminder_by_key(reminder_key)

        # Prevent duplicate reminders if already Sent, DryRun, Skipped, or Failed?
        # Re-attempt only if Pending; never duplicate already Sent/DryRun/Skipped reminders!
        if existing_rem and existing_rem["delivery_status"] in ("Sent", "DryRun", "Skipped"):
            continue

        if not existing_rem:
            scheduled_for = appt["appointment_date"] - timedelta(hours=lead_hours)
            upsert_pending_24h_reminder(
                appointment_id=appt["id"],
                patient_id=appt["patient_id"],
                hospital_id=appt["hospital_id"],
                reminder_key=reminder_key,
                scheduled_for_str=scheduled_for.strftime("%Y-%m-%d %H:%M:%S"),
            )
            existing_rem = get_reminder_by_key(reminder_key)

        appt_dt_str = appt["appointment_date"].strftime("%Y-%m-%d %H:%M")
        log_text = (
            f"Reminder: Upcoming appointment {appt['appointment_code']} on {appt_dt_str} "
            f"with {appt['doctor_name']} ({appt['department']}) at {appt['hospital_name']}."
        )

        delivery_status, wa_msg_id, err_detail = _send_appointment_template_notice(
            appointment=appt,
            reminder_type="24h_reminder",
            template_name=template_name,
            body_params=[
                appt["patient_name"],
                appt["hospital_name"],
                appt["doctor_name"],
                appt["department"],
                appt_dt_str,
            ],
            log_text=log_text,
        )

        update_reminder_status(
            reminder_id=existing_rem["id"],
            delivery_status=delivery_status,
            wa_message_id=wa_msg_id,
            error_detail=err_detail,
        )

        if delivery_status == "Sent":
            summary["sent"] += 1
        elif delivery_status == "DryRun":
            summary["dry_run"] += 1
        elif delivery_status == "Skipped":
            summary["skipped"] += 1
        else:
            summary["failed"] += 1

    return summary


def is_appointment_question(question):
    """Detect whether a patient's message asks about upcoming appointments, doctor, or department."""
    lower = (question or "").strip().lower()
    return any(re.search(pat, lower) for pat in APPOINTMENT_QUESTION_PATTERNS)


def answer_appointment_question(patient_id, question):
    """Answer appointment, doctor, and department questions directly from MySQL."""
    next_appt = get_next_upcoming_appointment_for_patient(patient_id)
    if not next_appt:
        return (
            "You do not have any upcoming scheduled appointments in the hospital database right now. "
            "Contact your hospital reception to schedule a consultation."
        )

    dt_str = next_appt["appointment_date"].strftime("%Y-%m-%d at %H:%M")
    return (
        f"Your next appointment ({next_appt['appointment_code']}) is scheduled for *{dt_str}* "
        f"at *{next_appt['hospital_name']}*.\n"
        f"- *Doctor:* {next_appt['doctor_name']}\n"
        f"- *Department:* {next_appt['department']}\n"
        f"- *Status:* {next_appt['status']}"
    )
