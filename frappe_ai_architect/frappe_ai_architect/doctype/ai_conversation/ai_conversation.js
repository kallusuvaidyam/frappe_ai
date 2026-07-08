// Copyright (c) 2026, kallu and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Conversation", {
	refresh(frm) {
		if (!frm.is_new()) {
			// Clear Messages button
			frm.add_custom_button(__("Clear Messages"), function () {
				frappe.confirm(
					__("Are you sure you want to clear all messages in this conversation?"),
					function () {
						frappe.call({
							method: "clear_messages",
							doc: frm.doc,
							callback: function () {
								frm.reload_doc();
								frappe.show_alert({
									message: __("Messages cleared"),
									indicator: "green",
								});
							},
						});
					}
				);
			}, __("Actions"));

			// Export button
			frm.add_custom_button(__("Export"), function () {
				frappe.call({
					method: "export_conversation",
					doc: frm.doc,
					callback: function (r) {
						if (r.message) {
							const blob = new Blob(
								[JSON.stringify(r.message, null, 2)],
								{ type: "application/json" }
							);
							const url = URL.createObjectURL(blob);
							const a = document.createElement("a");
							a.href = url;
							a.download = `conversation_${frm.doc.name}.json`;
							a.click();
							URL.revokeObjectURL(url);
						}
					},
				});
			}, __("Actions"));
		}
	},
});
