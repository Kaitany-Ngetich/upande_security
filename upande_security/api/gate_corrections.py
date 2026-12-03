# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Security Heads correct what guards keyed in at the gate - shortly after.

A guard types names, IDs, plates and mileage at the gate, fast, often in the
rain. A Security Head (or System Manager) may fix those typed details from
the app's Command Center for a short while after the guard's last action on
the record: Security Ops Settings > Gate Correction Window (40 minutes by
default). After that the record stands as it is.

What can be corrected is the typed detail only - names, numbers, plates,
host, purpose, driver, mileage. Gate times, statuses and who recorded the
entry stay as the gate saved them, so corrections cannot rewrite the trail.
Every correction is written to the record's timeline (a Comment naming who
changed what), on top of the document's own Version history.

Kinds of record:
- visit       Appointment (visitors and Other Visits) the gate created or
              checked in / out.
- contractor  Appointment with Visitor Type Contractor, same.
- staff       Gate Movement (staff signed in on a movement log).
- attendance  Attendance created by the gate app (custom_gate_app_entry).
- vehicle     Gate Vehicle Verification (company vehicle legs).

Gated by feature_gate_record_corrections (off by default) and scoped to the
farms the Head may see (User Permissions, as security_report.allowed_farms).
"""

import datetime

import frappe
from frappe import _

from upande_security.api.feature_flags import is_feature_enabled, require_feature

FEATURE = "feature_gate_record_corrections"
ROLES = ("Security Head", "System Manager")
DEFAULT_WINDOW_MIN = 40
GATE_ROLES = ("Gate Guard", "Security Guard")
TRANSPORT = ["On Foot", "Vehicle", "Motorcycle", "Taxi"]


# --- who and when -------------------------------------------------------------------

def window_minutes():
	value = frappe.db.get_single_value("Security Ops Settings", "gate_correction_window_minutes")
	try:
		value = int(value or 0)
	except (TypeError, ValueError):
		value = 0
	return value if value > 0 else DEFAULT_WINDOW_MIN


def _require_head():
	require_feature(FEATURE)
	if not set(ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Only a Security Head or System Manager can correct gate records."), frappe.PermissionError)


def _farms():
	from upande_security.api.security_report import allowed_farms

	if "System Manager" in frappe.get_roles():
		return None
	return allowed_farms(frappe.session.user)


def _in_scope(farms, *record_farms):
	if farms is None:
		return True
	return any(f in farms for f in record_farms if f)


def _latest(*values):
	times = [frappe.utils.get_datetime(v) for v in values if v]
	return max(times) if times else None


# --- the fields a Head may correct ---------------------------------------------------
# (fieldname, label, type, options). Types the app knows: text, longtext, int,
# number, select (options), employee, department.

def _visit_fields(doc):
	fields = [
		("customer_name", "Name", "text", None),
		("custom_id_number", "ID Number", "text", None),
		("customer_phone_number", "Phone", "text", None),
		("customer_organization", "Company / Organisation", "text", None),
	]
	if doc.get("custom_visitor_type") == "Other Visit" and frappe.db.table_exists("Other Visit Type"):
		fields.append(("custom_other_visit_type", "Kind of Visit", "select",
			frappe.get_all("Other Visit Type", pluck="name", order_by="name asc")))
	if doc.get("custom_visitor_type") != "Contractor":
		fields.append(("custom_meet_with", "Host", "employee", None))
	fields += [
		("customer_details", "Purpose", "longtext", None),
		("custom_mode_of_transport", "Mode of Transport", "select", TRANSPORT),
		("custom_vehicles_number_plate", "Number Plate", "text", None),
		("custom_vehicles_colour", "Vehicle Colour", "text", None),
		("custom_number_of_passengers", "Passengers", "int", None),
	]
	return fields


def _staff_fields(doc):
	fields = [
		("vehicle_plate", "Vehicle Plate", "text", None),
		("entry_gate", "Entry Gate", "text", None),
		("exit_gate", "Exit Gate", "text", None),
	]
	if is_feature_enabled("feature_staff_categories") and doc.meta.has_field("department"):
		fields.append(("department", "Department", "department", None))
	fields.append(("remarks", "Remarks", "longtext", None))
	return fields


def _attendance_fields(doc):
	fields = [
		("custom_vehicle_number_plate", "Vehicle Plate", "text", None),
		("custom_entry_gate", "Entry Gate", "text", None),
		("custom_exit_gate", "Exit Gate", "text", None),
	]
	if is_feature_enabled("feature_staff_categories") and doc.meta.has_field("custom_gate_department"):
		fields.append(("custom_gate_department", "Department", "department", None))
	return [f for f in fields if doc.meta.has_field(f[0])]


def _vehicle_fields(doc):
	fields = []
	if is_feature_enabled("feature_vehicle_trip_details") and doc.meta.has_field("driver"):
		fields += [
			("driver", "Driver (staff)", "employee", None),
			("driver_name", "Driver Name", "text", None),
			("exit_mileage", "Mileage Out (km)", "number", None),
			("entry_mileage", "Mileage In (km)", "number", None),
		]
	fields.append(("remarks", "Remarks", "longtext", None))
	return fields


KINDS = {
	"visit": {"doctype": "Appointment", "label": "Visitor", "fields": _visit_fields},
	"contractor": {"doctype": "Appointment", "label": "Contractor", "fields": _visit_fields},
	"staff": {"doctype": "Gate Movement", "label": "Staff sign-in", "fields": _staff_fields},
	"attendance": {"doctype": "Attendance", "label": "Staff sign-in", "fields": _attendance_fields},
	"vehicle": {"doctype": "Gate Vehicle Verification", "label": "Vehicle trip", "fields": _vehicle_fields},
}


# --- finding the records ------------------------------------------------------------

def _gate_users():
	return set(frappe.get_all("Has Role", filters={"role": ["in", GATE_ROLES], "parenttype": "User"},
		pluck="parent", distinct=True))


def _candidates(cutoff):
	"""[(kind, name, keyed_at, title, subtitle, farms, recorded_by)] keyed at
	the gate since `cutoff` - the latest gate action on each record."""
	out = []
	gate_users = None

	for r in frappe.db.sql(
		"""SELECT name, customer_name, custom_visitor_type, custom_other_visit_type, owner, creation,
			custom_check_in_time, custom_check_out_time, custom_farmunit, custom_meet_with_farm,
			custom_vehicles_number_plate
		FROM `tabAppointment`
		WHERE creation >= %(c)s OR custom_check_in_time >= %(c)s OR custom_check_out_time >= %(c)s""",
		{"c": cutoff}, as_dict=True,
	) if frappe.db.has_column("Appointment", "custom_other_visit_type") else []:
		times = [r.custom_check_in_time, r.custom_check_out_time]
		if r.creation >= cutoff:
			# Created at the gate (a walk-in, a contractor or a booking a guard
			# keyed in) - not a host's booking that merely exists.
			if gate_users is None:
				gate_users = _gate_users()
			if r.owner in gate_users:
				times.append(r.creation)
		keyed = _latest(*times)
		if not keyed or keyed < cutoff:
			continue
		contractor = r.custom_visitor_type == "Contractor"
		kind_label = r.custom_other_visit_type or r.custom_visitor_type or "Visitor"
		out.append(("contractor" if contractor else "visit", r.name, keyed, r.customer_name or r.name,
			" · ".join(x for x in (kind_label, r.custom_vehicles_number_plate) if x),
			(r.custom_farmunit, r.custom_meet_with_farm), r.owner))

	for r in frappe.db.sql(
		"""SELECT name, employee_name, employee, id_number, farm, vehicle_plate, recorded_by, owner,
			TIMESTAMP(movement_date, time_in) AS t_in,
			IF(time_out IS NULL, NULL, TIMESTAMP(movement_date, time_out)) AS t_out
		FROM `tabGate Movement` WHERE movement_date >= %(d)s AND docstatus < 2""",
		{"d": cutoff.date() - datetime.timedelta(days=1)}, as_dict=True,
	):
		keyed = _latest(r.t_in, r.t_out)
		if keyed and keyed >= cutoff:
			out.append(("staff", r.name, keyed, r.employee_name or r.employee or r.id_number or r.name,
				" · ".join(x for x in ("Staff", r.vehicle_plate) if x), (r.farm,), r.recorded_by or r.owner))

	if frappe.db.has_column("Attendance", "custom_gate_app_entry"):
		for r in frappe.db.sql(
			"""SELECT name, employee_name, employee, custom_farm, in_time, out_time, owner
			FROM `tabAttendance`
			WHERE custom_gate_app_entry = 1 AND docstatus < 2 AND (in_time >= %(c)s OR out_time >= %(c)s)""",
			{"c": cutoff}, as_dict=True,
		):
			keyed = _latest(r.in_time, r.out_time)
			if keyed and keyed >= cutoff:
				out.append(("attendance", r.name, keyed, r.employee_name or r.employee, "Staff · attendance",
					(r.custom_farm,), r.owner))

	for r in frappe.db.sql(
		"""SELECT name, vehicle_no, task_description, from_farm, to_farm, gate_exit_time, gate_entry_time,
			gate_exit_verified_by, gate_entry_verified_by
		FROM `tabGate Vehicle Verification`
		WHERE gate_exit_time >= %(c)s OR gate_entry_time >= %(c)s""",
		{"c": cutoff}, as_dict=True,
	):
		keyed = _latest(r.gate_exit_time, r.gate_entry_time)
		if keyed and keyed >= cutoff:
			entry_last = r.gate_entry_time and keyed == frappe.utils.get_datetime(r.gate_entry_time)
			out.append(("vehicle", r.name, keyed, r.vehicle_no or r.name, (r.task_description or "")[:60],
				(r.from_farm, r.to_farm), (r.gate_entry_verified_by if entry_last else r.gate_exit_verified_by)))
	return out


def _keyed_at(kind, doc):
	"""The record's latest gate action, read fresh for a save."""
	if kind in ("visit", "contractor"):
		times = [doc.custom_check_in_time, doc.custom_check_out_time]
		if doc.owner in _gate_users():
			times.append(doc.creation)
		return _latest(*times)
	if kind == "staff":
		def at(t):
			return datetime.datetime.combine(frappe.utils.getdate(doc.movement_date),
				frappe.utils.get_time(t)) if t else None
		return _latest(at(doc.time_in), at(doc.time_out))
	if kind == "attendance":
		return _latest(doc.in_time, doc.out_time)
	return _latest(doc.gate_exit_time, doc.gate_entry_time)


