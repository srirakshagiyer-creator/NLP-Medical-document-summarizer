import secrets
from app.utils.db import get_db_connection


def get_role_by_name(role_name):
    """Fetch a role record by its unique name."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, name, description FROM roles WHERE name = %s", (role_name,))
    role = cursor.fetchone()
    cursor.close()
    return role


def get_all_hospitals():
    """Return all registered hospitals ordered by name."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, name, code, address, phone, email FROM hospitals ORDER BY name ASC")
    hospitals = cursor.fetchall()
    cursor.close()
    return hospitals


def get_user_by_email(email):
    """Fetch a user along with their role name by email."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT u.id, u.role_id, r.name AS role_name, u.email, u.password_hash,
               u.full_name, u.phone, u.is_active, u.created_at
        FROM users u
        INNER JOIN roles r ON u.role_id = r.id
        WHERE u.email = %s
        """,
        (email,),
    )
    user = cursor.fetchone()
    cursor.close()
    return user


def get_user_by_id(user_id):
    """Fetch a user along with their role name by user ID."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT u.id, u.role_id, r.name AS role_name, u.email,
               u.full_name, u.phone, u.is_active, u.created_at
        FROM users u
        INNER JOIN roles r ON u.role_id = r.id
        WHERE u.id = %s
        """,
        (user_id,),
    )
    user = cursor.fetchone()
    cursor.close()
    return user


def _generate_patient_code(cursor):
    """Generate a unique patient code such as PAT-A1B2C3D4."""
    for _ in range(10):
        candidate = f"PAT-{secrets.token_hex(4).upper()}"
        cursor.execute("SELECT id FROM patients WHERE patient_code = %s", (candidate,))
        if cursor.fetchone() is None:
            return candidate
    raise RuntimeError("Unable to generate unique patient code.")


