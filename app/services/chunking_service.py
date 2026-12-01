import json
from pathlib import Path
from app.services.report_service import resolve_safe_report_path


def _load_report_pages(report):
    """Load per-page text for a processed report, falling back to full extracted_text as Page 1."""
    extracted_txt_path = report.get("extracted_text_path")
    if extracted_txt_path:
        safe_txt = resolve_safe_report_path(extracted_txt_path)
        if safe_txt:
            pages_json = safe_txt.with_name(f"{report['report_code']}_pages.json")
            if pages_json.is_file():
                try:
                    loaded = json.loads(pages_json.read_text(encoding="utf-8"))
                    valid = [
                        {"page_number": int(p["page_number"]), "text": p["text"].strip()}
                        for p in loaded
                        if (p.get("text") or "").strip()
                    ]
                    if valid:
                        return valid
                except (ValueError, KeyError, TypeError):
                    pass

    raw_text = (report.get("extracted_text") or "").strip()
    if not raw_text:
        return []
    return [{"page_number": 1, "text": raw_text}]


def _split_page_into_chunks(text, chunk_size=450, overlap=80):
    """Split a single page's text into overlapping chunks while preserving line context."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return []

    chunks = []
    current_lines = []
    current_len = 0

    for line in lines:
        line_len = len(line)
        # If a single long line exceeds chunk_size, emit current buffer and slice long line cleanly
        if line_len > chunk_size:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            start = 0
            step = max(1, chunk_size - overlap)
            while start < line_len:
                chunks.append(line[start : start + chunk_size].strip())
                start += step
            continue

        projected = current_len + (1 if current_lines else 0) + line_len
        if projected > chunk_size and current_lines:
            chunks.append("\n".join(current_lines))
            # Keep trailing lines up to `overlap` chars for context continuity
            overlap_lines = []
            overlap_len = 0
            for prev_line in reversed(current_lines):
                if overlap_len + len(prev_line) <= overlap or not overlap_lines:
                    overlap_lines.insert(0, prev_line)
                    overlap_len += len(prev_line) + 1
                else:
                    break
            current_lines = overlap_lines
            current_len = sum(len(l) for l in current_lines) + max(0, len(current_lines) - 1)

        current_lines.append(line)
        current_len += (1 if len(current_lines) > 1 else 0) + line_len

    if current_lines:
        chunks.append("\n".join(current_lines))

    return chunks


def chunk_report_document(report, chunk_size=450, overlap=80):
    """Chunk a processed medical report and attach strict patient/report/page metadata."""
    pages = _load_report_pages(report)
    if not pages:
        return []

    chunk_records = []
    chunk_index = 0
    for page in pages:
        page_num = page["page_number"]
        page_chunks = _split_page_into_chunks(page["text"], chunk_size=chunk_size, overlap=overlap)
        for text_chunk in page_chunks:
            chunk_records.append(
                {
                    "id": f"report_{report['id']}_chunk_{chunk_index}",
                    "text": text_chunk,
                    "metadata": {
                        "patient_id": int(report["patient_id"]),
                        "report_id": int(report["id"]),
                        "report_code": str(report["report_code"]),
                        "report_title": str(report["report_title"]),
                        "document_source": str(report.get("document_source") or "Hospital"),
                        "page_number": int(page_num),
                        "chunk_index": int(chunk_index),
                    },
                }
            )
            chunk_index += 1

    return chunk_records
