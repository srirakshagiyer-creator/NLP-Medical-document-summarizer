import io
import secrets
from datetime import datetime, timedelta
from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.security import check_password_hash, generate_password_hash
from app.models.qa_model import add_qa_message, create_qa_session, get_qa_messages
from app.models.report_model import (
    get_report_by_id,
    get_reports_by_patient_id,
    get_upcoming_appointments,
)
from app.models.user_model import get_patient_by_id
from app.models.whatsapp_model import (
    get_whatsapp_link_by_patient_id,
    get_whatsapp_link_by_phone,
    log_whatsapp_message,
    mark_whatsapp_verified,
    normalize_phone_number,
    set_active_whatsapp_report,
    update_whatsapp_message_status,
    upsert_whatsapp_link_request,
)
from app.services.document_processor import process_medical_report
from app.services.appointment_service import answer_appointment_question, is_appointment_question
from app.services.rag_service import answer_report_question, index_report_chunks
from app.services.report_service import resolve_safe_report_path, upload_external_patient_document
from app.services.summarizer_service import get_report_analysis, summarize_and_store_report
from app.services.whatsapp_client import (
    download_media,
    send_template_message,
    send_text_message,
    upload_and_send_document,
)

MIME_EXTENSION_GUESS = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/tiff": "tiff",
    "image/bmp": "bmp",
}


def _send_and_log_text(phone_number, body_text, patient_id=None, report_id=None, msg_type="text"):
    result = send_text_message(phone_number, body_text)
    log_whatsapp_message(
        phone_number=phone_number,
        direction="outbound",
        message_type=msg_type,
        message_body=body_text,
        patient_id=patient_id,
        wa_message_id=result.get("wa_message_id"),
        report_id=report_id,
        delivery_status=result.get("status", "failed"),
        error_detail=result.get("detail"),
    )
    return result


def request_whatsapp_link(patient_id, raw_phone, opt_in_consent):
    """Create/update a patient's WhatsApp link request, store hashed OTP, and send OTP."""
    if not opt_in_consent:
        return False, None, "You must grant WhatsApp opt-in consent to link your number."

    normalized = normalize_phone_number(raw_phone)
    if not normalized:
        return False, None, "Please enter a valid WhatsApp phone number with country code (8-15 digits)."

    existing_other = get_whatsapp_link_by_phone(normalized)
    if existing_other and int(existing_other["patient_id"]) != int(patient_id):
        return False, None, "This WhatsApp number is already linked to another patient account."

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    code_hash = generate_password_hash(otp_code)
    expires_at = datetime.now() + timedelta(minutes=15)

    upsert_whatsapp_link_request(
        patient_id=patient_id,
        phone_number=normalized,
        opt_in_consent=True,
        code_hash=code_hash,
        expires_at=expires_at.strftime("%Y-%m-%d %H:%M:%S"),
    )

    msg = (
        f"MediDoc AI Verification Code: {otp_code}\n"
        "Enter this code on your patient portal or reply 'VERIFY "
        f"{otp_code}' here within 15 minutes to confirm your WhatsApp link."
    )
    send_res = send_text_message(normalized, msg)
    log_whatsapp_message(
        phone_number=normalized,
        direction="outbound",
        message_type="system",
        message_body="Sent 6-digit WhatsApp verification OTP (redacted from logs)",
        patient_id=patient_id,
        wa_message_id=send_res.get("wa_message_id"),
        delivery_status=send_res.get("status", "failed"),
        error_detail=send_res.get("detail"),
    )
    return True, {"phone_number": normalized, "otp_code": otp_code, "send_result": send_res}, None


def verify_whatsapp_otp(otp_code, patient_id=None, phone_number=None):
    """Verify a 6-digit OTP for either a logged-in patient or an inbound WhatsApp sender."""
    cleaned_otp = (otp_code or "").strip()
    if not cleaned_otp:
        return False, "Verification code is required."

    link = (
        get_whatsapp_link_by_patient_id(patient_id)
        if patient_id is not None
        else get_whatsapp_link_by_phone(phone_number)
    )
    if not link:
        return False, "No pending WhatsApp link found."

    if not link.get("verification_code_hash"):
        if link.get("is_verified"):
            return True, "WhatsApp number is already verified."
        return False, "No active verification code found. Please request a new code."

    expires_at = link.get("verification_expires_at")
    if expires_at and datetime.now() > expires_at:
        return False, "Verification code has expired. Please request a new code."

    if not check_password_hash(link["verification_code_hash"], cleaned_otp):
        return False, "Invalid verification code."

    mark_whatsapp_verified(link["id"])
    return True, "WhatsApp number verified successfully."