def create_patient_account(
    email,
    password_hash,
    full_name,
    phone=None,
    date_of_birth=None,
    gender=None,
    blood_group=None,
    address=None,
    emergency_contact=None,
    primary_hospital_id=None,
):
    """Create a user with the 'patient' role and a linked patient record in one transaction."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id FROM roles WHERE name = %s", ("patient",))
        role = cursor.fetchone()
        if not role:
            raise ValueError("Role 'patient' does not exist in roles table.")

        cursor.execute(
            """
            INSERT INTO users (role_id, email, password_hash, full_name, phone, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (role["id"], email, password_hash, full_name, phone),
        )
        user_id = cursor.lastrowid
        patient_code = _generate_patient_code(cursor)

        cursor.execute(
            """
            INSERT INTO patients (
                user_id, patient_code, date_of_birth, gender,
                blood_group, address, emergency_contact, primary_hospital_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user_id,
                patient_code,
                date_of_birth,
                gender,
                blood_group,
                address,
                emergency_contact,
                primary_hospital_id,
            ),
        )
        patient_id = cursor.lastrowid
        conn.commit()
        return {"user_id": user_id, "patient_id": patient_id, "patient_code": patient_code}
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_patient_by_user_id(user_id):
    """Fetch full patient account details by user ID."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT p.id, p.user_id, p.patient_code, p.date_of_birth, p.gender,
               p.blood_group, p.address, p.emergency_contact, p.primary_hospital_id,
               p.created_at, u.email, u.full_name, u.phone,
               h.name AS hospital_name, h.code AS hospital_code
        FROM patients p
        INNER JOIN users u ON p.user_id = u.id
        LEFT JOIN hospitals h ON p.primary_hospital_id = h.id
        WHERE p.user_id = %s
        """,
        (user_id,),
    )
    patient = cursor.fetchone()
    cursor.close()
    return patient


def get_patient_by_id(patient_id):
    """Fetch full patient account details by patient primary key."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT p.id, p.user_id, p.patient_code, p.date_of_birth, p.gender,
               p.blood_group, p.address, p.emergency_contact, p.primary_hospital_id,
               p.created_at, u.email, u.full_name, u.phone,
               h.name AS hospital_name, h.code AS hospital_code
        FROM patients p
        INNER JOIN users u ON p.user_id = u.id
        LEFT JOIN hospitals h ON p.primary_hospital_id = h.id
        WHERE p.id = %s
        """,
        (patient_id,),
    )
    patient = cursor.fetchone()
    cursor.close()
    return patient


def get_staff_by_user_id(user_id):
    """Fetch hospital staff or admin details along with hospital info."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT hs.id, hs.user_id, hs.hospital_id, hs.employee_id,
               hs.department, hs.designation, hs.created_at,
               u.email, u.full_name, u.phone, r.name AS role_name,
               h.name AS hospital_name, h.code AS hospital_code,
               h.address AS hospital_address, h.phone AS hospital_phone
        FROM hospital_staff hs
        INNER JOIN users u ON hs.user_id = u.id
        INNER JOIN roles r ON u.role_id = r.id
        INNER JOIN hospitals h ON hs.hospital_id = h.id
        WHERE hs.user_id = %s
        """,
        (user_id,),
    )
    staff = cursor.fetchone()
    cursor.close()
    return staff


def get_hospital_staff_list(hospital_id):
    """List staff and administrators assigned to a given hospital."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT hs.id, hs.employee_id, hs.department, hs.designation,
               u.full_name, u.email, u.phone, u.is_active, r.name AS role_name
        FROM hospital_staff hs
        INNER JOIN users u ON hs.user_id = u.id
        INNER JOIN roles r ON u.role_id = r.id
        WHERE hs.hospital_id = %s
        ORDER BY r.name ASC, u.full_name ASC
        """,
        (hospital_id,),
    )
    rows = cursor.fetchall()
    cursor.close()
    return rows


def search_patients(query=None, hospital_id=None):
    """Search patients by patient ID/code or registered details (name, email, phone)."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    base_sql = """
        SELECT p.id, p.user_id, p.patient_code, p.date_of_birth, p.gender,
               p.blood_group, p.address, p.emergency_contact, p.primary_hospital_id,
               u.full_name, u.email, u.phone, u.created_at,
               h.name AS hospital_name, h.code AS hospital_code
        FROM patients p
        INNER JOIN users u ON p.user_id = u.id
        LEFT JOIN hospitals h ON p.primary_hospital_id = h.id
        WHERE 1=1
    """
    params = []

    if hospital_id is not None:
        base_sql += " AND p.primary_hospital_id = %s"
        params.append(hospital_id)

    cleaned_query = (query or "").strip()
    if cleaned_query:
        like_term = f"%{cleaned_query}%"
        if cleaned_query.isdigit():
            base_sql += (
                " AND (p.id = %s OR p.patient_code LIKE %s OR u.full_name LIKE %s"
                " OR u.email LIKE %s OR u.phone LIKE %s)"
            )
            params.extend([int(cleaned_query), like_term, like_term, like_term, like_term])
        else:
            base_sql += (
                " AND (p.patient_code LIKE %s OR u.full_name LIKE %s"
                " OR u.email LIKE %s OR u.phone LIKE %s)"
            )
            params.extend([like_term, like_term, like_term, like_term])

    base_sql += " ORDER BY u.created_at DESC"
    cursor.execute(base_sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def count_patients(hospital_id=None):
    """Return total number of patients (optionally scoped to primary_hospital_id)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    if hospital_id is not None:
        cursor.execute("SELECT COUNT(*) FROM patients WHERE primary_hospital_id = %s", (hospital_id,))
    else:
        cursor.execute("SELECT COUNT(*) FROM patients")
    total = cursor.fetchone()[0]
    cursor.close()
    return total


def update_patient_details(patient_id, phone, blood_group, address, emergency_contact, primary_hospital_id):
    """Update a patient's contact and hospital assignment details."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT user_id FROM patients WHERE id = %s", (patient_id,))
        row = cursor.fetchone()
        if not row:
            return False

        cursor.execute(
            "UPDATE users SET phone = %s WHERE id = %s",
            (phone or None, row["user_id"]),
        )
        cursor.execute(
            """
            UPDATE patients
            SET blood_group = %s,
                address = %s,
                emergency_contact = %s,
                primary_hospital_id = %s
            WHERE id = %s
            """,
            (
                blood_group or None,
                address or None,
                emergency_contact or None,
                primary_hospital_id,
                patient_id,
            ),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()


def get_hospital_patients_list(hospital_id):
    """List patients whose primary hospital matches hospital_id."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT p.id, p.patient_code, p.date_of_birth, p.gender, p.blood_group,
               u.full_name, u.email, u.phone, u.created_at
        FROM patients p
        INNER JOIN users u ON p.user_id = u.id
        WHERE p.primary_hospital_id = %s
        ORDER BY u.created_at DESC
        """,
        (hospital_id,),
    )
    rows = cursor.fetchall()
    cursor.close()
    return rows


def search_patients(query=None, hospital_id=None):
    """Search patients by patient ID/code or registered details (name, email, phone)."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    base_sql = """
        SELECT p.id, p.user_id, p.patient_code, p.date_of_birth, p.gender,
               p.blood_group, p.address, p.emergency_contact, p.primary_hospital_id,
               u.full_name, u.email, u.phone, u.created_at,
               h.name AS hospital_name, h.code AS hospital_code
        FROM patients p
        INNER JOIN users u ON p.user_id = u.id
        LEFT JOIN hospitals h ON p.primary_hospital_id = h.id
        WHERE 1=1
    """
    params = []

    if hospital_id is not None:
        base_sql += " AND p.primary_hospital_id = %s"
        params.append(hospital_id)

    cleaned_query = (query or "").strip()
    if cleaned_query:
        like_term = f"%{cleaned_query}%"
        if cleaned_query.isdigit():
            base_sql += (
                " AND (p.id = %s OR p.patient_code LIKE %s OR u.full_name LIKE %s"
                " OR u.email LIKE %s OR u.phone LIKE %s)"
            )
            params.extend([int(cleaned_query), like_term, like_term, like_term, like_term])
        else:
            base_sql += (
                " AND (p.patient_code LIKE %s OR u.full_name LIKE %s"
                " OR u.email LIKE %s OR u.phone LIKE %s)"
            )
            params.extend([like_term, like_term, like_term, like_term])

    base_sql += " ORDER BY u.created_at DESC"
    cursor.execute(base_sql, tuple(params))
    rows = cursor.fetchall()
    cursor.close()
    return rows


def count_patients(hospital_id=None):
    """Return total number of patients (optionally scoped to primary_hospital_id)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    if hospital_id is not None:
        cursor.execute("SELECT COUNT(*) FROM patients WHERE primary_hospital_id = %s", (hospital_id,))
    else:
        cursor.execute("SELECT COUNT(*) FROM patients")
    total = cursor.fetchone()[0]
    cursor.close()
    return total


def update_patient_details(patient_id, phone, blood_group, address, emergency_contact, primary_hospital_id):
    """Update a patient's contact and hospital assignment details."""
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT user_id FROM patients WHERE id = %s", (patient_id,))
        row = cursor.fetchone()
        if not row:
            return False

        cursor.execute(
            "UPDATE users SET phone = %s WHERE id = %s",
            (phone or None, row["user_id"]),
        )
        cursor.execute(
            """
            UPDATE patients
            SET blood_group = %s,
                address = %s,
                emergency_contact = %s,
                primary_hospital_id = %s
            WHERE id = %s
            """,
            (
                blood_group or None,
                address or None,
                emergency_contact or None,
                primary_hospital_id,
                patient_id,
            ),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
