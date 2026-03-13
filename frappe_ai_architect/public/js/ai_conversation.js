/**
 * frappe_ai_architect / public / js / ai_conversation.js
 * ────────────────────────────────────────────────────────
 * Client-side controller for the AI Conversation DocType form.
 * Renders a full chat UI inside the form body.
 */

frappe.ui.form.on("AI Conversation", {
	refresh(frm) {
		frm.disable_save();
		_render_chat_ui(frm);
	},
});

// ─── Chat UI Builder ──────────────────────────────────────────────────────────

function _render_chat_ui(frm) {
	frm.fields_dict.chat_area_html.$wrapper.html(`
        <div id="nexus-chat-root" style="
            display:flex; flex-direction:column; height:70vh;
            border:1px solid var(--border-color); border-radius:8px;
            overflow:hidden; background:var(--card-bg);
        ">
            <!-- Header -->
            <div style="
                display:flex; align-items:center; gap:10px;
                padding:12px 16px; background:var(--primary);
                color:#fff; font-weight:600; font-size:15px;
            ">
                <span style="font-size:22px;">🤖</span>
                NEXUS — AI ERP Architect
                <span id="nexus-status" style="
                    margin-left:auto; font-size:11px; font-weight:400;
                    opacity:0.8;
                ">Ready</span>
            </div>

            <!-- Messages -->
            <div id="nexus-messages" style="
                flex:1; overflow-y:auto; padding:16px;
                display:flex; flex-direction:column; gap:12px;
            ">
                <div class="nexus-msg assistant" data-role="assistant">
                    👋 Hello! I'm <b>NEXUS</b>, your AI ERP Developer Assistant.<br>
                    I can create DocTypes, analyze code, generate reports, import data,
                    and much more. What would you like to build today?
                </div>
            </div>

            <!-- Confirmation Banner -->
            <div id="nexus-confirm-banner" style="display:none;
                background:#fff3cd; border-top:1px solid #ffc107;
                padding:10px 16px; font-size:13px;
            ">
                <span id="nexus-confirm-text"></span>
                <div style="margin-top:8px; display:flex; gap:8px;">
                    <button class="btn btn-sm btn-danger" id="nexus-confirm-yes">✅ Confirm</button>
                    <button class="btn btn-sm btn-secondary" id="nexus-confirm-no">❌ Cancel</button>
                </div>
            </div>

            <!-- Input Bar -->
            <div style="
                display:flex; gap:8px; padding:12px 16px;
                border-top:1px solid var(--border-color);
                background:var(--card-bg);
            ">
                <textarea id="nexus-input" placeholder="Ask anything about your ERP…"
                    rows="2" style="
                        flex:1; resize:none; border-radius:6px;
                        border:1px solid var(--border-color);
                        padding:8px 12px; font-size:13px;
                        font-family:inherit; line-height:1.4;
                    "
                ></textarea>
                <div style="display:flex; flex-direction:column; gap:6px;">
                    <button class="btn btn-sm btn-primary" id="nexus-send">
                        Send ↵
                    </button>
                    <button class="btn btn-sm btn-light" id="nexus-refresh-map"
                        title="Refresh ERP System Map">
                        🔄 Map
                    </button>
                </div>
            </div>
        </div>
    `);

	_inject_styles();
	_bind_events(frm);
	_load_history(frm);
}

// ─── Event Binding ─────────────────────────────────────────────────────────────

function _bind_events(frm) {
	const $input = $("#nexus-input");
	const $send = $("#nexus-send");
	const $map = $("#nexus-refresh-map");

	$send.on("click", () => _send_message(frm));
	$map.on("click", () => _refresh_map());

	$input.on("keydown", (e) => {
		if (e.key === "Enter" && !e.shiftKey) {
			e.preventDefault();
			_send_message(frm);
		}
	});

	// Confirmation handlers (delegated — set on each response)
	$(document).on("click", "#nexus-confirm-yes", () => {
		const payload = frm._pending_confirmation;
		if (!payload) return;
		_send_message(frm, payload.original_message, [payload.tool]);
		$("#nexus-confirm-banner").hide();
		frm._pending_confirmation = null;
	});
	$(document).on("click", "#nexus-confirm-no", () => {
		$("#nexus-confirm-banner").hide();
		frm._pending_confirmation = null;
		_append_message("assistant", "Operation cancelled.");
	});
}

// ─── Send / Receive ────────────────────────────────────────────────────────────

