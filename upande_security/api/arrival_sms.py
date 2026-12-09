# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""An SMS to chosen people the moment someone enters a farm at the gate.

A general manager wants to know who comes onto the farm as it happens: every
visitor, customer, Other Visit (service providers and the like), contractor
and supplier delivery - but not staff, whose movements would fire all day.

Who gets it is the Appointment Notification Recipients table in Security Ops
Settings: a row with "SMS on Arrival" ticked. The row's farm narrows it to
that farm (blank = every farm), and the number is the row's own, else the
Employee's. The same "Extra Appointment Recipients" switch that turns that
table off turns these off too.

It fires on arrival, not on booking: from the gate check-in
(check_in_visitor, the gate walk-in, the contractor gate check-in) and from a
delivery verified at the gate (Gate Receiving Verification). Each visit is
texted once, however many check-in paths it goes through, and a lorry
carrying several purchase orders is one SMS, not one per order.

Best-effort throughout: nothing here may hold up or fail a check-in, and the
SMS itself goes out after the commit, in the background.
"""

import frappe

from upande_security.api.feature_flags import is_feature_enabled

SWITCH = "feature_appointment_extra_recipients"
# One SMS per visit (a visit is checked in once a day at most) and per lorry
# at a farm (bulk receiving verifies each PO separately, moments apart).
VISIT_ONCE_SECONDS = 24 * 3600
DELIVERY_ONCE_SECONDS = 30 * 60


def sms_recipients(farm):
	"""International numbers of everyone to text about an arrival at `farm`."""
	from upande_security.api.visitor_sms import _normalize_kenyan_number
	from upande_security.upande_security.doctype.appointment_notification_recipient.appointment_notification_recipient import (
		employee_contact,
	)

	settings = frappe.get_single("Security Ops Settings")
	numbers = []
	for row in settings.get("appointment_notification_recipients") or []:
		if not row.get("enabled") or not row.get("sms_on_arrival"):
			continue
		row_farm = (row.get("farm") or "").strip()
		if row_farm and row_farm != (farm or "").strip():
			continue
		number = (row.get("whatsapp_no") or "").strip()
		if not number and row.get("employee"):
			number = employee_contact(row.employee)[1] or ""
		digits = _normalize_kenyan_number(number)
		if digits and digits not in numbers:
			numbers.append(digits)
	return numbers


def _hhmm(value):
	try:
		return frappe.utils.get_datetime(value).strftime("%H:%M")
	except Exception:
		return ""


def visit_message(visit, team_leader=None):
	"""'Altura Blooms gate: Kenneth Koome (Visitor) in at Main Gate 10:18 to
	see Nicholas Otieno. Vehicle KDQ778Y.'"""
	kind = visit.get("custom_visitor_type") or "Visitor"
	if kind == "Other Visit" and visit.get("custom_other_visit_type"):
		kind = visit.get("custom_other_visit_type")
	who = (visit.get("customer_name") or "A visitor").strip()
	extra = [kind]
	org = (visit.get("customer_organization") or "").strip()
	if kind == "Contractor":
		# A contractor visit is named after the company; say who leads the team.
		if team_leader and team_leader.strip().lower() != who.lower():
			extra.append(team_leader.strip())
	elif org and org.lower() != who.lower():
		extra.append(org)
	text = (visit.get("custom_farmunit") or "Farm") + " gate: " + who + " (" + ", ".join(extra) + ") in"
	if visit.get("custom_entry_gate"):
		text += " at " + visit.get("custom_entry_gate")
	when = _hhmm(visit.get("custom_check_in_time"))
	if when:
		text += " " + when
	host = (visit.get("custom_meet_with_name") or "").strip()
	if host:
		text += " to see " + host
	text += "."
	plate = (visit.get("custom_vehicles_number_plate") or "").strip()
	if plate:
		text += " Vehicle " + plate + "."
	return text


def delivery_message(rcv):
	"""'Altura Blooms gate: delivery from IRRICO INTERNATIONAL LIMITED in at
	Main Gate 11:02. Vehicle KBY143T, driver Ayub Musa.'"""
	text = (rcv.get("farm") or "Farm") + " gate: delivery from " + (rcv.get("supplier") or "a supplier") + " in"
	if rcv.get("gate"):
		text += " at " + rcv.get("gate")
	when = _hhmm(rcv.get("gate_arrival_time"))
	if when:
		text += " " + when
	text += "."
	details = []
	if rcv.get("vehicle_no"):
		details.append("Vehicle " + rcv.get("vehicle_no"))
	if rcv.get("driver_name"):
		details.append("driver " + rcv.get("driver_name"))
	if details:
		text += " " + ", ".join(details) + "."
	return text


def _first_time(key, seconds):
	"""True the first time `key` is seen within `seconds`."""
	cache = frappe.cache()
	key = "upande_security:arrival_sms:" + key
	if cache.get_value(key):
		return False
	cache.set_value(key, 1, expires_in_sec=seconds)
	return True


def _queue(numbers, message):
	frappe.enqueue(
		"upande_security.api.arrival_sms.deliver",
		numbers=numbers,
		message=message,
		enqueue_after_commit=True,
	)


def deliver(numbers, message):
	"""Background job: send the SMS."""
	from upande_security.api.visitor_sms import send_system_sms

	try:
		send_system_sms(numbers, message)
	except Exception:
		frappe.log_error("arrival_sms", frappe.get_traceback())


def visit_arrived(appointment):
	"""A visit has just been checked in at the gate. Never raises."""
	try:
		if not is_feature_enabled(SWITCH):
			return
		visit = frappe.db.get_value(
			"Appointment",
			appointment,
			[
				"name", "customer_name", "customer_organization", "custom_visitor_type",
				"custom_other_visit_type", "custom_farmunit", "custom_entry_gate", "custom_check_in_time",
				"custom_meet_with_name", "custom_vehicles_number_plate",
			],
			as_dict=True,
		)
		if not visit or not visit.custom_check_in_time:
			return
		numbers = sms_recipients(visit.custom_farmunit)
		if not numbers or not _first_time("visit:" + visit.name, VISIT_ONCE_SECONDS):
			return
		leader = None
		if visit.custom_visitor_type == "Contractor":
			leader = frappe.db.get_value(
				"Contractor Personnel",
				{"parent": visit.name, "parenttype": "Appointment", "is_team_leader": 1},
				"full_name",
			)
		_queue(numbers, visit_message(visit, leader))
	except Exception:
		frappe.log_error("arrival_sms: visit " + str(appointment), frappe.get_traceback())


def delivery_arrived(doc, method=None):
	"""Gate Receiving Verification after_insert: a supplier's goods were let
	in at the gate (a rejected delivery never came in). Never raises."""
	try:
		if doc.get("gate_verification_status") != "Verified" or not is_feature_enabled(SWITCH):
			return
		numbers = sms_recipients(doc.get("farm"))
		if not numbers:
			return
		lorry = (doc.get("vehicle_no") or doc.get("driver_name") or doc.get("supplier") or doc.name).strip().upper()
		if not _first_time("delivery:" + (doc.get("farm") or "") + ":" + lorry, DELIVERY_ONCE_SECONDS):
			return
		rcv = frappe._dict(doc.as_dict())
		# supplier is the Supplier's code (SUP00046); the SMS names the company.
		if rcv.supplier:
			rcv.supplier = frappe.db.get_value("Supplier", rcv.supplier, "supplier_name") or rcv.supplier
		_queue(numbers, delivery_message(rcv))
	except Exception:
		frappe.log_error("arrival_sms: delivery " + str(doc.get("name")), frappe.get_traceback())
