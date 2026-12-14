# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Gate SMS: text chosen people about every transaction at the gate.

A general manager (or anyone else picked) wants to know what passes the gate
as it happens. Security Ops Settings > Alerts > Gate SMS lists who gets the
texts; each person ticks what they want:

    Visitors          visitor / customer / Other Visit checked in (and out)
    Contractors       contractor team checked in (and out)
    Deliveries        supplier delivery verified in at the gate
    Dispatches        dispatch verified out at the gate
    Company Vehicles  company vehicle out / back in
    Staff             staff signing in and out - off by default, it fires all day
    Exits Too         also text when visitors / contractors / staff leave

A row's farm narrows it to that farm (blank = every farm). The "Gate SMS"
switch on the same tab pauses everything without losing the list.

Two ways in, as with the watchlist (api/watchlist.py), because the gate
endpoints are not uniform:
- doc_events (hooks.py) for records created or saved normally - including a
  visit checked in from Desk;
- track() called by the endpoints that write check-ins and check-outs with
  frappe.db.set_value, which fire no hooks.
Each (record, event) is texted once, whichever path saw it first, and a lorry
carrying several purchase orders is one SMS, not one per order.

Best-effort throughout: nothing here may hold up or fail a gate transaction.
The SMS goes out after the commit, in the background, and a failure lands in
the Error Log titled "Gate SMS".
"""

import frappe

from upande_security.api.feature_flags import is_feature_enabled

SWITCH = "feature_gate_sms"
TABLE = "gate_sms_recipients"

VISITORS = "visitors"
CONTRACTORS = "contractors"
DELIVERIES = "deliveries"
DISPATCHES = "dispatches"
VEHICLES = "company_vehicles"
STAFF = "staff"
CATEGORIES = (VISITORS, CONTRACTORS, DELIVERIES, DISPATCHES, VEHICLES, STAFF)
# Categories whose departures are texted only to rows with "Exits Too".
EXIT_GATED = (VISITORS, CONTRACTORS, STAFF)

# The same record and event is texted once; a long window covers a visit
# seen by both the endpoint and the doc hook.
ONCE_SECONDS = 24 * 3600
# Bulk receiving verifies each PO on a lorry separately, moments apart.
LORRY_SECONDS = 30 * 60


# --- who gets it ------------------------------------------------------------------

def recipients(category, farm, exit=False):
	"""International numbers of everyone who wants `category` at `farm`."""
	from upande_security.api.visitor_sms import _normalize_kenyan_number

	settings = frappe.get_single("Security Ops Settings")
	farm = (farm or "").strip()
	numbers = []
	for row in settings.get(TABLE) or []:
		if not row.get("enabled") or not row.get(category):
			continue
		if exit and category in EXIT_GATED and not row.get("exits_too"):
			continue
		row_farm = (row.get("farm") or "").strip()
		if row_farm and farm and row_farm != farm:
			continue
		number = (row.get("mobile_no") or "").strip()
		if not number and row.get("employee"):
			from upande_security.upande_security.doctype.appointment_notification_recipient.appointment_notification_recipient import (
				employee_contact,
			)

			number = employee_contact(row.employee)[1] or ""
		digits = _normalize_kenyan_number(number)
		if digits and digits not in numbers:
			numbers.append(digits)
	return numbers


# --- what it says ---------------------------------------------------------------------

def _hhmm(value):
	if not value:
		return ""
	try:
		return frappe.utils.get_datetime(value).strftime("%H:%M")
	except Exception:
		text = str(value)
		return text[:5] if len(text) >= 5 and text[2] == ":" else ""


def _clean(value):
	return (str(value) if value is not None else "").strip()


def _line(farm, direction, when, who, kind, gate=None):
	"""'Altura Blooms gate IN 10:18: Kenneth Koome (Visitor) at Main Gate'"""
	text = (_clean(farm) or "Farm") + " gate " + direction
	if when:
		text += " " + when
	text += ": " + (_clean(who) or "Someone")
	if kind:
		text += " (" + kind + ")"
	if _clean(gate):
		text += " at " + _clean(gate)
	return text


def visit_message(visit, exit=False, team_leader=None):
	kind = visit.get("custom_visitor_type") or "Visitor"
	if kind == "Other Visit" and visit.get("custom_other_visit_type"):
		kind = visit.get("custom_other_visit_type")
	who = _clean(visit.get("customer_name")) or "A visitor"
	extra = [kind]
	org = _clean(visit.get("customer_organization"))
	if kind == "Contractor":
		# A contractor visit is named after the company; say who leads the team.
		if team_leader and _clean(team_leader).lower() != who.lower():
			extra.append(_clean(team_leader))
	elif org and org.lower() != who.lower():
		extra.append(org)
	if exit:
		text = _line(visit.get("custom_farmunit"), "OUT", _hhmm(visit.get("custom_check_out_time")), who,
			", ".join(extra), visit.get("custom_exit_gate"))
		return text + "."
	text = _line(visit.get("custom_farmunit"), "IN", _hhmm(visit.get("custom_check_in_time")), who,
		", ".join(extra), visit.get("custom_entry_gate"))
	host = _clean(visit.get("custom_meet_with_name"))
	if host:
		text += " to see " + host
	text += "."
	plate = _clean(visit.get("custom_vehicles_number_plate"))
	if plate:
		text += " Vehicle " + plate + "."
	return text


def staff_message(farm, name, when, gate, exit=False, plate=None):
	text = _line(farm, "OUT" if exit else "IN", when, name, "Staff", gate) + "."
	if _clean(plate):
		text += " Vehicle " + _clean(plate) + "."
	return text


def vehicle_message(doc, exit):
	farm = doc.get("from_farm") if exit else (doc.get("to_farm") or doc.get("from_farm"))
	when = _hhmm(doc.get("gate_exit_time") if exit else doc.get("gate_entry_time"))
	gate = doc.get("exit_gate") if exit else doc.get("entry_gate")
	text = _line(farm, "OUT" if exit else "IN", when, doc.get("vehicle_no") or "Vehicle", "Company vehicle", gate) + "."
	details = []
	if _clean(doc.get("driver_name")):
		details.append("Driver " + _clean(doc.get("driver_name")))
	if exit and _clean(doc.get("destination")):
		details.append("to " + _clean(doc.get("destination")))
	if not exit and _clean(doc.get("goods_status")) and doc.get("goods_status") != "Not Checked":
		details.append("goods " + _clean(doc.get("goods_status")).lower())
	if details:
		text += " " + ", ".join(details) + "."
	return text


def delivery_message(rcv):
	"""'Altura Blooms gate IN 11:02: delivery from IRRICO INTERNATIONAL LIMITED
	at Main Gate. Vehicle KBY143T, driver Ayub Musa.'"""
	text = _line(rcv.get("farm"), "IN", _hhmm(rcv.get("gate_arrival_time")),
		"delivery from " + (_clean(rcv.get("supplier")) or "a supplier"), None, rcv.get("gate")) + "."
	return text + _vehicle_tail(rcv)


