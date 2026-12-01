from flask import Blueprint, abort, render_template, session
from app.models.report_model import (
    count_reports_by_hospital,
    get_reports_by_hospital_id,
    get_upcoming_appointments,
)
from app.models.user_model import (
    count_patients,
    get_hospital_patients_list,
    get_hospital_staff_list,
    get_staff_by_user_id,
)
from app.utils.auth import roles_required

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@roles_required("hospital_admin")
def dashboard():
    """Render the Hospital Administrator dashboard with metrics, recent reports, and appointments."""
    admin_profile = get_staff_by_user_id(session["user_id"])
    if not admin_profile:
        abort(404)

    hospital_id = admin_profile["hospital_id"]
    staff_members = get_hospital_staff_list(hospital_id)
    hospital_patients = get_hospital_patients_list(hospital_id)
    total_patients = count_patients()
    total_reports = count_reports_by_hospital(hospital_id)
    recent_reports = get_reports_by_hospital_id(hospital_id, limit=8)
    upcoming_appointments = get_upcoming_appointments(hospital_id=hospital_id, limit=8)

    return render_template(
        "admin/dashboard.html",
        admin_profile=admin_profile,
        staff_members=staff_members,
        patients=hospital_patients,
        total_patients=total_patients,
        total_reports=total_reports,
        recent_reports=recent_reports,
        upcoming_appointments=upcoming_appointments,
    )
