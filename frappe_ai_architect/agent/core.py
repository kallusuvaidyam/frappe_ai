"""
frappe_ai_architect.agent.core
────────────────────────────────
AI Agent Core — the brain of the system.

Execution loop:
  1. Understand Request  — classify intent + extract params
  2. Inspect Context     — load system map + RAG context
  3. Generate Plan       — LLM decides tool sequence
  4. Call Tools          — execute via Tools Layer (with safety checks)
  5. Validate Result     — check for errors, ask confirmation if needed
  6. Update Memory       — record outcome for future learning

The agent is LLM-agnostic: Gemini / OpenAI / Claude / local models
are all supported by swapping the LLM provider in AI Architect Settings.
"""

import json
import frappe
from frappe.utils import now_datetime
from typing import Any

from frappe_ai_architect.safety.layer   import validate_tool_call, audit_log, sanitize_params
from frappe_ai_architect.context.engine import get_system_map
from frappe_ai_architect.memory.system  import (
    increment_command_frequency,
    record_successful_solution,
    get_top_commands,
    search_solutions,
)
from frappe_ai_architect.rag.retrieval  import retrieve_context
import frappe_ai_architect.tools as tools_module


# ══════════════════════════════════════════════════════════════════════════════
# RAG helpers — define BEFORE TOOL_REGISTRY (Python reads top-to-bottom)
# ══════════════════════════════════════════════════════════════════════════════

def _rag_search(query: str, top_k: int = 5) -> list[dict]:
    from frappe_ai_architect.rag.retrieval import search_codebase
    return search_codebase(query, top_k)


def _rag_summarize(module_name: str) -> str:
    from frappe_ai_architect.rag.retrieval import summarize_module
    return summarize_module(module_name)


# ══════════════════════════════════════════════════════════════════════════════
# Tool Registry — RAG helpers ab define ho chuke hain, safe to reference
# ══════════════════════════════════════════════════════════════════════════════

TOOL_REGISTRY: dict = {
    # System Inspection
    "get_modules":           tools_module.get_modules,
    "get_doctypes":          tools_module.get_doctypes,
    "get_doctype_fields":    tools_module.get_doctype_fields,
    "get_doctype_relations": tools_module.get_doctype_relations,
    "get_reports":           tools_module.get_reports,
    "get_dashboards":        tools_module.get_dashboards,
    "get_server_scripts":    tools_module.get_server_scripts,
    "get_client_scripts":    tools_module.get_client_scripts,
    # Development
    "create_doctype":             tools_module.create_doctype,
    "add_field":                  tools_module.add_field,
    "remove_field":               tools_module.remove_field,
    "update_field":               tools_module.update_field,
    "generate_server_script":     tools_module.generate_server_script,
    "generate_client_script":     tools_module.generate_client_script,
    "create_api_endpoint":        tools_module.create_api_endpoint,
    "generate_patch":             tools_module.generate_patch,
    # Data
    "create_record":        tools_module.create_record,
    "update_record":        tools_module.update_record,
    "delete_record":        tools_module.delete_record,
    "search_records":       tools_module.search_records,
    "bulk_insert_records":  tools_module.bulk_insert_records,
    "bulk_update_records":  tools_module.bulk_update_records,
    # Analytics
    "generate_report":  tools_module.generate_report,
    "create_dashboard": tools_module.create_dashboard,
    "analyze_records":  tools_module.analyze_records,
    # File
    "read_excel":                 tools_module.read_excel,
    "read_csv":                   tools_module.read_csv,
    "map_columns_to_fields":      tools_module.map_columns_to_fields,
    "generate_records_from_file": tools_module.generate_records_from_file,
    # Code Intelligence
    "explain_code":               tools_module.explain_code,
    "detect_duplicate_logic":     tools_module.detect_duplicate_logic,
    "detect_inefficient_queries": tools_module.detect_inefficient_queries,
    "suggest_code_optimization":  tools_module.suggest_code_optimization,
    # Safe SQL
    "execute_safe_sql": tools_module.execute_safe_sql,
    # RAG (defined above)
    "search_codebase":  _rag_search,
    "summarize_module": _rag_summarize,
}