def dispatch_message(doc):
	when = _hhmm(doc.get("gate_exit_time") or doc.get("gate_arrival_time") or doc.get("dispatch_datetime"))
	text = _line(doc.get("farm"), "OUT", when, "dispatch", None, doc.get("gate")) + "."
	text += _vehicle_tail(doc)
	items = " ".join(_clean(doc.get("items_summary")).split())
	if items:
		text += " " + (items if len(items) <= 80 else items[:77] + "...")
	return text


def _vehicle_tail(doc):
	details = []
	if _clean(doc.get("vehicle_no")):
		details.append("Vehicle " + _clean(doc.get("vehicle_no")))
	if _clean(doc.get("driver_name")):
		details.append("driver " + _clean(doc.get("driver_name")))
	return (" " + ", ".join(details) + ".") if details else ""


# --- sending ----------------------------------------------------------------------------

def _first_time(key, seconds=ONCE_SECONDS):
	"""True the first time `key` is seen within `seconds`."""
	cache = frappe.cache()
	key = "upande_security:gate_sms:" + key
	if cache.get_value(key):
		return False
	cache.set_value(key, 1, expires_in_sec=seconds)
	return True


def _send(category, farm, message, once_key, exit=False, seconds=ONCE_SECONDS):
	numbers = recipients(category, farm, exit=exit)
	if not numbers or not _first_time(once_key, seconds):
		return
	frappe.enqueue(
		"upande_security.api.gate_sms.deliver",
		numbers=numbers,
		message=message,
		enqueue_after_commit=True,
	)


