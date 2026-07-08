# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class AISystemMap(Document):
	def validate(self):
		self.validate_map_data()

	def validate_map_data(self):
		"""Ensure map_data_json is valid JSON."""
		if self.map_data_json:
			try:
				json.loads(self.map_data_json)
			except (json.JSONDecodeError, TypeError):
				frappe.throw(_("Invalid JSON in system map data"))

	def get_map_data(self):
		"""Return parsed system map."""
		try:
			return json.loads(self.map_data_json or "{}")
		except (json.JSONDecodeError, TypeError):
			return {}

	def get_module_count(self):
		data = self.get_map_data()
		return len(data.get("modules", {}))

	def get_doctype_count(self):
		data = self.get_map_data()
		return sum(
			len(v.get("doctypes", {}))
			for v in data.get("modules", {}).values()
		)

	@frappe.whitelist()
	def force_refresh(self):
		"""Trigger a manual refresh of the system map."""
		from frappe_ai_architect.context.engine import refresh_system_map
		refresh_system_map()
		self.reload()
		frappe.msgprint(_("System map refreshed successfully"), indicator="green", alert=True)
