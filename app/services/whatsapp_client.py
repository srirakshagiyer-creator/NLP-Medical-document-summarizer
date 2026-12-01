import base64
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
import requests
from flask import current_app

MEDIA_TOKEN_TTL_SECONDS = 600


def verify_webhook_signature(request_url, form_params, signature_header, auth_token):
    """Verify Twilio X-Twilio-Signature (HMAC-SHA1) using constant-time comparison."""
    if not auth_token:
        return True
    if not signature_header:
        return False

    params = form_params or {}
    payload_str = request_url
    for key in sorted(params.keys()):
        payload_str += f"{key}{params[key]}"

    digest = hmac.new(
        auth_token.encode("utf-8"),
        payload_str.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    expected_sig = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected_sig, signature_header.strip())


def compute_twilio_signature(request_url, form_params, auth_token):
    """Compute Twilio X-Twilio-Signature header value (useful for testing and signing checks)."""
    payload_str = request_url
    for key in sorted((form_params or {}).keys()):
        payload_str += f"{key}{form_params[key]}"
    digest = hmac.new(
        auth_token.encode("utf-8"),
        payload_str.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def _is_twilio_configured():
    return bool(
        current_app.config.get("TWILIO_ACCOUNT_SID")
        and current_app.config.get("TWILIO_AUTH_TOKEN")
        and current_app.config.get("TWILIO_WHATSAPP_NUMBER")
    )


def _twilio_messages_url():
    account_sid = current_app.config.get("TWILIO_ACCOUNT_SID")
    return f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"


def _twilio_auth():
    return (
        current_app.config.get("TWILIO_ACCOUNT_SID", ""),
        current_app.config.get("TWILIO_AUTH_TOKEN", ""),
    )


def _format_twilio_whatsapp_address(raw_phone):
    """Normalize any phone string into Twilio's 'whatsapp:+E164' address format."""
    cleaned = (raw_phone or "").strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned.split(":", 1)[1]
    digits = re.sub(r"\D+", "", cleaned)
    if not digits:
        return None
    return f"whatsapp:+{digits}"


def _split_whatsapp_text(text, max_len=1500):
    """Split long replies safely under Twilio WhatsApp's 1600-character message limit."""
    if len(text) <= max_len:
        return [text]
    chunks = []
    remaining = text
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at <= 0:
            split_at = max_len
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def _post_twilio_message(form_payload):
    """Send a form-encoded message create request to Twilio REST API."""
    try:
        resp = requests.post(
            _twilio_messages_url(),
            auth=_twilio_auth(),
            data=form_payload,
            timeout=15,
        )
        data = resp.json() if resp.content else {}
        if not resp.ok:
            err_msg = data.get("message") or f"HTTP {resp.status_code}"
            return {"ok": False, "status": "failed", "wa_message_id": None, "detail": err_msg}
        return {
            "ok": True,
            "status": "sent",
            "wa_message_id": data.get("sid"),
            "detail": None,
        }
    except requests.RequestException as exc:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": str(exc)}


def send_text_message(to_phone, body_text):
    """Send a WhatsApp text message via Twilio Messaging API (or dry-run if credentials unset)."""
    if not _is_twilio_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN not configured.",
        }

    from_addr = _format_twilio_whatsapp_address(current_app.config.get("TWILIO_WHATSAPP_NUMBER"))
    to_addr = _format_twilio_whatsapp_address(to_phone)
    if not from_addr or not to_addr:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": "Invalid phone number."}

    last_sid = None
    for chunk in _split_whatsapp_text(body_text):
        res = _post_twilio_message({"From": from_addr, "To": to_addr, "Body": chunk})
        if not res["ok"]:
            return res
        last_sid = res.get("wa_message_id")
    return {"ok": True, "status": "sent", "wa_message_id": last_sid, "detail": None}