def deliver(numbers, message):
	"""Background job: send the SMS (Frappe writes an SMS Log when it goes)."""
	from upande_security.api.visitor_sms import send_system_sms

	try:
		send_system_sms(numbers, message)
	except Exception:
		frappe.log_error("Gate SMS", frappe.get_traceback() + "\n\nTo: " + ", ".join(numbers) + "\n" + message)


# --- what each record means --------------------------------------------------------------

_VISIT_FIELDS = (
	"name", "customer_name", "customer_organization", "custom_visitor_type", "custom_other_visit_type",
	"custom_farmunit", "custom_meet_with_farm", "custom_entry_gate", "custom_exit_gate",
	"custom_check_in_time", "custom_check_out_time", "custom_meet_with_name", "custom_vehicles_number_plate",
)


def _visit(doc, exit):
	if not doc.get("custom_farmunit") and doc.get("custom_meet_with_farm"):
		doc.custom_farmunit = doc.custom_meet_with_farm
	contractor = doc.get("custom_visitor_type") == "Contractor"
	category = CONTRACTORS if contractor else VISITORS
	leader = None
	if contractor and not exit:
		leader = frappe.db.get_value(
			"Contractor Personnel",
			{"parent": doc.name, "parenttype": "Appointment", "is_team_leader": 1},
			"full_name",
		)
	_send(category, doc.custom_farmunit, visit_message(doc, exit=exit, team_leader=leader),
		"Appointment:" + doc.name + (":out" if exit else ":in"), exit=exit)


def _attendance(doc, exit):
	when = _hhmm(doc.get("out_time") if exit else doc.get("in_time"))
	gate = doc.get("custom_exit_gate") if exit else doc.get("custom_entry_gate")
	_send(STAFF, doc.get("custom_farm"),
		staff_message(doc.get("custom_farm"), doc.get("employee_name"), when, gate, exit, doc.get("custom_vehicle_number_plate")),
		"Attendance:" + doc.name + (":out" if exit else ":in"), exit=exit)


def _movement(doc, exit):
	# A contractor's crew each get a movement; their visit is texted once
	# from the Appointment, so only staff movements text here.
	if (doc.get("party_type") or "Staff") != "Staff":
		return
	when = _hhmm(doc.get("time_out") if exit else doc.get("time_in"))
	gate = doc.get("exit_gate") if exit else doc.get("entry_gate")
	_send(STAFF, doc.get("farm"),
		staff_message(doc.get("farm"), doc.get("employee_name"), when, gate, exit, doc.get("vehicle_plate")),
		"Gate Movement:" + doc.name + (":out" if exit else ":in"), exit=exit)


def _vehicle(doc, exit):
	farm = doc.get("from_farm") if exit else (doc.get("to_farm") or doc.get("from_farm"))
	_send(VEHICLES, farm, vehicle_message(doc, exit), "Gate Vehicle Verification:" + doc.name + (":out" if exit else ":in"))


def _lorry(doc):
	return (_clean(doc.get("vehicle_no")) or _clean(doc.get("driver_name")) or _clean(doc.get("supplier")) or doc.name).upper()


