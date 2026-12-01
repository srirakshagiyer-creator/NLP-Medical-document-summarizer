import re
from datetime import date
from werkzeug.security import check_password_hash, generate_password_hash
from app.models.user_model import (
    create_patient_account,
    get_patient_by_user_id,
    get_staff_by_user_id,
    get_user_by_email,
)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_GENDERS = {"Male", "Female", "Other", "Prefer not to say"}
VALID_BLOOD_GROUPS = {"", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"}


def validate_registration_form(form):
    """Validate patient registration inputs and return (cleaned_data, errors)."""
    errors = {}

    full_name = (form.get("full_name") or "").strip()
    email = (form.get("email") or "").strip().lower()
    phone = (form.get("phone") or "").strip()
    date_of_birth = (form.get("date_of_birth") or "").strip()
    gender = (form.get("gender") or "").strip()
    blood_group = (form.get("blood_group") or "").strip()
    address = (form.get("address") or "").strip()
    emergency_contact = (form.get("emergency_contact") or "").strip()
    hospital_raw = (form.get("primary_hospital_id") or "").strip()
    password = form.get("password") or ""
    confirm_password = form.get("confirm_password") or ""

    if len(full_name) < 2:
        errors["full_name"] = "Full name must be at least 2 characters."

    if not EMAIL_REGEX.match(email):
        errors["email"] = "Please enter a valid email address."

    if phone and len(phone) < 7:
        errors["phone"] = "Please enter a valid phone number."

    parsed_dob = None
    if not date_of_birth:
        errors["date_of_birth"] = "Date of birth is required."
    else:
        try:
            parsed_dob = date.fromisoformat(date_of_birth)
            if parsed_dob >= date.today():
                errors["date_of_birth"] = "Date of birth must be in the past."
        except ValueError:
            errors["date_of_birth"] = "Invalid date format (expected YYYY-MM-DD)."

    if gender not in VALID_GENDERS:
        errors["gender"] = "Please select a valid gender option."

    if blood_group not in VALID_BLOOD_GROUPS:
        errors["blood_group"] = "Please select a valid blood group."

    primary_hospital_id = None
    if hospital_raw:
        try:
            primary_hospital_id = int(hospital_raw)
        except ValueError:
            errors["primary_hospital_id"] = "Invalid hospital selection."

    if len(password) < 8:
        errors["password"] = "Password must be at least 8 characters long."
    elif password != confirm_password:
        errors["confirm_password"] = "Passwords do not match."

    cleaned = {
        "full_name": full_name,
        "email": email,
        "phone": phone or None,
        "date_of_birth": parsed_dob.isoformat() if parsed_dob else None,
        "gender": gender,
        "blood_group": blood_group or None,
        "address": address or None,
        "emergency_contact": emergency_contact or None,
        "primary_hospital_id": primary_hospital_id,
        "password": password,
    }
    return cleaned, errors


def register_patient(form):
    """Validate, hash password, and register a new patient account."""
    cleaned, errors = validate_registration_form(form)
    if errors:
        return False, None, errors

    existing = get_user_by_email(cleaned["email"])
    if existing:
        return False, None, {"email": "An account with this email already exists."}

    password_hash = generate_password_hash(cleaned["password"])
    result = create_patient_account(
        email=cleaned["email"],
        password_hash=password_hash,
        full_name=cleaned["full_name"],
        phone=cleaned["phone"],
        date_of_birth=cleaned["date_of_birth"],
        gender=cleaned["gender"],
        blood_group=cleaned["blood_group"],
        address=cleaned["address"],
        emergency_contact=cleaned["emergency_contact"],
        primary_hospital_id=cleaned["primary_hospital_id"],
    )
    return True, result, {}


def authenticate_user(email, password, allowed_roles):
    """Verify credentials and role for login. Returns (success, session_payload, error_msg)."""
    normalized_email = (email or "").strip().lower()
    raw_password = password or ""

    if not normalized_email or not raw_password:
        return False, None, "Email and password are required."

    user = get_user_by_email(normalized_email)
    if not user or not check_password_hash(user["password_hash"], raw_password):
        return False, None, "Invalid email or password."

    if not user["is_active"]:
        return False, None, "This account has been deactivated. Contact your administrator."

    if user["role_name"] not in allowed_roles:
        return False, None, "You do not have permission to sign in through this portal."

    session_payload = {
        "user_id": user["id"],
        "email": user["email"],
        "full_name": user["full_name"],
        "role": user["role_name"],
    }

    if user["role_name"] == "patient":
        patient = get_patient_by_user_id(user["id"])
        if not patient:
            return False, None, "Patient profile record not found."
        session_payload["patient_id"] = patient["id"]
        session_payload["patient_code"] = patient["patient_code"]
    else:
        staff = get_staff_by_user_id(user["id"])
        if not staff:
            return False, None, "Hospital staff profile record not found."
        session_payload["staff_id"] = staff["id"]
        session_payload["hospital_id"] = staff["hospital_id"]
        session_payload["hospital_name"] = staff["hospital_name"]

    return True, session_payload, None
