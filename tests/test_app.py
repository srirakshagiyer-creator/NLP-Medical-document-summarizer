import os
import pytest
from app import create_app
from app.utils.db import check_db_connection


@pytest.fixture
def client():
    app = create_app("testing")
    with app.test_client() as test_client:
        yield test_client


def test_app_factory():
    """Verify Flask application factory creates a configured Flask instance."""
    app = create_app("testing")
    assert app is not None
    assert app.config["TESTING"] is True


def test_environment_variables_loaded():
    """Verify required environment variables are loaded from .env."""
    app = create_app("testing")
    assert app.config.get("SECRET_KEY"), "SECRET_KEY must be loaded from environment"
    assert app.config.get("DB_HOST"), "DB_HOST must be loaded from environment"
    assert app.config.get("DB_NAME"), "DB_NAME must be loaded from environment"
    assert app.config.get("DB_USER"), "DB_USER must be loaded from environment"
    assert app.config.get("DB_PASSWORD") is not None, "DB_PASSWORD must be configured"


def test_home_route(client):
    """Verify home route returns HTTP 200 and renders the landing page."""
    response = client.get("/")
    assert response.status_code == 200
    assert b"Intelligent Healthcare Document Understanding System" in response.data


def test_health_route(client):
    """Verify /health returns HTTP 200 with Flask and MySQL status."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "healthy"
    assert data["application"] == "running"
    assert data["env_configured"] is True
    assert data["database"] == "connected"
    assert data["database_details"]["database"] == os.getenv("DB_NAME")


def test_mysql_connection():
    """Verify direct MySQL database connectivity inside app context."""
    app = create_app("testing")
    with app.app_context():
        ok, details = check_db_connection()
        assert ok is True, f"MySQL connection failed: {details}"
        assert details.get("database") == app.config.get("DB_NAME")
