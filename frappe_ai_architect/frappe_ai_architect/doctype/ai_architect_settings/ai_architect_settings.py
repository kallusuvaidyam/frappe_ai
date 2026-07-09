# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AIArchitectSettings(Document):
	def validate(self):
		self.warn_if_no_keys()

	def warn_if_no_keys(self):
		"""Provider Keys pool khali ho to warning do — AI kaam nahi karega."""
		if not any(r.enabled for r in (self.provider_keys or [])):
			frappe.msgprint(
				_("Provider Keys pool mein koi enabled API key nahi hai. AI assistant kaam nahi karega."),
				indicator="orange",
				alert=True,
			)

	@frappe.whitelist()
	def test_connection(self):
		"""Test the LLM connection with a simple prompt."""
		from frappe_ai_architect.agent.core import _llm_call

		try:
			result = _llm_call(
				system="You are a test bot.",
				messages=[{"role": "user", "content": "Reply with: Connection successful"}],
			)
			if result:
				frappe.msgprint(
					_("Connection successful! Response: {0}").format(result[:200]),
					indicator="green",
					alert=True,
				)
				return {"status": "success", "response": result[:200]}
		except Exception as e:
			frappe.msgprint(
				_("Connection failed: {0}").format(str(e)),
				indicator="red",
				alert=True,
			)
			return {"status": "failed", "error": str(e)}
