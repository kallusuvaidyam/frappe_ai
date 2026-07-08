// Copyright (c) 2026, kallu and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Architect Settings", {
	refresh(frm) {
		// Test Connection button
		frm.add_custom_button(__("Test Connection"), function () {
			frappe.call({
				method: "test_connection",
				doc: frm.doc,
				freeze: true,
				freeze_message: __("Testing LLM connection..."),
				callback: function (r) {
					if (r.message && r.message.status === "success") {
						frappe.show_alert({
							message: __("Connection successful!"),
							indicator: "green",
						});
					}
				},
			});
		});

		// Refresh System Map button
		frm.add_custom_button(__("Refresh System Map"), function () {
			frappe.call({
				method: "frappe_ai_architect.api.trigger_system_map_refresh",
				freeze: true,
				freeze_message: __("Refreshing system map..."),
				callback: function (r) {
					if (r.message) {
						frappe.show_alert({
							message: __("System map refreshed at {0}", [
								r.message.timestamp,
							]),
							indicator: "green",
						});
					}
				},
			});
		});
	},

	llm_provider(frm) {
		// Visual feedback on provider change
		frappe.show_alert({
			message: __("Provider changed to {0}. Don't forget to save!", [frm.doc.llm_provider]),
			indicator: "blue",
		});
	},
});
