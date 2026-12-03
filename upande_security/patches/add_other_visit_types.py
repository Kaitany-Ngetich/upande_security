import frappe

SEED = (
	("Service Provider", "Utilities, internet, pest control and other outside services."),
	("Mechanic", "Vehicle and machinery repairs."),
)


def execute():
	"""Start the Other Visits screen with the kinds of visit asked for first;
	each site adds its own from Desk (Other Visit Type)."""
	frappe.reload_doc("upande_security", "doctype", "other_visit_type")
	for name, description in SEED:
		if not frappe.db.exists("Other Visit Type", name):
			frappe.get_doc({"doctype": "Other Visit Type", "type_name": name, "enabled": 1,
				"description": description}).insert(ignore_permissions=True)
