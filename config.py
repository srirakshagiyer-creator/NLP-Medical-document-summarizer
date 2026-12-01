import os
from datetime import timedelta
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Base configuration loaded from environment variables."""

    SECRET_KEY = os.getenv("SECRET_KEY")
    FLASK_ENV = os.getenv("FLASK_ENV", "development")

    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_NAME = os.getenv("DB_NAME")
    DB_USER = os.getenv("DB_USER")
    DB_PASSWORD = os.getenv("DB_PASSWORD")

    UPLOAD_FOLDER = str(BASE_DIR / "uploads")
    EXTRACTED_TEXT_FOLDER = str(BASE_DIR / "uploads" / "extracted")
    MAX_REPORT_FILE_SIZE_BYTES = int(os.getenv("MAX_REPORT_FILE_SIZE_MB", "10")) * 1024 * 1024
    MAX_CONTENT_LENGTH = MAX_REPORT_FILE_SIZE_BYTES + (512 * 1024)
    ALLOWED_REPORT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"}
    TESSERACT_CMD = os.getenv("TESSERACT_CMD")

    # Optional LLM Configuration for Medical Summarization & RAG Q&A
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower()
    LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
    LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
    LLM_FALLBACK_MODELS = os.getenv("LLM_FALLBACK_MODELS", "").strip()
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip()

    # Vector Store & RAG Configuration
    CHROMA_PERSIST_DIR = os.getenv("CHROMA_PERSIST_DIR", str(BASE_DIR / "vector_store" / "chroma"))
    RAG_CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", "450"))
    RAG_CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", "80"))
    RAG_TOP_K = int(os.getenv("RAG_TOP_K", "4"))

    # Retention Policy
    ALLOW_PATIENT_DELETE_EXTERNAL = os.getenv("ALLOW_PATIENT_DELETE_EXTERNAL", "true").lower() == "true"
    RETENTION_POLICY_NOTE = (
        "Hospital-generated medical reports are retained under clinical record policy and cannot be "
        "deleted by patients. You may delete your own externally uploaded documents at any time."
    )

    # WhatsApp Business Cloud API Configuration
    WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v21.0").strip()
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    WHATSAPP_REPORT_TEMPLATE_NAME = os.getenv(
        "WHATSAPP_REPORT_TEMPLATE_NAME", "medical_report_ready"
    ).strip()
    WHATSAPP_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en_US").strip()

    # Appointment Reminder Configuration
    APPOINTMENT_REMINDER_HOURS = int(os.getenv("APPOINTMENT_REMINDER_HOURS", "24"))
    WHATSAPP_APPOINTMENT_TEMPLATE_NAME = os.getenv(
        "WHATSAPP_APPOINTMENT_TEMPLATE_NAME", "appointment_reminder"
    ).strip()
    WHATSAPP_APPOINTMENT_UPDATE_TEMPLATE_NAME = os.getenv(
        "WHATSAPP_APPOINTMENT_UPDATE_TEMPLATE_NAME", "appointment_update"
    ).strip()

    # Session security settings
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=2)


class DevelopmentConfig(Config):
    """Development configuration."""

    DEBUG = True
    SESSION_COOKIE_SECURE = False


class TestingConfig(Config):
    """Testing configuration."""

    TESTING = True
    DEBUG = False
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    """Production configuration."""

    DEBUG = False
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"


config_by_name = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