# ══════════════════════════════════════════════════════════════════════════════
# Agent Run
# ══════════════════════════════════════════════════════════════════════════════

def run_agent(
    user_message: str,
    conversation_name: str,
    history: list[dict] = None,
    user: str = None,
    confirmed_tools: list[str] = None,
) -> dict:
    """
    Main entry point. Called by the whitelisted API.

    Returns:
    {
        "intent":      str,
        "plan":        str,
        "tools_used":  [str],
        "result":      Any,
        "response":    str,     ← natural language answer for the user
        "requires_confirmation": bool,
        "confirmation_payload":  dict | None,
    }
    """
    user = user or frappe.session.user
    confirmed_tools = confirmed_tools or []
    history = history or []

    # ── Step 1: Understand ──────────────────────────────────────────────────
    intent = _classify_intent(user_message)
    increment_command_frequency(user, intent["category"])

    # ── Step 2: Context ─────────────────────────────────────────────────────
    rag_context  = retrieve_context(user_message, n_results=5)
    system_map   = {}
    try:
        system_map = get_system_map()
    except Exception:
        pass

    past_solutions = search_solutions(user_message.split()[:10])

    # ── Step 3: Generate Plan (LLM call) ────────────────────────────────────
    plan_response = _call_llm_for_plan(
        user_message=user_message,
        intent=intent,
        history=history,
        rag_context=rag_context,
        system_map_summary=_summarize_map(system_map),
        past_solutions=past_solutions,
    )

    # plan_response expected JSON:
    # { "plan": str, "tool_calls": [{ "tool": str, "params": {} }], "direct_answer": str | null }
    plan_data    = _safe_parse_json(plan_response)
    direct_answer = plan_data.get("direct_answer")
    if direct_answer:
        _save_to_conversation(conversation_name, "assistant", direct_answer)
        return {
            "intent": intent["category"],
            "plan": direct_answer,
            "tools_used": [],
            "result": None,
            "response": direct_answer,
            "requires_confirmation": False,
        }

    tool_calls = plan_data.get("tool_calls", [])
    plan_text  = plan_data.get("plan", "Executing plan…")

    # ── Step 4: Execute Tools ────────────────────────────────────────────────
    results = []
    tools_used = []
    needs_confirmation = None

    for tc in tool_calls:
        tool_name = tc.get("tool")
        params    = sanitize_params(tc.get("params", {}))

        if not tool_name or tool_name not in TOOL_REGISTRY:
            results.append({"tool": tool_name, "error": "Unknown tool"})
            continue

        # Safety check
        safety = validate_tool_call(
            tool_name, params, confirmed=(tool_name in confirmed_tools)
        )
        if not safety["allowed"]:
            needs_confirmation = {
                "tool":    tool_name,
                "params":  params,
                "message": safety["message"],
            }
            break   # stop; ask user

        # Execute
        try:
            result = TOOL_REGISTRY[tool_name](**params)
            results.append({"tool": tool_name, "result": result})
            tools_used.append(tool_name)
            audit_log(tool_name, params, result, user)
        except Exception as e:
            frappe.log_error(frappe.get_traceback(), f"AI Tool Error: {tool_name}")
            results.append({"tool": tool_name, "error": str(e)})

    # ── Step 5: Validate + Synthesize ────────────────────────────────────────
    if needs_confirmation:
        return {
            "intent": intent["category"],
            "plan":   plan_text,
            "tools_used": tools_used,
            "result": results,
            "response": needs_confirmation["message"],
            "requires_confirmation": True,
            "confirmation_payload":  needs_confirmation,
        }

    final_response = _call_llm_for_response(
        user_message=user_message,
        plan_text=plan_text,
        tool_results=results,
        history=history,
    )

    # ── Step 6: Memory ──────────────────────────────────────────────────────
    if tools_used and "error" not in str(results):
        record_successful_solution(
            problem=user_message[:300],
            solution=final_response[:300],
            tools_used=tools_used,
        )

    _save_to_conversation(conversation_name, "assistant", final_response)
    return {
        "intent":    intent["category"],
        "plan":      plan_text,
        "tools_used": tools_used,
        "result":    results,
        "response":  final_response,
        "requires_confirmation": False,
    }


