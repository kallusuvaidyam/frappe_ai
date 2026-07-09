"""
frappe_ai_architect.tools
──────────────────────────
Unified Tools Layer — every tool the AI Agent can call.
All functions are pure Python; they call Frappe APIs, never raw SQL writes.

Tools are grouped into six categories:
  1. System Inspection
  2. Development
  3. Data Operations
  4. Analytics
  5. File Processing
  6. Code Intelligence
  7. Safe SQL
"""

import re
import json
import frappe
from frappe import _
from frappe.utils import nowdate, now_datetime
from frappe_ai_architect.safety.layer import validate_sql, audit_log


# ══════════════════════════════════════════════════════════════════════════════
# 1. SYSTEM INSPECTION
# ══════════════════════════════════════════════════════════════════════════════

def get_modules() -> list[dict]:
    """Return all installed Frappe modules."""
    return frappe.get_all("Module Def", fields=["name", "app_name"])


def get_doctypes(module: str = None) -> list[dict]:
    fields = ["name", "module", "is_submittable", "is_tree"]
    if not module:
        return frappe.get_all("DocType", fields=fields)
    rows = frappe.get_all("DocType", filters={"module": module}, fields=fields)
    if not rows:
        # LLM aksar module ko snake_case/galat case mein bhejta hai
        # ("frappe_ai_architect" vs "Frappe Ai Architect") — normalized match try karo
        normalized = module.replace("_", " ").strip().lower()
        match = next(
            (m for m in frappe.get_all("Module Def", pluck="name")
             if m.lower() == normalized),
            None,
        )
        if match:
            rows = frappe.get_all("DocType", filters={"module": match}, fields=fields)
    return rows


def get_doctype_fields(doctype: str) -> list[dict]:
    meta = frappe.get_meta(doctype)
    return [
        {
            "fieldname": f.fieldname,
            "fieldtype": f.fieldtype,
            "label":     f.label,
            "reqd":      bool(f.reqd),
            "options":   f.options,
            "default":   f.default,
            "description": f.description,
        }
        for f in meta.fields
    ]


def get_doctype_relations(doctype: str) -> dict:
    meta = frappe.get_meta(doctype)
    parents = frappe.get_all(
        "DocField",
        filters={"options": doctype, "fieldtype": ["in", ["Link", "Table"]]},
        fields=["parent", "fieldname", "fieldtype"],
    )
    children = [
        {"fieldname": f.fieldname, "child_doctype": f.options}
        for f in meta.fields if f.fieldtype == "Table"
    ]
    links = [
        {"fieldname": f.fieldname, "links_to": f.options}
        for f in meta.fields if f.fieldtype == "Link"
    ]
    return {"parents": parents, "children": children, "links": links}


def get_reports(doctype: str = None) -> list[dict]:
    filters = {"disabled": 0}
    if doctype:
        filters["ref_doctype"] = doctype
    return frappe.get_all(
        "Report",
        filters=filters,
        fields=["name", "ref_doctype", "report_type", "module"],
    )


def get_dashboards() -> list[dict]:
    return frappe.get_all("Dashboard", fields=["name", "module"])


def get_server_scripts(doctype: str = None) -> list[dict]:
    filters = {"disabled": 0}
    if doctype:
        filters["reference_doctype"] = doctype
    return frappe.get_all(
        "Server Script",
        filters=filters,
        fields=["name", "script_type", "reference_doctype", "doctype_event"],
    )


def get_client_scripts(doctype: str = None) -> list[dict]:
    filters = {"enabled": 1}
    if doctype:
        filters["dt"] = doctype
    return frappe.get_all(
        "Client Script",
        filters=filters,
        fields=["name", "dt", "view", "script"],
    )


