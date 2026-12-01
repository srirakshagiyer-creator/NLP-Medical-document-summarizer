# Intelligent Healthcare Document Understanding System — Final Project Documentation

## 1. Project Abstract

The **Intelligent Healthcare Document Understanding System (MediDoc AI)** is a full-stack clinical document management, medical Natural Language Processing (NLP), Retrieval-Augmented Generation (RAG), and Twilio WhatsApp Bot platform built with Python Flask and MySQL. The platform bridges the communication gap between hospital systems and patients by securely storing hospital-generated reports and patient-uploaded external medical records, extracting text from both digital PDFs (PyMuPDF) and scanned documents/images (Tesseract OCR), performing Medical Named Entity Recognition (NER) and reference-range comparison without inventing missing ranges, generating patient-friendly non-diagnostic summaries, answering grounded multi-turn questions via ChromaDB semantic retrieval, and delivering consultation schedules, 24-hour appointment reminders, and report summaries through WhatsApp.

---

## 2. Problem Statement

Patients routinely receive laboratory reports, radiology notes, prescriptions, and discharge summaries containing dense clinical terminology, abbreviations, and numeric test results that are difficult to interpret outside a clinic visit. Furthermore, records are often fragmented across multiple hospitals and external diagnostic laboratories. Traditional patient portals act only as static file repositories without interactive explanations, automated text extraction from scanned documents, or timely mobile delivery via channels patients already use daily such as WhatsApp. Conversely, generic AI chatbots risk hallucinating medical values, inventing reference ranges, exposing cross-patient data, or offering unsafe diagnoses.

---

## 3. Objectives

1. Build a modular, role-based Flask + MySQL web platform supporting **Patients**, **Hospital Staff**, and **Hospital Administrators** with strict patient-level data isolation.
2. Enable hospital staff to search patients, upload and manage medical reports (PDF and medical images), and schedule/update patient consultations.
3. Enable patients to upload external medical documents, track processing status, view plain-language summaries, and delete external copies under institutional retention rules.
4. Implement an automated text extraction pipeline using **PyMuPDF** for digital PDFs and **Tesseract OCR** for scanned PDFs and medical images.
5. Perform **Medical NER** across 8 clinical entity types (`Disease`, `Symptom`, `Medicine`, `Medical Test`, `Test Value`, `Unit`, `Date`, `Medical Observation`) and compare test values strictly against reference ranges stated in the report.
6. Implement a **ChromaDB RAG** pipeline with page/report citations, multi-turn conversation history, and strict refusal when information is absent or diagnostic/medication advice is requested.
7. Integrate with the **Twilio WhatsApp Bot API** using opt-in consent, OTP phone verification, sandbox/template notifications, inbound document processing, and automated 24-hour appointment reminders.

---

## 4. System Architecture

```mermaid
flowchart TD
    UserWeb["Patient / Hospital Staff / Admin (Bootstrap 5 Web UI)"] --> FlaskApp["Flask Application Factory (app.py / wsgi.py)"]
    TwilioWA["WhatsApp User (Twilio Sandbox Webhook)"] -->|"HTTPS + X-Twilio-Signature"| FlaskApp

    subgraph CoreApp["Modular Flask Blueprints & Services"]
        AuthRBAC["Auth & RBAC (auth.py, utils/auth.py)"]
        ReportMgmt["Report & Patient Management (report.py, staff.py, admin.py)"]
        DocProc["Document Processor (PyMuPDF + Tesseract OCR)"]
        MedNLP["Medical NER & Summarizer (medical_nlp_service.py, summarizer_service.py)"]
        RAG["RAG Q&A Engine (chunking_service.py, rag_service.py)"]
        ApptSvc["Appointments & 24h Reminders (appointment_service.py)"]
        WASvc["WhatsApp Service & Client (whatsapp_service.py, whatsapp_client.py)"]
    end

    FlaskApp --> AuthRBAC
    FlaskApp --> ReportMgmt
    FlaskApp --> WASvc

    ReportMgmt --> DocProc
    WASvc --> DocProc
    DocProc --> MedNLP
    MedNLP --> RAG
    WASvc --> RAG
    WASvc --> ApptSvc

    AuthRBAC --> MySQL[("MySQL 8.0 (healthcare_doc_db)")]
    ReportMgmt --> MySQL
    MedNLP --> MySQL
    ApptSvc --> MySQL
    WASvc --> MySQL

    DocProc --> FileStore[("Private Disk Storage: uploads/reports & uploads/extracted")]
    RAG --> ChromaDB[("ChromaDB Vector Store: vector_store/chroma")]
```

---

## 5. Database ER Diagram