# ══════════════════════════════════════════════════════════════════════════════
# LLM Calls
# ══════════════════════════════════════════════════════════════════════════════

def _call_llm_for_plan(
    user_message: str,
    intent: dict,
    history: list,
    rag_context: list,
    system_map_summary: str,
    past_solutions: list,
) -> str:
    system_prompt = _build_system_prompt(system_map_summary, past_solutions, rag_context)

    plan_instructions = """
You are an AI ERP Developer Agent for Frappe/ERPNext.
Based on the user's message, respond ONLY with valid JSON in this exact format:

{
  "plan": "<one-sentence description of what you'll do>",
  "tool_calls": [
    { "tool": "<tool_name>", "params": { ... } }
  ],
  "direct_answer": null
}

If no tools are needed (e.g. a pure explanation question), set:
  "tool_calls": []
  "direct_answer": "<your full answer>"

Available tools:
""" + ", ".join(TOOL_REGISTRY.keys())

    messages = _build_messages(history, user_message)
    return _llm_call(
        system=system_prompt + "\n\n" + plan_instructions,
        messages=messages,
        json_mode=True,
    )


def _call_llm_for_response(
    user_message: str,
    plan_text: str,
    tool_results: list,
    history: list,
) -> str:
    synthesis_prompt = f"""
You are an AI ERP Developer Agent. You executed the following plan:
Plan: {plan_text}

Tool results:
{json.dumps(tool_results, indent=2, default=str)[:3000]}

Now write a clear, helpful response to the user's original question:
"{user_message}"

Format:
- Start with a brief summary
- List key results
- Suggest next steps if applicable
"""
    messages = [{"role": "user", "content": synthesis_prompt}]
    return _llm_call(system="You are a helpful Frappe ERP expert.", messages=messages)


def _llm_call(system: str, messages: list[dict], json_mode: bool = False) -> str:
    """
    LLM-agnostic call. Reads provider from AI Architect Settings.
    Supports: gemini, openai, claude.
    """
    try:
        settings = _get_ai_settings()
        provider = settings.get("llm_provider", "gemini").strip().lower()

        # API key check — helpful error message
        key_map = {
            "gemini":    "gemini_api_key",
            "openai":    "openai_api_key",
            "gpt":       "openai_api_key",
            "claude":    "anthropic_api_key",
            "anthropic": "anthropic_api_key",
        }
        key_field = key_map.get(provider)
        if key_field and not settings.get(key_field):
            msg = (
                f"API key missing for provider '{provider}'. "
                f"Please set {key_field} in AI Architect Settings and Save."
            )
            frappe.log_error(msg, "AI: Missing API Key")
            return json.dumps({"direct_answer": f"⚠️ {msg}"})

        if provider == "gemini":
            return _call_gemini(system, messages, settings, json_mode)
        elif provider in ("openai", "gpt"):
            return _call_openai(system, messages, settings, json_mode)
        elif provider in ("claude", "anthropic"):
            return _call_claude(system, messages, settings, json_mode)
        else:
            return json.dumps({
                "direct_answer": (
                    f"⚠️ Unknown LLM provider: '{provider}'. "
                    "AI Architect Settings mein provider 'gemini', 'openai', ya 'claude' set karo."
                )
            })
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "AI Agent LLM Call Failed")
        return json.dumps({"direct_answer": f"LLM error: {str(e)}"})