def analyze_system_health() -> dict:
    """Deep system health snapshot in ONE call:
    DB size, per-module disk usage, top DocTypes by size, aur saare
    customization artifacts (reports, charts, number cards, scripts...) ke counts.
    Payload compact rakha hai — tool results LLM ko truncate hokar jaate hain."""
    from frappe.utils import add_days

    db_name = frappe.conf.db_name
    tables = frappe.db.sql(
        """
        SELECT table_name AS name, table_rows AS row_count,
               ROUND((data_length + index_length) / 1048576, 2) AS size_mb
        FROM information_schema.tables
        WHERE table_schema = %s
        """,
        (db_name,),
        as_dict=True,
    )
    size_map = {t["name"]: t for t in tables}

    doctypes = frappe.get_all("DocType", fields=["name", "module", "custom"])
    module_stats: dict = {}
    doctype_sizes = []
    for dt in doctypes:
        t = size_map.get(f"tab{dt.name}")
        size_mb = float(t["size_mb"] or 0) if t else 0.0
        rows = int(t["row_count"] or 0) if t else 0
        m = module_stats.setdefault(
            dt.module, {"module": dt.module, "doctypes": 0, "size_mb": 0.0, "rows": 0}
        )
        m["doctypes"] += 1
        m["size_mb"] += size_mb
        m["rows"] += rows
        if size_mb > 0:
            doctype_sizes.append(
                {"doctype": dt.name, "module": dt.module, "rows": rows, "size_mb": size_mb}
            )

    modules_by_size = sorted(module_stats.values(), key=lambda m: m["size_mb"], reverse=True)
    for m in modules_by_size:
        m["size_mb"] = round(m["size_mb"], 2)
    doctype_sizes.sort(key=lambda d: d["size_mb"], reverse=True)

    def _count(doctype: str, filters: dict = None) -> int:
        try:
            return frappe.db.count(doctype, filters)
        except Exception:
            return 0

    week_ago = add_days(now_datetime(), -7)
    total_file_bytes = frappe.db.sql("SELECT COALESCE(SUM(file_size), 0) FROM `tabFile`")[0][0]

    summary = {
        "database_size_mb": round(sum(float(t["size_mb"] or 0) for t in tables), 2),
        "total_tables": len(tables),
        "modules": len(module_stats),
        "doctypes": len(doctypes),
        "custom_doctypes": sum(1 for d in doctypes if d.custom),
        "reports": _count("Report", {"disabled": 0}),
        "dashboards": _count("Dashboard"),
        "dashboard_charts": _count("Dashboard Chart"),
        "number_cards": _count("Number Card"),
        "server_scripts": _count("Server Script", {"disabled": 0}),
        "client_scripts": _count("Client Script", {"enabled": 1}),
        "custom_fields": _count("Custom Field"),
        "workflows": _count("Workflow", {"is_active": 1}),
        "active_users": _count("User", {"enabled": 1, "user_type": "System User"}),
        "files_count": _count("File"),
        "files_size_mb": round((total_file_bytes or 0) / 1048576, 2),
        "error_logs_total": _count("Error Log"),
        "error_logs_last_7_days": _count("Error Log", {"creation": [">", week_ago]}),
        "failed_jobs_last_7_days": _count(
            "Scheduled Job Log", {"status": "Failed", "creation": [">", week_ago]}
        ),
    }

    return {
        "summary": summary,
        "modules_by_size": modules_by_size[:20],
        "top_doctypes_by_size": doctype_sizes[:15],
        "note": (
            f"modules_by_size shows top 20 of {len(modules_by_size)} modules; "
            f"top_doctypes_by_size shows top 15 tables. Sizes = data + indexes."
        ),
    }


# ══════════════════════════════════════════════════════════════════════════════
# 2. DEVELOPMENT TOOLS
# ══════════════════════════════════════════════════════════════════════════════

