"""Appointment's Visitor Type options, in one place.

Customer and Contractor visits have their own check-in paths (a booking and
a supplier contract). The gate's walk-ins are either a Visitor or an Other
Visit: a service provider, a mechanic... - the kinds listed in the Other
Visit Type doctype, which each site keeps its own list of. An Other Visit
stores its kind in custom_other_visit_type, goes to the host for approval
like any walk-in, and the security report counts it by that kind.
"""

import frappe

VISITOR, OTHER_VISIT = "Visitor", "Other Visit"

VISITOR_TYPES = (VISITOR, "Customer", "Contractor", OTHER_VISIT)

# What the gate's walk-in forms create.
WALK_IN_TYPES = (VISITOR, OTHER_VISIT)

# Modes of transport that make a visit a drive-in.
DRIVE_IN_MODES = ("Vehicle", "Motorcycle", "Taxi")


def other_visit_types():
	"""The kinds of Other Visit the gate offers, by name."""
	if not frappe.db.table_exists("Other Visit Type"):
		return []
	return frappe.get_all("Other Visit Type", filters={"enabled": 1}, pluck="name", order_by="name asc")


def walk_in_type(visitor_type=None, other_visit_type=None):
	"""(custom_visitor_type, custom_other_visit_type) to store on a walk-in.

	"Other Visit" needs a kind on the Other Visit Type list. A kind sent as
	the visitor type itself ("Mechanic") is read the same way. Anything else,
	or nothing (an older app), is a Visitor."""
	visitor_type = (visitor_type or "").strip()
	other_visit_type = (other_visit_type or "").strip()
	if visitor_type.lower() != OTHER_VISIT.lower() and not other_visit_type:
		# Older spelling: the kind itself as the type.
		kind = _other_kind(visitor_type)
		return (OTHER_VISIT, kind) if kind else (VISITOR, None)
	kind = _other_kind(other_visit_type)
	if not kind:
		frappe.throw(frappe._("Pick what kind of visit this is (Other Visit Type: {0} not found).").format(
			other_visit_type or "none"))
	return OTHER_VISIT, kind


def _other_kind(value):
	if not value or not frappe.db.table_exists("Other Visit Type"):
		return None
	for name in frappe.get_all("Other Visit Type", pluck="name"):
		if name.lower() == value.lower():
			return name
	return None


@frappe.whitelist()
def list_other_visit_types():
	"""For the gate's Other Visits screen: [{name, description}]."""
	if not frappe.db.table_exists("Other Visit Type"):
		return []
	return frappe.get_all("Other Visit Type", filters={"enabled": 1}, fields=["name", "description"],
		order_by="name asc")