def _record_farms(kind, doc):
	if kind in ("visit", "contractor"):
		return (doc.get("custom_farmunit"), doc.get("custom_meet_with_farm"))
	if kind == "staff":
		return (doc.farm,)
	if kind == "attendance":
		return (doc.get("custom_farm"),)
	return (doc.from_farm, doc.to_farm)


def _field_rows(kind, doc):
	return [{"fieldname": f, "label": label, "type": t, "options": opts, "value": doc.get(f),
		"display": frappe.db.get_value("Employee", doc.get(f), "employee_name") if t == "employee" and doc.get(f)
		else (frappe.db.get_value("Department", doc.get(f), "department_name") if t == "department" and doc.get(f)
		else None)}
		for f, label, t, opts in KINDS[kind]["fields"](doc)]


# --- endpoints ------------------------------------------------------------------------

@frappe.whitelist()
def list_correctable():
	"""Gate records the signed-in Head may still correct, newest first:
	{window_minutes, now, records: [{kind, kind_label, name, title, subtitle,
	keyed_at, editable_until, recorded_by, fields}]}."""
	_require_head()
	minutes = window_minutes()
	now = frappe.utils.now_datetime()
	cutoff = now - datetime.timedelta(minutes=minutes)
	farms = _farms()
	records = []
	for kind, name, keyed, title, subtitle, rec_farms, by in _candidates(cutoff):
		if not _in_scope(farms, *rec_farms):
			continue
		doc = frappe.get_doc(KINDS[kind]["doctype"], name)
		records.append({
			"kind": kind, "kind_label": KINDS[kind]["label"], "name": name, "title": title, "subtitle": subtitle,
			"farm": next((f for f in rec_farms if f), None),
			"keyed_at": str(keyed), "editable_until": str(keyed + datetime.timedelta(minutes=minutes)),
			"recorded_by": frappe.utils.get_fullname(by) if by else None,
			"fields": _field_rows(kind, doc),
		})
	records.sort(key=lambda r: r["keyed_at"], reverse=True)
	# "now" is the server's clock, for the app's countdown (phone clocks drift).
	return {"window_minutes": minutes, "now": str(now), "records": records}


