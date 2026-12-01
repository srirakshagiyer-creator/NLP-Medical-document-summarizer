import json
import os
import re
import shutil
from pathlib import Path
import fitz  # PyMuPDF
import pytesseract
from flask import current_app
from PIL import Image, UnidentifiedImageError
from app.models.report_model import get_report_by_id, update_report_processing_result
from app.services.report_service import resolve_safe_report_path

MIN_SELECTABLE_TEXT_CHARS = 20


class DocumentProcessingError(Exception):
    """Raised when document validation, text extraction, or OCR fails."""


def resolve_tesseract_cmd():
    """Find the Tesseract OCR executable path from config, PATH, or standard install locations."""
    configured = current_app.config.get("TESSERACT_CMD")
    if configured and Path(configured).is_file():
        return configured

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        str(Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe"),
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def configure_tesseract():
    """Configure pytesseract executable path or raise DocumentProcessingError if unavailable."""
    cmd = resolve_tesseract_cmd()
    if not cmd:
        raise DocumentProcessingError(
            "Tesseract OCR executable not found. Install Tesseract OCR or set TESSERACT_CMD in .env."
        )
    pytesseract.pytesseract.tesseract_cmd = cmd
    return cmd


def clean_extracted_text(raw_text):
    """Normalize line endings, whitespace, and control characters in extracted text."""
    if not raw_text:
        return ""
    text = raw_text.replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)
    lines = [line.strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _ocr_pil_image(pil_image):
    """Prepare a PIL image and run Tesseract OCR."""
    configure_tesseract()
    try:
        image = pil_image.convert("L")
        width, height = image.size
        if width < 800 or height < 800:
            scale = max(2, min(4, 1200 // max(1, min(width, height))))
            image = image.resize((width * scale, height * scale), Image.Resampling.LANCZOS)
        return pytesseract.image_to_string(image, config="--oem 3 --psm 6")
    except pytesseract.TesseractError as exc:
        raise DocumentProcessingError(f"Tesseract OCR failed: {exc}") from exc


def _extract_from_pdf(file_path):
    """Detect text-based vs scanned PDF pages, extract text with PyMuPDF, and apply OCR where needed."""
    try:
        doc = fitz.open(file_path)
    except Exception as exc:
        raise DocumentProcessingError(f"Corrupted or unreadable PDF file: {exc}") from exc

    try:
        page_count = len(doc)
        if page_count == 0:
            raise DocumentProcessingError("PDF document contains no pages.")

        page_texts = []
        pages_structured = []
        text_pages = 0
        ocr_pages = 0

        for page_index, page in enumerate(doc, start=1):
            direct_text = (page.get_text("text") or "").strip()
            if len(direct_text) >= MIN_SELECTABLE_TEXT_CHARS:
                page_texts.append(direct_text)
                pages_structured.append({"page_number": page_index, "text": direct_text})
                text_pages += 1
            else:
                pix = page.get_pixmap(dpi=250, alpha=False)
                pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                ocr_text = _ocr_pil_image(pil_img).strip()
                chosen = ocr_text or direct_text
                if chosen:
                    page_texts.append(chosen)
                    pages_structured.append({"page_number": page_index, "text": chosen})
                ocr_pages += 1

        if ocr_pages == 0:
            doc_format = "text_pdf"
            method = "pymupdf"
        elif text_pages == 0:
            doc_format = "scanned_pdf"
            method = "tesseract_ocr"
        else:
            doc_format = "hybrid_pdf"
            method = "hybrid"

        return {
            "raw_text": "\n\n".join(page_texts),
            "pages": pages_structured,
            "detected_doc_format": doc_format,
            "extraction_method": method,
            "page_count": page_count,
            "ocr_applied": ocr_pages > 0,
        }
    finally:
        doc.close()


def _extract_from_image(file_path):
    """Validate an image file and extract text using Tesseract OCR."""
    try:
        with Image.open(file_path) as img:
            img.load()
            raw_text = _ocr_pil_image(img)
    except (UnidentifiedImageError, OSError) as exc:
        raise DocumentProcessingError(f"Corrupted or unreadable image file: {exc}") from exc

    return {
        "raw_text": raw_text,
        "pages": [{"page_number": 1, "text": raw_text}],
        "detected_doc_format": "image",
        "extraction_method": "tesseract_ocr",
        "page_count": 1,
        "ocr_applied": True,
    }


def save_extracted_text_file(patient_id, report_code, cleaned_text, cleaned_pages=None):
    """Persist extracted text and optional per-page JSON inside uploads/extracted."""
    upload_root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    rel_dir = Path("extracted") / f"patient_{patient_id}"
    target_dir = upload_root / rel_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{report_code}.txt"
    full_path = target_dir / filename
    full_path.write_text(cleaned_text, encoding="utf-8")

    if cleaned_pages is not None:
        pages_path = target_dir / f"{report_code}_pages.json"
        pages_path.write_text(json.dumps(cleaned_pages, ensure_ascii=False, indent=2), encoding="utf-8")

    return (rel_dir / filename).as_posix()


def process_medical_report(report_id):
    """Run the full document processing pipeline for a stored medical report."""
    report = get_report_by_id(report_id)
    if not report:
        raise DocumentProcessingError(f"Medical report {report_id} was not found.")

    update_report_processing_result(
        report_id=report_id,
        processing_status="Processing",
    )

    try:
        file_path = resolve_safe_report_path(report["file_path"])
        if not file_path or not file_path.is_file():
            raise DocumentProcessingError("Stored report file could not be located on disk.")

        if file_path.stat().st_size <= 0:
            raise DocumentProcessingError("Stored report file is empty.")

        mime_type = (report.get("mime_type") or "").lower()
        ext = file_path.suffix.lower().lstrip(".")

        if mime_type == "application/pdf" or ext == "pdf":
            extraction = _extract_from_pdf(file_path)
        elif mime_type.startswith("image/") or ext in {"png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"}:
            extraction = _extract_from_image(file_path)
        else:
            raise DocumentProcessingError(f"Unsupported document format for processing: {mime_type or ext}")

        cleaned_text = clean_extracted_text(extraction["raw_text"])
        if not cleaned_text:
            raise DocumentProcessingError(
                "No readable text could be extracted from this document."
            )

        cleaned_pages = [
            {"page_number": p["page_number"], "text": clean_extracted_text(p["text"])}
            for p in extraction.get("pages", [])
            if clean_extracted_text(p.get("text", ""))
        ]

        text_rel_path = save_extracted_text_file(
            patient_id=report["patient_id"],
            report_code=report["report_code"],
            cleaned_text=cleaned_text,
            cleaned_pages=cleaned_pages,
        )

        update_report_processing_result(
            report_id=report_id,
            processing_status="Completed",
            detected_doc_format=extraction["detected_doc_format"],
            extraction_method=extraction["extraction_method"],
            page_count=extraction["page_count"],
            ocr_applied=extraction["ocr_applied"],
            extracted_text=cleaned_text,
            extracted_text_path=text_rel_path,
            processing_error=None,
        )
        return True, {
            "status": "Completed",
            "detected_doc_format": extraction["detected_doc_format"],
            "extraction_method": extraction["extraction_method"],
            "page_count": extraction["page_count"],
            "ocr_applied": extraction["ocr_applied"],
            "text_length": len(cleaned_text),
        }
    except Exception as exc:
        update_report_processing_result(
            report_id=report_id,
            processing_status="Failed",
            processing_error=str(exc),
        )
        return False, {"status": "Failed", "error": str(exc)}
