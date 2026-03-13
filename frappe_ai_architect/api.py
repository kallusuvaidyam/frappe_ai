"""
frappe_ai_architect.api
────────────────────────
Whitelisted API endpoints exposed to the Frappe frontend.

All requests come through here → Agent Core → Tools Layer → Response.
"""

import frappe
from frappe import _
from frappe.utils import now_datetime
from frappe_ai_architect.agent.core import run_agent
from frappe_ai_architect.context.engine import get_system_map, refresh_system_map
from frappe_ai_architect.rag.retrieval import search_codebase
from frappe_ai_architect.rag.indexer import full_reindex, index_doctype_schema
from frappe_ai_architect.memory.system import get_top_commands, get_all_patterns
from frappe_ai_architect.safety.layer import check_ai_permission
from frappe_ai_architect.automation.engine import create_automation_from_description


# ══════════════════════════════════════════════════════════════════════════════
# Core Chat Endpoint
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def chat(
    message: str,
    conversation_name: str = None,
    confirmed_tools: str = None,
) -> dict:
    """
    Primary chat endpoint.
    Called by the AI Conversation Frappe form.

    Args:
        message           : The user's natural language message.
        conversation_name : Name of the AI Conversation doc (creates new if None).
        confirmed_tools   : Comma-separated tool names the user has confirmed.

    Returns:
        { intent, plan, tools_used, result, response, requires_confirmation }
    """
    # Get or create conversation
    if not conversation_name:
        conv = frappe.new_doc("AI Conversation")
        conv.title   = message[:60]
        conv.user    = frappe.session.user
        conv.insert(ignore_permissions=True)
        conversation_name = conv.name
    else:
        if not frappe.db.exists("AI Conversation", conversation_name):
            frappe.throw(_("Conversation not found"))

    # Save user message
    _append_message(conversation_name, "user", message)

    # Load history
    history = _get_conversation_history(conversation_name)

    confirmed = [t.strip() for t in (confirmed_tools or "").split(",") if t.strip()]

    response = run_agent(
        user_message=message,
        conversation_name=conversation_name,
        history=history,
        user=frappe.session.user,
        confirmed_tools=confirmed,
    )
    response["conversation_name"] = conversation_name
    return response


# ══════════════════════════════════════════════════════════════════════════════
# Conversation Management
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def get_conversations(limit: int = 20) -> list[dict]:
    return frappe.get_all(
        "AI Conversation",
        filters={"user": frappe.session.user},
        fields=["name", "title", "creation", "modified"],
        order_by="modified desc",
        limit=int(limit),
    )


@frappe.whitelist()
def get_conversation_messages(conversation_name: str) -> list[dict]:
    if not frappe.db.exists("AI Conversation", conversation_name):
        frappe.throw(_("Conversation not found"))
    doc = frappe.get_doc("AI Conversation", conversation_name)
    return [
        {"role": m.role, "content": m.content, "created_at": str(m.created_at)}
        for m in doc.messages
    ]


@frappe.whitelist()
def delete_conversation(conversation_name: str) -> dict:
    frappe.delete_doc("AI Conversation", conversation_name, ignore_permissions=True)
    return {"status": "deleted"}


# ══════════════════════════════════════════════════════════════════════════════
# System Map & RAG
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def get_erp_system_map(force_refresh: bool = False) -> dict:
    """Return the current ERP System Map."""
    return get_system_map(force_refresh=bool(force_refresh))


@frappe.whitelist()
def trigger_system_map_refresh() -> dict:
    refresh_system_map()
    return {"status": "refreshed", "timestamp": str(now_datetime())}


@frappe.whitelist()
def semantic_search(query: str, top_k: int = 5) -> list[dict]:
    """Semantic codebase search via RAG."""
    return search_codebase(query, int(top_k))


@frappe.whitelist()
def trigger_rag_reindex() -> dict:
    """Manually trigger a full RAG re-index (admin only)."""
    if "System Manager" not in frappe.get_roles():
        frappe.throw(_("Only System Manager can trigger re-index"))
    stats = full_reindex()
    return {"status": "completed", "stats": stats}


@frappe.whitelist()
def index_single_doctype(doctype: str) -> dict:
    index_doctype_schema(doctype)
    return {"status": "indexed", "doctype": doctype}


# ══════════════════════════════════════════════════════════════════════════════
# Memory & Analytics
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def get_user_insights() -> dict:
    """Return personalized usage insights for the current user."""
    user = frappe.session.user
    top_cmds = get_top_commands(user, top_n=5)
    patterns  = get_all_patterns()
    return {
        "top_commands": top_cmds,
        "known_patterns": list(patterns.keys()),
        "pattern_count": len(patterns),
    }


# ══════════════════════════════════════════════════════════════════════════════
# Automation
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def create_automation(description: str, trigger_doctype: str) -> dict:
    return create_automation_from_description(description, trigger_doctype)


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

# Frappe DocType options: User/Assistant/System (title case)
_ROLE_MAP = {"user": "User", "assistant": "Assistant", "system": "System"}


def _append_message(conversation_name: str, role: str, content: str) -> None:
    try:
        doc = frappe.get_doc("AI Conversation", conversation_name)
        doc.append("messages", {
            "role":       _ROLE_MAP.get(role.lower(), "User"),
            "content":    content,
            "created_at": now_datetime(),
        })
        doc.save(ignore_permissions=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "AI: _append_message failed")


def _get_conversation_history(conversation_name: str) -> list[dict]:
    try:
        doc = frappe.get_doc("AI Conversation", conversation_name)
        return [
            # LLM ko lowercase chahiye: User -> user, Assistant -> assistant
            {"role": m.role.lower(), "content": m.content}
            for m in (doc.messages or [])[-20:]
        ]
    except Exception:
        return []