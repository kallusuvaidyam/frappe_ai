# Copyright (c) 2026, kallu and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class AIConversation(Document):
	def before_insert(self):
		if not self.user:
			self.user = frappe.session.user
		if not self.title:
			self.title = _("New Conversation")

	def validate(self):
		self.validate_title_length()
		self.set_modified_timestamp()

	def validate_title_length(self):
		if self.title and len(self.title) > 140:
			self.title = self.title[:137] + "..."

	def set_modified_timestamp(self):
		self.modified = now_datetime()

	def on_trash(self):
		# Clean up related tool logs
		frappe.db.delete("AI Tool Log", {
			"owner": self.user,
			"creation": ("between", [self.creation, self.modified])
		})

	@frappe.whitelist()
	def clear_messages(self):
		"""Clear all messages in this conversation."""
		self.messages = []
		self.save(ignore_permissions=True)
		return {"status": "cleared"}

	@frappe.whitelist()
	def export_conversation(self):
		"""Export conversation as structured data."""
		return {
			"title": self.title,
			"user": self.user,
			"created": str(self.creation),
			"messages": [
				{
					"role": m.role,
					"content": m.content,
					"timestamp": str(m.created_at) if m.created_at else None,
				}
				for m in self.messages
			],
		}

	def get_message_count(self):
		return len(self.messages) if self.messages else 0

	def get_last_message(self):
		if self.messages:
			return self.messages[-1]
		return None
