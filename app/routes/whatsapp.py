import hmac
from flask import Blueprint, Response, current_app, jsonify, request
from app.services.whatsapp_client import verify_webhook_signature
from app.services.whatsapp_service import handle_whatsapp_webhook_payload

whatsapp_bp = Blueprint("whatsapp", __name__, url_prefix="/whatsapp")


@whatsapp_bp.route("/webhook", methods=["GET", "POST"])
def webhook():
    """Handle Meta WhatsApp Business Cloud API webhook verification and incoming events."""
    if request.method == "GET":
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected_token = current_app.config.get("WHATSAPP_VERIFY_TOKEN", "")

        if (
            mode == "subscribe"
            and expected_token
            and hmac.compare_digest(token, expected_token)
        ):
            return Response(challenge, status=200, mimetype="text/plain")
        return jsonify({"error": "Webhook verification failed."}), 403

    # POST: Verify signature when WHATSAPP_APP_SECRET is configured
    app_secret = current_app.config.get("WHATSAPP_APP_SECRET", "")
    signature = request.headers.get("X-Hub-Signature-256", "")
    raw_body = request.get_data()

    if not verify_webhook_signature(raw_body, signature, app_secret):
        return jsonify({"error": "Invalid webhook signature."}), 403

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "Malformed JSON webhook payload."}), 400

    result = handle_whatsapp_webhook_payload(payload)
    return jsonify({"status": "ok", **result}), 200
