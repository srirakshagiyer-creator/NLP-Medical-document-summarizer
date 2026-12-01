import os
from flask import Flask, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix
from config import config_by_name
from app.utils.db import close_db_connection
from app.utils.logger import configure_logging


def create_app(config_name=None):
    """Application factory for the Intelligent Healthcare Document Understanding System."""
    if config_name is None:
        config_name = os.getenv("FLASK_ENV", "development")

    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="../static",
        static_url_path="/static",
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    config_class = config_by_name.get(config_name, config_by_name["development"])
    app.config.from_object(config_class)

    if config_name == "production" and not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY environment variable must be set in production.")

    configure_logging(app)

    # Ensure uploads folder exists
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["EXTRACTED_TEXT_FOLDER"], exist_ok=True)

    # Register teardown handler for database connections
    app.teardown_appcontext(close_db_connection)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path.startswith(("/patient", "/reports", "/qa", "/admin", "/staff")):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
        return response

    # Register blueprints
    from app.routes.main import main_bp
    from app.routes.auth import auth_bp
    from app.routes.patient import patient_bp
    from app.routes.admin import admin_bp
    from app.routes.staff import staff_bp
    from app.routes.report import report_bp
    from app.routes.qa import qa_bp
    from app.routes.whatsapp import whatsapp_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(patient_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(report_bp)
    app.register_blueprint(qa_bp)
    app.register_blueprint(whatsapp_bp)

    @app.errorhandler(403)
    def forbidden_error(error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found_error(error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def payload_too_large_error(error):
        return render_template("errors/413.html"), 413

    @app.errorhandler(500)
    def internal_server_error(error):
        app.logger.error("Unhandled internal server error on %s", request.path)
        return render_template("errors/500.html"), 500

    return app
