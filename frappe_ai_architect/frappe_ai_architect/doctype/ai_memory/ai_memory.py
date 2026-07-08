# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class AIMemory(Document):
	def validate(self):
		self.validate_json_data()
		self.updated_at = now_datetime()

	def validate_json_data(self):
		"""Ensure json_data is valid JSON."""
		if self.json_data:
			try:
				json.loads(self.json_data)
			except (json.JSONDecodeError, TypeError):
				frappe.throw(_("Invalid JSON in memory data"))

	def get_data(self):
		"""Return parsed JSON data."""
		try:
			return json.loads(self.json_data or "{}")
		except (json.JSONDecodeError, TypeError):
			return {}

	def set_data(self, data):
		"""Set JSON data from a dict."""
		self.json_data = json.dumps(data, default=str)
		self.updated_at = now_datetime()
