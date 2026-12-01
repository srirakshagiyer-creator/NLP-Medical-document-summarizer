import hashlib
import hmac
from pathlib import Path
import requests
from flask import current_app


def verify_webhook_signature(raw_body, signature_header, app_secret):
    """Verify Meta X-Hub-Signature-256 HMAC signature using constant-time comparison."""
    if not app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected_sig = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected_sig, signature_header.strip())


def _is_cloud_api_configured():
    return bool(
        current_app.config.get("WHATSAPP_ACCESS_TOKEN")
        and current_app.config.get("WHATSAPP_PHONE_NUMBER_ID")
    )


def _graph_base_url():
    version = current_app.config.get("WHATSAPP_API_VERSION", "v21.0")
    return f"https://graph.facebook.com/{version}"


def _auth_headers():
    token = current_app.config.get("WHATSAPP_ACCESS_TOKEN")
    return {"Authorization": f"Bearer {token}"}


def _split_whatsapp_text(text, max_len=3900):
    """Split long replies safely below WhatsApp Cloud API's 4096-character message limit."""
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


def send_text_message(to_phone, body_text):
    """Send a text message via WhatsApp Business Cloud API (or dry-run if token unset)."""
    if not _is_cloud_api_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "WHATSAPP_ACCESS_TOKEN or WHATSAPP_PHONE_NUMBER_ID not configured.",
        }

    phone_id = current_app.config.get("WHATSAPP_PHONE_NUMBER_ID")
    url = f"{_graph_base_url()}/{phone_id}/messages"
    last_message_id = None

    try:
        for chunk in _split_whatsapp_text(body_text):
            resp = requests.post(
                url,
                headers={**_auth_headers(), "Content-Type": "application/json"},
                json={
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": to_phone,
                    "type": "text",
                    "text": {"preview_url": False, "body": chunk},
                },
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if not resp.ok:
                err_msg = (data.get("error") or {}).get("message") or f"HTTP {resp.status_code}"
                return {"ok": False, "status": "failed", "wa_message_id": None, "detail": err_msg}
            messages = data.get("messages") or []
            if messages:
                last_message_id = messages[0].get("id")
        return {"ok": True, "status": "sent", "wa_message_id": last_message_id, "detail": None}
    except requests.RequestException as exc:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": str(exc)}


def send_template_message(to_phone, template_name, language_code="en_US", body_parameters=None):
    """Send an approved WhatsApp template notification (required for hospital-initiated alerts)."""
    if not _is_cloud_api_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "WHATSAPP_ACCESS_TOKEN or WHATSAPP_PHONE_NUMBER_ID not configured.",
        }

    phone_id = current_app.config.get("WHATSAPP_PHONE_NUMBER_ID")
    url = f"{_graph_base_url()}/{phone_id}/messages"
    components = []
    if body_parameters:
        components.append(
            {
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in body_parameters],
            }
        )

    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code},
            "components": components,
        },
    }

    try:
        resp = requests.post(
            url,
            headers={**_auth_headers(), "Content-Type": "application/json"},
            json=payload,
            timeout=15,
        )
        data = resp.json() if resp.content else {}
        if not resp.ok:
            err_msg = (data.get("error") or {}).get("message") or f"HTTP {resp.status_code}"
            return {"ok": False, "status": "failed", "wa_message_id": None, "detail": err_msg}
        messages = data.get("messages") or []
        msg_id = messages[0].get("id") if messages else None
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}
    except requests.RequestException as exc:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": str(exc)}


def upload_and_send_document(to_phone, file_path, mime_type, filename, caption=None):
    """Upload a local PDF/image to WhatsApp Cloud Media API and send it to the patient."""
    if not _is_cloud_api_configured():
        return {
            "ok": True,
            "status": "dry_run",
            "wa_message_id": None,
            "detail": "WHATSAPP_ACCESS_TOKEN or WHATSAPP_PHONE_NUMBER_ID not configured.",
        }

    phone_id = current_app.config.get("WHATSAPP_PHONE_NUMBER_ID")
    media_url = f"{_graph_base_url()}/{phone_id}/media"
    msg_url = f"{_graph_base_url()}/{phone_id}/messages"
    path_obj = Path(file_path)
    if not path_obj.is_file():
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": "File missing on disk."}

    try:
        with path_obj.open("rb") as fh:
            media_resp = requests.post(
                media_url,
                headers=_auth_headers(),
                data={"messaging_product": "whatsapp", "type": mime_type},
                files={"file": (filename, fh, mime_type)},
                timeout=30,
            )
        media_data = media_resp.json() if media_resp.content else {}
        if not media_resp.ok or not media_data.get("id"):
            err_msg = (media_data.get("error") or {}).get("message") or f"HTTP {media_resp.status_code}"
            return {"ok": False, "status": "failed", "wa_message_id": None, "detail": err_msg}

        media_id = media_data["id"]
        doc_payload = {"id": media_id, "filename": filename}
        if caption:
            doc_payload["caption"] = caption[:1024]

        msg_type = "image" if mime_type.startswith("image/") else "document"
        if msg_type == "image":
            media_body = {"id": media_id}
            if caption:
                media_body["caption"] = caption[:1024]
        else:
            media_body = doc_payload

        send_resp = requests.post(
            msg_url,
            headers={**_auth_headers(), "Content-Type": "application/json"},
            json={
                "messaging_product": "whatsapp",
                "to": to_phone,
                "type": msg_type,
                msg_type: media_body,
            },
            timeout=15,
        )
        send_data = send_resp.json() if send_resp.content else {}
        if not send_resp.ok:
            err_msg = (send_data.get("error") or {}).get("message") or f"HTTP {send_resp.status_code}"
            return {"ok": False, "status": "failed", "wa_message_id": None, "detail": err_msg}

        messages = send_data.get("messages") or []
        msg_id = messages[0].get("id") if messages else None
        return {"ok": True, "status": "sent", "wa_message_id": msg_id, "detail": None}
    except requests.RequestException as exc:
        return {"ok": False, "status": "failed", "wa_message_id": None, "detail": str(exc)}


def download_media(media_id):
    """Download incoming WhatsApp document/image bytes securely from Meta Graph API."""
    if not _is_cloud_api_configured():
        return False, None, "WhatsApp Cloud API credentials are not configured."

    meta_url = f"{_graph_base_url()}/{media_id}"
    try:
        meta_resp = requests.get(meta_url, headers=_auth_headers(), timeout=15)
        meta_data = meta_resp.json() if meta_resp.content else {}
        if not meta_resp.ok or not meta_data.get("url"):
            err_msg = (meta_data.get("error") or {}).get("message") or f"HTTP {meta_resp.status_code}"
            return False, None, f"Unable to fetch WhatsApp media metadata: {err_msg}"

        download_url = meta_data["url"]
        mime_type = meta_data.get("mime_type") or "application/octet-stream"
        file_resp = requests.get(download_url, headers=_auth_headers(), timeout=30)
        if not file_resp.ok:
            return False, None, f"Failed to download WhatsApp media (HTTP {file_resp.status_code})."

        max_bytes = current_app.config.get("MAX_REPORT_FILE_SIZE_BYTES", 10 * 1024 * 1024)
        if len(file_resp.content) > max_bytes:
            return False, None, "Incoming WhatsApp file exceeds the maximum allowed 10 MB size limit."

        return True, {"bytes": file_resp.content, "mime_type": mime_type}, None
    except requests.RequestException as exc:
        return False, None, f"WhatsApp media download error: {exc}"
