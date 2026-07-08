"""
frappe_ai_architect.context.engine
────────────────────────────────────
Context Engine — builds a live ERP_SYSTEM_MAP by querying Frappe metadata.

The map is stored in a singleton AI System Map document and refreshed
on every hourly scheduler tick.

Structure:
  {
    "modules": {
      "Grants": {
        "doctypes": {
          "Grant": { "fields": [...], "has_workflow": True, "reports": [...] },
          ...
        }
      }
    },
    "workflows": { ... },
    "reports":   { ... },
    "dashboards": { ... },
    "server_scripts": [...],
    "client_scripts": [...],
  }
"""

import frappe
from frappe.utils import now_datetime


# ══════════════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════════════

def get_system_map(force_refresh: bool = False) -> dict:
    """
    Return the cached ERP system map.
    If it doesn't exist or force_refresh=True, rebuild it first.
    NOTE: AI System Map ek Single doctype hai — tab table nahi hoti,
    isliye db.exists/get_doc(name) nahi, get_single_value use karo.
    """
    import json
    map_data = frappe.db.get_single_value("AI System Map", "map_data_json")
    if force_refresh or not map_data:
        refresh_system_map()
        map_data = frappe.db.get_single_value("AI System Map", "map_data_json")
    return json.loads(map_data or "{}")


def refresh_system_map() -> None:
    """
    Scheduled hourly job — rebuilds the full system map and persists it.
    """
    try:
        system_map = _build_system_map()
        _persist_map(system_map)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "AI Context Engine: refresh_system_map failed")


# ══════════════════════════════════════════════════════════════════════════════
# Internal builders
# ══════════════════════════════════════════════════════════════════════════════

def _build_system_map() -> dict:
    return {
        "generated_at": str(now_datetime()),
        "modules":      _scan_modules(),
        "workflows":    _scan_workflows(),
        "reports":      _scan_reports(),
        "dashboards":   _scan_dashboards(),
        "server_scripts": _scan_server_scripts(),
        "client_scripts": _scan_client_scripts(),
        "custom_fields": _scan_custom_fields(),
    }


def _scan_modules() -> dict:
    modules = {}
    module_list = frappe.get_all("Module Def", fields=["name", "app_name"])

    for mod in module_list:
        mod_name = mod["name"]
        doctypes = frappe.get_all(
            "DocType",
            filters={"module": mod_name, "issingle": 0},
            fields=["name", "is_submittable", "is_tree", "track_changes"],
        )
        modules[mod_name] = {
            "app": mod.get("app_name"),
            "doctypes": {dt["name"]: _describe_doctype(dt) for dt in doctypes},
        }
    return modules


def _describe_doctype(dt_meta: dict) -> dict:
    name = dt_meta["name"]
    try:
        meta = frappe.get_meta(name)
        fields = [
            {
                "fieldname": f.fieldname,
                "fieldtype": f.fieldtype,
                "label":     f.label,
                "reqd":      bool(f.reqd),
                "options":   f.options,
            }
            for f in meta.fields
            if f.fieldtype not in ("Section Break", "Column Break", "Tab Break", "HTML")
        ]
        links = [
            {"fieldname": f.fieldname, "options": f.options}
            for f in meta.fields
            if f.fieldtype in ("Link", "Dynamic Link")
        ]
        child_tables = [
            {"fieldname": f.fieldname, "options": f.options}
            for f in meta.fields
            if f.fieldtype == "Table"
        ]
        reports = frappe.get_all(
            "Report",
            filters={"ref_doctype": name, "disabled": 0},
            pluck="name",
        )
        has_workflow = bool(
            frappe.db.exists("Workflow", {"document_type": name, "is_active": 1})
        )
        return {
            "is_submittable": dt_meta.get("is_submittable"),
            "is_tree":        dt_meta.get("is_tree"),
            "track_changes":  dt_meta.get("track_changes"),
            "fields":         fields,
            "links":          links,
            "child_tables":   child_tables,
            "reports":        reports,
            "has_workflow":   has_workflow,
        }
    except Exception:
        return {"error": "Could not describe doctype"}


def _scan_workflows() -> dict:
    workflows = frappe.get_all(
        "Workflow",
        filters={"is_active": 1},
        fields=["name", "document_type"],
    )
    result = {}
    for wf in workflows:
        # States is workflow ki child table (Workflow Document State) mein hote hain —
        # "Workflow State" master mein `state` field nahi hota (workflow_state_name hai)
        states = frappe.get_all(
            "Workflow Document State",
            filters={"parent": wf["name"], "parenttype": "Workflow"},
            pluck="state",
        )
        result[wf["name"]] = {
            "doctype": wf["document_type"],
            "states":  states,
        }
    return result


def _scan_reports() -> dict:
    reports = frappe.get_all(
        "Report",
        filters={"disabled": 0},
        fields=["name", "ref_doctype", "report_type", "module"],
    )
    return {r["name"]: r for r in reports}


def _scan_dashboards() -> dict:
    dashboards = frappe.get_all("Dashboard", fields=["name", "module"])
    return {d["name"]: d for d in dashboards}


def _scan_server_scripts() -> list:
    scripts = frappe.get_all(
        "Server Script",
        # fieldname `doctype_event` hai, `event` nahi
        fields=["name", "script_type", "reference_doctype", "doctype_event"],
        filters={"disabled": 0},
    )
    return scripts


def _scan_client_scripts() -> list:
    scripts = frappe.get_all(
        "Client Script",
        fields=["name", "dt", "view"],
        filters={"enabled": 1},
    )
    return scripts


def _scan_custom_fields() -> list:
    return frappe.get_all(
        "Custom Field",
        fields=["name", "dt", "fieldname", "fieldtype", "label", "module"],
    )


def _persist_map(system_map: dict) -> None:
    # Single doctype — get_single se load karo, fieldnames doctype ke hisaab se
    doc = frappe.get_single("AI System Map")
    doc.map_data_json  = frappe.as_json(system_map)
    doc.last_refreshed = now_datetime()
    doc.save(ignore_permissions=True)
    frappe.db.commit()