# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Per-instance feature flags, sourced from Security Ops Settings.

This app now deploys to more than one Frappe instance, and not every
instance wants every feature (e.g. one site may not want the visitor
approval workflow, another may not use Gate Dispatch Verification at
all). Security Ops Settings is the single control point: each flag is a
plain Check field there, defaulting to 1 (enabled) so a site that
predates a given flag - or simply hasn't touched Security Ops Settings
since it was added - keeps behaving exactly as it always has.

Enforcement is always both-sided: require_feature() blocks the
server-side endpoint outright (so disabling a feature is a real
guarantee, not just a hidden button), and get_session_info surfaces the
same flags to the mobile app so it can hide the entry point entirely
rather than showing a guard a button that then throws.
"""

import frappe

FEATURE_FIELDS = [
	"feature_visitor_approval_workflow",
	"feature_contractor_checkin",
	"feature_contractor_badges",
	"feature_sos_alert",
	"feature_patrol_geofence_alerts",
	"feature_patrol_coverage_grid",
	"feature_patrol_boundary_filter",
	"feature_patrol_playback",
	"feature_checkpoint_scanning",
	"feature_security_alerts",
	"feature_watchlist",
	"feature_zone_breach_alerts",
	"feature_asset_scanning",
	"feature_gate_dispatch",
	"feature_gate_receiving",
	"feature_farm_transfers",
	"feature_purchase_returns",
	"feature_vehicle_stickers",
	"feature_visitor_badges",
	"feature_supplier_badges",
	"feature_command_center",
	"feature_visitor_sms_otp",
	"feature_appointment_extra_recipients",
	"feature_staff_checkin",
	"feature_biometric_shift_checkin",
	"feature_vehicle_gate_tracking",
	"feature_taxi_driver_checkout",
	"feature_gate_temp_exit",
	"feature_host_receipt_confirmation",
	"feature_passenger_names",
	"feature_carried_items",
	"feature_cctv",
	"feature_pipeline_trace",
	"feature_staff_categories",
	"feature_vehicle_trip_details",
	"feature_gate_record_corrections",
	"feature_occurrence_book",
	"feature_gate_sms",
	# Which kinds of visit wait for the host before check-in, under the
	# master switch feature_visitor_approval_workflow (see needs_host_approval).
	"feature_approval_other_visits",
	"feature_approval_contractors",
	"feature_approval_customers",
]

# Flags that are OFF until someone switches them on. Every other flag counts as
# on while unset (sites that predate a flag keep the behaviour they had).
DEFAULT_OFF = {"feature_cctv", "feature_pipeline_trace", "feature_staff_categories", "feature_vehicle_trip_details",
	"feature_gate_record_corrections"}


def get_enabled_features():
	"""All feature flags as {fieldname: bool}. Request-local cache only
	(not frappe.cache) - Security Ops Settings can be edited at any time
	from Desk, and a feature toggle should take effect on the very next
	request, not linger behind a cross-request cache."""
	if not hasattr(frappe.local, "security_feature_flags"):
		values = (
			frappe.db.get_value(
				"Security Ops Settings",
				"Security Ops Settings",
				FEATURE_FIELDS,
				as_dict=True,
			)
			or {}
		)
		frappe.local.security_feature_flags = {
			field: bool(values.get(field) if values.get(field) is not None else (0 if field in DEFAULT_OFF else 1))
			for field in FEATURE_FIELDS
		}
	return frappe.local.security_feature_flags


# The visit kinds that can skip host approval, each with its own switch.
# Regular visitors always follow the master switch alone.
APPROVAL_SWITCHES = {
	"Other Visit": "feature_approval_other_visits",
	"Contractor": "feature_approval_contractors",
	"Customer": "feature_approval_customers",
}


def needs_host_approval(visitor_type=None):
	"""True when a visit of this kind must wait for the host before check-in:
	the approval workflow is on, and - for Other Visits, Contractors and
	Customers - that kind's own switch is on too. A kind switched off is
	booked Open: the guard issues its badge and checks it in straight away."""
	if not is_feature_enabled("feature_visitor_approval_workflow"):
		return False
	switch = APPROVAL_SWITCHES.get((visitor_type or "").strip())
	return is_feature_enabled(switch) if switch else True


def is_feature_enabled(name):
	"""True unless a Security Ops Settings row explicitly turned it off."""
	return get_enabled_features().get(name, True)


def require_feature(name, message=None):
	"""Call at the top of any whitelisted function or Server Script gated by
	a feature flag. Throws the same PermissionError shape every other
	access check in this app already uses, so callers (including the
	mobile client's soft-fail wrapper) see one consistent failure path."""
	if not is_feature_enabled(name):
		frappe.throw(
			message or frappe._("This feature is not enabled on this instance."),
			frappe.PermissionError,
		)


@frappe.whitelist()
def workspace_features():
	"""The feature flags, for Desk pages that show or hide whole features -
	the Security workspace's navigation block hides its CCTV section unless
	feature_cctv is on. Read fresh on every call, so a switch in Security Ops
	Settings shows on the next page load."""
	return get_enabled_features()
