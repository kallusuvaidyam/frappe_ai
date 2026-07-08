# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class AIToolLog(Document):
	def before_insert(self):
		if not self.executed_by:
			self.executed_by = frappe.session.user

	def autoname(self):
		"""Generate readable name: TOOL-YYYY-MM-DD-NNNN"""
		from frappe.utils import today
		prefix = f"TOOL-{today()}"
		self.name = frappe.model.naming.make_autoname(f"{prefix}-.####")
