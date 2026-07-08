"""frappe_ai_architect.rag.retrieval — Semantic search over indexed codebase."""

import frappe
from frappe_ai_architect.rag.embeddings import get_embedding

_COLLECTION = "frappe_codebase"


def _get_chroma_path():
    import os
    # frappe.utils.get_bench_path():- /workspace/development/frappe-bench
    # os.path.join(frappe.utils.get_bench_path(), "sites", "frappe_ai_rag_db"):- /workspace/development/frappe-bench/sites/frappe_ai_rag_db
    return os.path.join(frappe.utils.get_bench_path(), "sites", "frappe_ai_rag_db")


def _get_collection():
    import chromadb
    client = chromadb.PersistentClient(path=_get_chroma_path())
    return client.get_or_create_collection(_COLLECTION)


def retrieve_context(
    question: str, n_results: int = 6, filter_type: str = None
) -> list[dict]:
    """Return top-k relevant code/schema snippets for a question."""
    try:
        collection = _get_collection()
        query_emb  = get_embedding(question)
        where = {"type": filter_type} if filter_type else None
        results = collection.query(
            query_embeddings=[query_emb],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
            where=where,
        )
        context = []
        for doc, meta, dist in zip(
            results["documents"][0],
            results["metadatas"][0],
            results["distances"][0],
        ):
            context.append({
                "content":  doc,
                "filepath": meta.get("filepath", ""),
                "type":     meta.get("type", ""),
                "app":      meta.get("app", ""),
                "score":    round(1 - dist, 4),
            })
        return context
    except Exception as e:
        frappe.log_error(str(e), "RAG Retrieval Error")
        return []


def search_codebase(query: str, top_k: int = 5) -> list[dict]:
    return retrieve_context(query, n_results=top_k)


def summarize_module(module_name: str) -> str:
    results = retrieve_context(
        f"module {module_name} overview", n_results=10, filter_type="python_module"
    )
    if not results:
        return f"No indexed code found for module: {module_name}"
    snippets = "\n\n---\n\n".join(
        f"[{r['filepath']}]\n{r['content'][:600]}" for r in results
    )
    return f"Relevant code for module `{module_name}`:\n\n{snippets}"