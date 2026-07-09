app_name = "frappe_ai_architect"
app_title = "Frappe Ai Architect"
app_publisher = "kallu"
app_description = "Frappe Ai Architect"
app_email = "kk.sah@dhwaniris.com"
app_license = "mit"

# ─── Scheduled Jobs ───────────────────────────────────────────────────────────
scheduler_events = {
    "hourly": [
        "frappe_ai_architect.context.engine.refresh_system_map",
    ],
    "daily": [
        "frappe_ai_architect.rag.indexer.full_reindex",
        "frappe_ai_architect.memory.system.prune_old_logs",
    ],
    "weekly": [
        "frappe_ai_architect.rag.indexer.rebuild_embeddings",
    ],
}

# ─── DocType JS ───────────────────────────────────────────────────────────────
doctype_js = {
    "AI Conversation": "public/js/ai_conversation.js",
}

# ─── Fixtures ─────────────────────────────────────────────────────────────────
fixtures = [
    {"dt": "Custom Field",   "filters": [["module", "=", "Frappe AI Architect"]]},
    {"dt": "Property Setter","filters": [["module", "=", "Frappe AI Architect"]]},
    {"dt": "Role",           "filters": [["name", "in", ["AI Architect", "AI Viewer"]]]},
    {"dt": "Workspace",      "filters": [["module", "=", "Frappe Ai Architect"]]},
]

# ─── Permissions ──────────────────────────────────────────────────────────────
has_permission = {
    "AI Conversation": "frappe_ai_architect.safety.layer.check_ai_permission",
}

# ─── Doc Events ───────────────────────────────────────────────────────────────
doc_events = {
    "*": {
        "after_insert": "frappe_ai_architect.automation.engine.on_doc_after_insert",
        "before_save":  "frappe_ai_architect.automation.engine.on_doc_before_save",
        "on_update":    "frappe_ai_architect.automation.engine.on_doc_update",
        "on_submit":    "frappe_ai_architect.automation.engine.on_doc_submit",
        "on_cancel":    "frappe_ai_architect.automation.engine.on_doc_cancel",
        "on_trash":     "frappe_ai_architect.automation.engine.on_doc_trash",
        "after_delete": "frappe_ai_architect.automation.engine.on_doc_after_delete",
    }
}

# ─── Website ─────────────────────────────────────────────────────────────────
website_route_rules = [
    {"from_route": "/ai-chat", "to_route": "ai-chat"},
]

# ─── Override Whitelisted Methods ─────────────────────────────────────────────
override_whitelisted_methods = {}
