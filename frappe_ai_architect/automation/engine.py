"""
frappe_ai_architect.automation.engine
───────────────────────────────────────
Automation Engine — event-driven automations defined through natural language.

Stored in AI Automation Rule doctype:
  - trigger_doctype  : e.g. "Grant"
  - trigger_event    : "after_insert" | "on_update" | "on_submit"
  - condition_script : Python expression returning bool
  - action_type      : "create_child_records" | "send_notification" | "call_api" | "run_script"
  - action_config    : JSON with action parameters

Doc Events (hooks.py):
  after_insert → on_doc_after_insert()
  on_update    → on_doc_update()
"""

import frappe
from frappe.utils import now_datetime


# ══════════════════════════════════════════════════════════════════════════════
# Doc Event Hooks
# ══════════════════════════════════════════════════════════════════════════════

def on_doc_after_insert(doc, method=None):
    _process_automation_rules(doc, "after_insert")


def on_doc_update(doc, method=None):
    _process_automation_rules(doc, "on_update")


def on_doc_before_save(doc, method=None):
    _process_automation_rules(doc, "before_save")


def on_doc_submit(doc, method=None):
    _process_automation_rules(doc, "on_submit")


def on_doc_cancel(doc, method=None):
    _process_automation_rules(doc, "on_cancel")


def on_doc_trash(doc, method=None):
    _process_automation_rules(doc, "on_trash")


def on_doc_after_delete(doc, method=None):
    _process_automation_rules(doc, "after_delete")


def _process_automation_rules(doc, event: str) -> None:
    """Find matching AI Automation Rules and execute them."""
    if doc.doctype == "AI Automation Rule":
        return   # avoid recursion

    rules = frappe.get_all(
        "AI Automation Rule",
        filters={
            "trigger_doctype": doc.doctype,
            "trigger_event":   event,
            "enabled":         1,
        },
        fields=["name", "condition_script", "action_type", "action_config"],
    )

    for rule in rules:
        try:
            if _evaluate_condition(rule["condition_script"], doc):
                _execute_action(rule, doc, event)
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"AI Automation Rule {rule['name']} failed"
            )


# ══════════════════════════════════════════════════════════════════════════════
# Condition Evaluation
# ══════════════════════════════════════════════════════════════════════════════

def _evaluate_condition(condition_script: str, doc) -> bool:
    """
    Safely evaluate a simple Python boolean expression.
    Variables available: doc, frappe
    """
    if not condition_script or condition_script.strip() == "":
        return True
    try:
        result = eval(
            condition_script,
            {"__builtins__": {}},   # no builtins for safety
            {"doc": doc, "frappe": frappe},
        )
        return bool(result)
    except Exception as e:
        frappe.log_error(str(e), "AI Automation: condition eval error")
        return False


# ══════════════════════════════════════════════════════════════════════════════
# Action Execution
# ══════════════════════════════════════════════════════════════════════════════

def _execute_action(rule: dict, doc, event: str = "") -> None:
    import json
    action_type   = rule["action_type"]
    action_config = {}
    try:
        action_config = json.loads(rule["action_config"] or "{}")
    except Exception:
        pass

    if action_type == "create_child_records":
        _action_create_children(doc, action_config)
    elif action_type == "send_notification":
        _action_send_notification(doc, action_config)
    elif action_type == "call_api":
        _action_call_api(doc, action_config)
    elif action_type == "run_script":
        _action_run_script(doc, action_config)
    elif action_type == "update_field":
        _action_update_field(doc, action_config, event)
    else:
        frappe.log_error(f"Unknown action type: {action_type}", "AI Automation")


def _action_create_children(doc, config: dict) -> None:
    """
    Example config:
    {
      "child_doctype": "AEP",
      "link_field": "grant",
      "fields": { "status": "Draft", "grant_type": "{grant_type}" }
    }
    """
    child_doctype = config.get("child_doctype")
    link_field    = config.get("link_field", "parent")
    fields        = config.get("fields", {})

    if not child_doctype:
        return

    # Resolve template fields from parent doc
    resolved = {}
    for k, v in fields.items():
        if isinstance(v, str) and v.startswith("{") and v.endswith("}"):
            attr = v[1:-1]
            resolved[k] = getattr(doc, attr, v)
        else:
            resolved[k] = v

    resolved[link_field] = doc.name
    child = frappe.new_doc(child_doctype)
    child.update(resolved)
    child.insert(ignore_permissions=True)