def _call_gemini(system: str, messages: list, settings: dict, json_mode: bool) -> str:
    """Supports old SDK (google-generativeai) and new SDK (google-genai). Works with gemini-2.5-flash etc."""
    api_key    = settings["gemini_api_key"]
    model_name = settings.get("gemini_model", "gemini-1.5-pro")

    try:
        # New SDK: pip install google-genai (supports gemini-2.0+, 2.5+)
        from google import genai as new_genai
        from google.genai import types
        client   = new_genai.Client(api_key=api_key)
        contents = []
        for m in messages:
            role = "user" if m["role"] == "user" else "model"
            contents.append(types.Content(role=role, parts=[types.Part(text=m["content"])]))
        cfg_args = {"system_instruction": system, "temperature": 0.3}
        if json_mode:
            cfg_args["response_mime_type"] = "application/json"
        config   = types.GenerateContentConfig(**cfg_args)
        response = client.models.generate_content(model=model_name, contents=contents, config=config)
        return response.text
    except Exception:
        # Fallback: old SDK (google-generativeai)
        import google.generativeai as genai
        genai.configure(api_key=api_key)
        gen_cfg = {}
        if json_mode:
            gen_cfg["response_mime_type"] = "application/json"
        model = genai.GenerativeModel(
            model_name=model_name,
            system_instruction=system,
            generation_config=gen_cfg or None,
        )
        chat_history = []
        for m in messages[:-1]:
            role = "user" if m["role"] == "user" else "model"
            chat_history.append({"role": role, "parts": [m["content"]]})
        chat     = model.start_chat(history=chat_history)
        response = chat.send_message(messages[-1]["content"])
        return response.text


def _call_openai(system: str, messages: list, settings: dict, json_mode: bool) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=settings["openai_api_key"])
    all_messages = [{"role": "system", "content": system}] + messages
    kwargs = {
        "model": settings.get("openai_model", "gpt-4o"),
        "messages": all_messages,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    response = client.chat.completions.create(**kwargs)
    return response.choices[0].message.content


def _call_claude(system: str, messages: list, settings: dict, json_mode: bool) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=settings["anthropic_api_key"])
    response = client.messages.create(
        model=settings.get("claude_model", "claude-opus-4-6"),
        max_tokens=4096,
        system=system,
        messages=messages,
    )
    return response.content[0].text


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _classify_intent(message: str) -> dict:
    """
    Fast keyword-based intent classification (no LLM cost).
    The LLM will do proper NLU during plan generation.
    """
    msg_lower = message.lower()
    if any(w in msg_lower for w in ["create", "add", "new", "generate", "make"]):
        category = "creation"
    elif any(w in msg_lower for w in ["explain", "what", "how", "describe", "summarize"]):
        category = "explanation"
    elif any(w in msg_lower for w in ["analyze", "report", "dashboard", "chart"]):
        category = "analytics"
    elif any(w in msg_lower for w in ["fix", "bug", "error", "issue", "problem"]):
        category = "debugging"
    elif any(w in msg_lower for w in ["automate", "workflow", "trigger", "schedule"]):
        category = "automation"
    elif any(w in msg_lower for w in ["import", "upload", "excel", "csv", "file"]):
        category = "file_processing"
    elif any(w in msg_lower for w in ["search", "find", "where", "locate"]):
        category = "search"
    else:
        category = "general"
    return {"category": category, "raw": message}


def _build_system_prompt(system_map_summary: str, past_solutions: list, rag_context: list) -> str:
    rag_text = "\n".join([
        f"[{r['type']} | {r['filepath']}]\n{r['content'][:400]}"
        for r in rag_context[:4]
    ])
    solutions_text = "\n".join([
        f"- Problem: {s['problem'][:100]} → Solution: {s['solution'][:100]}"
        for s in past_solutions[:3]
    ])
    return f"""You are NEXUS — a God-level AI ERP Developer Agent for Frappe/ERPNext.

ERP SYSTEM OVERVIEW:
{system_map_summary}

RELEVANT CODE CONTEXT (from codebase):
{rag_text or "(no RAG context available)"}

PAST SUCCESSFUL SOLUTIONS:
{solutions_text or "(no past solutions)"}

You have deep expertise in:
- Frappe Framework (DocTypes, Hooks, Server Scripts, Client Scripts, Workflows)
- Python backend development
- Vue.js frontend
- MariaDB/MySQL optimization
- ERP architecture and business processes
- Grant management, NGO workflows, donor management

Always respond in the requested format. Suggest improvements proactively.
"""


