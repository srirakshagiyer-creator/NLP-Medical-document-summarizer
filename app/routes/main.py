from datetime import datetime, timezone
from flask import Blueprint, current_app, jsonify, render_template
from app.utils.db import check_db_connection

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    """Render the system landing page."""
    return render_template(
        "index.html",
        app_name="Intelligent Healthcare Document Understanding System",
        phase="Phase 1: Foundation & Architecture",
    )


@main_bp.route("/health")
def health():
    """Verify Flask application status and MySQL database connectivity."""
    db_ok, db_info = check_db_connection()
    env_loaded = bool(current_app.config.get("SECRET_KEY")) and bool(
        current_app.config.get("DB_NAME")
    )

    payload = {
        "status": "healthy" if db_ok else "degraded",
        "application": "running",
        "environment": current_app.config.get("FLASK_ENV"),
        "env_configured": env_loaded,
        "database": "connected" if db_ok else "disconnected",
        "database_details": db_info,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    status_code = 200 if db_ok else 503
    return jsonify(payload), status_code
