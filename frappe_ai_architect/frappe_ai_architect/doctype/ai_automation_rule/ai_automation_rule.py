# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.model.document import Document


class AIAutomationRule(Document):
	def validate(self):
		self.validate_trigger_doctype()
		self.validate_condition_script()
		self.validate_action_config()

	def validate_trigger_doctype(self):
		"""Ensure trigger DocType exists."""
		if self.trigger_doctype and not frappe.db.exists("DocType", self.trigger_doctype):
			frappe.throw(_("DocType {0} does not exist").format(self.trigger_doctype))

	def validate_condition_script(self):
		"""Basic safety check on condition script."""
		if not self.condition_script:
			return

		dangerous_keywords = ["import", "exec", "eval", "__", "os.", "subprocess", "open("]
		script_lower = self.condition_script.lower()
		for keyword in dangerous_keywords:
			if keyword in script_lower:
				frappe.throw(
					_("Condition script contains unsafe keyword: {0}").format(keyword)
				)

	def validate_action_config(self):
		"""Ensure action_config is valid JSON."""
		if self.action_config:
			try:
				json.loads(self.action_config)
			except (json.JSONDecodeError, TypeError):
				frappe.throw(_("Action Config must be valid JSON"))

	def on_update(self):
		# Clear automation cache when rules change
		frappe.cache.delete_key("ai_automation_rules")

	def on_trash(self):
		frappe.cache.delete_key("ai_automation_rules")
