# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Host / secretary review of visits from the Security Dashboard.

The same workflow actions Desk shows on an Appointment (Approve Visit,
Reschedule, Redirect to Another Host, Reject Visit, Forward to Host,
Approve on Behalf of Host), offered on the dashboard's Visitors,
Contractors and Customers tabs. Which actions a user gets is the
workflow's own answer (frappe.model.workflow.get_transitions), so roles
and transitions stay configured in one place.

A user whose only access to appointments is hosting (see
appointment_events.host_sees_own_appointments) may act only on the visits
they host - the list is already narrowed for them, and review_visit
checks it again for a name passed in directly.
"""

import re

import frappe

from upande_security.utils.live import live_update
from frappe import _
from frappe.model.workflow import apply_workflow, get_transitions

DOCTYPE = "Appointment"
REVIEW_STATES = ("Pending Host Review", "Pending Secretary Review")
# Visits booked longer ago than this are not offered for review - on live,
# hundreds of old walk-ins were never reviewed and are long gone.
REVIEW_WINDOW_DAYS = 7


def _own_employee_only(user):
	"""The user's Employee when they may review only the visits they host,
	"" when they have no Employee, None when their access is wider."""
	from upande_security.api.appointment_events import host_sees_own_appointments

	if host_sees_own_appointments(user) is None:
		return None
	return frappe.db.get_value("Employee", {"user_id": user}, "name") or ""


def review_actions(name, me=None):
	"""The workflow actions the current user may take on one visit. Both
	approvals land on the same state, so only the one that fits who is
	looking is offered - the host approves, anyone else approves on their
	behalf. `me` is the current user's Employee (looked up when omitted)."""
	if me is None:
		me = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
	doc = frappe.get_doc(DOCTYPE, name)
	actions = list(dict.fromkeys(t.action for t in get_transitions(doc, raise_exception=True)))
	if me and doc.custom_meet_with == me:
		actions = [a for a in actions if a != "Approve on Behalf of Host"]
	elif "Approve on Behalf of Host" in actions:
		actions = [a for a in actions if a != "Approve Visit"]
	return actions


@frappe.whitelist()
def review_queue():
	"""Visits waiting for review that the current user can act on, newest
	first, each with the workflow actions open to them."""
	since = frappe.utils.add_days(frappe.utils.nowdate(), -REVIEW_WINDOW_DAYS)
	rows = frappe.get_list(
		DOCTYPE,
		filters={"workflow_state": ["in", REVIEW_STATES], "creation": [">=", since]},
		fields=[
			"name", "customer_name", "customer_phone_number", "customer_organization",
			"custom_visitor_type", "custom_meet_with", "scheduled_time", "customer_details",
			"workflow_state", "creation", "owner",
		],
		order_by="creation desc",
		limit_page_length=200,
	)
	me = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
	queue = []
	for row in rows:
		actions = review_actions(row.name, me)
		if not actions:
			continue
		row.actions = actions
		row.host_name = (
			frappe.db.get_value("Employee", row.custom_meet_with, "employee_name")
			if row.custom_meet_with else None
		)
		queue.append(row)
	return queue


@frappe.whitelist(methods=["POST"])
def review_visit(name, action, scheduled_time=None, new_host=None, note=None):
	"""Apply one workflow action to a visit. Reschedule needs scheduled_time,
	Redirect to Another Host needs new_host; note is kept as a comment."""
	user = frappe.session.user
	doc = frappe.get_doc(DOCTYPE, name)

	own = _own_employee_only(user)
	if own is not None and (not own or doc.custom_meet_with != own):
		frappe.throw(_("You can only review visits you are hosting."), frappe.PermissionError)

	allowed = [t.action for t in get_transitions(doc, raise_exception=True)]
	if action not in allowed:
		frappe.throw(_("{0} is not available for this visit (now {1}).").format(action, doc.workflow_state))

	changed = False
	if action == "Reschedule":
		if not scheduled_time:
			frappe.throw(_("Choose the new date and time."))
		doc.scheduled_time = frappe.utils.get_datetime(scheduled_time)
		changed = True
	elif action == "Redirect to Another Host":
		if not new_host or not frappe.db.exists("Employee", new_host):
			frappe.throw(_("Choose the host to redirect to."))
		if new_host == doc.custom_meet_with:
			frappe.throw(_("Choose a different host."))
		doc.custom_meet_with = new_host
		changed = True
	if changed:
		doc.save()

	apply_workflow({"doctype": DOCTYPE, "name": name}, action)
	note = (note or "").strip()
	if note:
		frappe.get_doc(DOCTYPE, name).add_comment("Comment", action + ": " + note)

	return frappe.db.get_value(DOCTYPE, name, ["name", "workflow_state", "scheduled_time", "custom_meet_with"], as_dict=True)


