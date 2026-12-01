from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from app.models.user_model import get_all_hospitals
from app.services.auth_service import authenticate_user, register_patient
from app.utils.auth import login_required

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _redirect_for_role(role):
    """Return the home dashboard URL for an authenticated role."""
    if role == "patient":
        return url_for("patient.dashboard")
    if role == "hospital_admin":
        return url_for("admin.dashboard")
    if role == "hospital_staff":
        return url_for("staff.dashboard")
    return url_for("main.index")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Patient registration page and handler."""
    if "user_id" in session:
        return redirect(_redirect_for_role(session.get("role")))

    hospitals = get_all_hospitals()
    errors = {}
    form_data = {}

    if request.method == "POST":
        form_data = request.form.to_dict()
        success, result, errors = register_patient(form_data)
        if success:
            flash(
                f"Registration successful! Your Patient ID is {result['patient_code']}. Please sign in.",
                "success",
            )
            return redirect(url_for("auth.login"))
        flash("Please correct the highlighted errors below.", "danger")

    return render_template(
        "auth/register.html",
        hospitals=hospitals,
        errors=errors,
        form_data=form_data,
    )


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Patient login page and handler."""
    if "user_id" in session:
        return redirect(_redirect_for_role(session.get("role")))

    error_message = None
    email = ""

    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""
        ok, payload, error_message = authenticate_user(email, password, allowed_roles=("patient",))
        if ok:
            session.clear()
            session.permanent = True
            session.update(payload)
            flash(f"Welcome back, {payload['full_name']}.", "success")
            return redirect(url_for("patient.dashboard"))
        flash(error_message, "danger")

    return render_template("auth/login.html", email=email, error_message=error_message)


@auth_bp.route("/admin-login", methods=["GET", "POST"])
def admin_login():
    """Hospital Administrator and Staff login page and handler."""
    if "user_id" in session:
        return redirect(_redirect_for_role(session.get("role")))

    error_message = None
    email = ""

    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""
        ok, payload, error_message = authenticate_user(
            email,
            password,
            allowed_roles=("hospital_admin", "hospital_staff"),
        )
        if ok:
            session.clear()
            session.permanent = True
            session.update(payload)
            flash(f"Signed in as {payload['full_name']}.", "success")
            return redirect(_redirect_for_role(payload["role"]))
        flash(error_message, "danger")

    return render_template("auth/admin_login.html", email=email, error_message=error_message)


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Clear user session and display logout confirmation page."""
    was_authenticated = "user_id" in session
    session.clear()
    return render_template("auth/logged_out.html", was_authenticated=was_authenticated)


@auth_bp.route("/account")
@login_required
def account_redirect():
    """Redirect authenticated user to their role-specific dashboard."""
    return redirect(_redirect_for_role(session.get("role")))
