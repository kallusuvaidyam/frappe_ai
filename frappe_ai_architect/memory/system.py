"""
frappe_ai_architect.memory.system
──────────────────────────────────
Memory System — stores three tiers of persistent knowledge:

  PROJECT  — module structures, doctype schemas, relationships
  USER     — preferences, common tasks, repeated commands
  LEARNING — successful solutions, patterns, automation recipes
"""

import json
import frappe
from frappe.utils import now_datetime
from typing import Any, Literal

MemoryType = Literal["project", "user", "learning"]


# ══════════════════════════════════════════════════════════════════════════════
# Low-level helpers
# ══════════════════════════════════════════════════════════════════════════════

def _get_store(memory_type: MemoryType, scope: str = "global") -> dict:
    """
    Load a memory record from the AI Memory doctype.
    Returns the `data` dict (empty dict if not yet created).
    """
    name = f"{memory_type}::{scope}"
    if frappe.db.exists("AI Memory", name):
        doc = frappe.get_doc("AI Memory", name)
        try:
            return json.loads(doc.json_data or "{}")
        except Exception:
            return {}
    return {}


def _save_store(memory_type: MemoryType, scope: str, data: dict) -> None:
    name = f"{memory_type}::{scope}"
    # Capitalize to match DocType Select options
    type_map = {
        "project": "Project",
        "user": "User", 
        "learning": "Learning",
        "Project": "Project",
        "User": "User",
        "Learning": "Learning",
    }
    memory_type_capitalized = type_map.get(memory_type, "Project")
    
    if frappe.db.exists("AI Memory", name):
        doc = frappe.get_doc("AI Memory", name)
        doc.json_data = frappe.as_json(data)
        doc.updated_at = now_datetime()
        doc.save(ignore_permissions=True)
    else:
        frappe.get_doc({
            "doctype":      "AI Memory",
            "name":         name,
            "memory_type":  memory_type_capitalized,
            "scope":        scope,
            "json_data":    frappe.as_json(data),
            "updated_at":   now_datetime(),
        }).insert(ignore_permissions=True)


# ══════════════════════════════════════════════════════════════════════════════
# Project Memory
# ══════════════════════════════════════════════════════════════════════════════

def remember_doctype_schema(doctype: str, schema: dict) -> None:
    """Store a doctype's field schema for fast future reference."""
    store = _get_store("project", "schemas")
    store[doctype] = schema
    _save_store("project", "schemas", store)


def get_doctype_schema(doctype: str) -> dict | None:
    store = _get_store("project", "schemas")
    return store.get(doctype)


def remember_module_structure(module: str, structure: dict) -> None:
    store = _get_store("project", "modules")
    store[module] = structure
    _save_store("project", "modules", store)


def get_all_module_structures() -> dict:
    return _get_store("project", "modules")


def remember_relationship(parent: str, child: str, link_field: str) -> None:
    store = _get_store("project", "relationships")
    key = f"{parent}→{child}"
    store[key] = {"parent": parent, "child": child, "link_field": link_field}
    _save_store("project", "relationships", store)


def get_relationships(doctype: str) -> list[dict]:
    store = _get_store("project", "relationships")
    return [v for k, v in store.items() if doctype in k]


# ══════════════════════════════════════════════════════════════════════════════
# User Memory
# ══════════════════════════════════════════════════════════════════════════════

def remember_user_preference(user: str, key: str, value: Any) -> None:
    store = _get_store("user", user)
    store.setdefault("preferences", {})[key] = value
    _save_store("user", user, store)


def get_user_preference(user: str, key: str, default: Any = None) -> Any:
    store = _get_store("user", user)
    return store.get("preferences", {}).get(key, default)


def increment_command_frequency(user: str, command_intent: str) -> None:
    store = _get_store("user", user)
    freq = store.setdefault("command_freq", {})
    freq[command_intent] = freq.get(command_intent, 0) + 1
    _save_store("user", user, store)


def get_top_commands(user: str, top_n: int = 5) -> list[dict]:
    store = _get_store("user", user)
    freq = store.get("command_freq", {})
    sorted_items = sorted(freq.items(), key=lambda x: x[1], reverse=True)
    return [{"command": k, "count": v} for k, v in sorted_items[:top_n]]


# ══════════════════════════════════════════════════════════════════════════════
# Learning Memory
# ══════════════════════════════════════════════════════════════════════════════

def record_successful_solution(problem: str, solution: str, tools_used: list[str]) -> None:
    """
    Record a problem–solution pair that worked, so it can be retrieved later
    when a similar problem occurs.
    """
    store = _get_store("learning", "solutions")
    solutions: list = store.setdefault("solutions", [])
    solutions.append({
        "problem":    problem,
        "solution":   solution,
        "tools_used": tools_used,
        "recorded_at": str(now_datetime()),
    })
    # Keep only last 200 solutions to bound storage
    store["solutions"] = solutions[-200:]
    _save_store("learning", "solutions", store)


def search_solutions(problem_keywords: list[str]) -> list[dict]:
    """Simple keyword search over stored solutions."""
    store = _get_store("learning", "solutions")
    solutions = store.get("solutions", [])
    keywords_lower = [k.lower() for k in problem_keywords]
    matches = []
    for sol in solutions:
        text = (sol.get("problem", "") + " " + sol.get("solution", "")).lower()
        score = sum(1 for kw in keywords_lower if kw in text)
        if score > 0:
            matches.append({**sol, "_score": score})
    return sorted(matches, key=lambda x: x["_score"], reverse=True)[:5]


def record_pattern(pattern_name: str, pattern_description: str, example_code: str) -> None:
    store = _get_store("learning", "patterns")
    store[pattern_name] = {
        "description": pattern_description,
        "example":     example_code,
        "recorded_at": str(now_datetime()),
    }
    _save_store("learning", "patterns", store)


def get_all_patterns() -> dict:
    return _get_store("learning", "patterns")


# ══════════════════════════════════════════════════════════════════════════════
# Maintenance
# ══════════════════════════════════════════════════════════════════════════════

def prune_old_logs() -> None:
    """Scheduled: remove AI Tool Log entries older than 90 days."""
    cutoff = frappe.utils.add_days(frappe.utils.today(), -90)
    frappe.db.delete("AI Tool Log", {"creation": ("<", cutoff)})
    frappe.db.commit()