```mermaid
erDiagram
    roles ||--o{ users : assigns
    hospitals ||--o{ hospital_staff : employs
    hospitals ||--o{ patients : primary_care
    hospitals ||--o{ medical_reports : issues
    hospitals ||--o{ appointments : hosts

    users ||--o| patients : extends
    users ||--o| hospital_staff : extends
    hospital_staff ||--o{ medical_reports : uploads
    hospital_staff ||--o{ appointments : schedules

    patients ||--o{ medical_reports : owns
    patients ||--o{ appointments : attends
    patients ||--o{ qa_sessions : initiates
    patients ||--o| whatsapp_links : links
    patients ||--o{ whatsapp_message_logs : logs

    medical_reports ||--o{ medical_entities : contains
    medical_reports ||--o| report_summaries : summarizes
    medical_reports ||--o{ qa_sessions : scopes

    qa_sessions ||--o{ qa_messages : stores
    appointments ||--o{ appointment_reminders : triggers
```

---

## 6. Data Flow Diagram (Level 1)

```mermaid
flowchart LR
    Patient["Patient"] -->|"1. Register / Login / Upload External Doc"| AuthPortal["Web Portal"]
    Staff["Hospital Staff / Admin"] -->|"2. Upload Hospital Report / Schedule Appt"| StaffPortal["Admin & Staff Portal"]

    AuthPortal -->|"Validate & Store File"| Storage["Private File Store (uploads/)"]
    StaffPortal -->|"Validate & Store File"| Storage

    Storage -->|"PyMuPDF / Tesseract OCR"| TextClean["Cleaned Text & Per-Page JSON"]
    TextClean -->|"Medical NER & Range Check"| SummaryDB["MySQL (medical_entities, report_summaries)"]
    TextClean -->|"Overlapping Chunks + Metadata"| VectorDB["ChromaDB (patient_id, report_id, page_number)"]

    Patient -->|"3. Ask Report Question (Web or WhatsApp)"| RAGQuery["Semantic Retrieval (Scoped by patient_id + report_id)"]
    VectorDB -->|"Top-K Grounded Chunks"| RAGQuery
    RAGQuery -->|"Grounded Answer + Citations"| Patient

    StaffPortal -->|"Schedule / Update Appt"| ApptDB["MySQL (appointments, appointment_reminders)"]
    ApptDB -->|"24h Due Check + Dedup Key"| TwilioAPI["Twilio WhatsApp API"]
    WACloud -->|"Approved Template Notification"| Patient
```

---

## 7. Module Descriptions

| Module | Key Files | Responsibilities |
| :--- | :--- | :--- |
| **1. Core & Security** | `app/__init__.py`, `config.py`, `app/utils/logger.py`, `wsgi.py` | Application factory, environment configuration, security headers, `no-store` cache policy, and privacy-redacting rotating logger. |
| **2. Authentication & RBAC** | `app/routes/auth.py`, `app/services/auth_service.py`, `app/utils/auth.py`, `app/models/user_model.py` | Patient registration, patient & admin/staff logins, Werkzeug password hashing, session management, and `@login_required` / `@roles_required` access control. |
| **3. Hospital Admin & Report Management** | `app/routes/admin.py`, `app/routes/staff.py`, `app/routes/report.py`, `app/services/report_service.py`, `app/models/report_model.py` | Admin metrics dashboard, patient search, PDF/image magic-byte & size validation, UUID file storage, metadata editing, and retention-policy deletion. |
| **4. Document Processing & OCR** | `app/services/document_processor.py` | Detects text PDFs vs. scanned/hybrid PDFs vs. images; extracts text via PyMuPDF and applies Tesseract OCR where selectable text is absent. |
| **5. Medical NLP & Summarization** | `app/services/medical_nlp_service.py`, `app/services/summarizer_service.py`, `app/models/nlp_model.py` | Extracts 8 medical entity types, compares lab values strictly against report-stated ranges, explains medical terms simply, and stores non-diagnostic summaries. |
| **6. RAG Question Answering** | `app/services/chunking_service.py`, `app/services/rag_service.py`, `app/models/qa_model.py`, `app/routes/qa.py` | Chunks documents with `patient_id`/`report_id`/`page_number` metadata, indexes embeddings in ChromaDB, retrieves patient-scoped chunks, and tracks multi-turn sessions. |
| **7. Patient Dashboard & Portal** | `app/routes/patient.py`, `static/js/patient.js`, `static/css/style.css`, `app/templates/patient/*` | Responsive dashboard, Hospital vs. External report tabs, AJAX upload progress indicator, tabbed report detail view, and external document deletion. |
| **8. WhatsApp Business Integration** | `app/routes/whatsapp.py`, `app/services/whatsapp_client.py`, `app/services/whatsapp_service.py`, `app/models/whatsapp_model.py` | Webhook challenge & HMAC signature verification, OTP phone verification & opt-in consent, report delivery, commands (`HELP`, `MY REPORTS`, `SUMMARY`, `SELECT`, `APPOINTMENTS`), inbound PDF/image processing, and audit logs. |
| **9. Appointments & Reminders** | `app/models/appointment_model.py`, `app/services/appointment_service.py`, `app/templates/staff/appointments.html`, `app/templates/patient/appointments.html` | Consultation CRUD, schedule-change notifications, deduplicated 24-hour WhatsApp template reminders, and MySQL-backed appointment/doctor/department Q&A. |

