# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AIArchitectSettings(Document):
	def validate(self):
		self.validate_provider_keys()
		self.validate_model_names()

	def validate_provider_keys(self):
		"""Ensure selected provider has an API key configured."""
		provider = (self.llm_provider or "").strip().lower()
		if not provider:
			return

		key_field_map = {
			"gemini": "gemini_api_key",
			"openai": "openai_api_key",
			"claude": "anthropic_api_key",
		}

		key_field = key_field_map.get(provider)
		if key_field:
			try:
				raw = frappe.db.get_single_value("AI Architect Settings", key_field)
				if not raw:
					frappe.msgprint(
						_("API key for {0} is not set. The AI assistant will not work until configured.").format(
							provider.title()
						),
						indicator="orange",
						alert=True,
					)
			except Exception:
				pass

	def validate_model_names(self):
		"""Set sensible defaults for empty model fields."""
		defaults = {
			"gemini_model": "gemini-2.5-flash-preview-05-20",
			"openai_model": "gpt-4o",
			"claude_model": "claude-opus-4-6",
		}
		for field, default in defaults.items():
			if not self.get(field):
				self.set(field, default)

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