# ---------------------------------------------------------------------------
# My Visitors - the host's own view in the mobile app
# ---------------------------------------------------------------------------

_MY_VISIT_FIELDS = [
	"name", "customer_name", "customer_phone_number", "customer_organization",
	"custom_visitor_type", "scheduled_time", "customer_details", "workflow_state",
	"custom_check_in_time", "custom_check_out_time", "custom_mode_of_transport",
	"custom_vehicles_number_plate", "creation",
]
_DONE_STATES = ("Visitor Checked Out", "Rejected by Host", "Rejected by Secretary", "Redirected to Another Host")


def _my_employee():
	"""The Employee linked to the caller's login - a host is an employee."""
	return frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user, "status": "Active"},
		["name", "employee_name", "company", "custom_farm"],
		as_dict=True,
	)


@frappe.whitelist()
def my_visits():
	"""The caller's own visits, as their host: those waiting for their
	decision (with the workflow actions open to them) and today's and
	upcoming ones. Only visits where the caller is the host - never anyone
	else's, whatever wider access their roles give them on Desk."""
	me = _my_employee()
	if not me:
		return {"is_host": False, "waiting": [], "upcoming": []}

	since = frappe.utils.add_days(frappe.utils.nowdate(), -REVIEW_WINDOW_DAYS)
	waiting = []
	for row in frappe.get_all(
		DOCTYPE,
		filters={"custom_meet_with": me.name, "workflow_state": ["in", REVIEW_STATES], "creation": [">=", since]},
		fields=_MY_VISIT_FIELDS,
		order_by="creation desc",
		limit_page_length=100,
	):
		try:
			row.actions = review_actions(row.name, me.name)
		except Exception:
			row.actions = []
		waiting.append(row)

	upcoming = frappe.get_all(
		DOCTYPE,
		filters={
			"custom_meet_with": me.name,
			"scheduled_time": [">=", frappe.utils.nowdate()],
			"workflow_state": ["not in", list(REVIEW_STATES) + list(_DONE_STATES)],
		},
		fields=_MY_VISIT_FIELDS,
		order_by="scheduled_time asc",
		limit_page_length=100,
	)
	return {
		"is_host": True,
		"employee": me.name,
		"employee_name": me.employee_name,
		# Approving needs a workflow role (Visit Approver). Without it the
		# app explains who to ask instead of offering buttons that fail.
		"can_review": bool(set(frappe.get_roles()) & {"Visit Approver", "System Manager"}),
		"waiting": waiting,
		"upcoming": upcoming,
	}


@frappe.whitelist(methods=["POST"])
def host_book_visit(visitor_name=None, phone=None, scheduled_time=None, purpose=None, id_number=None,
		organization=None, transport=None, plate=None, colour=None):
	"""A host schedules a visitor to see them. The visit is theirs, so it
	is approved already (Approved by Host) - the guard checks the visitor in
	without waiting. Farm and company come from the host's own Employee, so
	the gate finds it by the visit code the visitor gets by SMS.

	Inserted in the workflow's first state and then moved on with
	db.set_value, as book_customer_appointment does: the workflow has no
	named action from Open straight to Approved by Host."""
	me = _my_employee()
	if not me:
		return {"error": _("Your login is not linked to an active Employee, so you cannot host visits.")}
	return _book_visit(me, visitor_name, phone, scheduled_time, purpose, id_number, organization, transport, plate, colour)


@frappe.whitelist(methods=["POST"])
def book_visit_for(host, visitor_name=None, phone=None, scheduled_time=None, purpose=None, id_number=None,
		organization=None, transport=None, plate=None, colour=None, visitor_type=None, other_visit_type=None,
		customer=None):
	"""The dashboard's Book a visit: someone who may create visits (a Security
	Head, a secretary) books one for any active host. Approved already, as if
	the host had booked it, and told to the host like their own booking."""
	if not frappe.has_permission(DOCTYPE, "create"):
		frappe.throw(_("You do not have permission to book visits."), frappe.PermissionError)
	emp = frappe.db.get_value("Employee", {"name": host, "status": "Active"},
		["name", "employee_name", "company", "custom_farm"], as_dict=True)
	if not emp:
		return {"error": _("Choose an active employee as the host.")}
	kind = {}
	visitor_type = (visitor_type or "Visitor").strip()
	if visitor_type == "Customer":
		cust = frappe.db.get_value("Customer", customer, ["name", "customer_name", "email_id"], as_dict=True) if customer else None
		if not cust:
			return {"error": _("Choose the customer the visitor comes from.")}
		kind = {"custom_visitor_type": "Customer", "custom_customer": cust.name,
			"customer_organization": organization or cust.customer_name, "customer_email": cust.email_id or None}
	elif visitor_type in ("Other Visit", "Visitor"):
		from upande_security.utils.visitor_types import walk_in_type

		vt, ov = walk_in_type(visitor_type, other_visit_type)
		kind = {"custom_visitor_type": vt, "custom_other_visit_type": ov}
	else:
		return {"error": _("Book contractors from their contract; here a Visitor, Customer or Other Visit.")}
	return _book_visit(emp, visitor_name, phone, scheduled_time, purpose, id_number, organization, transport, plate, colour, kind)