---

## 8. Testing Results

Full automated test suite executed via `pytest -v` against MySQL `8.0.43`, PyMuPDF `1.25.3`, Tesseract OCR `v5.4.0.20240606`, and ChromaDB `1.5.9`:

- **Total Tests Collected:** 27
- **Passed:** 27 (100%)
- **Failed:** 0
- **Execution Time:** 30.30s

| Test Suite | Tests | Scope Verified | Result |
| :--- | :---: | :--- | :---: |
| `tests/test_app.py` | 5 | App factory, `.env` loading, `/` landing page, `/health`, MySQL connection | **5/5 PASSED** |
| `tests/test_auth.py` | 6 | Registration validation, password hashing, patient/admin/staff login & logout, RBAC & `403` isolation | **6/6 PASSED** |
| `tests/test_reports.py` | 2 | Admin dashboard sections, patient search, PDF/image upload validation, metadata editing, `403` isolation | **2/2 PASSED** |
| `tests/test_processing.py` | 3 | Text PDF extraction, external upload + image OCR + scanned PDF OCR, corrupted/blank error handling | **3/3 PASSED** |
| `tests/test_nlp_summarization.py` | 3 | 8-category Medical NER, reference-range comparison without invention, DB persistence, incomplete report handling | **3/3 PASSED** |
| `tests/test_rag_qa.py` | 1 | Page-aware chunking, ChromaDB retrieval, multi-turn Q&A, unsupported refusal, cross-patient `403` isolation | **1/1 PASSED** |
| `tests/test_patient_portal.py` | 2 | Patient auth guard, dashboard sections, AJAX upload, report detail tabs, retention policy deletion rules | **2/2 PASSED** |
| `tests/test_whatsapp.py` | 2 | Twilio webhook verification/HMAC-SHA1/malformed payload, OTP verification, hospital delivery, commands, inbound PDF, RAG (mocked Twilio API) | **2/2 PASSED** |
| `tests/test_appointments.py` | 1 | Staff appointment creation, cancellation suppression, 24h WhatsApp reminders, deduplication, schedule updates, DB Q&A | **1/1 PASSED** |
| `tests/test_e2e_workflows.py` | 2 | Security headers, log redaction, path-traversal guard, and End-to-End Workflows 1, 2, and 3 | **2/2 PASSED** |

---

## 9. UI Screens & Demonstration Walkthrough

Live application routes available when running `python app.py` (`http://127.0.0.1:5000`):
- **Landing Page & Health Check:** `/` and `/health`
- **Authentication Portals:** `/auth/register`, `/auth/login`, `/auth/admin-login`, `/auth/logout`
- **Hospital Admin & Staff Portal:** `/admin/dashboard`, `/staff/dashboard`, `/staff/patients`, `/staff/appointments`, `/reports/upload`, `/reports/<id>`
- **Patient Portal:** `/patient/dashboard`, `/patient/reports`, `/patient/upload`, `/patient/appointments`, `/patient/whatsapp`, `/reports/<id>/summary`, `/qa/`

See [DEMO_GUIDE.md](file:///c:/Users/Navya/Desktop/NLP-Hospital%20document/intelligent-healthcare-document-system/docs/DEMO_GUIDE.md) for the complete live demonstration script covering Workflows 1, 2, and 3 (and recommended screenshots to capture for academic/project submission).

---

## 10. Future Enhancements

1. **Background Task Queue (Celery / Redis):** Offload high-volume multi-page OCR and batch reminder dispatch to asynchronous worker queues.
2. **Multilingual OCR & Translation:** Support regional language medical prescriptions and multilingual patient summaries.
3. **HL7 FHIR / EHR Interoperability:** Import and export structured lab observations and appointments using HL7 FHIR R4 bundles.
4. **Trend Analytics Dashboard:** Visualize longitudinal lab parameter trends (e.g., HbA1c or Cholesterol over time) across a patient's historical reports.
5. **Two-Factor Authentication (2FA) for Hospital Staff:** Add TOTP/MFA protection for clinical staff and hospital administrator accounts.