def _delivery(doc):
	if doc.get("gate_verification_status") != "Verified":
		return
	rcv = frappe._dict(doc.as_dict())
	# supplier is the Supplier's code (SUP00046); the SMS names the company.
	if rcv.supplier:
		rcv.supplier = frappe.db.get_value("Supplier", rcv.supplier, "supplier_name") or rcv.supplier
	_send(DELIVERIES, doc.get("farm"), delivery_message(rcv),
		"delivery:" + _clean(doc.get("farm")) + ":" + _lorry(doc), seconds=LORRY_SECONDS)


def _dispatch(doc):
	if doc.get("gate_verification_status") != "Verified":
		return
	_send(DISPATCHES, doc.get("farm"), dispatch_message(doc),
		"dispatch:" + _clean(doc.get("farm")) + ":" + _lorry(doc), seconds=LORRY_SECONDS)


def _changed_to(doc, field):
	return bool(doc.get(field)) and doc.has_value_changed(field)


def _handle(doc, method):
	dt = doc.doctype
	insert = method == "after_insert"
	if dt == "Appointment":
		# Walk-ins and contractor check-ins are created already checked in.
		if doc.get("custom_check_in_time") and (insert or doc.has_value_changed("custom_check_in_time")):
			_visit(doc, exit=False)
		if doc.get("custom_check_out_time") and (insert or doc.has_value_changed("custom_check_out_time")):
			_visit(doc, exit=True)
	elif dt == "Attendance":
		# Only a gate sign-in - not HRMS auto-attendance, leave or absences.
		if insert and doc.get("status") == "Present" and doc.get("custom_gate_app_entry"):
			_attendance(doc, exit=False)
	elif dt == "Gate Movement":
		if insert and doc.get("time_in"):
			_movement(doc, exit=False)
	elif dt == "Gate Vehicle Verification":
		if (insert and doc.get("gate_exit_time")) or (not insert and _changed_to(doc, "gate_exit_time")):
			_vehicle(doc, exit=True)
		if (insert and doc.get("gate_entry_time")) or (not insert and _changed_to(doc, "gate_entry_time")):
			_vehicle(doc, exit=False)
	elif dt == "Gate Receiving Verification":
		if insert or doc.has_value_changed("gate_verification_status"):
			_delivery(doc)
	elif dt == "Gate Dispatch Verification":
		if insert or doc.has_value_changed("gate_verification_status"):
			_dispatch(doc)


# --- entry points -------------------------------------------------------------------------

def _active():
	return is_feature_enabled(SWITCH) and bool(frappe.get_single("Security Ops Settings").get(TABLE))


def on_doc_event(doc, method=None):
	"""doc_events handler for every gate doctype. Never raises."""
	try:
		if _active():
			_handle(doc, method)
	except Exception:
		frappe.log_error("Gate SMS: " + doc.doctype + " " + str(doc.name), frappe.get_traceback())


# Endpoint events that are departures; everything else passed to track() is an arrival.
_EXIT_EVENTS = ("check-out", "checkout", "exit", "out")


def track(doctype, name, event):
	"""For endpoints that write with frappe.db.set_value (no hooks fire).
	`event` is the watchlist's activity name, e.g. "Visitor Check-in" or
	"Staff Check-out". Call it after the commit. Never raises."""
	try:
		if not _active():
			return
		exit = any(word in (event or "").lower() for word in _EXIT_EVENTS)
		doc = frappe.get_doc(doctype, name)
		if doctype == "Appointment":
			if exit and not doc.get("custom_check_out_time"):
				return
			if not exit and not doc.get("custom_check_in_time"):
				return
			_visit(doc, exit)
		elif doctype == "Attendance":
			_attendance(doc, exit)
		elif doctype == "Gate Movement":
			_movement(doc, exit)
	except Exception:
		frappe.log_error("Gate SMS: " + doctype + " " + str(name), frappe.get_traceback())
