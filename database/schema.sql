-- Phase 1 & Phase 2: Database Schema
-- Intelligent Healthcare Document Understanding System

CREATE DATABASE IF NOT EXISTS healthcare_doc_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE healthcare_doc_db;

-- 1. Roles Table
CREATE TABLE IF NOT EXISTS roles (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(50) NOT NULL UNIQUE,
    description VARCHAR(255) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 2. Hospitals Table
CREATE TABLE IF NOT EXISTS hospitals (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    code VARCHAR(50) NOT NULL UNIQUE,
    address VARCHAR(255) NULL,
    phone VARCHAR(30) NULL,
    email VARCHAR(120) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 3. Users Table (Central authentication identity)
CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    role_id INT NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    phone VARCHAR(30) NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_users_role
        FOREIGN KEY (role_id) REFERENCES roles(id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    INDEX idx_users_role_id (role_id),
    INDEX idx_users_email (email)
) ENGINE=InnoDB;

-- 4. Patients Table (1-to-1 extension of users for patient accounts)
CREATE TABLE IF NOT EXISTS patients (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL UNIQUE,
    patient_code VARCHAR(40) NOT NULL UNIQUE,
    date_of_birth DATE NULL,
    gender ENUM('Male', 'Female', 'Other', 'Prefer not to say') NULL,
    blood_group VARCHAR(10) NULL,
    address VARCHAR(255) NULL,
    emergency_contact VARCHAR(100) NULL,
    primary_hospital_id INT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_patients_user
        FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_patients_hospital
        FOREIGN KEY (primary_hospital_id) REFERENCES hospitals(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    INDEX idx_patients_hospital_id (primary_hospital_id)
) ENGINE=InnoDB;

-- 5. Hospital Staff Table (1-to-1 extension of users for hospital admins & staff)
CREATE TABLE IF NOT EXISTS hospital_staff (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL UNIQUE,
    hospital_id INT NOT NULL,
    employee_id VARCHAR(50) NOT NULL UNIQUE,
    department VARCHAR(100) NULL,
    designation VARCHAR(100) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_staff_user
        FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_staff_hospital
        FOREIGN KEY (hospital_id) REFERENCES hospitals(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    INDEX idx_staff_hospital_id (hospital_id)
) ENGINE=InnoDB;

-- 6. Medical Reports Table
CREATE TABLE IF NOT EXISTS medical_reports (
    id INT AUTO_INCREMENT PRIMARY KEY,
    report_code VARCHAR(40) NOT NULL UNIQUE,
    patient_id INT NOT NULL,
    hospital_id INT NULL,
    uploaded_by_staff_id INT NULL,
    report_title VARCHAR(200) NOT NULL,
    report_type VARCHAR(80) NOT NULL,
    file_path VARCHAR(500) NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    file_size_bytes INT UNSIGNED NOT NULL,
    mime_type VARCHAR(100) NOT NULL,
    upload_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    document_source ENUM('Hospital', 'External') NOT NULL DEFAULT 'Hospital',
    report_source VARCHAR(60) NOT NULL DEFAULT 'Hospital Upload',
    processing_status ENUM('Uploaded', 'Processing', 'Completed', 'Failed') NOT NULL DEFAULT 'Uploaded',
    detected_doc_format VARCHAR(40) NULL,
    extraction_method VARCHAR(40) NULL,
    page_count INT NULL,
    ocr_applied TINYINT(1) NOT NULL DEFAULT 0,
    extracted_text LONGTEXT NULL,
    extracted_text_path VARCHAR(500) NULL,
    processing_error TEXT NULL,
    processed_at TIMESTAMP NULL,
    notes TEXT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_reports_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_reports_hospital
        FOREIGN KEY (hospital_id) REFERENCES hospitals(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    CONSTRAINT fk_reports_staff
        FOREIGN KEY (uploaded_by_staff_id) REFERENCES hospital_staff(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    INDEX idx_reports_patient_id (patient_id),
    INDEX idx_reports_hospital_id (hospital_id),
    INDEX idx_reports_upload_date (upload_date),
    INDEX idx_reports_status (processing_status),
    INDEX idx_reports_doc_source (document_source)
) ENGINE=InnoDB;

-- 7. Appointments Table (Phase 3 & Phase 9: Hospital Consultation Scheduling)
CREATE TABLE IF NOT EXISTS appointments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    appointment_code VARCHAR(40) NULL UNIQUE,
    patient_id INT NOT NULL,
    hospital_id INT NOT NULL,
    staff_id INT NULL,
    doctor_name VARCHAR(150) NOT NULL DEFAULT 'Assigned Physician',
    department VARCHAR(100) NOT NULL DEFAULT 'General Medicine',
    appointment_date DATETIME NOT NULL,
    appointment_day DATE NULL,
    appointment_time TIME NULL,
    reason VARCHAR(255) NULL,
    status ENUM('Scheduled', 'Rescheduled', 'Completed', 'Cancelled') NOT NULL DEFAULT 'Scheduled',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_appointments_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_appointments_hospital
        FOREIGN KEY (hospital_id) REFERENCES hospitals(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_appointments_staff
        FOREIGN KEY (staff_id) REFERENCES hospital_staff(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    INDEX idx_appointments_hospital_date (hospital_id, appointment_date),
    INDEX idx_appointments_patient_id (patient_id)
) ENGINE=InnoDB;

-- 14. Appointment Reminders Table (Phase 9: 24h Reminders, Updates & Deduplication)
CREATE TABLE IF NOT EXISTS appointment_reminders (
    id INT AUTO_INCREMENT PRIMARY KEY,
    appointment_id INT NOT NULL,
    patient_id INT NOT NULL,
    hospital_id INT NOT NULL,
    reminder_type ENUM('24h_reminder', 'schedule_update', 'cancellation_notice') NOT NULL DEFAULT '24h_reminder',
    reminder_key VARCHAR(150) NOT NULL UNIQUE,
    scheduled_for DATETIME NOT NULL,
    delivery_status ENUM('Pending', 'Sent', 'DryRun', 'Skipped', 'Failed') NOT NULL DEFAULT 'Pending',
    wa_message_id VARCHAR(150) NULL,
    error_detail TEXT NULL,
    sent_at TIMESTAMP NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_reminders_appointment
        FOREIGN KEY (appointment_id) REFERENCES appointments(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_reminders_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_reminders_hospital
        FOREIGN KEY (hospital_id) REFERENCES hospitals(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    INDEX idx_reminders_status_sched (delivery_status, scheduled_for)
) ENGINE=InnoDB;

-- 8. Medical Entities Table (Phase 5: Medical NER)
CREATE TABLE IF NOT EXISTS medical_entities (
    id INT AUTO_INCREMENT PRIMARY KEY,
    report_id INT NOT NULL,
    entity_type ENUM(
        'Disease',
        'Symptom',
        'Medicine',
        'Medical Test',
        'Test Value',
        'Unit',
        'Date',
        'Medical Observation'
    ) NOT NULL,
    entity_text VARCHAR(255) NOT NULL,
    normalized_value VARCHAR(255) NULL,
    reference_range VARCHAR(120) NULL,
    range_status ENUM(
        'Within reference range',
        'Below reference range',
        'Above reference range',
        'Not available'
    ) NOT NULL DEFAULT 'Not available',
    source_context TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_entities_report
        FOREIGN KEY (report_id) REFERENCES medical_reports(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    INDEX idx_entities_report_id (report_id),
    INDEX idx_entities_type (entity_type)
) ENGINE=InnoDB;

-- 9. Report Summaries Table (Phase 5: Patient-Friendly Summaries)
CREATE TABLE IF NOT EXISTS report_summaries (
    id INT AUTO_INCREMENT PRIMARY KEY,
    report_id INT NOT NULL UNIQUE,
    report_type VARCHAR(100) NOT NULL,
    main_findings LONGTEXT NOT NULL,
    important_test_values LONGTEXT NOT NULL,
    medical_terms_explained LONGTEXT NOT NULL,
    important_observations LONGTEXT NOT NULL,
    suggested_questions LONGTEXT NOT NULL,
    patient_friendly_overview TEXT NOT NULL,
    summarizer_engine VARCHAR(50) NOT NULL DEFAULT 'structured_clinical_nlp',
    is_incomplete_report TINYINT(1) NOT NULL DEFAULT 0,
    disclaimer TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_summaries_report
        FOREIGN KEY (report_id) REFERENCES medical_reports(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE
) ENGINE=InnoDB;

-- 10. RAG Q&A Sessions Table (Phase 6: Conversation Sessions per Report)
CREATE TABLE IF NOT EXISTS qa_sessions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_id INT NOT NULL,
    report_id INT NOT NULL,
    title VARCHAR(200) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_qa_sessions_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_qa_sessions_report
        FOREIGN KEY (report_id) REFERENCES medical_reports(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    INDEX idx_qa_sessions_patient_report (patient_id, report_id)
) ENGINE=InnoDB;

-- 11. RAG Q&A Messages Table (Phase 6: Multi-turn Conversation History)
CREATE TABLE IF NOT EXISTS qa_messages (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NOT NULL,
    role ENUM('user', 'assistant') NOT NULL,
    message_text LONGTEXT NOT NULL,
    citations LONGTEXT NULL,
    is_grounded TINYINT(1) NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_qa_messages_session
        FOREIGN KEY (session_id) REFERENCES qa_sessions(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    INDEX idx_qa_messages_session_id (session_id)
) ENGINE=InnoDB;

-- 12. WhatsApp Account Links Table (Phase 8: Verified Patient Phone & Consent)
CREATE TABLE IF NOT EXISTS whatsapp_links (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_id INT NOT NULL UNIQUE,
    phone_number VARCHAR(30) NOT NULL UNIQUE,
    is_verified TINYINT(1) NOT NULL DEFAULT 0,
    opt_in_consent TINYINT(1) NOT NULL DEFAULT 0,
    verification_code_hash VARCHAR(255) NULL,
    verification_expires_at DATETIME NULL,
    verified_at TIMESTAMP NULL,
    active_report_id INT NULL,
    active_qa_session_id INT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_wa_link_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_wa_link_report
        FOREIGN KEY (active_report_id) REFERENCES medical_reports(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    CONSTRAINT fk_wa_link_session
        FOREIGN KEY (active_qa_session_id) REFERENCES qa_sessions(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    INDEX idx_wa_link_phone (phone_number)
) ENGINE=InnoDB;

-- 13. WhatsApp Message Logs Table (Phase 8: Inbound/Outbound Audit & Error Logging)
CREATE TABLE IF NOT EXISTS whatsapp_message_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_id INT NULL,
    phone_number VARCHAR(30) NOT NULL,
    direction ENUM('inbound', 'outbound') NOT NULL,
    message_type VARCHAR(40) NOT NULL,
    wa_message_id VARCHAR(150) NULL,
    report_id INT NULL,
    message_body LONGTEXT NULL,
    delivery_status VARCHAR(40) NOT NULL DEFAULT 'received',
    error_detail TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_wa_log_patient
        FOREIGN KEY (patient_id) REFERENCES patients(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    CONSTRAINT fk_wa_log_report
        FOREIGN KEY (report_id) REFERENCES medical_reports(id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    INDEX idx_wa_log_phone (phone_number),
    INDEX idx_wa_log_patient (patient_id),
    INDEX idx_wa_log_wa_id (wa_message_id)
) ENGINE=InnoDB;
