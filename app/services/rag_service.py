import hashlib
import re
from pathlib import Path
import chromadb
import numpy as np
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from chromadb.utils import embedding_functions
from flask import current_app
from app.models.report_model import get_report_by_id
from app.services.chunking_service import chunk_report_document
from app.services.llm_client import generate_llm_response
from app.services.medical_nlp_service import (
    MEDICAL_GLOSSARY,
    RANGE_ABOVE,
    RANGE_BELOW,
    RANGE_WITHIN,
    extract_medical_entities,
)
from app.services.summarizer_service import NON_DIAGNOSTIC_DISCLAIMER, _passes_safety_guardrails

COLLECTION_NAME = "medical_report_chunks"
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "did", "do",
    "does", "for", "from", "have", "how", "i", "in", "is", "it", "its", "me", "my",
    "of", "on", "or", "report", "result", "results", "say", "show", "tell", "that",
    "the", "their", "this", "to", "was", "were", "what", "when", "where", "which",
    "who", "why", "will", "with", "you", "your", "about", "mean", "meaning", "explain",
    "normal", "high", "low", "value", "values", "level", "levels",
}
PRONOUN_FOLLOWUP_PATTERN = re.compile(
    r"\b(?:it|that|this|those|they|same|range for it|mean)\b", re.IGNORECASE
)
MEDICATION_OR_DIAGNOSIS_ADVICE_PATTERN = re.compile(
    r"\b(?:should i (?:stop|start|take|change|increase|decrease)|"
    r"do i have|diagnose|what medicine should i take|prescribe)\b",
    re.IGNORECASE,
)


MEDICAL_SYNONYM_CLUSTERS = {
    "glucose": ["sugar", "blood sugar", "fasting glucose", "glycemic"],
    "sugar": ["glucose", "blood sugar", "hba1c"],
    "hba1c": ["a1c", "hemoglobin a1c", "blood sugar", "glucose"],
    "hemoglobin": ["hb", "hgb", "anemia", "red blood cell"],
    "cholesterol": ["lipid", "hyperlipidemia", "dyslipidemia", "ldl", "hdl"],
    "hyperlipidemia": ["cholesterol", "lipid", "triglycerides"],
    "hypertension": ["blood pressure", "bp", "high blood pressure"],
    "creatinine": ["kidney", "renal", "egfr"],
    "tsh": ["thyroid", "hypothyroidism", "hyperthyroidism"],
    "reference": ["range", "normal", "target", "limits"],
    "range": ["reference", "normal", "limits", "within", "above", "below"],
}


class LocalMedicalEmbeddingFunction(EmbeddingFunction[Documents]):
    """Deterministic 384-dim dense embedding function with medical synonym expansion."""

    DIM = 384

    def __init__(self) -> None:
        pass

    @staticmethod
    def name() -> str:
        return "local_medical_embedding"

    def default_space(self) -> str:
        return "cosine"

    def supported_spaces(self) -> list:
        return ["cosine", "l2", "ip"]

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(config: dict) -> "LocalMedicalEmbeddingFunction":
        return LocalMedicalEmbeddingFunction()

    def validate_config_update(self, old_config: dict, new_config: dict) -> None:
        pass

    @staticmethod
    def validate_config(config: dict) -> None:
        pass

    def __call__(self, input: Documents) -> Embeddings:
        vectors = []
        for doc in input:
            vec = np.zeros(self.DIM, dtype=np.float32)
            tokens = re.findall(r"[a-z0-9]+", (doc or "").lower())
            features = list(tokens)
            for idx in range(len(tokens) - 1):
                features.append(f"{tokens[idx]}_{tokens[idx + 1]}")
            for tok in tokens:
                for syn in MEDICAL_SYNONYM_CLUSTERS.get(tok, ()):
                    features.append(f"syn_{syn}")
                if len(tok) >= 4:
                    for i in range(len(tok) - 2):
                        features.append(f"c3_{tok[i:i+3]}")

            for feat in features:
                digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                h = int.from_bytes(digest, "little")
                bucket = h % self.DIM
                sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
                weight = 1.5 if not feat.startswith("c3_") else 0.4
                vec[bucket] += sign * weight

            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec = vec / norm
            vectors.append(vec)
        return vectors