function _send_message(frm, override_message = null, confirmed_tools = []) {
	const $input = $("#nexus-input");
	const message = override_message || $input.val().trim();
	if (!message) return;

	$input.val("");
	if (!override_message) _append_message("user", message);
	_set_status("Thinking…", true);

	frappe.call({
		method: "frappe_ai_architect.api.chat",
		args: {
			message,
			conversation_name: frm.is_new() ? null : frm.doc.name,
			confirmed_tools: confirmed_tools.join(","),
		},
		callback(r) {
			_set_status("Ready");
			if (!r.exc && r.message) {
				const data = r.message;

				// Update conversation name if new
				if (data.conversation_name) {
					if (frm.is_new()) {
						// Nayi URL pe redirect karo saved doc ki
						frappe.set_route("Form", "AI Conversation", data.conversation_name);
					} else {
						frm.doc.name = data.conversation_name;
					}
				}

				if (data.requires_confirmation) {
					_show_confirmation(frm, message, data.confirmation_payload);
				} else {
					_append_message("assistant", _format_response(data));
				}
			} else {
				_append_message("assistant", "⚠️ Error: " + (r.exc || "Unknown error"));
			}
		},
		error() {
			_set_status("Ready");
			_append_message("assistant", "⚠️ Network error. Please try again.");
		},
	});
}

function _format_response(data) {
	let html = data.response || "";

	// Show tool badge
	if (data.tools_used && data.tools_used.length) {
		const badges = data.tools_used
			.map(
				(t) =>
					`<span style="
                background:#e8f4f8; color:#0d6efd;
                padding:2px 8px; border-radius:10px; font-size:11px;
            ">${t}</span>`,
			)
			.join(" ");
		html += `<div style="margin-top:8px; display:flex; gap:4px; flex-wrap:wrap;">${badges}</div>`;
	}

	// Show plan
	if (data.plan && data.plan !== data.response) {
		html += `<div style="
            margin-top:8px; padding:6px 10px;
            background:var(--subtle-fg); border-radius:4px;
            font-size:11px; color:var(--text-muted);
        ">Plan: ${frappe.utils.escape_html(data.plan)}</div>`;
	}
	return html;
}

// ─── Confirmation Banner ────────────────────────────────────────────────────────

function _show_confirmation(frm, original_message, payload) {
	frm._pending_confirmation = { original_message, tool: payload.tool };
	$("#nexus-confirm-text").html(payload.message || "Confirm this destructive operation?");
	$("#nexus-confirm-banner").show();
}

// ─── Load History ──────────────────────────────────────────────────────────────

function _load_history(frm) {
	if (!frm.doc.name || frm.is_new()) return;
	frappe.call({
		method: "frappe_ai_architect.api.get_conversation_messages",
		args: { conversation_name: frm.doc.name },
		callback(r) {
			if (r.message) {
				r.message.forEach((m) => _append_message(m.role, m.content));
			}
		},
	});
}

// ─── Map Refresh ────────────────────────────────────────────────────────────────

function _refresh_map() {
	_append_message("assistant", "🔄 Refreshing ERP System Map…");
	frappe.call({
		method: "frappe_ai_architect.api.trigger_system_map_refresh",
		callback(r) {
			_append_message(
				"assistant",
				r.message
					? "✅ System Map refreshed at " + r.message.timestamp
					: "⚠️ Refresh failed",
			);
		},
	});
}

// ─── DOM Helpers ─────────────────────────────────────────────────────────────────

function _append_message(role, html_content) {
	const isUser = role === "user";
	const $msgs = $("#nexus-messages");
	$msgs.append(`
        <div class="nexus-msg ${role}" style="
            max-width:80%;
            align-self:${isUser ? "flex-end" : "flex-start"};
            background:${isUser ? "var(--primary)" : "var(--control-bg)"};
            color:${isUser ? "#fff" : "inherit"};
            padding:10px 14px; border-radius:${isUser ? "14px 14px 4px 14px" : "14px 14px 14px 4px"};
            font-size:13px; line-height:1.55;
            box-shadow:0 1px 3px rgba(0,0,0,0.08);
        ">${html_content}</div>
    `);
	$msgs.scrollTop($msgs[0].scrollHeight);
}

function _set_status(text, loading = false) {
	const $s = $("#nexus-status");
	$s.text(loading ? "⏳ " + text : text);
}

function _inject_styles() {
	if ($("#nexus-styles").length) return;
	$("head").append(`
        <style id="nexus-styles">
            #nexus-messages::-webkit-scrollbar { width:4px; }
            #nexus-messages::-webkit-scrollbar-thumb { background:var(--border-color); border-radius:2px; }
            #nexus-input:focus { outline:none; border-color:var(--primary); box-shadow:0 0 0 2px var(--primary-light); }
        </style>
    `);
}
