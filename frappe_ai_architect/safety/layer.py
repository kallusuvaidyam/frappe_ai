"""
frappe_ai_architect.safety.layer
────────────────────────────────
Safe Execution Layer — blocks destructive SQL and operations.
All AI tool calls pass through here before touching the system.
"""

import re
import frappe
from frappe import _
from typing import Any

# ─── Blocked SQL patterns ─────────────────────────────────────────────────────
_BLOCKED_SQL = re.compile(
    r"\b(DROP|TRUNCATE|DELETE\s+FROM|ALTER\s+TABLE|CREATE\s+TABLE"
    r"|RENAME\s+TABLE|INSERT\s+INTO|UPDATE\s+\w+\s+SET)\b",
    re.IGNORECASE,
)

# ─── Destructive tool names that require confirmation ─────────────────────────
DESTRUCTIVE_TOOLS = {
    "delete_doctype",
    "delete_record",
    "bulk_delete_records",
    "rename_doctype",
    "generate_patch",           # schema-level change
    "remove_field",
    "create_automation_rule",   # system behavior badalta hai — user confirm kare
}

# ─── Roles allowed to use AI Architect ───────────────────────────────────────
ALLOWED_ROLES = {"AI Architect", "System Manager", "Administrator"}


# ══════════════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════════════

def validate_sql(query: str) -> dict:
    """
    Validate a SQL query before execution.
    Returns {"safe": True} or {"safe": False, "reason": "..."}.
    """
    stripped = query.strip()
    if _BLOCKED_SQL.search(stripped):
        return {
            "safe": False,
            "reason": (
                "Query contains a blocked SQL keyword "
                "(DROP / TRUNCATE / DELETE / ALTER / INSERT / UPDATE). "
                "Only SELECT queries are permitted."
            ),
        }
    if not stripped.lower().startswith("select"):
        return {
            "safe": False,
            "reason": "Only SELECT statements are allowed through the Safe SQL tool.",
        }
    if len(stripped) > 4000:
        return {"safe": False, "reason": "Query exceeds maximum allowed length of 4000 characters."}
    return {"safe": True}


def validate_tool_call(tool_name: str, params: dict, confirmed: bool = False) -> dict:
    """
    Validate a tool call before execution.
    Returns {"allowed": True} or {"allowed": False, "requires_confirmation": True, "message": "..."}.
    """
    if tool_name in DESTRUCTIVE_TOOLS and not confirmed:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "message": (
                f"⚠️ **{tool_name}** is a destructive operation. "
                f"Parameters: `{params}`. "
                "Please confirm to proceed."
            ),
        }
    return {"allowed": True}


def check_ai_permission(doc, ptype):
    """has_permission hook for AI Conversation doctype."""
    if frappe.session.user == "Administrator":
        return True
    user_roles = set(frappe.get_roles(frappe.session.user))
    return bool(user_roles & ALLOWED_ROLES)


def sanitize_params(params: dict) -> dict:
    """Strip any keys that attempt prototype pollution or injection."""
    forbidden_keys = {"__proto__", "constructor", "prototype"}
    return {k: v for k, v in params.items() if k not in forbidden_keys}


def audit_log(tool_name: str, params: dict, result: Any, user: str = None) -> None:
    """
    Write an immutable audit entry to the AI Tool Log doctype.
    NOTE: Ye function NEVER raise karta — audit failure se main chat flow block nahi hona chahiye.
    """
    try:
        safe_tool_name = (tool_name or "unknown").strip() or "unknown"
        # frappe.db.insert direct use karo — validation bypass karta hai
        frappe.db.sql("""
            INSERT INTO `tabAI Tool Log`
                (name, creation, modified, modified_by, owner,
                 docstatus, tool, params, result_summary, executed_by, status)
            VALUES (%(name)s, NOW(), NOW(), %(user)s, %(user)s,
                    0, %(tool)s, %(params)s, %(result)s, %(user)s, 'Success')
        """, {
            "name":   frappe.generate_hash(length=10),
            "user":   user or frappe.session.user,
            "tool":   safe_tool_name[:140],
            "params": str(frappe.as_json(params, indent=None))[:500],
            "result": str(result)[:500],
        })
        frappe.db.commit()
    except Exception:
        pass