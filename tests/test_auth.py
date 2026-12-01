import secrets
import pytest
from werkzeug.security import check_password_hash, generate_password_hash
from app import create_app
from app.models.user_model import get_patient_by_user_id, get_user_by_email
from app.services.auth_service import validate_registration_form
from app.utils.db import get_db_connection


@pytest.fixture
def app():
    flask_app = create_app("testing")
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _cleanup_user_by_email(app, email):
    """Remove test user rows so tests are idempotent."""
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        conn.commit()
        cursor.close()


def _ensure_staff_test_user(app, role_name, email, password, employee_id):
    """Create a temporary staff/admin user in MySQL for testing and return cleanup info."""
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM roles WHERE name = %s", (role_name,))
        role = cursor.fetchone()
        assert role is not None, f"Role '{role_name}' must exist (run database/init_db.py)"

        cursor.execute("SELECT id FROM hospitals LIMIT 1")
        hospital = cursor.fetchone()
        assert hospital is not None, "At least one hospital must exist (run database/init_db.py)"

        cursor.execute("DELETE FROM users WHERE email = %s", (email,))
        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role["id"], email, generate_password_hash(password), f"Test {role_name}", "+1-555-9999"),
        )
        user_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO hospital_staff (user_id, hospital_id, employee_id, department, designation)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, hospital["id"], employee_id, "Testing", "Test Role"),
        )
        conn.commit()
        cursor.close()


def test_auth_pages_render(client):
    """Verify login, admin-login, and logout pages render with HTTP 200."""
    assert client.get("/auth/login").status_code == 200
    assert client.get("/auth/admin-login").status_code == 200
    assert client.get("/auth/logout").status_code == 200


def test_registration_form_validation():
    """Verify registration form validation rules catch invalid inputs."""
    _, errors = validate_registration_form(
        {
            "full_name": "A",
            "email": "not-an-email",
            "date_of_birth": "2099-01-01",
            "gender": "Invalid",
            "password": "short",
            "confirm_password": "different",
        }
    )
    assert "full_name" in errors
    assert "email" in errors
    assert "date_of_birth" in errors
    assert "gender" in errors
    assert "password" in errors

    cleaned, ok_errors = validate_registration_form(
        {
            "full_name": "Jane Doe",
            "email": "JANE.DOE@EXAMPLE.ORG",
            "date_of_birth": "1995-03-15",
            "gender": "Female",
            "blood_group": "O+",
            "password": "ValidPassword123",
            "confirm_password": "ValidPassword123",
        }
    )
    assert ok_errors == {}
    assert cleaned["email"] == "jane.doe@example.org"


def test_unauthorized_access_blocked(client):
    """Unauthorized users must be redirected away from protected dashboards."""
    for path in ["/patient/dashboard", "/patient/profile/1", "/admin/dashboard", "/staff/dashboard"]:
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 302
        assert "/auth/" in resp.headers["Location"]


def test_patient_registration_and_password_hashing(app, client):
    """Patient registration validates inputs, hashes password, and creates linked records."""
    unique_tag = secrets.token_hex(4)
    email = f"test.patient.{unique_tag}@example.org"
    raw_password = f"Str0ngPass!{unique_tag}"

    try:
        # Reject mismatched passwords
        bad_resp = client.post(
            "/auth/register",
            data={
                "full_name": "Test Patient",
                "email": email,
                "date_of_birth": "1992-04-10",
                "gender": "Female",
                "password": raw_password,
                "confirm_password": "DifferentPassword123",
            },
        )
        assert bad_resp.status_code == 200
        assert b"Passwords do not match" in bad_resp.data

        # Valid registration
        ok_resp = client.post(
            "/auth/register",
            data={
                "full_name": "Test Patient",
                "email": email,
                "phone": "+1-555-0144",
                "date_of_birth": "1992-04-10",
                "gender": "Female",
                "blood_group": "B+",
                "password": raw_password,
                "confirm_password": raw_password,
            },
            follow_redirects=False,
        )
        assert ok_resp.status_code == 302
        assert "/auth/login" in ok_resp.headers["Location"]

        # Verify stored password is hashed, never plain-text
        with app.app_context():
            user = get_user_by_email(email)
            assert user is not None
            assert user["password_hash"] != raw_password
            assert check_password_hash(user["password_hash"], raw_password)
            patient = get_patient_by_user_id(user["id"])
            assert patient is not None
            assert patient["patient_code"].startswith("PAT-")
    finally:
        _cleanup_user_by_email(app, email)