def _get_embedding_function():
    """Use cached ONNX all-MiniLM-L6-v2 when available locally, else LocalMedicalEmbeddingFunction."""
    onnx_model_file = (
        Path.home() / ".cache" / "chroma" / "onnx_models" / "all-MiniLM-L6-v2" / "onnx" / "model.onnx"
    )
    if onnx_model_file.is_file():
        return embedding_functions.DefaultEmbeddingFunction()
    return LocalMedicalEmbeddingFunction()


def _get_chroma_collection():
    """Initialize persistent ChromaDB client and embedding collection."""
    persist_dir = Path(current_app.config["CHROMA_PERSIST_DIR"]).resolve()
    persist_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(persist_dir))
    embed_fn = _get_embedding_function()
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=embed_fn,
        metadata={"hnsw:space": "cosine"},
    )


def index_report_chunks(report_id):
    """Chunk a processed report, generate embeddings, and store them in ChromaDB."""
    report = get_report_by_id(report_id)
    if not report or report["processing_status"] != "Completed":
        return 0

    chunk_size = current_app.config.get("RAG_CHUNK_SIZE", 450)
    overlap = current_app.config.get("RAG_CHUNK_OVERLAP", 80)
    chunks = chunk_report_document(report, chunk_size=chunk_size, overlap=overlap)
    if not chunks:
        return 0

    collection = _get_chroma_collection()
    # Replace existing vectors for this report cleanly
    collection.delete(where={"report_id": int(report_id)})
    collection.upsert(
        ids=[c["id"] for c in chunks],
        documents=[c["text"] for c in chunks],
        metadatas=[c["metadata"] for c in chunks],
    )
    return len(chunks)


def delete_report_chunks(report_id):
    """Remove stored embeddings for a report from ChromaDB."""
    try:
        collection = _get_chroma_collection()
        collection.delete(where={"report_id": int(report_id)})
    except Exception:
        pass


def get_indexed_chunk_count(report_id):
    """Return how many chunks are currently stored in ChromaDB for a report."""
    collection = _get_chroma_collection()
    existing = collection.get(where={"report_id": int(report_id)}, include=[])
    return len(existing.get("ids") or [])


def retrieve_relevant_chunks(patient_id, report_id, query_text, top_k=None):
    """Retrieve semantically relevant chunks strictly scoped to patient_id and report_id."""
    if top_k is None:
        top_k = current_app.config.get("RAG_TOP_K", 4)

    if get_indexed_chunk_count(report_id) == 0:
        indexed = index_report_chunks(report_id)
        if indexed == 0:
            return []

    collection = _get_chroma_collection()
    total_for_report = get_indexed_chunk_count(report_id)
    n_results = min(int(top_k), max(1, total_for_report))

    raw = collection.query(
        query_texts=[query_text],
        n_results=n_results,
        where={
            "$and": [
                {"patient_id": int(patient_id)},
                {"report_id": int(report_id)},
            ]
        },
        include=["documents", "metadatas", "distances"],
    )

    docs = (raw.get("documents") or [[]])[0]
    metas = (raw.get("metadatas") or [[]])[0]
    dists = (raw.get("distances") or [[]])[0]

    results = []
    for doc, meta, dist in zip(docs, metas, dists):
        # Defense-in-depth patient and report isolation check
        if int(meta.get("patient_id", -1)) != int(patient_id):
            continue
        if int(meta.get("report_id", -1)) != int(report_id):
            continue
        similarity = round(1.0 - float(dist), 4)
        results.append(
            {
                "text": doc,
                "metadata": meta,
                "distance": float(dist),
                "similarity": similarity,
            }
        )
    return results


def _content_tokens(text):
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {t for t in tokens if len(t) >= 2 and t not in STOPWORDS}


def _resolve_followup_query(question, conversation_history):
    """Augment short follow-up questions using recent user context in the same session."""
    if not conversation_history or not PRONOUN_FOLLOWUP_PATTERN.search(question):
        return question

    prev_user_msgs = [m["message_text"] for m in conversation_history if m["role"] == "user"]
    if not prev_user_msgs:
        return question
    last_topic = prev_user_msgs[-1]
    return f"{question} (context from previous question: {last_topic})"