def format_whatsapp_summary(report, summary):
    """Format an existing Phase 5 summary cleanly for WhatsApp text messaging."""
    lines = [
        f"*Medical Report Summary: {report['report_title']}* ({report['report_code']})",
        f"Type: {summary['report_type']} | Source: {report['document_source']}",
        "",
        f"*Overview:*\n{summary['patient_friendly_overview']}",
    ]

    if summary.get("main_findings"):
        lines.append("\n*Main Findings:*")
        for item in summary["main_findings"][:5]:
            lines.append(f"- {item}")

    if summary.get("important_test_values"):
        lines.append("\n*Key Lab Values:*")
        for tv in summary["important_test_values"][:6]:
            unit = f" {tv['unit']}" if tv.get("unit") else ""
            ref = f" (Ref: {tv['reference_range']})" if tv.get("reference_range") else " (Ref: Not provided)"
            lines.append(f"- {tv['test_name']}: {tv['value']}{unit}{ref} — {tv['range_status']}")

    if summary.get("medical_terms_explained"):
        lines.append("\n*Simple Term Explanations:*")
        for term in summary["medical_terms_explained"][:4]:
            lines.append(f"- {term['term']}: {term['simple_explanation']}")

    if summary.get("suggested_questions"):
        lines.append("\n*Questions for Your Doctor:*")
        for q in summary["suggested_questions"][:3]:
            lines.append(f"- {q}")

    lines.append(f"\n_Note: {summary['disclaimer']}_")
    lines.append("Reply with any question about this report, or send HELP for commands.")
    return "\n".join(lines)


def send_report_to_patient_whatsapp(report_id, staff_hospital_id):
    """Send a hospital report notification + attachment to a verified, opted-in patient."""
    report = get_report_by_id(report_id)
    if not report:
        return False, 404, "Medical report not found."

    if report["hospital_id"] != staff_hospital_id and not (
        report.get("document_source") == "External"
        and report.get("patient_primary_hospital_id") == staff_hospital_id
    ):
        return False, 403, "You do not have permission to send this report."

    link = get_whatsapp_link_by_patient_id(report["patient_id"])
    if not link or not link.get("is_verified") or not link.get("opt_in_consent"):
        return (
            False,
            400,
            "Patient has not verified and opted in to WhatsApp notifications.",
        )

    phone = link["phone_number"]
    template_name = current_app.config.get("WHATSAPP_REPORT_TEMPLATE_NAME", "medical_report_ready")
    template_lang = current_app.config.get("WHATSAPP_TEMPLATE_LANGUAGE", "en_US")

    # 1. Respect WhatsApp Business rules: approved template for hospital-initiated notification
    tmpl_res = send_template_message(
        to_phone=phone,
        template_name=template_name,
        language_code=template_lang,
        body_parameters=[
            report["patient_name"],
            report["report_title"],
            report["report_code"],
        ],
    )
    log_whatsapp_message(
        phone_number=phone,
        direction="outbound",
        message_type="template",
        message_body=f"Template '{template_name}': {report['report_title']} ({report['report_code']})",
        patient_id=report["patient_id"],
        wa_message_id=tmpl_res.get("wa_message_id"),
        report_id=report["id"],
        delivery_status=tmpl_res.get("status", "failed"),
        error_detail=tmpl_res.get("detail"),
    )

    if not tmpl_res.get("ok"):
        return False, 502, f"WhatsApp template delivery failed: {tmpl_res.get('detail')}"

    # 2. Send document attachment when file exists on disk
    file_path = resolve_safe_report_path(report["file_path"])
    if file_path and file_path.is_file():
        doc_res = upload_and_send_document(
            to_phone=phone,
            file_path=file_path,
            mime_type=report["mime_type"],
            filename=report["original_filename"],
            caption=f"{report['report_title']} ({report['report_code']}). Reply SUMMARY for a plain-language overview.",
        )
        log_whatsapp_message(
            phone_number=phone,
            direction="outbound",
            message_type="document",
            message_body=f"Sent file {report['original_filename']} ({report['report_code']})",
            patient_id=report["patient_id"],
            wa_message_id=doc_res.get("wa_message_id"),
            report_id=report["id"],
            delivery_status=doc_res.get("status", "failed"),
            error_detail=doc_res.get("detail"),
        )

    # Set this report as active for follow-up WhatsApp commands/questions
    set_active_whatsapp_report(report["patient_id"], report["id"], None)
    return True, 200, f"Report {report['report_code']} sent to patient via WhatsApp ({phone})."