def _summarize_map(system_map: dict) -> str:
    if not system_map:
        return "System map not available."
    modules = list((system_map.get("modules") or {}).keys())
    total_doctypes = sum(
        len(v.get("doctypes", {}))
        for v in (system_map.get("modules") or {}).values()
    )
    return (
        f"Modules: {', '.join(modules[:10])} ({len(modules)} total). "
        f"Total DocTypes: {total_doctypes}. "
        f"Reports: {len(system_map.get('reports', {}))}. "
        f"Dashboards: {len(system_map.get('dashboards', {}))}."
    )


def _build_messages(history: list, current_message: str) -> list[dict]:
    messages = []
    for h in history[-10:]:   # last 10 turns max
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": current_message})
    return messages


def _safe_parse_json(text: str) -> dict:
    try:
        # Strip markdown fences if any
        clean = text.strip()
        if clean.startswith("```"):
            clean = "\n".join(clean.split("\n")[1:-1])
        return json.loads(clean)
    except Exception:
        return {"direct_answer": text}


# Role value ka title case mapping (Frappe DocType options: User/Assistant/System)
_ROLE_MAP = {"user": "User", "assistant": "Assistant", "system": "System"}


def _save_to_conversation(conversation_name: str, role: str, content: str) -> None:
    try:
        if not frappe.db.exists("AI Conversation", conversation_name):
            return
        doc = frappe.get_doc("AI Conversation", conversation_name)
        doc.append("messages", {
            "role":       _ROLE_MAP.get(role.lower(), "User"),
            "content":    content,
            "created_at": now_datetime(),
        })
        doc.save(ignore_permissions=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "AI: save_to_conversation failed")


def _safe_password(doc, fieldname: str) -> str:
    """
    Frappe get_password() raises if field is empty.
    Ye wrapper pehle raw DB value check karta hai — empty ho toh silently "" return karta hai.
    Single DocType ke liye frappe.db.get_single_value use karta hai.
    """
    try:
        # Single doctype ke liye direct DB se check karo
        raw = frappe.db.get_single_value("AI Architect Settings", fieldname)
        if not raw:
            return ""
        return doc.get_password(fieldname) or ""
    except Exception:
        return ""


def _get_ai_settings() -> dict:
    """
    AI Architect Settings load karo.
    get_cached_doc ki jagah get_doc use karo — Single doctypes ke liye
    cached doc stale/empty ho sakta hai.
    """
    try:
        # Cache clear karo pehle — stale data ki problem avoid karne ke liye
        frappe.clear_cache(doctype="AI Architect Settings")
        doc = frappe.get_doc("AI Architect Settings", "AI Architect Settings")

        provider = (doc.llm_provider or "gemini").strip().lower()

        settings = {
            "llm_provider":      provider,
            "gemini_api_key":    _safe_password(doc, "gemini_api_key"),
            "gemini_model":      (doc.gemini_model or "gemini-1.5-pro").strip(),
            "openai_api_key":    _safe_password(doc, "openai_api_key"),
            "openai_model":      (doc.openai_model or "gpt-4o").strip(),
            "anthropic_api_key": _safe_password(doc, "anthropic_api_key"),
            "claude_model":      (doc.claude_model or "claude-opus-4-6").strip(),
        }

        # Debug log — settings load hone ka confirmation
        frappe.logger().info(
            f"AI Settings loaded: provider={provider}, "            f"gemini_key={'SET' if settings['gemini_api_key'] else 'EMPTY'}, "            f"model={settings['gemini_model']}"
        )
        return settings

    except Exception:
        frappe.log_error(frappe.get_traceback(), "AI: _get_ai_settings failed")
        return {"llm_provider": "gemini", "gemini_api_key": ""}