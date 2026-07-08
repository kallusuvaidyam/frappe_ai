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
                _execute_action(rule, doc)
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

def _execute_action(rule: dict, doc) -> None:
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
        _action_update_field(doc, action_config)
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


def _action_update_field(doc, config: dict) -> None:
    field = config.get("field")
    value = config.get("value")
    if field and hasattr(doc, field):
        setattr(doc, field, value)
        doc.save(ignore_permissions=True)


# ══════════════════════════════════════════════════════════════════════════════
# AI-Generated Automation
# ══════════════════════════════════════════════════════════════════════════════

def create_automation_from_description(
    description: str,
    trigger_doctype: str,
) -> dict:
    """
    Accept a natural language automation description and create an
    AI Automation Rule document.

    Example:
      description = "When a new Grant is created, automatically create AEP records"
      trigger_doctype = "Grant"
    """
    # This would normally call the LLM; here we return a template
    rule_doc = frappe.new_doc("AI Automation Rule")
    rule_doc.rule_name       = f"Auto: {description[:60]}"
    rule_doc.trigger_doctype = trigger_doctype
    rule_doc.trigger_event   = "after_insert"
    rule_doc.condition_script = ""
    rule_doc.action_type     = "create_child_records"
    rule_doc.action_config   = '{"child_doctype": "", "link_field": "", "fields": {}}'
    rule_doc.description     = description
    rule_doc.enabled         = 0   # disabled until user reviews
    rule_doc.insert(ignore_permissions=True)

    return {
        "status": "created",
        "name": rule_doc.name,
        "message": (
            f"Automation rule created (disabled). "
            f"Please review and configure the action_config, then enable it."
        ),
    }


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