"""frappe_ai_architect.rag.embeddings — LLM-agnostic embedding engine."""

import frappe
from typing import Union


def get_embedding(text: str) -> list[float]:
    settings = _get_settings()
    # Settings mein value Title Case hoti hai ("Gemini"/"OpenAI") — compare lowercase mein
    provider = (settings.get("embedding_provider") or "gemini").lower()
    if provider == "gemini":
        return _embed_gemini(text, settings)
    elif provider == "openai":
        return _embed_openai(text, settings)
    else:
        return _embed_local(text)


def get_embeddings_batch(texts: list[str]) -> list[list[float]]:
    return [get_embedding(t) for t in texts]


def _safe_password(doc, fieldname: str) -> str:
    try:
        raw = doc.get(fieldname)
        if not raw:
            return ""
        return doc.get_password(fieldname) or ""
    except Exception:
        return ""


def _get_settings() -> dict:
    try:
        doc = frappe.get_cached_doc("AI Architect Settings", "AI Architect Settings")
        return {
            "embedding_provider": doc.embedding_provider or "gemini",
            "gemini_api_key":     _safe_password(doc, "gemini_api_key"),
            "openai_api_key":     _safe_password(doc, "openai_api_key"),
        }
    except Exception:
        return {"embedding_provider": "local"}


def _embed_gemini(text: str, settings: dict) -> list[float]:
    import google.generativeai as genai
    genai.configure(api_key=settings["gemini_api_key"])
    # text-embedding-004 Jan-2026 mein retire ho gaya (404 deta hai)
    result = genai.embed_content(
        model="models/gemini-embedding-2",
        content=text,
        task_type="retrieval_document",
    )
    return result["embedding"]


def _embed_openai(text: str, settings: dict) -> list[float]:
    from openai import OpenAI
    client = OpenAI(api_key=settings["openai_api_key"])
    resp = client.embeddings.create(input=text, model="text-embedding-3-small")
    return resp.data[0].embedding


def _embed_local(text: str) -> list[float]:
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer("all-MiniLM-L6-v2")
        return model.encode(text).tolist()
    except ImportError:
        frappe.throw("Install sentence-transformers: pip install sentence-transformers")