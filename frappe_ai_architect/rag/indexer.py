"""frappe_ai_architect.rag.indexer — Repository indexing into ChromaDB."""

import os
import hashlib
import frappe
from frappe_ai_architect.rag.embeddings import get_embedding

_COLLECTION  = "frappe_codebase"
INDEXED_EXTENSIONS = {".py", ".js", ".json", ".md"}
SKIP_DIRS = {"node_modules", "__pycache__", ".git", "env", "venv", ".cache"}


def _get_chroma_path():
    return os.path.join(frappe.utils.get_bench_path(), "sites", "frappe_ai_rag_db")


def _get_collection():
    import chromadb
    client = chromadb.PersistentClient(path=_get_chroma_path())
    return client.get_or_create_collection(
        name=_COLLECTION, metadata={"hnsw:space": "cosine"}
    )


def _get_apps_to_index() -> set:
    """Sirf is site pe installed apps, minus Settings ki excluded list.
    Default exclude: frappe — framework code LLM ko training se pata hai,
    RAG ki value custom apps mein hai."""
    installed = set(frappe.get_installed_apps())
    excluded_raw = frappe.db.get_single_value("AI Architect Settings", "excluded_apps") or "frappe"
    excluded = {a.strip() for a in excluded_raw.split(",") if a.strip()}
    return installed - excluded


class EmbeddingQuotaExhausted(Exception):
    """Provider ne 429/quota error diya — aaj ke liye aage badhna bekar hai."""
    pass


def full_reindex() -> dict:
    """Scheduled daily — scan installed (non-excluded) apps and index changed files.
    Quota khatam hone par gracefully abort karta hai; bachi files agla run utha lega
    (hash-check unchanged files ko dobara embed nahi hone deta)."""
    collection = _get_collection()
    apps_to_index = _get_apps_to_index()
    stats = {"indexed": 0, "skipped": 0, "errors": 0, "apps": sorted(apps_to_index)}
    try:
        for app in sorted(apps_to_index):
            # apps/<app>/<app> ka parent = app ka repo root (README/docs samet)
            repo_root = os.path.dirname(frappe.get_app_path(app))
            for root, dirs, files in os.walk(repo_root):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for filename in files:
                    if os.path.splitext(filename)[1] not in INDEXED_EXTENSIONS:
                        continue
                    result = _index_file(collection, os.path.join(root, filename), app)
                    stats[result] = stats.get(result, 0) + 1
    except EmbeddingQuotaExhausted as e:
        # Circuit breaker: ek quota-fail ke baad har call fail hogi —
        # worker ko ghanton retry mein bandhak mat banao
        stats["aborted"] = "embedding quota exhausted — baaki files agle run mein index hongi"
        frappe.log_error(str(e), "RAG: reindex aborted (quota exhausted)")
    frappe.db.commit()
    return stats


def index_doctype_schema(doctype: str) -> None:
    collection = _get_collection()
    try:
        meta = frappe.get_meta(doctype)
        fields_text = "\n".join(
            f"  {f.fieldname} ({f.fieldtype}): {f.label}" for f in meta.fields
        )
        content   = f"DocType: {doctype}\nFields:\n{fields_text}"
        doc_id    = f"schema::{doctype}"
        embedding = get_embedding(content)
        collection.upsert(
            ids=[doc_id],
            embeddings=[embedding],
            documents=[content],
            metadatas=[{"type": "doctype_schema", "doctype": doctype}],
        )
    except Exception as e:
        frappe.log_error(str(e), f"RAG: schema index failed for {doctype}")


def _index_file(collection, filepath: str, app_name: str) -> str:
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        if not content.strip():
            return "skipped"
        file_hash = hashlib.md5(content.encode()).hexdigest()
        doc_id    = f"file::{filepath}"
        existing  = collection.get(ids=[doc_id], include=["metadatas"])
        if existing["ids"] and existing["metadatas"][0].get("hash") == file_hash:
            return "skipped"
        for i, chunk in enumerate(_chunk_text(content)):
            embedding = get_embedding(chunk)
            collection.upsert(
                ids=[f"{doc_id}::chunk{i}"],
                embeddings=[embedding],
                documents=[chunk],
                metadatas=[{
                    "type":     _detect_type(filepath),
                    "filepath": filepath,
                    "app":      app_name,
                    "chunk":    i,
                    "hash":     file_hash,
                }],
            )
        return "indexed"
    except Exception as e:
        # Quota/rate-limit error terminal hai — upar pahunchao taaki pura run abort ho
        msg = str(e)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
            raise EmbeddingQuotaExhausted(msg[:300])
        return "errors"


def _chunk_text(text: str, max_chars: int = 1500) -> list[str]:
    lines = text.splitlines(keepends=True)
    chunks, current, current_len = [], [], 0
    for line in lines:
        current.append(line)
        current_len += len(line)
        if current_len >= max_chars:
            chunks.append("".join(current))
            overlap = max(1, len(current) // 5)
            current = current[-overlap:]
            current_len = sum(len(l) for l in current)
    if current:
        chunks.append("".join(current))
    return chunks


def _detect_type(filepath: str) -> str:
    fp = filepath.lower()
    if "doctype" in fp and fp.endswith(".json"):
        return "doctype_definition"
    if fp.endswith(".py"):  return "python_module"
    if fp.endswith(".js"):  return "javascript_module"
    if "report" in fp:      return "report"
    return "source_file"


def rebuild_embeddings() -> None:
    """Weekly — wipe and full re-index."""
    import chromadb
    client = chromadb.PersistentClient(path=_get_chroma_path())
    client.delete_collection(_COLLECTION)
    full_reindex()