def _resolve_target_report(link, report_code=None):
    """Find the requested or active completed report strictly belonging to the patient."""
    patient_id = link["patient_id"]
    all_reports = get_reports_by_patient_id(patient_id)

    if report_code:
        code_upper = report_code.strip().upper()
        for r in all_reports:
            if r["report_code"].upper() == code_upper:
                return get_report_by_id(r["id"])
        return None

    if link.get("active_report_id"):
        active = get_report_by_id(link["active_report_id"])
        if active and int(active["patient_id"]) == int(patient_id):
            return active

    completed = [r for r in all_reports if r["processing_status"] == "Completed"]
    if completed:
        return get_report_by_id(completed[0]["id"])
    if all_reports:
        return get_report_by_id(all_reports[0]["id"])
    return None


def _handle_verified_text_message(link, text):
    """Route verified patient WhatsApp commands and RAG Q&A questions."""
    patient_id = link["patient_id"]
    phone = link["phone_number"]
    stripped = (text or "").strip()
    upper = stripped.upper()

    # HELP command
    if upper in ("HELP", "MENU", "HI", "HELLO", "START"):
        reply = (
            f"Hello {link['patient_name']}! Here is what you can do on MediDoc AI:\n"
            "- *MY REPORTS*: List your hospital & external reports\n"
            "- *SUMMARY*: Get a simple summary of your active report (or *SUMMARY RPT-XXXX*)\n"
            "- *SELECT RPT-XXXX*: Choose a specific report for questions\n"
            "- *APPOINTMENTS*: View your upcoming hospital appointments\n"
            "- *Send a PDF or image*: Upload an external lab report or prescription\n"
            "- *Ask any question*: Ask about test values or medical terms in your selected report"
        )
        _send_and_log_text(phone, reply, patient_id=patient_id)
        return

    # MY REPORTS command
    if upper in ("MY REPORTS", "REPORTS"):
        reports = get_reports_by_patient_id(patient_id)
        if not reports:
            _send_and_log_text(
                phone,
                "You do not have any medical reports yet. Send a PDF or medical image here to upload one.",
                patient_id=patient_id,
            )
            return
        lines = ["*Your Medical Reports:*"]
        for r in reports[:8]:
            lines.append(
                f"- *{r['report_code']}*: {r['report_title']} ({r['document_source']}, {r['processing_status']})"
            )
        lines.append("\nReply *SUMMARY RPT-XXXX* or *SELECT RPT-XXXX* to ask questions about a specific report.")
        _send_and_log_text(phone, "\n".join(lines), patient_id=patient_id)
        return

    # APPOINTMENTS command or appointment/doctor/department questions
    if upper == "APPOINTMENTS" or is_appointment_question(stripped):
        if upper == "APPOINTMENTS":
            appts = get_upcoming_appointments(patient_id=patient_id, limit=5)
            if not appts:
                _send_and_log_text(phone, "You have no upcoming scheduled appointments.", patient_id=patient_id)
                return
            lines = ["*Your Upcoming Appointments:*"]
            for a in appts:
                dt = a["appointment_date"].strftime("%Y-%m-%d %H:%M") if a.get("appointment_date") else "-"
                lines.append(
                    f"- *{a.get('appointment_code') or a['id']}*: {dt} | {a.get('doctor_name', 'Physician')} "
                    f"({a.get('department') or 'General'}) at {a['hospital_name']} [{a['status']}]"
                )
            _send_and_log_text(phone, "\n".join(lines), patient_id=patient_id)
            return

        appt_answer = answer_appointment_question(patient_id, stripped)
        _send_and_log_text(phone, appt_answer, patient_id=patient_id)
        return

    # SELECT <REPORT_CODE> command
    if upper.startswith("SELECT "):
        code = stripped.split(None, 1)[1].strip()
        target = _resolve_target_report(link, report_code=code)
        if not target:
            _send_and_log_text(
                phone,
                f"Report '{code}' was not found in your account. Reply *MY REPORTS* to see your report codes.",
                patient_id=patient_id,
            )
            return
        sid = create_qa_session(
            patient_id=patient_id,
            report_id=target["id"],
            title=f"WhatsApp Chat - {target['report_code']}",
        )
        set_active_whatsapp_report(patient_id, target["id"], sid)
        _send_and_log_text(
            phone,
            f"Selected *{target['report_title']}* ({target['report_code']}). "
            "You can now ask questions or reply *SUMMARY*.",
            patient_id=patient_id,
            report_id=target["id"],
        )
        return

    # SUMMARY [REPORT_CODE] command
    if upper == "SUMMARY" or upper.startswith("SUMMARY "):
        code = stripped.split(None, 1)[1].strip() if " " in stripped else None
        target = _resolve_target_report(link, report_code=code)
        if not target:
            _send_and_log_text(
                phone,
                "No matching report was found in your account. Reply *MY REPORTS* or send a PDF/image to upload one.",
                patient_id=patient_id,
            )
            return
        if target["processing_status"] != "Completed":
            _send_and_log_text(
                phone,
                f"Report {target['report_code']} has status '{target['processing_status']}' and cannot be summarized.",
                patient_id=patient_id,
                report_id=target["id"],
            )
            return

        summary, _ = get_report_analysis(target["id"])
        if not summary:
            summarize_and_store_report(target["id"])
            summary, _ = get_report_analysis(target["id"])

        set_active_whatsapp_report(patient_id, target["id"], link.get("active_qa_session_id"))
        _send_and_log_text(
            phone,
            format_whatsapp_summary(target, summary),
            patient_id=patient_id,
            report_id=target["id"],
        )
        return

    # Otherwise: RAG Question Answering using existing Phase 6 pipeline
    target = _resolve_target_report(link)
    if not target:
        _send_and_log_text(
            phone,
            "You don't have a processed medical report yet. Send a PDF or image first, or type HELP.",
            patient_id=patient_id,
        )
        return

    if target["processing_status"] != "Completed":
        _send_and_log_text(
            phone,
            f"Your active report {target['report_code']} is '{target['processing_status']}'. Please select another report with *SELECT RPT-XXXX*.",
            patient_id=patient_id,
            report_id=target["id"],
        )
        return

    session_id = link.get("active_qa_session_id")
    history = get_qa_messages(session_id) if session_id else []
    if not session_id or int(link.get("active_report_id") or 0) != int(target["id"]):
        session_id = create_qa_session(
            patient_id=patient_id,
            report_id=target["id"],
            title=f"WhatsApp Chat - {target['report_code']}",
        )
        set_active_whatsapp_report(patient_id, target["id"], session_id)
        history = []

    rag_result = answer_report_question(
        patient_id=patient_id,
        report_id=target["id"],
        question=stripped,
        conversation_history=history,
    )
    add_qa_message(session_id, "user", stripped, citations=[], is_grounded=True)
    add_qa_message(
        session_id,
        "assistant",
        rag_result["answer"],
        citations=rag_result["citations"],
        is_grounded=rag_result["is_grounded"],
    )

    _send_and_log_text(
        phone,
        rag_result["answer"],
        patient_id=patient_id,
        report_id=target["id"],
    )