def create_doctype(
    name: str,
    module: str,
    fields: list[dict],
    is_submittable: bool = False,
    is_child_table: bool = False,
) -> dict:
    """
    Programmatically create a new DocType.

    Each field dict: { fieldname, fieldtype, label, reqd?, options?, default? }
    """
    if frappe.db.exists("DocType", name):
        return {"status": "exists", "message": f"DocType '{name}' already exists."}

    doc = frappe.new_doc("DocType")
    doc.name           = name
    doc.module         = module
    doc.is_submittable = 1 if is_submittable else 0
    doc.istable        = 1 if is_child_table  else 0
    doc.custom         = 1  # mark as custom so bench migrate recognises it

    for f in fields:
        doc.append("fields", {
            "fieldname": f["fieldname"],
            "fieldtype": f["fieldtype"],
            "label":     f.get("label", f["fieldname"].replace("_", " ").title()),
            "reqd":      int(f.get("reqd", 0)),
            "options":   f.get("options", ""),
            "default":   f.get("default", ""),
        })

    doc.insert(ignore_permissions=True)
    audit_log("create_doctype", {"name": name, "module": module}, "created")
    return {"status": "created", "doctype": name}


def add_field(doctype: str, field: dict) -> dict:
    """Add a Custom Field to an existing DocType."""
    existing = frappe.db.exists("Custom Field", {
        "dt": doctype, "fieldname": field["fieldname"]
    })
    if existing:
        return {"status": "exists", "fieldname": field["fieldname"]}

    cf = frappe.new_doc("Custom Field")
    cf.dt        = doctype
    cf.fieldname = field["fieldname"]
    cf.fieldtype = field["fieldtype"]
    cf.label     = field.get("label", field["fieldname"].replace("_", " ").title())
    cf.reqd      = int(field.get("reqd", 0))
    cf.options   = field.get("options", "")
    cf.insert_after = field.get("insert_after", "")
    cf.insert(ignore_permissions=True)
    audit_log("add_field", {"doctype": doctype, "field": field}, "added")
    return {"status": "added", "fieldname": cf.fieldname}


def remove_field(doctype: str, fieldname: str, confirmed: bool = False) -> dict:
    if not confirmed:
        return {
            "status": "requires_confirmation",
            "message": f"Removing field `{fieldname}` from `{doctype}` is irreversible. Pass confirmed=True.",
        }
    cf = frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname})
    if cf:
        frappe.delete_doc("Custom Field", cf, ignore_permissions=True)
        audit_log("remove_field", {"doctype": doctype, "fieldname": fieldname}, "removed")
        return {"status": "removed"}
    return {"status": "not_found"}


def update_field(doctype: str, fieldname: str, updates: dict) -> dict:
    """Update properties of a Custom Field."""
    cf_name = frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname})
    if not cf_name:
        return {"status": "not_found", "message": f"Custom field '{fieldname}' not found on '{doctype}'."}
    doc = frappe.get_doc("Custom Field", cf_name)
    for k, v in updates.items():
        if hasattr(doc, k):
            setattr(doc, k, v)
    doc.save(ignore_permissions=True)
    audit_log("update_field", {"doctype": doctype, "fieldname": fieldname, "updates": updates}, "updated")
    return {"status": "updated", "fieldname": fieldname}


def generate_server_script(
    script_type: str,
    reference_doctype: str,
    event: str,
    script_code: str,
    script_name: str = None,
) -> dict:
    """Create a Server Script document."""
    doc = frappe.new_doc("Server Script")
    doc.script_type         = script_type   # "DocType Event", "Scheduler Event", "API", "Permission Query"
    doc.reference_doctype   = reference_doctype
    doc.event               = event
    doc.script              = script_code
    if script_name:
        doc.name = script_name
    doc.insert(ignore_permissions=True)
    audit_log("generate_server_script", {"name": doc.name}, "created")
    return {"status": "created", "name": doc.name}


def generate_client_script(
    doctype: str,
    script_code: str,
    view: str = "Form",
    script_name: str = None,
) -> dict:
    """Create a Client Script document."""
    doc = frappe.new_doc("Client Script")
    doc.dt     = doctype
    doc.view   = view
    doc.script = script_code
    doc.enabled = 1
    if script_name:
        doc.name = script_name
    doc.insert(ignore_permissions=True)
    audit_log("generate_client_script", {"name": doc.name}, "created")
    return {"status": "created", "name": doc.name}


