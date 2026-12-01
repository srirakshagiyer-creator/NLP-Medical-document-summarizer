# Production Deployment Guide

## 1. Hosting Platform Options

This repository includes ready-to-use deployment descriptors:
- **Docker / Render (`Dockerfile` + `render.yaml`)**: Bundles Python 3.12, Tesseract OCR (`tesseract-ocr`), PyMuPDF, ChromaDB, and Gunicorn (`wsgi:app`).
- **PaaS (`Procfile` + `wsgi.py`)**: Compatible with Railway, Heroku, or Fly.io (ensure `tesseract-ocr` apt buildpack is enabled).
- **Windows Server / On-Premises**: Use `waitress-serve --host=127.0.0.1 --port=8000 wsgi:app` behind IIS/Nginx reverse proxy with TLS.

## 2. Production MySQL Database Setup

1. Provision a managed MySQL 8.0+ database (e.g., AWS RDS, Azure Database for MySQL, PlanetScale/Aiven, or private hospital MySQL instance) with TLS enabled.
2. Create a least-privilege database user for the application (`SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX` on `healthcare_doc_db`).
3. Set database connection variables in the host's environment secret store (never commit `.env`):
   - `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`
4. Run `python database/init_db.py` once to initialize all 14 schema tables and default roles.

## 3. Secure Environment & File Storage Configuration

1. Generate a strong `SECRET_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`).
2. Set `FLASK_ENV=production` and `SESSION_COOKIE_SECURE=true` (requires HTTPS termination at the load balancer/reverse proxy).
3. Mount persistent private storage outside the `static/` web root for:
   - `uploads/reports/` (original medical PDFs & images)
   - `uploads/extracted/` (private extracted text & page JSON)
   - `CHROMA_PERSIST_DIR` (`vector_store/chroma/`)
4. Ensure filesystem permissions restrict `uploads/`, `vector_store/`, and `logs/` to the application service user only.

## 4. Production Twilio WhatsApp Webhook Setup

1. Create a free account at [Twilio Console](https://console.twilio.com/) and activate the **WhatsApp Sandbox** (or configure a registered Twilio WhatsApp Sender for production).
2. Set environment secrets on your production server:
   - `TWILIO_ACCOUNT_SID` (`AC...`)
   - `TWILIO_AUTH_TOKEN` (used both for Twilio REST API auth and `X-Twilio-Signature` HMAC-SHA1 webhook verification)
   - `TWILIO_WHATSAPP_NUMBER` (e.g., `whatsapp:+14155238886` for Sandbox)
   - `PUBLIC_BASE_URL` (`https://<your-production-domain>` — required if attaching signed report PDFs via `MediaUrl`)
   - *(Optional for production outside Sandbox)* `TWILIO_REPORT_CONTENT_SID`, `TWILIO_APPOINTMENT_CONTENT_SID`, `TWILIO_APPOINTMENT_UPDATE_CONTENT_SID`
3. Configure the Webhook URL in Twilio Console (**Messaging > Try it out > Send a WhatsApp message > Sandbox Settings**):
   - **When a message comes in:** `https://<your-production-domain>/whatsapp/webhook` (`HTTP POST`)
4. Verify `/health` returns HTTP `200` (`"status": "healthy"`, `"database": "connected"`).