def _handle_incoming_media(link, message):
    """Download incoming PDF/image from WhatsApp and run existing upload, OCR, summary, and RAG pipelines."""
    patient = get_patient_by_id(link["patient_id"])
    phone = link["phone_number"]
    msg_type = message.get("type")
    media_obj = message.get(msg_type) or {}
    media_id = media_obj.get("id")
    caption = (media_obj.get("caption") or "").strip()

    if not media_id:
        _send_and_log_text(phone, "Incoming media was missing a file reference.", patient_id=patient["id"])
        return

    ok_dl, media_info, dl_err = download_media(media_id)
    if not ok_dl:
        _send_and_log_text(phone, dl_err, patient_id=patient["id"])
        return

    mime_type = (media_obj.get("mime_type") or media_info.get("mime_type") or "").split(";")[0].strip().lower()
    orig_filename = media_obj.get("filename")
    if not orig_filename:
        ext = MIME_EXTENSION_GUESS.get(mime_type, "bin")
        orig_filename = f"whatsapp_{msg_type}_{media_id[:8]}.{ext}"

    file_storage = FileStorage(
        stream=io.BytesIO(media_info["bytes"]),
        filename=orig_filename,
        content_type=mime_type,
    )

    report_title = caption if len(caption) >= 3 else f"WhatsApp Medical Document ({orig_filename})"
    form_data = {
        "report_title": report_title[:180],
        "report_type": "Scanned Medical Document" if msg_type == "image" else "External Laboratory Report",
        "report_source": "Patient External Upload",
        "notes": "Uploaded via WhatsApp Business Cloud API",
    }

    ok_up, created, errors = upload_external_patient_document(
        form_data=form_data,
        file_storage=file_storage,
        patient=patient,
    )
    if not ok_up:
        err_text = " ".join(errors.values())
        _send_and_log_text(
            phone,
            f"Could not accept this file: {err_text}",
            patient_id=patient["id"],
        )
        return

    report_id = created["report_id"]
    proc_ok, proc_result = process_medical_report(report_id)
    if not proc_ok:
        _send_and_log_text(
            phone,
            f"Document {created['report_code']} was saved, but text extraction failed: {proc_result.get('error')}",
            patient_id=patient["id"],
            report_id=report_id,
        )
        return

    summarize_and_store_report(report_id)
    index_report_chunks(report_id)

    qa_sid = create_qa_session(
        patient_id=patient["id"],
        report_id=report_id,
        title=f"WhatsApp Chat - {created['report_code']}",
    )
    set_active_whatsapp_report(patient["id"], report_id, qa_sid)

    report = get_report_by_id(report_id)
    summary, _ = get_report_analysis(report_id)
    _send_and_log_text(
        phone,
        format_whatsapp_summary(report, summary),
        patient_id=patient["id"],
        report_id=report_id,
    )