def _action_send_notification(doc, config: dict) -> None:
    recipients = config.get("recipients", [])
    subject    = config.get("subject", f"Notification: {doc.doctype} {doc.name}")
    message    = config.get("message", f"{doc.doctype} {doc.name} has been updated.")

    # Resolve {field} templates in message
    import re
    for match in re.findall(r"\{(\w+)\}", message):
        message = message.replace(f"{{{match}}}", str(getattr(doc, match, "")))

    if not recipients:
        return

    frappe.sendmail(
        recipients=recipients,
        subject=subject,
        message=message,
    )


def _action_call_api(doc, config: dict) -> None:
    method = config.get("method")
    params = config.get("params", {})
    if method:
        try:
            frappe.call(method, **params)
        except Exception as e:
            frappe.log_error(str(e), f"AI Automation: call_api {method} failed")


def _action_run_script(doc, config: dict) -> None:
    script = config.get("script", "")
    if script:
        exec(script, {"doc": doc, "frappe": frappe})   # noqa: S102


def _action_update_field(doc, config: dict, event: str = "") -> None:
    field = config.get("field")
    value = config.get("value")
    if not field or not hasattr(doc, field):
        return
    setattr(doc, field, value)
    # before_save mein doc waise hi save hone wala hai — dobara save karna
    # infinite recursion banata; delete events mein save ka matlab hi nahi
    if event not in ("before_save", "on_trash", "after_delete"):
        doc.save(ignore_permissions=True)


# ══════════════════════════════════════════════════════════════════════════════
# AI-Generated Automation
# ══════════════════════════════════════════════════════════════════════════════

ALLOWED_TRIGGER_EVENTS = {
    "after_insert", "before_save", "on_update",
    "on_submit", "on_cancel", "on_trash", "after_delete",
}

# run_script jaan-bujh kar NAHI hai — wo raw exec chalata hai, sirf insaan
# form se banaye. Agent/API in safe action types tak seemit hai.
AGENT_ALLOWED_ACTIONS = {"create_child_records", "send_notification", "call_api", "update_field"}


def create_automation_rule(
    rule_name: str,
    trigger_doctype: str,
    trigger_event: str = "after_insert",
    condition_script: str = "",
    action_type: str = "send_notification",
    action_config=None,
    description: str = "",
) -> dict:
    """
    NEXUS tool — validated AI Automation Rule banata hai.
    Hamesha DISABLED banta hai; insaan review karke enable karta hai.
    """
    import json as _json

    if not frappe.db.exists("DocType", trigger_doctype):
        raise ValueError(f"Trigger DocType '{trigger_doctype}' exist nahi karta")
    if trigger_event not in ALLOWED_TRIGGER_EVENTS:
        raise ValueError(f"trigger_event inme se ho: {sorted(ALLOWED_TRIGGER_EVENTS)}")
    if action_type not in AGENT_ALLOWED_ACTIONS:
        raise ValueError(
            f"action_type inme se ho: {sorted(AGENT_ALLOWED_ACTIONS)} "
            "(run_script sirf manually, form se banta hai)"
        )

    if isinstance(action_config, str):
        try:
            action_config = _json.loads(action_config or "{}")
        except Exception:
            raise ValueError("action_config valid JSON nahi hai")
    action_config = action_config or {}

    if condition_script:
        try:
            compile(condition_script, "<condition>", "eval")
        except SyntaxError as e:
            raise ValueError(f"condition_script mein syntax error: {e}")

    rule = frappe.get_doc({
        "doctype":          "AI Automation Rule",
        "rule_name":        rule_name[:140],
        "trigger_doctype":  trigger_doctype,
        "trigger_event":    trigger_event,
        "condition_script": condition_script,
        "action_type":      action_type,
        "action_config":    frappe.as_json(action_config),
        "description":      description,
        "enabled":          0,   # hamesha disabled — insaan review karke enable kare
    })
    rule.insert(ignore_permissions=True)

    return {
        "status": "created",
        "name": rule.name,
        "enabled": 0,
        "message": (
            f"Automation rule '{rule_name}' ban gaya (disabled). "
            f"AI Automation Rule > {rule.name} mein review karke enable karein."
        ),
    }


