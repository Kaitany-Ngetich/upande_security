import frappe

from upande_security.api.patrol_sweep import DEFAULT_OFFSET_M


def execute():
	"""Sites that had Security Ops Settings before the Sweep Offset field
	existed store 0, which the ranking already reads as the 100 m default.
	Save that default so the form shows the offset actually in use."""
	value = frappe.db.get_single_value("Security Ops Settings", "coverage_sweep_offset_m")
	if not value:
		frappe.db.set_single_value("Security Ops Settings", "coverage_sweep_offset_m", DEFAULT_OFFSET_M)
