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
from frappe_ai_architect.context.engine import refresh_system_map
from frappe_ai_architect.memory.system import get_top_commands, get_all_patterns
from frappe_ai_architect.safety.layer import check_ai_permission, ALLOWED_ROLES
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

    confirmed = [t.strip() for t in (confirmed_tools or "").split(",") if t.strip()]

    # History PEHLE load karo, message save BAAD mein — ulta karne par current
    # message history mein bhi aa jata hai aur _build_messages use dobara jod
    # deta hai (LLM ko har message do baar jata tha — "HiiHii" echo bug)
    history = _get_conversation_history(conversation_name)

    # Save user message — confirmation-resend par nahi (wahi message dobara aata hai)
    if not confirmed:
        _append_message(conversation_name, "user", message)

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
    if not frappe.db.exists("AI Conversation", conversation_name):
        frappe.throw("Conversation not found")
    frappe.delete_doc("AI Conversation", conversation_name, ignore_permissions=True, force=True)
    frappe.db.commit()
    return {"status": "deleted"}


# ══════════════════════════════════════════════════════════════════════════════
# System Map & RAG
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def trigger_system_map_refresh() -> dict:
    # Heavy operation (full metadata scan) — sirf AI-authorized roles ke liye
    if not set(frappe.get_roles()) & ALLOWED_ROLES:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    refresh_system_map()
    return {"status": "refreshed", "timestamp": str(now_datetime())}


@frappe.whitelist()
def trigger_rag_reindex() -> dict:
    """Manually trigger a full RAG re-index (admin only).
    Bada kaam hai (hazaron files + embedding API calls) — background worker
    mein chalta hai taaki HTTP request timeout na ho."""
    if "System Manager" not in frappe.get_roles():
        frappe.throw(_("Only System Manager can trigger re-index"))
    frappe.enqueue(
        "frappe_ai_architect.rag.indexer.full_reindex",
        queue="long",
        job_id="rag-full-reindex",
        deduplicate=True,   # pehle se queued/running ho to dobara mat daalo
        timeout=3600,
    )
    return {
        "status": "queued",
        "message": "Re-index background mein shuru ho gaya. Progress: RQ Job list mein 'rag-full-reindex' dekho.",
    }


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


def _command_count(category: str) -> dict:
    """Number Card helper — current user ke ek intent-category ka count.
    Custom Number Card isi format ki ummeed karta hai: {value, fieldtype}."""
    count = next(
        (c["count"] for c in get_top_commands(frappe.session.user, top_n=50)
         if c["command"] == category),
        0,
    )
    return {"value": count, "fieldtype": "Int"}


@frappe.whitelist()
def analytics_command_count() -> dict:
    return _command_count("analytics")


@frappe.whitelist()
def creation_command_count() -> dict:
    return _command_count("creation")


@frappe.whitelist()
def general_command_count() -> dict:
    return _command_count("general")


@frappe.whitelist()
def known_patterns_count() -> dict:
    """Number Card method — learning memory mein kitne coding patterns recorded hain."""
    return {"value": len(get_all_patterns()), "fieldtype": "Int"}


# ══════════════════════════════════════════════════════════════════════════════
# Automation
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def create_automation(description: str, trigger_doctype: str) -> dict:
    """Natural language se automation rule (hamesha disabled banta hai)."""
    if not set(frappe.get_roles()) & ALLOWED_ROLES:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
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