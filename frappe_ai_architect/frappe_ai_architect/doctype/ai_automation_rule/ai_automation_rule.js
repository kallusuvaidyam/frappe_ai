// Copyright (c) 2026, kallu and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Automation Rule", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.enabled) {
			frm.dashboard.set_headline(
				__("This automation rule is <strong>active</strong> and will trigger on {0} events for {1}.", [
					frm.doc.trigger_event,
					frm.doc.trigger_doctype,
				])
			);
		}

		if (!frm.is_new()) {
			frm.add_custom_button(__("Test Rule"), function () {
				frappe.prompt(
					{
						fieldname: "doc_name",
						label: __("Document Name"),
						fieldtype: "Dynamic Link",
						options: frm.doc.trigger_doctype,
						reqd: 1,
					},
					function (values) {
						frappe.call({
							method: "frappe_ai_architect.automation.engine.test_rule",
							args: {
								rule_name: frm.doc.name,
								doc_name: values.doc_name,
							},
							freeze: true,
							callback: function (r) {
								if (r.message) {
									frappe.msgprint({
										title: __("Test Result"),
										message: r.message.result || __("Rule executed"),
										indicator: r.message.status === "success" ? "green" : "red",
									});
								}
							},
						});
					},
					__("Test Automation Rule"),
					__("Run Test")
				);
			});
		}
	},

	trigger_doctype(frm) {
		// Clear condition and action when doctype changes
		if (frm.doc.condition_script) {
			frappe.confirm(
				__("Changing DocType will affect condition script. Continue?"),
				function () {
					// User confirmed, keep going
				},
				function () {
					frm.set_value("trigger_doctype", frm.doc.__last_saved_trigger_doctype || "");
				}
			);
		}
	},
});
