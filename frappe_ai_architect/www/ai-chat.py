import frappe

no_cache = 1

def get_context(context):
	if frappe.session.user == "Guest":
		frappe.throw("Please login to access AI Chat", frappe.PermissionError)

	context.no_breadcrumbs = True
	context.no_header = True
