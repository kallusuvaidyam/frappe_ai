"""frappe_ai_architect.rag.embeddings — LLM-agnostic embedding engine."""

import frappe
from typing import Union


def get_embedding(text: str) -> list[float]:
    settings = _get_settings()
    # Settings mein value Title Case hoti hai ("Gemini"/"OpenAI") — compare lowercase mein
    provider = (settings.get("embedding_provider") or "gemini").lower()
    if provider == "local":
        return _embed_local(text)

    # Failover pool: usi provider ki saari keys try karo (quota-out par agli)
    from frappe_ai_architect.agent.providers import (
        get_llm_candidates, is_failover_error, mark_key_failed,
    )
    candidates = [c for c in get_llm_candidates() if c["provider"] == provider]
    if not candidates:
        frappe.throw(
            f"Embedding ke liye Provider Keys pool mein {provider} ki koi enabled key nahi hai "
            "(AI Architect Settings > Provider Keys)"
        )

    embed_fn = _embed_gemini if provider == "gemini" else _embed_openai
    key_field = "gemini_api_key" if provider == "gemini" else "openai_api_key"
    last_error = None
    for cand in candidates:
        try:
            return embed_fn(text, {key_field: cand["api_key"]})
        except Exception as e:
            last_error = e
            if is_failover_error(e):
                mark_key_failed(cand["row_name"])
                continue
            raise
    raise last_error


def get_embeddings_batch(texts: list[str]) -> list[list[float]]:
    return [get_embedding(t) for t in texts]


def _get_settings() -> dict:
    # API keys ab Provider Keys pool se aati hain (agent/providers.py) —
    # yahan sirf embedding provider ka chunav chahiye
    try:
        doc = frappe.get_cached_doc("AI Architect Settings", "AI Architect Settings")
        return {"embedding_provider": doc.embedding_provider or "gemini"}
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