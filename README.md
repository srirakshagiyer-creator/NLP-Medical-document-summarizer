# Intelligent Healthcare Document Understanding System (MediDoc AI)

## Project Introduction

The **Intelligent Healthcare Document Understanding System** is an end-to-end web and WhatsApp-enabled clinical document platform built with **Python Flask**, **MySQL**, **PyMuPDF**, **Tesseract OCR**, **ChromaDB**, and **Bootstrap 5**. It enables hospitals to manage and deliver medical reports and appointments while empowering patients to upload external documents, read plain-language non-diagnostic summaries, and ask grounded questions about their own medical records.

## Key Features

- **Role-Based Authentication & Access Control:** Separate portals and permissions for **Patients**, **Hospital Staff**, and **Hospital Administrators** with Werkzeug password hashing and strict patient-level data isolation.
- **Hospital & External Report Management:** Upload PDF and medical report images with magic-byte & size validation, UUID storage, metadata updates, and institutional retention-policy enforcement.
- **Document Processing & OCR Pipeline:** Automatic detection of text-based PDFs (PyMuPDF) vs. scanned PDFs and images (Tesseract OCR) with per-page text preservation and error handling.
- **Medical NER & Grounded Summarization:** Extracts 8 medical entity categories (`Disease`, `Symptom`, `Medicine`, `Medical Test`, `Test Value`, `Unit`, `Date`, `Medical Observation`), compares lab values strictly against report-stated reference ranges without inventing missing ranges, and generates patient-friendly summaries with doctor discussion questions.
- **RAG Question Answering (ChromaDB):** Page-aware chunking and semantic retrieval strictly scoped to `patient_id` and `report_id`, multi-turn conversation history in MySQL, report/page citations, and safe refusals for unsupported or diagnostic questions.
- **Twilio WhatsApp Bot Integration:** Opt-in consent, OTP phone verification, HMAC-SHA1 (`X-Twilio-Signature`) webhook security, hospital report & media delivery, inbound PDF/image processing, commands (`HELP`, `MY REPORTS`, `SUMMARY`, `SELECT`, `APPOINTMENTS`), and automated 24-hour appointment reminders.

## Technology Stack

- **Backend:** Python 3.12, Flask 3.1, Waitress / Gunicorn
- **Database:** MySQL 8.0 (`mysql-connector-python`)
- **Document Processing & OCR:** PyMuPDF (`fitz`), Tesseract OCR (`pytesseract`), Pillow
- **Vector Store & RAG:** ChromaDB (`chromadb`), NumPy, optional OpenAI / Gemini API support
- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5.3, Bootstrap Icons
- **Testing:** `pytest` (27 automated unit, integration, security, and end-to-end workflow tests)

## Installation & Setup

1. **Navigate to the project directory:**
   ```powershell
   cd intelligent-healthcare-document-system
   ```

2. **Create and activate a Python virtual environment:**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

3. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```
   Ensure **Tesseract OCR** is installed on your system (or set `TESSERACT_CMD` in `.env`).

4. **Configure environment variables:**
   Copy `.env.example` to `.env` and set `SECRET_KEY`, MySQL credentials (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`), and optional LLM (`gemini-3.8-flash` / Groq) / Twilio WhatsApp Sandbox settings. See [SETUP_GUIDE.md](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/SETUP_GUIDE.md) for full instructions.

5. **Initialize the MySQL database and sample users:**
   ```powershell
   python database/init_db.py
   ```

6. **Run the test suite:**
   ```powershell
   pytest -v
   ```

7. **Run the application:**
   - **Development:** `python app.py`
   - **Production (Windows):** `waitress-serve --host=127.0.0.1 --port=8000 wsgi:app`
   - **Production (Linux / Docker):** `gunicorn --bind 0.0.0.0:8000 --workers 2 --threads 4 wsgi:app`

## Documentation

- [Complete Project Documentation (Architecture, ER Diagram, DFD, Test Results)](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/docs/PROJECT_DOCUMENTATION.md)
- [Production Deployment Guide](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/docs/DEPLOYMENT_GUIDE.md)
- [Project Demonstration Guide](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/docs/DEMO_GUIDE.md)

## Project Folder Structure

```text
intelligent-healthcare-document-system/
├── app.py
├── wsgi.py
├── config.py
├── requirements.txt
├── Dockerfile
├── Procfile
├── render.yaml
├── .env.example
├── .gitignore
├── app/
│   ├── __init__.py
│   ├── models/        # user_model, report_model, nlp_model, qa_model, whatsapp_model, appointment_model
│   ├── routes/        # main, auth, admin, staff, patient, report, qa, whatsapp
│   ├── services/      # auth_service, report_service, document_processor, medical_nlp_service, summarizer_service, chunking_service, rag_service, whatsapp_client, whatsapp_service, appointment_service
│   ├── utils/         # db, auth, logger
│   └── templates/     # Bootstrap 5 UI templates across all portals & error pages
├── static/            # css/, js/, images/
├── uploads/           # Private report & extracted text storage (gitignored)
├── vector_store/      # Persistent ChromaDB storage (gitignored)
├── logs/              # Privacy-redacted rotating logs (gitignored)
├── database/          # schema.sql, init_db.py
├── docs/              # PROJECT_DOCUMENTATION.md, DEPLOYMENT_GUIDE.md, DEMO_GUIDE.md
└── tests/             # 27 automated tests covering Phases 1–10
```