def _book_visit(me, visitor_name, phone, scheduled_time, purpose, id_number, organization, transport, plate, colour, kind=None):
	visitor_name = (visitor_name or "").strip()
	phone = (phone or "").strip()
	if not visitor_name:
		return {"error": _("Enter the visitor's name.")}
	if not phone:
		return {"error": _("Enter the visitor's phone number - their visit code goes to it by SMS.")}
	if not scheduled_time:
		return {"error": _("Choose the date and time of the visit.")}
	when = frappe.utils.get_datetime(scheduled_time)
	if when < frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=-5):
		return {"error": _("The visit time is in the past.")}

	try:
		doc = frappe.new_doc(DOCTYPE)
		doc.flags.ignore_mandatory = True
		doc.customer_name = visitor_name
		doc.customer_phone_number = phone
		doc.custom_id_number = (id_number or "").strip() or None
		doc.customer_organization = (organization or "").strip() or None
		doc.custom_meet_with = me.name
		doc.scheduled_time = when
		doc.customer_details = (purpose or "").strip() or None
		doc.custom_visitor_type = "Visitor"
		for k, v in (kind or {}).items():
			if v is not None and doc.meta.has_field(k):
				doc.set(k, v)
		doc.custom_mode_of_transport = transport or "On Foot"
		if plate:
			doc.custom_vehicles_number_plate = plate.strip()
		if colour:
			doc.custom_vehicles_colour = colour.strip()
		doc.custom_company = me.company
		doc.custom_farmunit = me.custom_farm
		doc.status = "Open"
		doc.insert(ignore_permissions=True)
		frappe.db.set_value(
			DOCTYPE,
			doc.name,
			{"workflow_state": "Approved by Host", "custom_reporting_status": "Scheduled"},
		)
		live_update(DOCTYPE, doc.name)
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error("host_book_visit", str(e))
		return {"error": str(e)}
	return {
		"name": doc.name,
		"customer_name": doc.customer_name,
		"scheduled_time": str(doc.scheduled_time),
		"workflow_state": "Approved by Host",
	}


ID_LIKE = re.compile(r"^[A-Za-z]{0,2}\d{5,}$")


@frappe.whitelist()
def find_returning_visitors(query=None):
	"""Past visitors for the Book a visit form, so a host booking someone
	who has been before picks them instead of retyping. An ID number (digits,
	at least five, optionally after a letter or two) finds only that exact
	person; anything else matches names (at least two letters), newest
	visit first, one entry per person. Only visits that really happened
	(checked in) count, as for the gate's own returning-visitor lookup."""
	if not (frappe.has_permission(DOCTYPE, "create") or _my_employee()):
		frappe.throw(_("You do not have permission to book visits."), frappe.PermissionError)
	q = str(query or "").strip()
	by_id = bool(ID_LIKE.match(q.replace(" ", "")))
	if by_id:
		filters = [["custom_id_number", "=", q.replace(" ", "")]]
	elif len(q) >= 2:
		filters = [["customer_name", "like", f"%{q}%"]]
	else:
		return []
	rows = frappe.get_all(DOCTYPE, filters=filters + [["custom_check_in_time", "is", "set"]],
		fields=["customer_name", "customer_phone_number", "custom_id_number", "customer_organization",
			"custom_mode_of_transport", "custom_vehicles_number_plate", "custom_vehicles_colour",
			"custom_check_in_time"],
		order_by="custom_check_in_time desc", limit_page_length=200, ignore_permissions=True)
	people, seen = [], set()
	for r in rows:
		key = (r.custom_id_number or "").strip().upper() or ((r.customer_name or "").strip().lower(), r.customer_phone_number)
		if key in seen:
			continue
		seen.add(key)
		people.append({
			"name": r.customer_name, "phone": r.customer_phone_number, "id_number": r.custom_id_number,
			"organization": r.customer_organization, "transport": r.custom_mode_of_transport,
			"plate": r.custom_vehicles_number_plate, "colour": r.custom_vehicles_colour,
			"last_visit": str(r.custom_check_in_time)[:10] if r.custom_check_in_time else None,
		})
		if by_id or len(people) >= 8:
			break
	return people
