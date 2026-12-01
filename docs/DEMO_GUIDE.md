# Final Project Demonstration Guide

This guide walks through demonstrating all major features and the three end-to-end workflows of the **Intelligent Healthcare Document Understanding System**.

## Prerequisites

1. Ensure MySQL is running and initialized (`python database/init_db.py`).
2. Ensure the Flask server is running:
   ```powershell
   .\venv\Scripts\python.exe app.py
   ```
3. Open `http://127.0.0.1:5000` in your browser.

---

## Demo Script

### Part 1: Foundation, Health & Authentication
1. Show the landing page (`/`) and live status card calling `/health`.
2. Sign in as **Hospital Administrator** at `/auth/admin-login` (using the seeded admin credentials from `init_db.py`).
3. Highlight the **Admin Dashboard** metrics: Total Patients, Total Reports, Recently Uploaded Reports, Upcoming Appointments, and Authorized Staff.

### Part 2: Workflow 1 — Hospital Report Upload → Summary & WhatsApp Delivery
1. Navigate to **Upload Report** (`/reports/upload`).
2. Select a patient (e.g., `Alice Morgan / PAT-1001`), enter a title and report type (`Lab Report`), choose Document Source `Hospital`, and upload a PDF lab report.
3. Show the **Report Details** page (`/reports/<id>`) displaying:
   - **AI-Generated Report Summary** (non-diagnostic overview, main findings, doctor questions)
   - **Extracted Medical Information** (color-coded `Within reference range`, `Below reference range`, `Above reference range`, or `Not available`)
   - **Original Document & Extracted Text**
4. If the patient's WhatsApp is linked and verified, click **Send via WhatsApp** to demonstrate approved template notification + attachment delivery.

### Part 3: Workflow 2 — Patient Portal, External Upload (OCR) & Multi-Turn RAG Q&A
1. Sign out and log in as **Patient** at `/auth/login`.
2. Show the **Patient Dashboard** (`/patient/dashboard`): Patient Profile, Hospital vs. External report tabs, Recently Processed Documents, and Upcoming Appointments.
3. Visit **Upload Document** (`/patient/upload`) and upload an external scanned PDF or PNG medical report image; highlight the live 4-step progress bar (`Upload File` → `Text / OCR` → `NLP Summary` → `Index for Q&A`).
4. Open **Ask AI** (`/qa/`), select the uploaded report, and ask:
   - *"What are my test values?"*
   - *"What does Hemoglobin mean?"*
   - *"What did my brain MRI show?"* (demonstrates safe insufficient-information handling when absent from the report).
5. Visit **My Reports** (`/patient/reports`) and demonstrate that an **External** report can be deleted while a **Hospital** report is protected by retention policy.

### Part 4: Workflow 3 — Hospital Appointments & Automated 24h Reminders
1. Sign back in as **Hospital Admin / Staff** and open **Appointments** (`/staff/appointments`).
2. Schedule a new consultation within the next 24 hours (specifying Doctor Name, Department, Date, and Time).
3. Click **Dispatch Due 24h Reminders** and show the **WhatsApp Reminder Logs & Delivery Status** table (plus duplicate prevention when clicked again).
4. Show the patient's **Appointments** page (`/patient/appointments`) and demonstrate asking *"When is my next appointment?"*, *"Who is my doctor?"*, and *"Which department should I visit?"* in chat.

---

## Recommended Screenshots for Final Report Submission
1. Landing Page with Live Health Check (`/`)
2. Hospital Admin Dashboard (`/admin/dashboard`)
3. Hospital Report Upload & Extracted Lab Reference Comparison (`/reports/<id>`)
4. Patient-Friendly Medical Summary Page (`/reports/<id>/summary`)
5. Patient Dashboard & External Upload Progress (`/patient/dashboard`, `/patient/upload`)
6. Multi-Turn RAG Question Answering Interface (`/qa/`)
7. Hospital Appointments & Reminder Delivery Logs (`/staff/appointments`)
8. WhatsApp Settings & Activity Logs (`/patient/whatsapp`)
