import os
import uuid
from pathlib import Path
from flask import current_app
from werkzeug.utils import secure_filename
from app.models.report_model import create_medical_report, delete_report_by_id, get_report_by_id, update_report_metadata
from app.models.user_model import get_patient_by_id

REPORT_TYPES = [
    "Hospital-Generated Report",
    "Lab Report",
    "External Laboratory Report",
    "Other Hospital Report",
    "Radiology / Imaging",
    "Discharge Summary",
    "Prescription",
    "Scanned Medical Document",
    "Pathology Report",
    "Cardiology Report",
    "Consultation Note",
    "Other",
]

DOCUMENT_SOURCES = [
    "Hospital",
    "External",
]

REPORT_SOURCES = [
    "Hospital Upload",
    "External Laboratory",
    "Other Hospital",
    "Patient External Upload",
    "Diagnostic Lab",
    "External Referral",
    "Emergency Department",
    "Outpatient Clinic",
]

PROCESSING_STATUSES = [
    "Uploaded",
    "Processing",
    "Completed",
    "Failed",
]

EXTENSION_MIME_MAP = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
}


def _matches_magic_bytes(ext, header):
    """Verify file magic bytes match the claimed PDF or image extension."""
    if ext == "pdf":
        return header.startswith(b"%PDF-")
    if ext == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {"jpg", "jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if ext == "bmp":
        return header.startswith(b"BM")
    if ext in {"tif", "tiff"}:
        return header.startswith((b"II*\x00", b"MM\x00*"))
    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def validate_uploaded_file(file_storage):
    """Validate uploaded PDF or medical image file type, signature, and size."""
    if not file_storage or not file_storage.filename:
        return False, None, "Please select a PDF or medical image file to upload."

    cleaned_name = secure_filename(file_storage.filename)
    if "." not in cleaned_name:
        return False, None, "Uploaded file must have a valid file extension."

    ext = cleaned_name.rsplit(".", 1)[1].lower()
    allowed = current_app.config.get("ALLOWED_REPORT_EXTENSIONS", set(EXTENSION_MIME_MAP.keys()))
    if ext not in allowed:
        allowed_str = ", ".join(sorted(allowed))
        return False, None, f"Unsupported file type '.{ext}'. Allowed types: {allowed_str}."

    stream = file_storage.stream
    stream.seek(0, os.SEEK_END)
    file_size = stream.tell()
    stream.seek(0)

    if file_size <= 0:
        return False, None, "Uploaded file is empty."

    max_bytes = current_app.config.get("MAX_REPORT_FILE_SIZE_BYTES", 10 * 1024 * 1024)
    if file_size > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        return False, None, f"File exceeds the maximum allowed size of {max_mb:.0f} MB."

    header = stream.read(16)
    stream.seek(0)
    if not _matches_magic_bytes(ext, header):
        return (
            False,
            None,
            f"File content does not match a valid .{ext} document or medical image.",
        )

    return True, {
        "ext": ext,
        "original_filename": cleaned_name,
        "file_size_bytes": file_size,
        "mime_type": EXTENSION_MIME_MAP.get(ext, "application/octet-stream"),
    }, None


def validate_report_metadata(form_data, is_edit=False, default_doc_source="Hospital"):
    """Validate report title, type, document source, source label, and status inputs."""
    errors = {}
    report_title = (form_data.get("report_title") or "").strip()
    report_type = (form_data.get("report_type") or "").strip()
    document_source = (form_data.get("document_source") or default_doc_source).strip()
    default_source = "Patient External Upload" if document_source == "External" else "Hospital Upload"
    report_source = (form_data.get("report_source") or default_source).strip()
    processing_status = (form_data.get("processing_status") or "Uploaded").strip()
    notes = (form_data.get("notes") or "").strip()

    if len(report_title) < 3:
        errors["report_title"] = "Report title must be at least 3 characters."
    if report_type not in REPORT_TYPES:
        errors["report_type"] = "Please select a valid report type."
    if document_source not in DOCUMENT_SOURCES:
        errors["document_source"] = "Document source must be Hospital or External."
    if report_source not in REPORT_SOURCES:
        errors["report_source"] = "Please select a valid report source."
    if is_edit and processing_status not in PROCESSING_STATUSES:
        errors["processing_status"] = "Please select a valid processing status."

    cleaned = {
        "report_title": report_title,
        "report_type": report_type,
        "document_source": document_source,
        "report_source": report_source,
        "processing_status": processing_status if is_edit else "Uploaded",
        "notes": notes or None,
    }
    return cleaned, errors


def save_report_file(file_storage, hospital_id, patient_id, ext):
    """Store uploaded file with a UUID filename inside uploads/reports/... and return relative path."""
    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    scope_folder = f"hospital_{hospital_id}" if hospital_id else "external"
    rel_dir = Path("reports") / scope_folder / f"patient_{patient_id}"
    target_dir = upload_root / rel_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    unique_filename = f"{uuid.uuid4().hex}.{ext}"
    full_path = target_dir / unique_filename
    file_storage.save(full_path)

    return (rel_dir / unique_filename).as_posix(), full_path


def resolve_safe_report_path(relative_file_path):
    """Safely resolve stored relative path within UPLOAD_FOLDER without traversal."""
    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    candidate = (upload_root / relative_file_path).resolve()
    if not candidate.is_relative_to(upload_root):
        return None
    return candidate


def upload_medical_report(form_data, file_storage, hospital_id, staff_id):
    """Validate patient, metadata, and file; store file and save metadata in MySQL."""
    errors = {}
    patient_id_raw = (form_data.get("patient_id") or "").strip()
    patient = None
    if not patient_id_raw.isdigit():
        errors["patient_id"] = "Please select a valid patient."
    else:
        patient = get_patient_by_id(int(patient_id_raw))
        if not patient:
            errors["patient_id"] = "Selected patient was not found."

    cleaned_meta, meta_errors = validate_report_metadata(
        form_data, is_edit=False, default_doc_source="Hospital"
    )
    errors.update(meta_errors)

    file_ok, file_info, file_error = validate_uploaded_file(file_storage)
    if not file_ok:
        errors["report_file"] = file_error

    if errors:
        return False, None, errors

    relative_path, full_path = save_report_file(
        file_storage,
        hospital_id=hospital_id,
        patient_id=patient["id"],
        ext=file_info["ext"],
    )

    try:
        created = create_medical_report(
            patient_id=patient["id"],
            hospital_id=hospital_id,
            uploaded_by_staff_id=staff_id,
            report_title=cleaned_meta["report_title"],
            report_type=cleaned_meta["report_type"],
            file_path=relative_path,
            original_filename=file_info["original_filename"],
            file_size_bytes=file_info["file_size_bytes"],
            mime_type=file_info["mime_type"],
            document_source=cleaned_meta["document_source"],
            report_source=cleaned_meta["report_source"],
            processing_status=cleaned_meta["processing_status"],
            notes=cleaned_meta["notes"],
        )
        return True, created, {}
    except Exception:
        if full_path.exists():
            full_path.unlink(missing_ok=True)
        raise


def upload_external_patient_document(form_data, file_storage, patient):
    """Allow an authenticated patient to upload an external document linked strictly to their account."""
    scoped_form = dict(form_data)
    scoped_form["document_source"] = "External"
    if not scoped_form.get("report_source"):
        scoped_form["report_source"] = "Patient External Upload"

    cleaned_meta, errors = validate_report_metadata(
        scoped_form, is_edit=False, default_doc_source="External"
    )

    file_ok, file_info, file_error = validate_uploaded_file(file_storage)
    if not file_ok:
        errors["report_file"] = file_error

    if errors:
        return False, None, errors

    hospital_id = patient.get("primary_hospital_id")
    relative_path, full_path = save_report_file(
        file_storage,
        hospital_id=None,
        patient_id=patient["id"],
        ext=file_info["ext"],
    )

    try:
        created = create_medical_report(
            patient_id=patient["id"],
            hospital_id=hospital_id,
            uploaded_by_staff_id=None,
            report_title=cleaned_meta["report_title"],
            report_type=cleaned_meta["report_type"],
            file_path=relative_path,
            original_filename=file_info["original_filename"],
            file_size_bytes=file_info["file_size_bytes"],
            mime_type=file_info["mime_type"],
            document_source="External",
            report_source=cleaned_meta["report_source"],
            processing_status="Uploaded",
            notes=cleaned_meta["notes"],
        )
        return True, created, {}
    except Exception:
        if full_path.exists():
            full_path.unlink(missing_ok=True)
        raise


def edit_report_metadata(report_id, hospital_id, form_data):
    """Validate and update report metadata in MySQL."""
    cleaned, errors = validate_report_metadata(form_data, is_edit=True)
    if errors:
        return False, errors

    updated = update_report_metadata(
        report_id=report_id,
        hospital_id=hospital_id,
        report_title=cleaned["report_title"],
        report_type=cleaned["report_type"],
        report_source=cleaned["report_source"],
        processing_status=cleaned["processing_status"],
        notes=cleaned["notes"],
    )
    if not updated:
        return False, {"general": "Report could not be updated or belongs to another hospital."}
    return True, {}


def delete_external_patient_report(report_id, patient_id):
    """Delete a patient's own external document in accordance with the retention policy."""
    report = get_report_by_id(report_id)
    if not report:
        return False, 404, "Medical report not found."

    if int(report["patient_id"]) != int(patient_id):
        return False, 403, "You do not have permission to delete another patient's report."

    if report.get("document_source") != "External":
        return (
            False,
            403,
            "Retention policy prohibits deleting hospital-generated medical reports.",
        )

    if not current_app.config.get("ALLOW_PATIENT_DELETE_EXTERNAL", True):
        return (
            False,
            403,
            "External document deletion is currently disabled by retention policy.",
        )

    # Remove ChromaDB embeddings if indexed
    try:
        from app.services.rag_service import delete_report_chunks
        delete_report_chunks(report_id)
    except Exception:
        pass

    # Remove stored original document, extracted text, and companion page JSON
    for rel_key in ("file_path", "extracted_text_path"):
        rel_val = report.get(rel_key)
        if rel_val:
            full_path = resolve_safe_report_path(rel_val)
            if full_path and full_path.exists():
                full_path.unlink(missing_ok=True)
            if full_path and rel_key == "extracted_text_path" and full_path.suffix == ".txt":
                pages_file = full_path.with_name(f"{full_path.stem}_pages.json")
                if pages_file.exists():
                    pages_file.unlink(missing_ok=True)

    delete_report_by_id(report_id)
    return True, 200, f"External document {report['report_code']} deleted successfully."