def handle_whatsapp_webhook_payload(payload):
    """Process an incoming Meta WhatsApp Business Cloud API webhook JSON payload."""
    if not isinstance(payload, dict):
        return {"processed": 0, "errors": ["Invalid webhook payload format."]}

    processed = 0
    errors = []

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}

            # 1. Handle outbound message delivery statuses
            for status_obj in value.get("statuses") or []:
                wa_id = status_obj.get("id")
                status_val = status_obj.get("status", "unknown")
                err_list = status_obj.get("errors") or []
                err_msg = err_list[0].get("title") if err_list else None
                update_whatsapp_message_status(wa_id, status_val, err_msg)

            # 2. Handle incoming messages
            for message in value.get("messages") or []:
                sender_raw = message.get("from") or ""
                sender_phone = normalize_phone_number(sender_raw) or sender_raw
                msg_type = message.get("type") or "unknown"
                wa_msg_id = message.get("id")
                body_preview = (
                    (message.get("text") or {}).get("body")
                    if msg_type == "text"
                    else f"[{msg_type}]"
                )
                logged_body = (
                    "VERIFY [REDACTED_OTP]"
                    if msg_type == "text" and body_preview.strip().upper().startswith("VERIFY ")
                    else body_preview
                )

                link = get_whatsapp_link_by_phone(sender_phone)
                patient_id = link["patient_id"] if link else None

                log_whatsapp_message(
                    phone_number=sender_phone,
                    direction="inbound",
                    message_type=msg_type,
                    message_body=logged_body,
                    patient_id=patient_id,
                    wa_message_id=wa_msg_id,
                    delivery_status="received",
                )

                try:
                    # Check OTP verification message even before verified == 1
                    if msg_type == "text" and body_preview.strip().upper().startswith("VERIFY "):
                        code = body_preview.strip().split(None, 1)[1].strip()
                        ok_v, v_msg = verify_whatsapp_otp(code, phone_number=sender_phone)
                        _send_and_log_text(sender_phone, v_msg, patient_id=patient_id)
                        processed += 1
                        continue

                    # Enforce verified + consented identity before any medical data access
                    if not link or not link.get("is_verified") or not link.get("opt_in_consent"):
                        _send_and_log_text(
                            sender_phone,
                            "Your WhatsApp number is not linked and verified with a MediDoc AI patient account. "
                            "Please sign in to the Patient Portal -> WhatsApp Settings to link and verify your number.",
                            patient_id=patient_id,
                        )
                        processed += 1
                        continue

                    if msg_type == "text":
                        _handle_verified_text_message(link, body_preview)
                    elif msg_type in ("document", "image"):
                        _handle_incoming_media(link, message)
                    else:
                        _send_and_log_text(
                            sender_phone,
                            f"Unsupported message type '{msg_type}'. Please send a text command/question, "
                            "a PDF document, or a medical report image (PNG/JPG). Reply HELP for commands.",
                            patient_id=patient_id,
                            msg_type="unsupported",
                        )
                    processed += 1
                except Exception as exc:
                    errors.append(str(exc))
                    log_whatsapp_message(
                        phone_number=sender_phone,
                        direction="outbound",
                        message_type="system",
                        message_body="Internal processing error",
                        patient_id=patient_id,
                        delivery_status="failed",
                        error_detail=str(exc),
                    )
                    _send_and_log_text(
                        sender_phone,
                        "We encountered an issue processing your request. Please try again or reply HELP.",
                        patient_id=patient_id,
                    )

    return {"processed": processed, "errors": errors}