def create_api_endpoint(
    endpoint_name: str,
    doctype: str,
    script_code: str,
) -> dict:
    """Expose a Server Script as a whitelisted API endpoint."""
    return generate_server_script(
        script_type="API",
        reference_doctype=doctype,
        event="",
        script_code=script_code,
        script_name=endpoint_name,
    )


def generate_patch(patch_code: str, patch_name: str, app: str) -> dict:
    """
    Save a migration patch file to disk (returns the path; apply via bench migrate).
    In production this would write to <app>/patches/; here we return the content.
    """
    return {
        "status": "patch_ready",
        "patch_name": patch_name,
        "instructions": f"Add `{app}.patches.{patch_name}` to patches.txt then run `bench --site <site> migrate`.",
        "code": patch_code,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 3. DATA OPERATIONS
# ══════════════════════════════════════════════════════════════════════════════

def create_record(doctype: str, values: dict) -> dict:
    doc = frappe.new_doc(doctype)
    doc.update(values)
    doc.insert(ignore_permissions=True)
    return {"status": "created", "name": doc.name}


def update_record(doctype: str, name: str, values: dict) -> dict:
    doc = frappe.get_doc(doctype, name)
    doc.update(values)
    doc.save(ignore_permissions=True)
    return {"status": "updated", "name": name}


def delete_record(doctype: str, name: str, confirmed: bool = False) -> dict:
    if not confirmed:
        return {
            "status": "requires_confirmation",
            "message": f"Delete `{name}` from `{doctype}`? Pass confirmed=True.",
        }
    frappe.delete_doc(doctype, name, ignore_permissions=True)
    audit_log("delete_record", {"doctype": doctype, "name": name}, "deleted")
    return {"status": "deleted"}


def search_records(
    doctype: str,
    filters: dict = None,
    fields: list[str] = None,
    limit: int = 20,
    order_by: str = "creation desc",
) -> list[dict]:
    return frappe.get_all(
        doctype,
        filters=filters or {},
        fields=fields or ["name", "creation"],
        limit=limit,
        order_by=order_by,
    )


def count_records(doctype: str, filters: dict = None) -> dict:
    """Count total records in a DocType, optionally with filters."""
    count = frappe.db.count(doctype, filters=filters or {})
    return {"doctype": doctype, "count": count, "filters": filters or {}}


def bulk_insert_records(doctype: str, rows: list[dict]) -> dict:
    created, errors = [], []
    for row in rows:
        try:
            doc = frappe.new_doc(doctype)
            doc.update(row)
            doc.insert(ignore_permissions=True)
            created.append(doc.name)
        except Exception as e:
            errors.append({"row": row, "error": str(e)})
    frappe.db.commit()
    return {"created": len(created), "errors": errors}


def bulk_update_records(doctype: str, updates: list[dict]) -> dict:
    """Each item: { "name": "<docname>", "values": { ... } }"""
    updated, errors = [], []
    for item in updates:
        try:
            doc = frappe.get_doc(doctype, item["name"])
            doc.update(item["values"])
            doc.save(ignore_permissions=True)
            updated.append(item["name"])
        except Exception as e:
            errors.append({"name": item["name"], "error": str(e)})
    frappe.db.commit()
    return {"updated": len(updated), "errors": errors}


# ══════════════════════════════════════════════════════════════════════════════
# 4. ANALYTICS
# ══════════════════════════════════════════════════════════════════════════════

def generate_report(
    report_name: str,
    ref_doctype: str,
    columns: list[dict],
    script_code: str,
    module: str = "Frappe AI Architect",
) -> dict:
    """Create a Script Report document."""
    if frappe.db.exists("Report", report_name):
        return {"status": "exists", "name": report_name}

    doc = frappe.new_doc("Report")
    doc.report_name  = report_name
    doc.ref_doctype  = ref_doctype
    doc.report_type  = "Script Report"
    doc.module       = module
    doc.is_standard  = "No"
    doc.json         = frappe.as_json({"columns": columns})
    doc.insert(ignore_permissions=True)

    # Save the Python script file separately (caller must handle file placement)
    audit_log("generate_report", {"name": report_name}, "created")
    return {"status": "created", "name": report_name, "script_code": script_code}


def create_dashboard(name: str, charts: list[dict], module: str = "Frappe AI Architect") -> dict:
    """Create a Dashboard with charts."""
    doc = frappe.new_doc("Dashboard")
    doc.dashboard_name = name
    doc.module = module
    for chart in charts:
        doc.append("charts", chart)
    doc.insert(ignore_permissions=True)
    return {"status": "created", "name": doc.name}


def analyze_records(doctype: str, group_by: str, aggregate: str = "count") -> list[dict]:
    """Quick GROUP BY aggregation — returns counts/sums via Frappe db.sql."""
    if aggregate == "count":
        sql = f"""
            SELECT `{group_by}` as grp, COUNT(*) as total
            FROM `tab{doctype}`
            WHERE docstatus < 2
            GROUP BY `{group_by}`
            ORDER BY total DESC
            LIMIT 50
        """
    else:
        return [{"error": "Only 'count' aggregate supported without specifying a numeric field."}]

    rows = frappe.db.sql(sql, as_dict=True)
    return rows


# ══════════════════════════════════════════════════════════════════════════════
# 5. FILE PROCESSING
# ══════════════════════════════════════════════════════════════════════════════

def read_excel(file_url: str, sheet_name: str = None) -> dict:
    """
    Read an Excel file uploaded to Frappe.
    Returns { "columns": [...], "rows": [[...], ...] }
    """
    try:
        import openpyxl
        from frappe.utils.file_manager import get_file_path
        path = get_file_path(file_url)
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb[sheet_name] if sheet_name else wb.active
        data = list(ws.values)
        if not data:
            return {"columns": [], "rows": []}
        columns = [str(c) if c is not None else f"col_{i}" for i, c in enumerate(data[0])]
        rows = [list(r) for r in data[1:]]
        return {"columns": columns, "rows": rows}
    except Exception as e:
        return {"error": str(e)}


def read_csv(file_url: str) -> dict:
    try:
        import csv
        from frappe.utils.file_manager import get_file_path
        path = get_file_path(file_url)
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        return {"columns": list(rows[0].keys()) if rows else [], "rows": rows}
    except Exception as e:
        return {"error": str(e)}


def map_columns_to_fields(
    file_columns: list[str],
    doctype: str,
) -> dict:
    """
    Attempt to auto-map spreadsheet column names to DocType fieldnames
    using fuzzy matching.
    """
    import difflib
    meta = frappe.get_meta(doctype)
    field_map = {f.label.lower(): f.fieldname for f in meta.fields if f.label}
    field_map.update({f.fieldname.lower(): f.fieldname for f in meta.fields})

    mapping = {}
    for col in file_columns:
        col_lower = col.lower().strip().replace(" ", "_")
        matches = difflib.get_close_matches(col_lower, list(field_map.keys()), n=1, cutoff=0.6)
        if matches:
            mapping[col] = field_map[matches[0]]
        else:
            mapping[col] = None   # unmapped

    return {"mapping": mapping, "doctype": doctype}


def generate_records_from_file(
    file_url: str,
    doctype: str,
    column_mapping: dict,
    dry_run: bool = True,
) -> dict:
    """
    Import rows from Excel/CSV into a DocType using a column→field mapping.
    If dry_run=True, returns preview without inserting.
    """
    # Detect file type
    if file_url.endswith(".csv"):
        file_data = read_csv(file_url)
    else:
        file_data = read_excel(file_url)

    if "error" in file_data:
        return file_data

    columns = file_data["columns"]
    rows    = file_data["rows"]

    records = []
    for row in rows:
        record = {}
        for col, fieldname in column_mapping.items():
            if fieldname and col in columns:
                idx = columns.index(col)
                val = row[idx] if isinstance(row, list) else row.get(col)
                record[fieldname] = val
        records.append(record)

    if dry_run:
        return {"dry_run": True, "preview": records[:5], "total_rows": len(records)}

    return bulk_insert_records(doctype, records)


# ══════════════════════════════════════════════════════════════════════════════
# 6. CODE INTELLIGENCE
# ══════════════════════════════════════════════════════════════════════════════

def explain_code(code: str, context: str = "") -> str:
    """
    Return a structured explanation of a code snippet.
    (Actual LLM call is made by the Agent Core; this prepares the prompt.)
    """
    return f"""Explain the following Frappe/Python code in detail.
Context: {context}

```python
{code}
```

Focus on:
1. What this code does
2. Which Frappe APIs it uses
3. Potential issues or improvements
4. Where this code fits in the ERP workflow
"""


def detect_duplicate_logic(module_name: str) -> list[dict]:
    """
    Scan Server Scripts for functions with similar names (heuristic duplicate detection).
    A full implementation would use embedding similarity from the RAG engine.
    """
    scripts = frappe.get_all(
        "Server Script",
        filters={"disabled": 0},
        fields=["name", "script_type", "reference_doctype"],
    )
    # Group by reference_doctype and event to find potential duplicates
    from collections import defaultdict
    groups = defaultdict(list)
    for s in scripts:
        key = s.get("reference_doctype") or "global"
        groups[key].append(s)

    duplicates = []
    for key, items in groups.items():
        if len(items) > 3:   # heuristic: many scripts on same doctype
            duplicates.append({
                "doctype": key,
                "count": len(items),
                "scripts": [i["name"] for i in items],
                "warning": "High script density — review for duplicate logic",
            })
    return duplicates


def detect_inefficient_queries() -> list[dict]:
    """
    Detect Server Scripts that may contain inefficient query patterns.
    Looks for: frappe.db.sql without parameterization, SELECT * patterns, etc.
    """
    scripts = frappe.db.get_all(
        "Server Script",
        fields=["name", "script"],
        filters={"disabled": 0},
    )
    issues = []
    patterns = [
        (r'frappe\.db\.sql\s*\(\s*f["\']', "F-string in SQL — SQL injection risk"),
        (r'SELECT \*',                       "SELECT * — fetch only required fields"),
        (r'frappe\.get_all\([^)]{200,}\)',   "Very long get_all call — consider optimization"),
        (r'for .+ in frappe\.get_all',       "Iterating large get_all inside loop — N+1 risk"),
    ]
    for s in scripts:
        code = s.get("script") or ""
        for pattern, msg in patterns:
            if re.search(pattern, code, re.IGNORECASE):
                issues.append({"script": s["name"], "issue": msg})
    return issues


def suggest_code_optimization(code: str) -> dict:
    """Return structured suggestions for improving Frappe code."""
    suggestions = []
    if "frappe.db.sql" in code and "%" not in code and "?" not in code:
        suggestions.append("Use parameterized queries: frappe.db.sql(query, values)")
    if "frappe.get_doc" in code and "for " in code:
        suggestions.append("Replace get_doc in loop with get_all + bulk operation")
    if "frappe.db.commit()" not in code and "insert(" in code:
        suggestions.append("Consider explicit frappe.db.commit() after bulk inserts")
    return {"suggestions": suggestions, "count": len(suggestions)}


# ══════════════════════════════════════════════════════════════════════════════
# 7. SAFE SQL
# ══════════════════════════════════════════════════════════════════════════════

def execute_safe_sql(query: str, values: tuple = None) -> dict:
    """
    Execute a validated SELECT-only SQL query.
    Blocked keywords: DROP, TRUNCATE, DELETE, ALTER, INSERT, UPDATE.
    """
    validation = validate_sql(query)
    if not validation["safe"]:
        return {"error": validation["reason"]}
    try:
        rows = frappe.db.sql(query, values or (), as_dict=True)
        audit_log("execute_safe_sql", {"query": query[:200]}, f"{len(rows)} rows")
        return {"rows": rows, "count": len(rows)}
    except Exception as e:
        return {"error": str(e)}