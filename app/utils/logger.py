import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path


class PrivacyRedactingFilter(logging.Filter):
    """Redact potential credentials, tokens, OTP codes, and emails from log records."""

    PATTERNS = [
        (re.compile(r"(password|secret|token|api_key)\s*[:=]\s*\S+", re.IGNORECASE), r"\1=[REDACTED]"),
        (re.compile(r"\b\d{6}\b(?=\s*(?:otp|code|verification))", re.IGNORECASE), "[REDACTED_OTP]"),
        (re.compile(r"(Verification Code:\s*)\d{6}", re.IGNORECASE), r"\1[REDACTED_OTP]"),
        (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    ]

    def filter(self, record):
        msg = record.getMessage()
        for pattern, replacement in self.PATTERNS:
            msg = pattern.sub(replacement, msg)
        record.msg = msg
        record.args = ()
        return True


def configure_logging(app):
    """Configure privacy-safe rotating file and console logging on the Flask app."""
    log_dir = Path(app.root_path).parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    privacy_filter = PrivacyRedactingFilter()

    file_handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(privacy_filter)

    # Avoid duplicate handlers when create_app() is called multiple times in tests
    app.logger.handlers.clear()
    app.logger.addHandler(file_handler)
    app.logger.setLevel(logging.INFO)
    app.logger.propagate = False
