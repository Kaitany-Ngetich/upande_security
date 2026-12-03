import frappe


def execute():
	"""Sites that had Security Ops Settings before staff categories existed
	store nothing, which utils/staff_category already reads as "Casual" and
	Permanent. Save those defaults so the form shows what is in use."""
	if not frappe.db.get_single_value("Security Ops Settings", "casual_employment_types"):
		frappe.db.set_single_value("Security Ops Settings", "casual_employment_types", "Casual")
	if not frappe.db.get_single_value("Security Ops Settings", "unclassified_staff_category"):
		frappe.db.set_single_value("Security Ops Settings", "unclassified_staff_category", "Permanent")