def test_patient_login_logout_and_isolation(app, client):
    """Patient login/logout works, bad credentials fail, and patient A cannot view patient B."""
    tag = secrets.token_hex(4)
    email_a = f"patient.a.{tag}@example.org"
    email_b = f"patient.b.{tag}@example.org"
    pw_a = f"PassA!{tag}123"
    pw_b = f"PassB!{tag}123"

    try:
        client.post(
            "/auth/register",
            data={
                "full_name": "Patient Alpha",
                "email": email_a,
                "date_of_birth": "1990-01-01",
                "gender": "Male",
                "password": pw_a,
                "confirm_password": pw_a,
            },
        )
        client.post(
            "/auth/register",
            data={
                "full_name": "Patient Beta",
                "email": email_b,
                "date_of_birth": "1991-02-02",
                "gender": "Female",
                "password": pw_b,
                "confirm_password": pw_b,
            },
        )

        with app.app_context():
            user_a = get_user_by_email(email_a)
            user_b = get_user_by_email(email_b)
            patient_a = get_patient_by_user_id(user_a["id"])
            patient_b = get_patient_by_user_id(user_b["id"])

        # Incorrect password rejected
        bad_login = client.post(
            "/auth/login",
            data={"email": email_a, "password": "wrong-password"},
        )
        assert bad_login.status_code == 200
        assert b"Invalid email or password" in bad_login.data

        # Valid login for Patient A
        login_resp = client.post(
            "/auth/login",
            data={"email": email_a, "password": pw_a},
            follow_redirects=False,
        )
        assert login_resp.status_code == 302
        assert "/patient/dashboard" in login_resp.headers["Location"]

        # Patient A can access own dashboard and own profile
        dash_resp = client.get("/patient/dashboard")
        assert dash_resp.status_code == 200
        assert b"Patient Alpha" in dash_resp.data

        own_profile = client.get(f"/patient/profile/{patient_a['id']}")
        assert own_profile.status_code == 200

        # Patient A CANNOT access Patient B's profile or Admin/Staff dashboards
        other_profile = client.get(f"/patient/profile/{patient_b['id']}")
        assert other_profile.status_code == 403

        admin_resp = client.get("/admin/dashboard")
        assert admin_resp.status_code == 403

        staff_resp = client.get("/staff/dashboard")
        assert staff_resp.status_code == 403

        # Logout clears session
        logout_resp = client.post("/auth/logout")
        assert logout_resp.status_code == 200
        assert b"You Have Been Signed Out" in logout_resp.data

        after_logout = client.get("/patient/dashboard", follow_redirects=False)
        assert after_logout.status_code == 302
    finally:
        _cleanup_user_by_email(app, email_a)
        _cleanup_user_by_email(app, email_b)


def test_admin_and_staff_login_and_rbac(app, client):
    """Admin and staff login work and enforce role-based access boundaries."""
    tag = secrets.token_hex(4)
    admin_email = f"admin.{tag}@example.org"
    staff_email = f"staff.{tag}@example.org"
    pw = f"AdminPass!{tag}"

    try:
        _ensure_staff_test_user(app, "hospital_admin", admin_email, pw, f"EMP-A-{tag}")
        _ensure_staff_test_user(app, "hospital_staff", staff_email, pw, f"EMP-S-{tag}")

        # Admin cannot log in through patient portal
        wrong_portal = client.post(
            "/auth/login",
            data={"email": admin_email, "password": pw},
        )
        assert wrong_portal.status_code == 200
        assert b"do not have permission" in wrong_portal.data

        # Admin logs in through /auth/admin-login
        admin_login = client.post(
            "/auth/admin-login",
            data={"email": admin_email, "password": pw},
            follow_redirects=False,
        )
        assert admin_login.status_code == 302
        assert "/admin/dashboard" in admin_login.headers["Location"]

        assert client.get("/admin/dashboard").status_code == 200
        assert client.get("/staff/dashboard").status_code == 200
        assert client.get("/patient/dashboard").status_code == 403

        client.post("/auth/logout")

        # Staff logs in and can access /staff/dashboard but NOT /admin/dashboard
        staff_login = client.post(
            "/auth/admin-login",
            data={"email": staff_email, "password": pw},
            follow_redirects=False,
        )
        assert staff_login.status_code == 302
        assert "/staff/dashboard" in staff_login.headers["Location"]

        assert client.get("/staff/dashboard").status_code == 200
        assert client.get("/admin/dashboard").status_code == 403
        assert client.get("/patient/dashboard").status_code == 403
    finally:
        _cleanup_user_by_email(app, admin_email)
        _cleanup_user_by_email(app, staff_email)