def send_template_message(
    to_phone,
    template_name,
    language_code="en_US",
    body_parameters=None,
    fallback_body=None,
):
    """Send a structured Twilio WhatsApp notification (ContentSid if set, or formatted Sandbox text)."""
    if not _is_twilio_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN not configured.",
        }

    from_addr = _format_twilio_whatsapp_address(current_app.config.get("TWILIO_WHATSAPP_NUMBER"))
    to_addr = _format_twilio_whatsapp_address(to_phone)
    if not from_addr or not to_addr:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": "Invalid phone number."}

    content_sid_map = {
        "medical_report_ready": current_app.config.get("TWILIO_REPORT_CONTENT_SID", ""),
        "appointment_reminder": current_app.config.get("TWILIO_APPOINTMENT_CONTENT_SID", ""),
        "appointment_update": current_app.config.get("TWILIO_APPOINTMENT_UPDATE_CONTENT_SID", ""),
    }
    content_sid = content_sid_map.get(template_name, "").strip()

    if content_sid:
        vars_dict = {str(idx + 1): str(val) for idx, val in enumerate(body_parameters or [])}
        return _post_twilio_message(
            {
                "From": from_addr,
                "To": to_addr,
                "ContentSid": content_sid,
                "ContentVariables": json.dumps(vars_dict),
            }
        )

    # Free Twilio Sandbox mode: send formatted notification text directly
    body_text = fallback_body or " | ".join(str(p) for p in (body_parameters or []))
    return send_text_message(to_phone, body_text)


def create_signed_media_token(report_id, expires_in=MEDIA_TOKEN_TTL_SECONDS):
    """Create a short-lived HMAC-SHA256 signed token so Twilio can fetch a report MediaUrl safely."""
    secret = (current_app.config.get("SECRET_KEY") or "").encode("utf-8")
    exp = int(time.time()) + int(expires_in)
    msg = f"{int(report_id)}:{exp}".encode("utf-8")
    sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return f"{int(report_id)}.{exp}.{sig}"


def verify_signed_media_token(token):
    """Validate short-lived Twilio MediaUrl token and return report_id or None."""
    try:
        report_id_s, exp_s, sig = (token or "").split(".", 2)
        report_id = int(report_id_s)
        exp = int(exp_s)
    except (ValueError, AttributeError):
        return None

    if exp < int(time.time()):
        return None

    secret = (current_app.config.get("SECRET_KEY") or "").encode("utf-8")
    expected = hmac.new(secret, f"{report_id}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    return report_id


def upload_and_send_document(to_phone, file_path, mime_type, filename, caption=None, report_id=None):
    """Send a report document via Twilio MediaUrl (if HTTPS PUBLIC_BASE_URL is configured) or notification text."""
    if not _is_twilio_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN not configured.",
        }

    path_obj = Path(file_path)
    if not path_obj.is_file():
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": "File missing on disk."}

    from_addr = _format_twilio_whatsapp_address(current_app.config.get("TWILIO_WHATSAPP_NUMBER"))
    to_addr = _format_twilio_whatsapp_address(to_phone)
    public_base = (current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    body_text = caption or f"Medical document available: {filename}"

    if public_base.startswith("https://") and report_id is not None:
        token = create_signed_media_token(report_id)
        media_url = f"{public_base}/whatsapp/media/{token}"
        return _post_twilio_message(
            {
                "From": from_addr,
                "To": to_addr,
                "Body": body_text[:1500],
                "MediaUrl": media_url,
            }
        )

    # Without a public HTTPS MediaUrl tunnel, Twilio still delivers the report availability text cleanly
    fallback_notice = (
        f"{body_text}\n"
        "(To attach PDFs directly in WhatsApp, set PUBLIC_BASE_URL to your HTTPS URL, "
        "or sign in to the Patient Portal to download the full file.)"
    )
    return send_text_message(to_phone, fallback_notice)


def download_media(media_url):
    """Download incoming WhatsApp document/image bytes securely from Twilio MediaUrl."""
    if not _is_twilio_configured():
        return False, None, "Twilio WhatsApp credentials are not configured."

    if not media_url:
        return False, None, "Incoming media URL is missing."

    try:
        file_resp = requests.get(media_url, auth=_twilio_auth(), timeout=30, allow_redirects=True)
        if not file_resp.ok:
            return False, None, f"Failed to download WhatsApp media (HTTP {file_resp.status_code})."

        max_bytes = current_app.config.get("MAX_REPORT_FILE_SIZE_BYTES", 10 * 1024 * 1024)
        if len(file_resp.content) > max_bytes:
            return False, None, "Incoming WhatsApp file exceeds the maximum allowed 10 MB size limit."

        mime_type = (
            file_resp.headers.get("Content-Type", "application/octet-stream")
            .split(";")[0]
            .strip()
            .lower()
        )
        return True, {"bytes": file_resp.content, "mime_type": mime_type}, None
    except requests.RequestException as exc:
        return False, None, f"WhatsApp media download error: {exc}"