def _coerce(fieldname, label, ftype, options, value):
	if value in (None, ""):
		return None
	if ftype in ("text", "longtext"):
		return str(value).strip() or None
	if ftype in ("int", "number"):
		try:
			num = int(value) if ftype == "int" else float(value)
		except (TypeError, ValueError):
			frappe.throw(_("{0} must be a number.").format(label))
		if num < 0:
			frappe.throw(_("{0} cannot be negative.").format(label))
		return num
	if ftype == "select":
		if value not in (options or []):
			frappe.throw(_("{0}: {1} is not one of the choices.").format(label, value))
		return value
	if ftype == "employee":
		if not frappe.db.exists("Employee", value):
			frappe.throw(_("Employee {0} not found.").format(value))
		return value
	if ftype == "department":
		if not frappe.db.exists("Department", value):
			frappe.throw(_("Department {0} not found.").format(value))
		return value
	frappe.throw(_("{0} cannot be corrected here.").format(label))


@frappe.whitelist(methods=["POST"])
def save_correction(kind, name, values):
	"""Correct the typed details of one gate record inside the window.
	`values` is {fieldname: new value} for fields listed by list_correctable;
	anything else is refused. Returns the record as list_correctable shows it."""
	_require_head()
	if kind not in KINDS:
		frappe.throw(_("Unknown kind of gate record: {0}").format(kind))
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	doc = frappe.get_doc(KINDS[kind]["doctype"], name)
	if kind == "visit" and doc.get("custom_visitor_type") == "Contractor":
		kind = "contractor"
	if kind == "attendance" and not doc.get("custom_gate_app_entry"):
		frappe.throw(_("Only staff sign-ins made at the gate can be corrected here."))

	if not _in_scope(_farms(), *_record_farms(kind, doc)):
		frappe.throw(_("This record is not at one of your farms."), frappe.PermissionError)
	keyed = _keyed_at(kind, doc)
	minutes = window_minutes()
	if not keyed or frappe.utils.now_datetime() > keyed + datetime.timedelta(minutes=minutes):
		frappe.throw(_("The {0}-minute correction window for this record has closed.").format(minutes),
			title=_("Too Late to Correct"))

	allowed = {f: (label, t, opts) for f, label, t, opts in KINDS[kind]["fields"](doc)}
	unknown = [f for f in values if f not in allowed]
	if unknown:
		frappe.throw(_("These cannot be corrected here: {0}").format(", ".join(unknown)))

	changes = []
	for fieldname, raw in values.items():
		label, ftype, opts = allowed[fieldname]
		new = _coerce(fieldname, label, ftype, opts, raw)
		old = doc.get(fieldname)
		if (old in (None, "", 0) and new in (None, "", 0)) or old == new:
			continue
		changes.append((fieldname, label, old, new))
	if not changes:
		return {"changed": [], "record": None}

	for fieldname, _label, _old, new in changes:
		doc.set(fieldname, new)
	if kind == "vehicle" and any(c[0] == "driver" for c in changes) and doc.driver:
		# A staff driver brings their name with them.
		doc.driver_name = frappe.db.get_value("Employee", doc.driver, "employee_name") or doc.driver_name

	if doc.docstatus == 1:
		# A submitted sign-in (HR Attendance): only these gate fields, as written.
		for fieldname, _label, _old, new in changes:
			doc.db_set(fieldname, new)
	else:
		doc.flags.ignore_permissions = True
		# The gate creates these with ignore_mandatory (a walk-in has no
		# scheduled booking, a contractor no host); a correction must not
		# trip over fields the gate never asks for. Validation still runs.
		doc.flags.ignore_mandatory = True
		doc.save()

	who = frappe.utils.get_fullname(frappe.session.user)
	lines = [f"{label}: {_shown(old)} → {_shown(new)}" for _f, label, old, new in changes]
	doc.add_comment("Edit", _("Corrected by {0} within the gate correction window:").format(who)
		+ "<br>" + "<br>".join(frappe.utils.escape_html(x) for x in lines))
	frappe.db.commit()
	return {
		"changed": [c[0] for c in changes],
		"record": {"kind": kind, "name": doc.name, "fields": _field_rows(kind, doc)},
	}


def _shown(value):
	return "(blank)" if value in (None, "") else str(value)