def _find_matching_glossary_terms(question, chunk_text):
    """Find medical glossary terms asked about in the question that also appear in the report."""
    q_lower = question.lower()
    c_lower = chunk_text.lower()
    matches = []
    for term, explanation in MEDICAL_GLOSSARY.items():
        if re.search(rf"\b{re.escape(term)}\b", q_lower) and re.search(
            rf"\b{re.escape(term)}\b", c_lower
        ):
            matches.append((term, explanation))
    return matches


def _score_evidence_relevance(effective_query, retrieved_chunks, report_text):
    """Verify retrieved chunks contain genuine semantic or lexical evidence for the query."""
    if not retrieved_chunks:
        return False, []

    q_tokens = _content_tokens(effective_query)
    if not q_tokens:
        return True, retrieved_chunks

    scored = []
    for chunk in retrieved_chunks:
        c_tokens = _content_tokens(chunk["text"])
        overlap = len(q_tokens & c_tokens)
        # Also allow strong semantic similarity (>= 0.35) even with synonym phrasing
        has_evidence = overlap > 0 or chunk["similarity"] >= 0.35
        if has_evidence:
            scored.append((overlap, chunk["similarity"], chunk))

    if not scored:
        # Double-check glossary terms appearing in report
        glossary_hits = _find_matching_glossary_terms(effective_query, report_text)
        if not glossary_hits:
            return False, []
        return True, retrieved_chunks

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return True, [item[2] for item in scored]


def _try_llm_rag_answer(report, question, retrieved_chunks, conversation_history):
    """Optionally generate a grounded RAG answer using configured LLM provider."""
    context_blocks = []
    for ch in retrieved_chunks:
        meta = ch["metadata"]
        context_blocks.append(
            f"[Report {meta['report_code']}, Page {meta['page_number']}]\n{ch['text']}"
        )

    history_text = ""
    if conversation_history:
        recent = conversation_history[-6:]
        history_text = "\n".join(f"{m['role'].upper()}: {m['message_text']}" for m in recent)

    system_prompt = (
        "You are a careful patient-facing healthcare document assistant. Answer the user's question "
        "ONLY using the provided report excerpts. Cite report code and page number like "
        "[Report RPT-XXXX, Page 1]. Do NOT invent missing test values or reference ranges. "
        "Do NOT make medical diagnoses or recommend changing medications. "
        "If the excerpts do not contain enough information to answer, reply: "
        "'This report does not contain sufficient information to answer your question.'"
    )
    user_prompt = (
        f"Report Title: {report['report_title']} ({report['report_code']})\n"
        f"Previous Conversation:\n{history_text or 'None'}\n\n"
        f"Retrieved Report Excerpts:\n" + "\n\n".join(context_blocks) + f"\n\nQuestion: {question}"
    )

    answer = generate_llm_response(system_prompt, user_prompt, json_mode=False, timeout=15)
    if answer and _passes_safety_guardrails(answer):
        return answer
    return None


def _build_extractive_grounded_answer(report, question, effective_query, relevant_chunks):
    """Construct a clear, grounded answer directly from retrieved chunks, lab parsing, and glossary."""
    combined_chunks_text = "\n".join(ch["text"] for ch in relevant_chunks)
    q_tokens = _content_tokens(effective_query)

    # Check matching structured test values from retrieved chunks
    extraction = extract_medical_entities(combined_chunks_text)
    matching_tests = []
    for tr in extraction["test_results"]:
        test_tokens = _content_tokens(tr["test_name"])
        if q_tokens & test_tokens or tr["test_name"].lower() in effective_query.lower():
            matching_tests.append(tr)

    # Check matching glossary explanations for medical terms in question + report
    glossary_matches = _find_matching_glossary_terms(effective_query, combined_chunks_text)

    # Find best matching lines with their chunk/page reference
    matched_lines = []
    for ch in relevant_chunks:
        page_num = ch["metadata"]["page_number"]
        for line in ch["text"].splitlines():
            clean_line = line.strip()
            if not clean_line:
                continue
            line_tokens = _content_tokens(clean_line)
            overlap = len(q_tokens & line_tokens)
            if overlap > 0:
                matched_lines.append((overlap, page_num, clean_line))

    matched_lines.sort(key=lambda x: x[0], reverse=True)

    # If no test match, no glossary match, and no overlapping lines, treat as insufficient info
    if not matching_tests and not glossary_matches and not matched_lines:
        return None

    parts = []
    if matching_tests:
        for tr in matching_tests[:3]:
            unit_part = f" {tr['unit']}" if tr.get("unit") else ""
            if tr["range_status"] in (RANGE_ABOVE, RANGE_BELOW, RANGE_WITHIN):
                parts.append(
                    f"According to your report, **{tr['test_name']}** is **{tr['value']}{unit_part}**, "
                    f"which is **{tr['range_status'].lower()}** compared to the report's reference range "
                    f"({tr['reference_range']})."
                )
            else:
                parts.append(
                    f"According to your report, **{tr['test_name']}** is **{tr['value']}{unit_part}** "
                    f"(no reference range is stated for this measurement in the report)."
                )

    if glossary_matches:
        for term, explanation in glossary_matches[:2]:
            parts.append(f"**What {term} means:** {explanation}")

    if matched_lines and not matching_tests:
        top_snippets = []
        seen_snip = set()
        for _, pg, line in matched_lines[:3]:
            if line not in seen_snip:
                seen_snip.add(line)
                top_snippets.append(f'"{line}" (Report {report["report_code"]}, Page {pg})')
        parts.append("Relevant details from your report:\n- " + "\n- ".join(top_snippets))

    # Build clean page citations
    cited_pages = sorted({ch["metadata"]["page_number"] for ch in relevant_chunks})
    page_ref = ", ".join(f"Page {p}" for p in cited_pages)
    parts.append(f"Source reference: Report `{report['report_code']}` ({report['report_title']}, {page_ref}).")

    return "\n\n".join(parts)


