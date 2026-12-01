from flask import Blueprint, Response, abort, current_app, jsonify, request, send_file
from app.models.report_model import get_report_by_id
from app.services.report_service import resolve_safe_report_path
from app.services.whatsapp_client import verify_signed_media_token, verify_webhook_signature
from app.services.whatsapp_service import handle_whatsapp_webhook_payload

whatsapp_bp = Blueprint("whatsapp", __name__, url_prefix="/whatsapp")


@whatsapp_bp.route("/webhook", methods=["GET", "POST"])
def webhook():
    """Handle Twilio WhatsApp Sandbox / Messaging webhook verification and incoming events."""
    if request.method == "GET":
        return jsonify({"status": "ok", "provider": "twilio_whatsapp"}), 200

    form_data = request.form.to_dict(flat=True)
    auth_token = current_app.config.get("TWILIO_AUTH_TOKEN", "")
    signature = request.headers.get("X-Twilio-Signature", "")

    if not verify_webhook_signature(request.url, form_data, signature, auth_token):
        return jsonify({"error": "Invalid Twilio webhook signature."}), 403

    has_sender = bool((form_data.get("From") or "").strip())
    has_status = bool((form_data.get("MessageStatus") or form_data.get("SmsStatus") or "").strip())
    if not form_data or (not has_sender and not has_status):
        return jsonify({"error": "Malformed Twilio webhook payload."}), 400

    handle_whatsapp_webhook_payload(form_data)
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        status=200,
        mimetype="text/xml",
    )


@whatsapp_bp.route("/media/<token>", methods=["GET"])
def signed_media(token):
    """Serve a medical report temporarily via short-lived HMAC token for Twilio MediaUrl delivery."""
    report_id = verify_signed_media_token(token)
    if not report_id:
        abort(403)

    report = get_report_by_id(report_id)
    if not report:
        abort(404)

    file_path = resolve_safe_report_path(report["file_path"])
    if not file_path or not file_path.is_file():
        abort(404)

    return send_file(
        file_path,
        mimetype=report["mime_type"],
        as_attachment=False,
        download_name=report["original_filename"],
    )
