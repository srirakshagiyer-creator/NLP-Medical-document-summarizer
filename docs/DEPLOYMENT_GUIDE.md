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

## 4. Production WhatsApp Business Cloud API Webhook Setup

1. Create a Meta App in **Meta for Developers** and add the **WhatsApp** product.
2. Set environment secrets on your production server:
   - `WHATSAPP_PHONE_NUMBER_ID`
   - `WHATSAPP_ACCESS_TOKEN` (System User permanent token)
   - `WHATSAPP_VERIFY_TOKEN` (strong random string)
   - `WHATSAPP_APP_SECRET` (Meta App Secret for `X-Hub-Signature-256` HMAC verification)
3. Approve your outbound utility templates in WhatsApp Manager:
   - `medical_report_ready` (body parameters: patient name, report title, report code)
   - `appointment_reminder` (body parameters: patient name, hospital name, doctor name, department, date/time)
   - `appointment_update` (body parameters: patient name, appointment code, status, doctor name, department, date/time)
4. Configure the Webhook Callback URL in Meta Developer Dashboard:
   - **Callback URL:** `https://<your-production-domain>/whatsapp/webhook`
   - **Verify Token:** value of `WHATSAPP_VERIFY_TOKEN`
   - Subscribe to the `messages` webhook field.
5. Verify `/health` returns HTTP `200` (`"status": "healthy"`, `"database": "connected"`).
