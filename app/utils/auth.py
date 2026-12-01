from functools import wraps
from flask import abort, flash, redirect, request, session, url_for


def _login_redirect_target():
    """Choose the appropriate login route based on requested URL prefix."""
    if request.path.startswith("/admin") or request.path.startswith("/staff"):
        return url_for("auth.admin_login")
    return url_for("auth.login")


def login_required(view_func):
    """Require an authenticated session to access a route."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please sign in to access this page.", "warning")
            return redirect(_login_redirect_target())
        return view_func(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles):
    """Require an authenticated user whose role is in allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please sign in to continue.", "warning")
                return redirect(_login_redirect_target())

            user_role = session.get("role")
            if user_role not in allowed_roles:
                abort(403)

            return view_func(*args, **kwargs)

        return wrapped

    return decorator
