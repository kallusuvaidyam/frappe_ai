"""
frappe_ai_architect.agent.providers
────────────────────────────────────
Multi-provider / multi-key failover pool.

AI Architect Settings ke `provider_keys` child table se candidates deta hai
(priority order, cooldown-aware). Ye pool hi keys ka single source of truth
hai — legacy single-provider fields hata diye gaye hain.

NOTE: Ye module sirf frappe import karta hai — core/embeddings dono isse
import karte hain, isliye yahan se unka import kabhi mat karna (circular).
"""

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

# Quota-fail hui key itni der skip hoti hai (baaki keys pehle try hoti hain)
COOLDOWN_MINUTES = 10

# Pool mein allowed providers
VALID_PROVIDERS = {"gemini", "openai", "claude", "groq", "openrouter"}

# Row mein model khali ho to ye defaults
FALLBACK_MODELS = {
    "gemini":     "gemini-2.5-flash",
    "openai":     "gpt-4o",
    "claude":     "claude-opus-4-6",
    "groq":       "llama-3.3-70b-versatile",
    "openrouter": "meta-llama/llama-3.3-70b-instruct:free",
}


def get_llm_candidates() -> list[dict]:
    """
    Failover-ready candidates, try-karne-ke-order mein:
    [{"row_name", "provider", "api_key", "model"}]
    Cooldown wali keys list ke aakhir mein aati hain (sab thandi hon to bhi
    try hoti hain — refuse karne se better hai koshish karna).
    """
    # get_doc (not cached) — Single doctype ka cache key-save ke baad stale mil sakta hai
    settings = frappe.get_doc("AI Architect Settings", "AI Architect Settings")
    rows = [r for r in (settings.get("provider_keys") or []) if r.enabled]

    fresh, cooling = [], []
    if rows:
        rows.sort(key=lambda r: (r.priority or 0, r.idx))
        cutoff = add_to_date(now_datetime(), minutes=-COOLDOWN_MINUTES)
        for r in rows:
            provider = (r.provider or "").strip().lower()
            api_key = _row_password(r)
            if provider not in VALID_PROVIDERS or not api_key:
                continue
            cand = {
                "row_name": r.name,
                "provider": provider,
                "api_key": api_key,
                "model": (r.model or "").strip() or FALLBACK_MODELS.get(provider, ""),
            }
            if r.last_failed_at and get_datetime(r.last_failed_at) > cutoff:
                cooling.append(cand)
            else:
                fresh.append(cand)

    return fresh + cooling


def mark_key_failed(row_name) -> None:
    """Fail hui key ko cooldown timestamp do (legacy candidate ka row_name None hai)."""
    if not row_name:
        return
    try:
        frappe.db.set_value(
            "AI Provider Key", row_name, "last_failed_at", now_datetime(),
            update_modified=False,
        )
        frappe.db.commit()
    except Exception:
        pass


def is_failover_error(exc: Exception) -> bool:
    """Kya is error par agli key/provider try karna chahiye?"""
    msg = str(exc).lower()
    return any(s in msg for s in (
        "429", "resource_exhausted", "quota", "rate limit",
        "401", "403", "api key", "unauthenticated", "permission denied",
        "timeout", "timed out", "deadline",
        "503", "overloaded", "unavailable",
    ))


def _row_password(row) -> str:
    try:
        return row.get_password("api_key") or ""
    except Exception:
        return ""
