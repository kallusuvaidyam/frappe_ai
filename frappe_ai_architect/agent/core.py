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
    "analyze_system_health": tools_module.analyze_system_health,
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
    "count_records":        tools_module.count_records,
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
    # Automation (lazy import neeche — DESTRUCTIVE_TOOLS mein hai, confirmation ke saath chalta hai)
    "create_automation_rule": None,   # _register_automation_tool() mein set hota hai
}


def _register_automation_tool():
    """Automation tool ko lazy register karo — engine ka import yahin hota hai."""
    from frappe_ai_architect.automation.engine import create_automation_rule
    TOOL_REGISTRY["create_automation_rule"] = create_automation_rule


_register_automation_tool()


# ══════════════════════════════════════════════════════════════════════════════
# Agent Run
# ══════════════════════════════════════════════════════════════════════════════

# Agentic loop ki upper limit — runaway loop se bachne ke liye
MAX_AGENT_ITERATIONS = 8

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
    frappe.local.nexus_llm_used = None   # pichhli request ka stale data hatao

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

    # ── Step 3-5: Agentic Loop ──────────────────────────────────────────────
    # Har round: LLM ya to tool_calls deta hai (execute karke results wapas
    # bhejte hain) ya final_answer deke loop khatam karta hai.
    system_prompt = (
        _build_system_prompt(_summarize_map(system_map), past_solutions, rag_context)
        + "\n\n" + _agent_instructions()
    )
    messages = _build_messages(history, user_message)

    results = []
    tools_used = []
    plan_text = ""
    final_response = None
    needs_confirmation = None
    iterations = 0

    for iterations in range(1, MAX_AGENT_ITERATIONS + 1):
        raw_response = _llm_call(system=system_prompt, messages=messages, json_mode=True)
        data = _safe_parse_json(raw_response)

        # direct_answer: purane prompt/error-paths ka naam — final_answer jaisa hi treat karo
        final = data.get("final_answer") or data.get("direct_answer")
        plan_text = data.get("plan") or plan_text
        if final:
            final_response = final
            break

        tool_calls = data.get("tool_calls") or []
        if not tool_calls:
            break   # na tools, na answer — loop se nikal kar synthesize karo

        # Execute this round's tools
        round_results = []
        for tc in tool_calls:
            tool_name = tc.get("tool")
            params    = sanitize_params(tc.get("params", {}) or {})

            if not tool_name or tool_name not in TOOL_REGISTRY:
                round_results.append({"tool": tool_name, "error": "Unknown tool"})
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
                round_results.append({"tool": tool_name, "result": result})
                tools_used.append(tool_name)
                audit_log(tool_name, params, result, user)
            except Exception as e:
                frappe.log_error(frappe.get_traceback(), f"AI Tool Error: {tool_name}")
                # Tool ke andar ka frappe.throw message_log mein msg chhod deta hai,
                # jo user ko popup ban kar dikhta — ye AI-internal error hai, saaf karo
                frappe.clear_messages()
                round_results.append({"tool": tool_name, "error": str(e)})

        results.extend(round_results)
        if needs_confirmation:
            break

        # Results wapas LLM ko — agla round decide kare
        messages.append({"role": "assistant", "content": raw_response})
        messages.append({
            "role": "user",
            "content": (
                "TOOL_RESULTS:\n"
                + json.dumps(round_results, default=str)[:6000]
                + "\n\nInspect these results. Call more tools if the task is not "
                  "complete, or respond with final_answer."
            ),
        })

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

    if final_response is None:
        # Loop bina final_answer ke khatam hua (max iterations ya khali response)
        final_response = _call_llm_for_response(
            user_message=user_message,
            plan_text=plan_text or "Multi-step execution",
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

    final_response = _append_provider_info(final_response)
    _save_to_conversation(conversation_name, "assistant", final_response)
    return {
        "intent":    intent["category"],
        "plan":      plan_text,
        "tools_used": tools_used,
        "result":    results,
        "response":  final_response,
        "iterations": iterations,
        "llm_used":  getattr(frappe.local, "nexus_llm_used", None),
        "requires_confirmation": False,
    }


_PROVIDER_LABELS = {
    "gemini": "Gemini", "openai": "OpenAI", "claude": "Claude",
    "groq": "Groq", "openrouter": "OpenRouter",
}


def _append_provider_info(text: str) -> str:
    """show_provider_info checkbox on ho to response ke neeche batao
    ki jawab kis provider/model ne diya (failover transparency)."""
    try:
        if not frappe.db.get_single_value("AI Architect Settings", "show_provider_info"):
            return text
        used = getattr(frappe.local, "nexus_llm_used", None)
        if not used:
            return text
        label = _PROVIDER_LABELS.get(used["provider"], used["provider"].title())
        return f"{text}\n\n— ⚡ {label} ({used['model']})"
    except Exception:
        return text


# ══════════════════════════════════════════════════════════════════════════════
# LLM Calls
# ══════════════════════════════════════════════════════════════════════════════

def _agent_instructions() -> str:
    """Agentic-loop instructions — LLM har round mein ya to tools call karta hai
    ya final_answer deta hai. Tool results agle round mein wapas milte hain."""
    return """
You are an AI ERP Developer Agent for Frappe/ERPNext, running in an AGENTIC LOOP.

Each round, respond ONLY with valid JSON in ONE of these two formats:

1. To execute tools (when you need information or must perform actions):
{
  "plan": "<one-sentence description of what you're doing and why>",
  "tool_calls": [
    { "tool": "<tool_name>", "params": { ... } }
  ],
  "final_answer": null
}

2. To finish (when you have everything needed to answer):
{
  "plan": "<what was done>",
  "tool_calls": [],
  "final_answer": "<your complete answer to the user>"
}

AGENTIC LOOP RULES:
- After your tool_calls execute, you receive their results in a TOOL_RESULTS message.
- INSPECT the results before deciding the next step. If a tool errored or returned
  something unexpected, adapt: fix the params, try a different tool, or explain the failure.
- Chain as many rounds as the task needs (multi-step tasks are expected), but never
  repeat the exact same failing call twice.
- For a pure explanation question that needs no tools, give final_answer in round 1.
- Do NOT invent tool results. Only state facts that came from actual TOOL_RESULTS.

CRITICAL LANGUAGE RULE:
- Detect the language/style of user's message.
- If user writes in Hinglish (Hindi+English mix like "Test doctype me kitne records hai?"), reply in NATURAL Hinglish.
- If user writes in pure English, reply in English.
- If user writes in pure Hindi (Devanagari), reply in simple Hindi mixed with English technical terms.
- NEVER use overly formal/Sanskritized Hindi. Keep it natural and conversational like a developer would speak.
- Technical terms (DocType, records, fields, API, CSV, module etc.) should ALWAYS stay in English.
- Example good: "Test DocType me 45 records hain." NOT "टेस्ट डॉकटाइप में 45 अभिलेख हैं।"

FORMATTING RULE:
- Whenever you present stats or lists with multiple attributes (system health, module/doctype
  lists with counts or sizes), format them as GitHub-style markdown tables:
  | Module | DocTypes | Size (MB) |
  |---|---|---|
  Put units in the header, numbers in the cells. Use SEPARATE tables per section
  (e.g. Summary, Storage by Module, Top DocTypes) with a short **bold heading** above each.
- After the tables, add 2-3 bullet-point observations (e.g. biggest storage consumer,
  error log spike, missing automation).
- analyze_system_health() → ONE-call deep health snapshot: DB size, per-module disk usage (MB),
  top DocTypes by table size, counts of reports/dashboards/dashboard charts/number cards/
  server scripts/client scripts/custom fields/workflows/users/files/error logs/failed jobs.
  ALWAYS use this single tool (no params) when user asks for system health / system analysis /
  storage usage — do NOT chain get_modules + get_doctypes + count_records for that.
- count_records(doctype: str, filters: dict|None) → count records
- search_records(doctype: str, filters: dict|None, fields: list|None, limit: int, order_by: str) → list records
- analyze_records(doctype: str, group_by: str, aggregate: str) → group/aggregate
- execute_safe_sql(query: str, values: dict|None) → SELECT only
- read_csv(file_url: str) → read CSV file. Parameter is "file_url" NOT "file_path"
- read_excel(file_url: str, sheet_name: str|None) → read Excel file
- map_columns_to_fields(file_columns: list[str], doctype: str) → auto-map columns to fields
- generate_records_from_file(file_url: str, doctype: str, column_mapping: dict, dry_run: bool) → import file data. Parameter is "file_url" NOT "file_path" or "file_id"
- create_record(doctype: str, values: dict) → create single record
- bulk_insert_records(doctype: str, rows: list[dict]) → bulk create
- create_automation_rule(rule_name, trigger_doctype, trigger_event, condition_script, action_type, action_config, description)
  → event-driven automation rule banata hai (hamesha disabled banta hai, user review karke enable karta hai).
  PEHLE get_doctype_fields se trigger_doctype ke asli fieldnames dekho, TABHI condition_script/action_config likho.
  action_type: create_child_records | send_notification | call_api | update_field (run_script allowed NAHI hai)
  condition_script python bool expr hai jisme doc.<fieldname> use hota hai, e.g. "doc.grand_total > 500000"

FILE IMPORT WORKFLOW (when user uploads a file):
1. First call read_csv or read_excel with {"file_url": "<the file URL from user message>"}
2. Then call map_columns_to_fields with {"file_columns": <columns from step 1>, "doctype": "<target>"}
3. Then call generate_records_from_file with {"file_url": "<file URL>", "doctype": "<target>", "column_mapping": <mapping from step 2>, "dry_run": false}

IMPORTANT: When user message contains [File: name → /private/files/...], extract the file_url (the path after →) and use it.

Available tools:
""" + ", ".join(TOOL_REGISTRY.keys())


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

CRITICAL LANGUAGE RULE:
- Match the user's language style exactly.
- If user wrote in Hinglish → reply in natural Hinglish (Hindi+English mix).
- If user wrote in English → reply in English.
- NEVER use overly formal/Sanskritized Hindi. Be natural and conversational.
- Technical terms (DocType, records, fields, API, CSV etc.) ALWAYS stay in English.
- Example: "Test DocType me 45 records successfully add ho gaye." NOT "टेस्ट डॉकटाइप में 45 अभिलेख सफलतापूर्वक जोड़ दिए गए।"

Format:
- Start with a brief summary
- List key results
- Suggest next steps if applicable
"""
    messages = [{"role": "user", "content": synthesis_prompt}]
    return _llm_call(system="You are a helpful Frappe ERP expert. Reply in the same language style as the user — natural Hinglish if they use Hinglish, English if they use English. Keep technical terms in English always.", messages=messages)


def _llm_call(system: str, messages: list[dict], json_mode: bool = False) -> str:
    """
    LLM-agnostic call with multi-key failover.
    Candidates AI Architect Settings ke provider_keys pool se aate hain
    (priority order); quota/auth/timeout error par agli key try hoti hai.
    Pool khali ho to legacy single-provider fields use hote hain.
    """
    from frappe_ai_architect.agent.providers import (
        get_llm_candidates, is_failover_error, mark_key_failed,
    )

    candidates = get_llm_candidates()
    if not candidates:
        msg = "Koi API key configured nahi hai. AI Architect Settings mein Provider Keys (ya single API key) set karke Save karein."
        frappe.log_error(msg, "AI: No API Keys")
        return json.dumps({"direct_answer": f"⚠️ {msg}"})

    # Groq/OpenRouter OpenAI-compatible hain — wahi client, alag base_url
    dispatch = {
        "gemini":     _call_gemini,
        "openai":     _call_openai,
        "claude":     _call_claude,
        "groq":       _call_openai,
        "openrouter": _call_openai,
    }
    base_urls = {
        "groq":       "https://api.groq.com/openai/v1",
        "openrouter": "https://openrouter.ai/api/v1",
    }
    last_error = None

    for cand in candidates:
        # _call_* functions apne provider ki key/model in naamon se padhte hain
        call_settings = {
            "gemini_api_key":    cand["api_key"],
            "openai_api_key":    cand["api_key"],
            "anthropic_api_key": cand["api_key"],
        }
        if cand["model"]:
            call_settings.update({
                "gemini_model": cand["model"],
                "openai_model": cand["model"],
                "claude_model": cand["model"],
            })
        if cand["provider"] in base_urls:
            call_settings["base_url"] = base_urls[cand["provider"]]
        try:
            result = dispatch[cand["provider"]](system, messages, call_settings, json_mode)
            # Kis provider ne jawab diya — response footer (show_provider_info) ke liye
            frappe.local.nexus_llm_used = {"provider": cand["provider"], "model": cand["model"]}
            return result
        except ImportError as e:
            # SDK installed nahi (e.g. openai package missing) — bina cooldown ke agla try karo
            last_error = e
            continue
        except Exception as e:
            last_error = e
            frappe.log_error(
                frappe.get_traceback(),
                f"AI LLM call failed ({cand['provider']}) — trying next key" if is_failover_error(e)
                else f"AI LLM call failed ({cand['provider']})",
            )
            if is_failover_error(e):
                mark_key_failed(cand["row_name"])
                continue   # agli key/provider try karo
            break   # code/config bug jaisa error — failover se hal nahi hoga

    return json.dumps({"direct_answer": _friendly_llm_error(last_error or Exception("all keys failed"))})


def _friendly_llm_error(e: Exception) -> str:
    """Raw provider exception ko user-friendly message mein badlo.
    Pura technical detail Error Log mein already hai."""
    msg = str(e).lower()
    if "429" in msg or "quota" in msg or "rate limit" in msg or "resource_exhausted" in msg:
        return (
            "⏳ **AI ki daily limit khatam ho gayi hai.**\n\n"
            "LLM provider ka free-tier quota poora ho chuka hai. Aap ye kar sakte hain:\n"
            "- Kal dobara try karein (quota roz reset hota hai)\n"
            "- AI Architect Settings mein doosra model ya provider chunein\n"
            "- Billing enable karke limit badhayein"
        )
    if "401" in msg or "403" in msg or "api key" in msg or "unauthenticated" in msg:
        return "🔑 **API key invalid ya expired hai.** AI Architect Settings mein key check karke save karein."
    if "timeout" in msg or "timed out" in msg or "deadline" in msg:
        return "⌛ **LLM ne time par jawab nahi diya.** Ek baar phir try karein."
    if "404" in msg and "model" in msg:
        return "🤖 **Chuna gaya model ab available nahi hai.** AI Architect Settings mein model ka naam update karein."
    return "⚠️ **AI service mein kuch gadbad hui.** Dobara try karein — technical detail Error Log mein hai."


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
    """OpenAI + OpenAI-compatible providers (Groq, OpenRouter) — base_url se route hota hai."""
    from openai import OpenAI
    client_kwargs = {"api_key": settings["openai_api_key"]}
    if settings.get("base_url"):
        client_kwargs["base_url"] = settings["base_url"]
    client = OpenAI(**client_kwargs)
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
    Supports English + Hindi/Hinglish keywords.
    The LLM will do proper NLU during plan generation.
    """
    msg_lower = message.lower()
    # any:- built-in function, True if at least one value is True
    if any(w in msg_lower for w in ["create", "add", "new", "generate", "make", "banao", "बनाओ", "naya"]):
        category = "creation"
    elif any(w in msg_lower for w in ["explain", "what", "how", "describe", "summarize", "batao", "बताओ", "kya", "kaise", "क्या", "कैसे"]):
        category = "explanation"
    elif any(w in msg_lower for w in ["analyze", "report", "dashboard", "chart", "count", "kitne", "कितने", "total", "ginti"]):
        category = "analytics"
    elif any(w in msg_lower for w in ["fix", "bug", "error", "issue", "problem", "galti", "गलती", "theek", "ठीक"]):
        category = "debugging"
    elif any(w in msg_lower for w in ["automate", "workflow", "trigger", "schedule", "automatic"]):
        category = "automation"
    elif any(w in msg_lower for w in ["import", "upload", "excel", "csv", "file"]):
        category = "file_processing"
    elif any(w in msg_lower for w in ["search", "find", "where", "locate", "dhundho", "ढूंढो", "kahan", "कहाँ"]):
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


# NOTE: _get_ai_settings/_safe_password hata diye gaye — provider/key resolution
# ab agent/providers.py ke failover pool se hoti hai (get_llm_candidates).