def _parse_rule_with_llm(description: str, trigger_doctype: str):
    """Description ko LLM se rule-fields mein parse karo. Fail/quota par None."""
    try:
        # Lazy import — circular import se bachne ke liye (core automation ko import nahi karta)
        from frappe_ai_architect.agent.core import _llm_call, _safe_parse_json

        meta = frappe.get_meta(trigger_doctype)
        fields_text = "\n".join(
            f"- {f.fieldname} ({f.fieldtype})"
            for f in meta.fields
            if f.fieldtype not in ("Section Break", "Column Break", "Tab Break", "HTML")
        )
        prompt = f"""DocType: {trigger_doctype}
Fields:
{fields_text}

User's automation description: "{description}"

Convert this into a Frappe automation rule. Respond ONLY with valid JSON:
{{
  "rule_name": "<short descriptive name>",
  "trigger_event": "after_insert" | "on_update" | "on_submit" | "on_cancel",
  "condition_script": "<python bool expression using doc.<fieldname>, or empty string>",
  "action_type": "create_child_records" | "send_notification" | "call_api" | "update_field",
  "action_config": {{ ... }}
}}

action_config formats:
- send_notification: {{"recipients": ["email@x.com"], "subject": "...", "message": "text with {{fieldname}} templates"}}
- create_child_records: {{"child_doctype": "...", "link_field": "...", "fields": {{"fieldname": "value or {{parent_field}}"}}}}
- update_field: {{"field": "fieldname", "value": "..."}}
- call_api: {{"method": "dotted.method.path", "params": {{}}}}

Use ONLY fieldnames that exist in the field list above."""

        raw = _llm_call(
            system="You convert automation descriptions into Frappe rule JSON. Respond only with JSON.",
            messages=[{"role": "user", "content": prompt}],
            json_mode=True,
        )
        data = _safe_parse_json(raw)
        # direct_answer = LLM error path (quota etc.) ya non-JSON response
        if not isinstance(data, dict) or data.get("direct_answer") or not data.get("action_type"):
            return None
        return data
    except Exception:
        frappe.log_error(frappe.get_traceback(), "AI Automation: LLM parse failed")
        return None


def create_automation_from_description(
    description: str,
    trigger_doctype: str,
) -> dict:
    """
    Natural language description → AI Automation Rule.

    LLM available ho to description se poora rule (condition + action config)
    parse hota hai; LLM fail/quota-out ho to khali template rule banta hai
    jise user form mein configure kare. Dono case mein rule DISABLED banta hai.

    Example:
      description = "When a new Grant is created, automatically create AEP records"
      trigger_doctype = "Grant"
    """
    parsed = _parse_rule_with_llm(description, trigger_doctype)
    if parsed:
        try:
            return create_automation_rule(
                rule_name=parsed.get("rule_name") or f"Auto: {description[:50]}",
                trigger_doctype=trigger_doctype,
                trigger_event=parsed.get("trigger_event", "after_insert"),
                condition_script=parsed.get("condition_script") or "",
                action_type=parsed.get("action_type", "send_notification"),
                action_config=parsed.get("action_config") or {},
                description=description,
            )
        except Exception:
            # LLM ne invalid fields diye — template fallback pe giro
            frappe.log_error(frappe.get_traceback(), "AI Automation: parsed rule invalid, using template")

    # Fallback: khali template (LLM unavailable ya parse fail)
    result = create_automation_rule(
        rule_name=f"Auto: {description[:50]}",
        trigger_doctype=trigger_doctype,
        description=description,
        action_type="send_notification",
        action_config={},
    )
    result["message"] += " (LLM unavailable tha — action_config khali hai, khud configure karein.)"
    return result


# ══════════════════════════════════════════════════════════════════════════════
# Test Rule (called from form button)
# ══════════════════════════════════════════════════════════════════════════════

@frappe.whitelist()
def test_rule(rule_name: str, doc_name: str) -> dict:
    """Test an automation rule against a specific document."""
    import json

    rule = frappe.get_doc("AI Automation Rule", rule_name)
    doc = frappe.get_doc(rule.trigger_doctype, doc_name)

    # Test condition
    condition_result = _evaluate_condition(rule.condition_script, doc)

    if not condition_result:
        return {
            "status": "skipped",
            "result": f"Condition evaluated to False for {doc_name}. Rule would NOT fire.",
        }

    # Dry-run: show what would happen without executing
    action_config = {}
    try:
        action_config = json.loads(rule.action_config or "{}")
    except Exception:
        pass

    return {
        "status": "success",
        "result": (
            f"Condition evaluated to True for {doc_name}. "
            f"Action '{rule.action_type}' would execute with config: "
            f"{json.dumps(action_config, indent=2)}"
        ),
    }