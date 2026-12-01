# Setup, API Keys, WhatsApp & Docker Guide

Complete step-by-step guide to install and run the **Intelligent Healthcare Document Understanding System (MediDoc AI)** on a new desktop/laptop, connect free LLM API keys, integrate the WhatsApp Business Cloud API, and run or publish the project with Docker.

---

## Table of Contents

1. [System Prerequisites (New Desktop Setup)](#1-system-prerequisites-new-desktop-setup)
2. [Transferring & Installing on Another Desktop (`requirements.txt`)](#2-transferring--installing-on-another-desktop-requirementstxt)
3. [Database Initialization & Seed Accounts](#3-database-initialization--seed-accounts)
4. [Environment Configuration & Connecting LLM API Keys](#4-environment-configuration--connecting-llm-api-keys)
5. [Twilio WhatsApp Bot Integration (Free Sandbox)](#5-twilio-whatsapp-bot-integration-free-sandbox)
6. [Running & Verifying the Application](#6-running--verifying-the-application)
7. [Docker & Docker Compose Commands (Local Run & Docker Hub Push)](#7-docker--docker-compose-commands-local-run--docker-hub-push)
8. [Troubleshooting & Security Checklist](#8-troubleshooting--security-checklist)

---

## 1. System Prerequisites (New Desktop Setup)

Before running the Python app directly on a new machine (without Docker), install:

1. **Python 3.12+**
   - Windows: Download from [python.org](https://www.python.org/downloads/) (check **"Add python.exe to PATH"** during install).
   - Ubuntu/Debian: `sudo apt update && sudo apt install -y python3.12 python3.12-venv python3-pip`
   - macOS: `brew install python@3.12`
2. **MySQL Server 8.0+**
   - Windows: [MySQL Installer for Windows](https://dev.mysql.com/downloads/installer/) (enable MySQL Server on port `3306`).
   - Ubuntu/Debian: `sudo apt install -y mysql-server`
   - macOS: `brew install mysql && brew services start mysql`
   - *Alternative:* Use Docker Compose (`mysql:8.0` is included automatically in `docker-compose.yml`).
3. **Tesseract OCR Engine (Required for Scanned PDFs & Images)**
   - Note: `requirements.txt` installs the Python wrapper `pytesseract`, which requires the native Tesseract binary on the OS.
   - **Windows:** Install from UB-Mannheim Tesseract installer (`C:\Program Files\Tesseract-OCR\tesseract.exe`). If installed elsewhere, set `TESSERACT_CMD` in `.env`.
   - **Ubuntu/Debian:** `sudo apt install -y tesseract-ocr tesseract-ocr-eng`
   - **macOS:** `brew install tesseract`
4. **Docker Desktop (Optional, for Containerized Runs / Docker Hub)**
   - Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) (includes `docker` and `docker compose`).

---

## 2. Transferring & Installing on Another Desktop (`requirements.txt`)

When moving the project to another desktop (via Git, ZIP, or USB):

> **Important:** Do **not** reuse the `venv/` folder across different computers/OSes, and do **not** commit `.env`, `uploads/reports/`, `vector_store/`, or `logs/` to version control. Always create a fresh virtual environment and `.env` on the target desktop.

### Step 2.1 — Open Terminal in Project Root

```powershell
cd intelligent-healthcare-document-system
```

### Step 2.2 — Create and Activate Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```
*(If PowerShell blocks script execution, run once: `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`)*

**Windows (Command Prompt / CMD):**
```cmd
python -m venv venv
venv\Scripts\activate.bat
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### Step 2.3 — Install Python Dependencies (`requirements.txt`)

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

What `requirements.txt` installs:

| Package | Version | Purpose |
| :--- | :--- | :--- |
| `Flask` | `3.1.0` | Web framework, Blueprints, sessions, Jinja2 UI |
| `python-dotenv` | `1.2.4` | Loads variables from `.env` |
| `mysql-connector-python` | `9.2.0` | MySQL 8 database connectivity |
| `PyMuPDF` | `1.25.3` | Text extraction and PDF page rendering (`fitz`) |
| `pytesseract` | `0.3.13` | Python interface to Tesseract OCR |
| `Pillow` | `11.1.0` | Image preprocessing for OCR and upload validation |
| `chromadb` | `1.5.9` | Persistent local vector store & embeddings for RAG Q&A |
| `requests` | `2.34.2` | Outbound WhatsApp Business Cloud API HTTP calls |
| `waitress` | `3.0.2` | Production WSGI server for Windows |
| `pytest` | `8.3.5` | Automated test runner |

> **First-Run Note:** The first time RAG indexing runs on a document, ChromaDB downloads its default local ONNX embedding model (~80 MB) if internet access is available; if offline, the app falls back to deterministic local hash embeddings.

---

## 3. Database Initialization & Seed Accounts

### Step 3.1 — Create `.env` from Template

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

### Step 3.2 — Generate a Secure `SECRET_KEY` and Set MySQL Credentials

Run this command to generate a random 64-character secret key:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Update `.env`:

```env
FLASK_APP=app.py
FLASK_ENV=development
FLASK_HOST=127.0.0.1
FLASK_PORT=5000
SECRET_KEY=<paste-generated-hex-key>

DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=healthcare_doc_db
DB_USER=root
DB_PASSWORD=your-mysql-password
```

If you want to use a dedicated MySQL user instead of `root`, run in MySQL first:

```sql
CREATE DATABASE IF NOT EXISTS healthcare_doc_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'medidoc'@'localhost' IDENTIFIED BY 'your-strong-password';
GRANT ALL PRIVILEGES ON healthcare_doc_db.* TO 'medidoc'@'localhost';
FLUSH PRIVILEGES;
```

### Step 3.3 — Initialize Schema & Sample Accounts

Run once to create all 14 tables (`database/schema.sql`), hospitals, roles, sample reports, and demo users:

```powershell
python database/init_db.py
```

By default, `init_db.py` prints one-time generated passwords for the demo accounts in the terminal. To set deterministic passwords instead, pass environment variables before running `init_db.py` (or add them temporarily):

```powershell
$env:SEED_ADMIN_PASSWORD="AdminPassword123!"
$env:SEED_STAFF_PASSWORD="StaffPassword123!"
$env:SEED_PATIENT_PASSWORD="PatientPassword123!"
$env:SEED_PATIENT_TWO_PASSWORD="Patient2Password123!"
python database/init_db.py
```

Seeded login emails:
- **Hospital Admin:** `admin@citygeneral.example.org`
- **Hospital Staff:** `staff@citygeneral.example.org`
- **Patient 1:** `patient.one@example.org`
- **Patient 2:** `patient.two@example.org`

*(You can also register new patients via `/auth/register`.)*

---

## 4. Environment Configuration & Connecting LLM API Keys

The application supports optional cloud LLM enhancement via `app/services/llm_client.py` for:
- Plain-language report summarization (`app/services/summarizer_service.py`)
- Grounded RAG Q&A responses (`app/services/rag_service.py`)

**Without any LLM API key configured**, the system remains 100% functional using its built-in deterministic Medical NER, reference-range comparison engine, template clinical summaries, and ChromaDB extractive RAG pipeline.

> **Important:** `gemini-2.0-flash` was retired by Google on June 1, 2026. Use `gemini-3.8-flash` (default) with `gemini-3.5-flash-lite` fallback, or a free alternative like Groq or OpenRouter.

### Option A — Google Gemini API (Free Tier via Google AI Studio)

1. Sign in at [Google AI Studio](https://aistudio.google.com/) and click **Get API key** -> **Create API key**.
2. Add to `.env`:
   ```env
   LLM_PROVIDER=gemini
   LLM_API_KEY=AIzaSy...your-gemini-key...
   LLM_MODEL=gemini-3.8-flash
   LLM_FALLBACK_MODELS=gemini-3.5-flash-lite
   ```
   *(If `gemini-3.8-flash` hits a free-tier rate limit, the client automatically falls back to `gemini-3.5-flash-lite`.)*

### Option B — Groq API (Free Tier, Fast LPU Inference)

1. Sign in at [Groq Console](https://console.groq.com/) and generate an API key (`gsk_...`).
2. Add to `.env`:
   ```env
   LLM_PROVIDER=groq
   LLM_API_KEY=gsk_...your-groq-key...
   LLM_MODEL=llama-3.3-70b-versatile
   LLM_FALLBACK_MODELS=llama-3.1-8b-instant
   ```

### Option C — OpenRouter API (Free Tier Router)

1. Create an account at [OpenRouter](https://openrouter.ai/) and generate an API key (`sk-or-v1-...`).
2. Add to `.env`:
   ```env
   LLM_PROVIDER=openrouter
   LLM_API_KEY=sk-or-v1-...your-openrouter-key...
   LLM_MODEL=openrouter/free
   ```

### Option D — OpenAI or Custom OpenAI-Compatible Endpoint (e.g., Local Ollama)

- **OpenAI:**
  ```env
  LLM_PROVIDER=openai
  LLM_API_KEY=sk-...your-openai-key...
  LLM_MODEL=gpt-4o-mini
  ```
- **Local / Custom Endpoint:**
  ```env
  LLM_PROVIDER=openai_compatible
  LLM_BASE_URL=http://localhost:11434/v1/chat/completions
  LLM_API_KEY=ollama
  LLM_MODEL=llama3.2
  ```

### Verify `.env` Security

- Never commit `.env` to Git (`.gitignore` already excludes `.env`).
- Never log or share your API keys. Logs automatically strip/omit API keys from error messages.

---

## 5. Twilio WhatsApp Bot Integration (Free Sandbox)

The project uses **Twilio WhatsApp** (`app/routes/whatsapp.py`, `app/services/whatsapp_client.py`, `app/services/whatsapp_service.py`), which provides a **completely free WhatsApp Sandbox** on Twilio trial accounts (unlike Meta Business Cloud API).

### Step 5.1 — Create a Free Twilio Account & Activate WhatsApp Sandbox

1. Sign up for a free account at [Twilio Console](https://www.twilio.com/try-twilio) (no credit card required for trial).
2. On the Twilio Console **Account Dashboard**, copy:
   - **Account SID** (`AC...`) -> `TWILIO_ACCOUNT_SID`
   - **Auth Token** -> `TWILIO_AUTH_TOKEN`
3. In the left menu, open **Messaging > Try it out > Send a WhatsApp message**.
4. You will see the **Twilio Sandbox for WhatsApp** number (typically `+1 415 523 8886`) and a join phrase (e.g. `join example-word`).
5. **Join the Sandbox from your phone:** Send that exact `join ...` message from your personal WhatsApp to `+1 415 523 8886`. Twilio will confirm your device joined the Sandbox.

Add these to `.env`:

```env
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=your-twilio-auth-token
TWILIO_WHATSAPP_NUMBER=whatsapp:+14155238886
PUBLIC_BASE_URL=
APPOINTMENT_REMINDER_HOURS=24
```

### Step 5.2 — Expose Your Local Server with HTTPS (`ngrok`)

Twilio requires a public **HTTPS** URL to deliver inbound WhatsApp webhooks to your local desktop:

1. Install [ngrok](https://ngrok.com/) (or Cloudflare Tunnel `cloudflared`).
2. Start the Flask app first (`python app.py` on port `5000`, or Docker on `8000`), then run in another terminal:
   ```powershell
   ngrok http 5000
   ```
3. Copy the HTTPS forwarding URL printed by ngrok (for example `https://abc123.ngrok-free.app`) and set it in `.env` so Twilio can also fetch outgoing PDF/image attachments safely:
   ```env
   PUBLIC_BASE_URL=https://abc123.ngrok-free.app
   ```
   *(Restart Flask after updating `.env`. Note: Outgoing media attachments use short-lived HMAC-signed URLs `/whatsapp/media/<token>` that expire in 10 minutes.)*

### Step 5.3 — Configure the Webhook in Twilio Sandbox Settings

1. In Twilio Console, open **Messaging > Try it out > Send a WhatsApp message** and click the **Sandbox settings** tab.
2. In **When a message comes in**, enter:
   - **URL:** `https://<your-domain-or-ngrok>/whatsapp/webhook`
   - **Method:** `HTTP POST`
3. *(Optional)* In **Status callback URL**, you can also enter `https://<your-domain-or-ngrok>/whatsapp/webhook` (`HTTP POST`) to track `sent` / `delivered` / `failed` message statuses in the database.
4. Click **Save**.

> **Security Note:** Every incoming `POST /whatsapp/webhook` request is verified against Twilio's `X-Twilio-Signature` header (HMAC-SHA1) using `TWILIO_AUTH_TOKEN`. `ProxyFix` is enabled in `app/__init__.py` so `https://` URLs behind `ngrok` match Twilio's signature check.

### Step 5.4 — Production WhatsApp Templates (Optional Outside Sandbox)

In Twilio's free Sandbox, notifications and reminders work immediately as formatted messages with zero template pre-approval required. When upgrading to a paid registered WhatsApp Sender in production, you can optionally map approved Twilio Content Templates in `.env`:

- `TWILIO_REPORT_CONTENT_SID` (parameters: `1` Patient Name, `2` Report Title, `3` Report Code)
- `TWILIO_APPOINTMENT_CONTENT_SID` (parameters: `1` Patient Name, `2` Hospital Name, `3` Doctor Name, `4` Department, `5` Date/Time)
- `TWILIO_APPOINTMENT_UPDATE_CONTENT_SID` (parameters: `1` Patient Name, `2` Appointment Code, `3` Status, `4` Doctor Name, `5` Department, `6` Date/Time)

### Step 5.5 — Linking a Patient's WhatsApp Number & Testing Commands

1. Log in as a patient in the web portal and open **`/patient/whatsapp`**.
2. Enter your WhatsApp phone number in international format (e.g., `+919876543210` or `+15551234567` — must match the phone you used to join the Twilio Sandbox), check **opt-in consent**, and submit.
3. MediDoc AI sends a 6-digit OTP via Twilio to your WhatsApp. Enter the code on `/patient/whatsapp` **or** reply `VERIFY <6-digit-code>` directly in WhatsApp.
4. Once verified, send any command or file in WhatsApp:
   - `HELP` — List available commands
   - `MY REPORTS` — List your processed hospital & external reports
   - `SELECT <REPORT_CODE>` — Focus subsequent questions/summaries on a specific report
   - `SUMMARY` — Receive the plain-language summary for your active/latest report
   - `APPOINTMENTS` — View upcoming consultations
   - **Send a PDF or Photo** — Automatically ingests, OCRs, summarizes, indexes in ChromaDB, and replies
   - **Ask any question** (e.g., *"What is my hemoglobin level?"*, *"When is my next appointment?"*) — Answered via RAG / hospital database
5. **Hospital Staff Actions:**
   - Click **Send via WhatsApp** on a report page (`POST /reports/<id>/send-whatsapp`) to notify the linked patient.
   - Click **Dispatch 24h Reminders** on `/staff/appointments` (`POST /staff/appointments/reminders/dispatch`) to send due reminders without duplicates.

---

## 6. Running & Verifying the Application

### Run Automated Tests

```powershell
pytest -v
```
*(Expected: all 28 tests pass, assuming local MySQL is running and `.env` database credentials are valid.)*

### Start Development Server

```powershell
python app.py
```
Access at `http://127.0.0.1:5000` (health check: `http://127.0.0.1:5000/health`).

### Start Production Server

**Windows (Waitress):**
```powershell
waitress-serve --host=0.0.0.0 --port=8000 wsgi:app
```

**Linux / macOS (Gunicorn):**
```bash
gunicorn --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 120 wsgi:app
```

---

## 7. Docker & Docker Compose Commands (Local Run & Docker Hub Push)

This repository includes both [Dockerfile](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/Dockerfile) (bundles Python 3.12, Tesseract OCR, PyMuPDF, ChromaDB, Gunicorn) and [docker-compose.yml](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/docker-compose.yml) (runs both the Flask app and MySQL 8.0 with `database/schema.sql` auto-loaded).

### 7.1 — Run Locally with Docker Compose (Recommended on Any New Desktop)

1. Make sure `.env` exists and `DB_PASSWORD`, `SECRET_KEY`, and any LLM/WhatsApp keys are set. *(Note: `docker-compose.yml` automatically sets `DB_HOST=db` inside the `web` container, so you do not need to change `DB_HOST=127.0.0.1` in `.env`.)*
2. Start MySQL + Web app in the background:
   ```powershell
   docker compose up -d --build
   ```
3. Check running containers & logs:
   ```powershell
   docker compose ps
   docker compose logs -f web
   ```
4. Seed initial roles, hospitals, and sample accounts inside the container (run once after DB is healthy):
   ```powershell
   docker compose exec web python database/init_db.py
   ```
5. Open `http://localhost:8000` (and verify `http://localhost:8000/health`).
6. Stop containers (keeps MySQL data & uploaded files):
   ```powershell
   docker compose down
   ```
7. Full reset including MySQL volume deletion (destructive):
   ```powershell
   docker compose down -v
   ```

### 7.2 — Build, Tag & Push Image to Docker Hub

Replace `<dockerhub-username>` with your Docker Hub username:

```powershell
# 1. Authenticate with Docker Hub
docker login

# 2. Build the production image with version + latest tags
docker build -t <dockerhub-username>/intelligent-healthcare-doc-system:1.0.0 -t <dockerhub-username>/intelligent-healthcare-doc-system:latest .

# 3. Push both tags to Docker Hub
docker push <dockerhub-username>/intelligent-healthcare-doc-system:1.0.0
docker push <dockerhub-username>/intelligent-healthcare-doc-system:latest
```

*(Multi-architecture push for both Windows/Intel and Apple Silicon/ARM64 servers using Buildx:)*
```powershell
docker buildx build --platform linux/amd64,linux/arm64 -t <dockerhub-username>/intelligent-healthcare-doc-system:latest --push .
```

### 7.3 — Pull & Run Image on Another Desktop

On a destination server/desktop that already has `.env` (pointing `DB_HOST` to your MySQL instance) and persistent folders:

```powershell
docker pull <dockerhub-username>/intelligent-healthcare-doc-system:latest

docker run -d `
  --name medidoc-web `
  -p 8000:8000 `
  --env-file .env `
  -v "${PWD}/uploads:/app/uploads" `
  -v "${PWD}/vector_store:/app/vector_store" `
  -v "${PWD}/logs:/app/logs" `
  <dockerhub-username>/intelligent-healthcare-doc-system:latest
```

---

## 8. Troubleshooting & Security Checklist

- **`Can't connect to MySQL server on '127.0.0.1:3306'`**: Verify MySQL service is running, credentials in `.env` match, and run `python database/init_db.py`. In Docker Compose, confirm `db` container is `healthy` (`docker compose ps`).
- **`TesseractNotFoundError` / OCR failure on images**: Install Tesseract OCR for your OS and set `TESSERACT_CMD` in `.env` if not on system `PATH` (not needed inside Docker, where Tesseract is pre-installed).
- **LLM falls back to local NLP**: Check `logs/` for HTTP status warnings (e.g., `401` invalid key, `429` free-tier rate limit, or retired model IDs). Verify `LLM_PROVIDER`, `LLM_API_KEY`, and `LLM_MODEL` (e.g. `gemini-3.8-flash` or Groq `llama-3.3-70b-versatile`).
- **WhatsApp webhook returns `403`**: Confirm `TWILIO_AUTH_TOKEN` matches your Twilio Console Auth Token and that the Sandbox webhook URL in Twilio uses the exact `https://` URL (with `ProxyFix` handling `X-Forwarded-Proto` behind `ngrok`).
- **Production HTTPS cookies**: Set `SESSION_COOKIE_SECURE=true` in `.env` only when serving behind HTTPS (TLS reverse proxy, Render, Nginx, etc.); leave `false` for plain `http://localhost` testing.