def answer_report_question(patient_id, report_id, question, conversation_history=None):
    """Run the complete RAG retrieval and grounded answering pipeline for a patient's report."""
    cleaned_question = (question or "").strip()
    if not cleaned_question:
        return {
            "answer": "Please enter a question about your selected medical report.",
            "citations": [],
            "is_grounded": False,
        }

    report = get_report_by_id(report_id)
    if not report or int(report["patient_id"]) != int(patient_id):
        raise PermissionError("Unauthorized report access.")

    if report["processing_status"] != "Completed" or not (report.get("extracted_text") or "").strip():
        return {
            "answer": (
                f"Report {report['report_code']} has not completed text extraction yet "
                f"(status: {report['processing_status']}). Please wait for processing to complete."
            ),
            "citations": [],
            "is_grounded": False,
        }

    if MEDICATION_OR_DIAGNOSIS_ADVICE_PATTERN.search(cleaned_question):
        return {
            "answer": (
                "I cannot provide medical diagnoses or recommend starting, stopping, or changing medications. "
                f"Please discuss treatment decisions directly with your doctor. ({NON_DIAGNOSTIC_DISCLAIMER})"
            ),
            "citations": [],
            "is_grounded": True,
        }

    effective_query = _resolve_followup_query(cleaned_question, conversation_history)
    retrieved = retrieve_relevant_chunks(patient_id=patient_id, report_id=report_id, query_text=effective_query)

    has_evidence, relevant_chunks = _score_evidence_relevance(
        effective_query, retrieved, report["extracted_text"]
    )

    if not has_evidence:
        return {
            "answer": (
                f"Report {report['report_code']} ({report['report_title']}) does not contain "
                "sufficient information to answer that question."
            ),
            "citations": [],
            "is_grounded": False,
        }

    llm_answer = _try_llm_rag_answer(report, cleaned_question, relevant_chunks, conversation_history)
    if llm_answer:
        answer_text = llm_answer
    else:
        extractive = _build_extractive_grounded_answer(
            report, cleaned_question, effective_query, relevant_chunks
        )
        if not extractive:
            return {
                "answer": (
                    f"Report {report['report_code']} ({report['report_title']}) does not contain "
                    "sufficient information to answer that question."
                ),
                "citations": [],
                "is_grounded": False,
            }
        answer_text = extractive

    citations = []
    seen_citations = set()
    for ch in relevant_chunks:
        meta = ch["metadata"]
        key = (meta["report_code"], meta["page_number"])
        if key not in seen_citations:
            seen_citations.add(key)
            citations.append(
                {
                    "report_code": meta["report_code"],
                    "report_title": meta["report_title"],
                    "page_number": meta["page_number"],
                    "document_source": meta["document_source"],
                    "similarity": ch["similarity"],
                    "snippet": ch["text"][:220],
                }
            )

    return {
        "answer": answer_text,
        "citations": citations,
        "is_grounded": True,
    }
