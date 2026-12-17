# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Occurrence Book and shift handover - the paper OB and the handover at
shift change, in the app.

During the shift a guard writes OB entries (Occurrence Book Entry), numbered
per farm like the paper book and never edited afterwards - a mistake is put
right by a correction entry. At the end of the shift the guard hands the post
over (Shift Handover): the post's equipment from Security Ops Settings (keys,
radio, torch...), open issues for the next guard, and a summary the server
fills in from what already happened at the farm - visitors and staff still
inside, incidents, checkpoint scans, the shift's OB entries. The incoming
guard, suggested from the roster, gets a push and accepts the handover or
disputes it; a dispute (or a missing item) is sent to the farm's Security
Heads.

Guards act through this module only (ignore_permissions, scoped here to their
own post and handovers); Security Heads read their farms' books and handovers
(User Permissions on Farm / Company), System Managers everything.
"""

import json
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from upande_security.api.feature_flags import require_feature
from upande_security.api.gate_movement import _covers, _roster_guard, _shift_window, get_farm_gates, guard_post

FEATURE = "feature_occurrence_book"
OB = "Occurrence Book Entry"
HO = "Shift Handover"
SHIFT = "Security Guard Shift Assignment"
GUARD_CATEGORIES = (
	"Routine",
	"Patrol",
	"Visitor",
	"Vehicle",
	"Keys / Equipment",
	"Power / Utilities",
	"Suspicious Activity",
	"Incident",
	"Other",
)
# A handover is made around shift change: from this long before the shift
# ends until this long after it.
HANDOVER_BEFORE = timedelta(hours=2)
HANDOVER_AFTER = timedelta(hours=4)
REVIEW_ROLES = {"System Manager", "Security Head"}
GUARD_ROLES = ("Gate Guard", "Security Guard")
# A Security Head hands their duty (all their farms) to the next Security Head.
HEAD_ROLE = "Security Head"
HEAD_TYPE = "Security Head"
HEAD_POST = "Security Head duty"
# Guards need not be on the roster: their linked farm, or the farm they chose
# on the Gate screen (sent as checking_farm), is enough.
NO_FARM = "We can't tell which farm you are at. Choose your farm on the Gate screen, then try again."


# --- who and where ------------------------------------------------------------


def _name(user):
	return frappe.db.get_value("User", user, "full_name") or user


def _my_shift(user, now=None):
	"""The caller's shift around now: the one running, else the one that ended
	within HANDOVER_AFTER (a guard handing over just after the hour). As a
	dict with start/end datetimes, or None."""
	now = now or now_datetime()
	employee, guard = _roster_guard(user)
	or_filters = []
	if employee:
		or_filters.append(["internal_guard", "=", employee])
	if guard:
		or_filters.append(["external_guard", "=", guard])
	if not or_filters:
		return None
	rows = frappe.get_all(
		SHIFT,
		filters=[
			["status", "!=", "Cancelled"],
			["start_date", "<=", now.date()],
			["end_date", ">=", frappe.utils.add_days(now.date(), -1)],
		],
		or_filters=or_filters,
		fields=["name", "farm", "block", "start_date", "end_date", "start_time", "end_time"],
		order_by="start_date desc, start_time desc",
	)
	for s in rows:
		if _covers(s, now):
			s.start, s.end = _shift_window(s)
			return s
	for s in rows:
		s.start, s.end = _shift_window(s)
		if s.end <= now <= s.end + HANDOVER_AFTER:
			return s
	return None


def _where(user, shift=None):
	"""(farm, post) the caller is at: their post (location change or roster),
	else the shift's farm/block, else the farm on their records."""
	farm, gate = guard_post(user)
	if not farm and shift:
		farm, gate = shift.farm, shift.block
	if not farm:
		from upande_security.api.gate_vehicle import _resolve_checking_farm

		farm = _resolve_checking_farm(user)
	return farm, (gate or (shift.block if shift else None))


def _review_farms(user):
	"""Farms a reviewer may read: None for all (System Manager, or a Security
	Head with no farm/company restriction), else a list. [] = none."""
	roles = set(frappe.get_roles(user))
	if user == "Administrator" or "System Manager" in roles:
		return None
	if "Security Head" not in roles:
		return []
	perms = frappe.get_all(
		"User Permission", filters={"user": user, "allow": ["in", ["Farm", "Company"]]}, fields=["allow", "for_value"]
	)
	if not perms:
		return None
	farms = {p.for_value for p in perms if p.allow == "Farm"}
	companies = [p.for_value for p in perms if p.allow == "Company"]
	if companies:
		farms |= set(frappe.get_all("Farm", filters={"company": ["in", companies]}, pluck="name"))
	return sorted(farms)


def _can_review(user, farm):
	farms = _review_farms(user)
	return farms is None or farm in farms


def _user_of_shift(row):
	"""The login of the guard on a roster row (external guard's User Account,
	else the internal guard's Employee user)."""
	if row.get("external_guard"):
		user = frappe.db.get_value("Security Guard", row.external_guard, "user")
		if user:
			return user
	if row.get("internal_guard"):
		return frappe.db.get_value("Employee", row.internal_guard, "user_id")
	return None


def _guard_label(row):
	if row.get("external_guard"):
		return frappe.db.get_value("Security Guard", row.external_guard, "full_name") or row.external_guard
	if row.get("internal_guard"):
		return frappe.db.get_value("Employee", row.internal_guard, "employee_name") or row.internal_guard
	return ""


# --- Occurrence Book -----------------------------------------------------------


def _add_entry(user, farm, post, category, details, shift=None, **extra):
	doc = frappe.get_doc(
		{
			"doctype": OB,
			"entry_time": now_datetime(),
			"farm": farm,
			"post": post,
			"category": category,
			"details": details,
			"guard_user": user,
			"guard_name": _name(user),
			"shift": shift,
			**extra,
		}
	)
	doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
	return doc


def _entry_row(d):
	return {
		"name": d.name,
		"ob_number": d.ob_number,
		"entry_time": str(d.entry_time),
		"category": d.category,
		"details": d.details,
		"farm": d.farm,
		"post": d.post or "",
		"guard_name": d.guard_name or "",
		"photo": d.photo or "",
		"incident": d.incident or "",
		"correction_of": d.correction_of or "",
		"handover": d.handover or "",
	}


OB_FIELDS = ["name", "ob_number", "entry_time", "category", "details", "farm", "post", "guard_name", "photo", "incident", "correction_of", "handover"]


@frappe.whitelist(methods=["POST"])
def add_entry(category, details, incident=None, photo=None, correction_of=None):
	"""A guard writes an OB entry at their post."""
	require_feature(FEATURE)
	user = frappe.session.user
	category = (category or "").strip()
	details = (details or "").strip()
	if category not in GUARD_CATEGORIES:
		frappe.throw(_("Choose a category."))
	if len(details) < 3:
		frappe.throw(_("Write what happened."))
	shift = _my_shift(user)
	farm, post = _where(user, shift)
	if not farm:
		frappe.throw(_("You are not on a farm's roster today, so the entry has no book to go in."))
	if correction_of:
		if not frappe.db.exists(OB, {"name": correction_of, "farm": farm}):
			frappe.throw(_("Only an entry of this farm's book can be corrected."))
		category = "Correction"
	if incident and not frappe.db.exists("Incident Report", incident):
		incident = None
	doc = _add_entry(user, farm, post, category, details[:4000], shift.name if shift else None,
		incident=incident, photo=photo, correction_of=correction_of)
	return _entry_row(doc)


@frappe.whitelist()
def list_entries(farm=None, date=None, hours=24, limit=100):
	"""The book. A guard sees their farm's last `hours`; a reviewer any farm
	they cover, for a day (`date`) or the last `hours`."""
	require_feature(FEATURE)
	user = frappe.session.user
	reviewer = bool(REVIEW_ROLES & set(frappe.get_roles(user)))
	if reviewer and farm:
		if not _can_review(user, farm):
			frappe.throw(_("Not permitted for this farm."), frappe.PermissionError)
	elif reviewer and not farm:
		farms = _review_farms(user)
		farm = None if farms is None else farms
	else:
		farm, _post = _where(user, _my_shift(user))
		if not farm:
			return {"farm": None, "entries": []}
	filters = []
	if isinstance(farm, list):
		if not farm:
			return {"farm": None, "entries": []}
		filters.append(["farm", "in", farm])
	elif farm:
		filters.append(["farm", "=", farm])
	if date:
		day = frappe.utils.getdate(date)
		filters.append(["entry_time", "between", [f"{day} 00:00:00", f"{day} 23:59:59"]])
	else:
		filters.append(["entry_time", ">=", now_datetime() - timedelta(hours=min(cint(hours) or 24, 24 * 31))])
	rows = frappe.get_all(OB, filters=filters, fields=OB_FIELDS, order_by="entry_time desc",
		limit_page_length=min(cint(limit) or 100, 500))
	return {"farm": farm if isinstance(farm, str) else None, "categories": list(GUARD_CATEGORIES),
		"entries": [_entry_row(r) for r in rows]}


# --- handover ------------------------------------------------------------------


def _equipment(farm, post):
	rows = frappe.get_all(
		"Security Post Equipment",
		filters={"parent": "Security Ops Settings", "parenttype": "Security Ops Settings", "farm": farm},
		fields=["post", "item", "qty"],
		order_by="idx asc",
	)
	post_l = (post or "").strip().lower()
	out = []
	for r in rows:
		p = (r.post or "").strip().lower()
		if not p or (post_l and (p == post_l or p in post_l or post_l in p)):
			out.append({"item": r.item, "expected_qty": cint(r.qty) or 1})
	return out


def _summary(user, farm, start, end):
	"""What the next guard should know, from records already in the system."""
	from upande_security.api.security_api import _VISIT_FARM_SQL

	visitors = frappe.db.sql(
		"SELECT a.name, a.customer_name, a.custom_check_in_time FROM `tabAppointment` a"
		" WHERE a.workflow_state = 'Visitor Checked In' AND " + _VISIT_FARM_SQL.format(a="a") + " = %s"
		" ORDER BY a.custom_check_in_time LIMIT 30",
		(farm,),
		as_dict=True,
	)
	inside = frappe.get_all(
		"Gate Movement",
		filters=[["farm", "=", farm], ["movement_date", ">=", frappe.utils.add_days(end.date(), -1)],
			["time_in", "is", "set"], ["time_out", "is", "not set"]],
		fields=["name", "party_type", "employee_name", "vehicle_plate"],
		limit_page_length=200,
	)
	# The same incidents the book shows: those that happened in the shift, and
	# those reported (so logged in the book) during it, even if back-dated.
	logged = frappe.get_all(OB, filters={"farm": farm, "entry_time": ["between", [start, end]], "incident": ["is", "set"]},
		pluck="incident")
	incidents = frappe.get_all(
		"Incident Report",
		filters=[["farm", "=", farm]],
		or_filters=[["incident_datetime", "between", [start, end]]] + ([["name", "in", list(set(logged))]] if logged else []),
		fields=["name", "nature_of_incident", "severity", "status"],
		order_by="incident_datetime asc",
		limit_page_length=50,
	)
	scans = frappe.db.count("Checkpoint Scan Log", {"farm": farm, "scanned_by": user, "scanned_at": ["between", [start, end]]})
	entries = frappe.db.count(OB, {"farm": farm, "entry_time": ["between", [start, end]]})
	return {
		"visitors_inside": [{"name": v.name, "visitor": v.customer_name or v.name} for v in visitors],
		"still_inside": len(inside),
		"vehicles_inside": sorted({m.vehicle_plate for m in inside if m.vehicle_plate}),
		"incidents": [{"name": i.name, "what": i.nature_of_incident or "Incident", "severity": i.severity or "",
			"status": i.status or ""} for i in incidents],
		"checkpoint_scans": scans,
		"ob_entries": entries,
	}


def _summary_text(s):
	lines = [f"OB entries this shift: {s['ob_entries']}", f"Checkpoint scans: {s['checkpoint_scans']}"]
	lines.append(f"Visitors inside: {len(s['visitors_inside'])}"
		+ (" (" + ", ".join(v["visitor"] for v in s["visitors_inside"][:10]) + ")" if s["visitors_inside"] else ""))
	lines.append(f"Staff / others signed in and not out: {s['still_inside']}")
	if s["vehicles_inside"]:
		lines.append("Vehicles inside: " + ", ".join(s["vehicles_inside"][:15]))
	if s["incidents"]:
		lines.append("Incidents: " + "; ".join(f"{i['name']} {i['what']} ({i['status']})" for i in s["incidents"]))
	return "\n".join(lines)


def _candidates(user, shift, farm, post):
	"""Guards who could take over: rostered at this farm, starting around the
	end of the caller's shift (same post first), or on duty there now."""
	end = shift.end if shift else now_datetime()
	rows = frappe.get_all(
		SHIFT,
		filters=[["farm", "=", farm], ["status", "!=", "Cancelled"],
			["start_date", "between", [frappe.utils.add_days(end.date(), -1), frappe.utils.add_days(end.date(), 1)]]],
		fields=["name", "block", "start_date", "end_date", "start_time", "end_time", "external_guard", "internal_guard"],
	)
	out, seen = [], set()
	for r in rows:
		start, stop = _shift_window(r)
		if not (end - HANDOVER_BEFORE <= start <= end + HANDOVER_AFTER or start <= end < stop):
			continue
		login = _user_of_shift(r)
		if not login or login == user or login in seen:
			continue
		seen.add(login)
		out.append({
			"user": login,
			"name": _guard_label(r) or _name(login),
			"shift": r.name,
			"post": r.block or "",
			"starts": str(start),
			"same_post": bool(post and r.block and r.block == post),
		})
	out.sort(key=lambda c: (not c["same_post"], c["starts"]))
	return out


@frappe.whitelist()
def search_handover_guards(query=None):
	"""People the outgoing guard can hand over to when the roster lists nobody,
	or not the person actually taking over - farms like Endebess, Lokitela,
	Vale and Saboti run without a roster. Searched by name, employee number or
	login; only people with an enabled login (they accept on their phone),
	within the farm's company, the caller's own farm first."""
	require_feature(FEATURE)
	user = frappe.session.user
	q = (query or "").strip()
	if len(q) < 2:
		return []
	farm, _post = _where(user, _my_shift(user))
	if not farm:
		frappe.throw(_(NO_FARM))
	company = frappe.db.get_value("Farm", farm, "company") if frappe.get_meta("Farm").has_field("company") else None
	like = f"%{q}%"
	found = {}

	emp_farm = frappe.get_meta("Employee").has_field("custom_farm")
	filters = {"status": "Active", "user_id": ["is", "set"]}
	if company:
		filters["company"] = company
	for e in frappe.get_all(
		"Employee",
		filters=filters,
		or_filters=[["employee_name", "like", like], ["name", "like", like], ["user_id", "like", like]],
		fields=["name", "employee_name", "user_id", "designation"] + (["custom_farm"] if emp_farm else []),
		limit_page_length=50,
	):
		found.setdefault(e.user_id, {"name": e.employee_name or e.name, "ref": e.name,
			"designation": e.designation or "", "farm": e.get("custom_farm") or ""})

	filters = {"user": ["is", "set"]}
	if company:
		filters["company"] = company
	for g in frappe.get_all(
		"Security Guard",
		filters=filters,
		or_filters=[["full_name", "like", like], ["name", "like", like], ["user", "like", like]],
		fields=["name", "full_name", "user", "farm", "status"],
		limit_page_length=50,
	):
		if g.status and g.status != "Active":
			continue
		found.setdefault(g.user, {"name": g.full_name or g.name, "ref": g.name, "designation": "Security Guard",
			"farm": g.farm or ""})

	# Guard logins linked to no Employee or Security Guard record - common on
	# farms without a roster. Kept to this farm's company: Farm / Company
	# permission, or (no such permission at all) an email domain the company's
	# employees use.
	role_users = set(frappe.get_all("Has Role", filters={"role": ["in", GUARD_ROLES], "parenttype": "User"},
		pluck="parent", distinct=True))
	for u in frappe.get_all(
		"User",
		filters={"enabled": 1, "name": ["in", list(role_users) or [""]]},
		or_filters=[["full_name", "like", like], ["name", "like", like]],
		fields=["name", "full_name"],
		limit_page_length=50,
	):
		if u.name in found:
			continue
		perms = frappe.get_all("User Permission", filters={"user": u.name, "allow": ["in", ["Farm", "Company"]]},
			fields=["allow", "for_value"])
		farms = {p.for_value for p in perms if p.allow == "Farm"}
		companies = {p.for_value for p in perms if p.allow == "Company"}
		if company and perms:
			farm_companies = {frappe.db.get_value("Farm", f, "company") for f in farms} if farms else set()
			if company not in companies and company not in farm_companies:
				continue
		elif company and _domain(u.name) not in _company_domains(company):
			continue
		found[u.name] = {"name": u.full_name or u.name, "ref": "", "designation": "Guard",
			"farm": farm if farm in farms else (sorted(farms)[0] if farms else "")}

	found.pop(user, None)
	if not found:
		return []
	enabled = set(frappe.get_all("User", filters={"name": ["in", list(found)], "enabled": 1}, pluck="name"))
	at_farm = set(frappe.get_all("User Permission", filters={"user": ["in", list(found)], "allow": "Farm",
		"for_value": farm}, pluck="user"))
	out = []
	for login, p in found.items():
		if login not in enabled:
			continue
		same = p["farm"] == farm or login in at_farm
		out.append({"user": login, "name": p["name"], "ref": p["ref"], "designation": p["designation"],
			"farm": farm if same else p["farm"], "same_farm": same})
	out.sort(key=lambda c: (not c["same_farm"], c["name"].lower()))
	return out[:20]


def _domain(email):
	return (email or "").rpartition("@")[2].lower()


def _company_domains(company):
	"""Email domains the company's employees log in with (cached per request)."""
	cache = frappe.flags.setdefault("handover_domains", {})
	if company not in cache:
		cache[company] = {_domain(u) for u in frappe.get_all("Employee",
			filters={"company": company, "user_id": ["is", "set"]}, pluck="user_id") if "@" in (u or "")}
	return cache[company]


def _handover_row(h, with_items=False):
	row = {
		"name": h.name,
		"status": h.status,
		"handover_type": h.get("handover_type") or "Post",
		"farms": [f for f in (h.get("farms") or "").split("\n") if f],
		"farm": h.farm,
		"post": h.post or "",
		"handed_over_at": str(h.handed_over_at) if h.handed_over_at else None,
		"responded_at": str(h.responded_at) if h.responded_at else None,
		"outgoing_name": h.outgoing_name,
		"incoming_name": h.incoming_name,
		"notes": h.notes or "",
		"summary": h.summary or "",
		"response_note": h.response_note or "",
		"reviewed_by": _name(h.reviewed_by) if h.get("reviewed_by") else "",
		"reviewed_at": str(h.reviewed_at) if h.get("reviewed_at") else None,
		"review_note": h.get("review_note") or "",
	}
	if with_items:
		row["items"] = [
			{"item": i.item, "expected_qty": i.expected_qty, "qty": i.qty, "condition": i.condition,
				"received": bool(i.received), "remark": i.remark or ""}
			for i in h.items
		]
		row["summary_data"] = json.loads(h.summary_json) if h.summary_json else None
		row["shift_start"] = str(h.shift_start) if h.shift_start else None
		row["shift_end"] = str(h.shift_end) if h.shift_end else None
	return row


@frappe.whitelist()
def prepare_handover():
	"""Everything the outgoing guard's Hand Over screen shows, pre-filled."""
	require_feature(FEATURE)
	user = frappe.session.user
	shift = _my_shift(user)
	farm, post = _where(user, shift)
	if not farm:
		frappe.throw(_(NO_FARM))
	start = shift.start if shift else now_datetime() - timedelta(hours=12)
	end = min(shift.end, now_datetime()) if shift else now_datetime()
	pending = frappe.db.get_value(HO, {"outgoing_user": user, "status": "Pending",
		"handed_over_at": [">=", now_datetime() - timedelta(hours=12)]}, "name")
	entries = frappe.get_all(OB, filters={"farm": farm, "entry_time": ["between", [start, now_datetime()]]},
		fields=OB_FIELDS, order_by="entry_time asc", limit_page_length=200)
	return {
		"farm": farm,
		"post": post or "",
		"shift": shift.name if shift else None,
		"shift_start": str(start),
		"shift_end": str(shift.end) if shift else None,
		"equipment": _equipment(farm, post),
		"summary": _summary(user, farm, start, end),
		"entries": [_entry_row(e) for e in entries],
		"candidates": _candidates(user, shift, farm, post),
		# No post known (not on the roster): the app asks which post, suggesting these.
		"post_options": [] if post else [g["gate_name"] for g in get_farm_gates(farm)],
		"pending": _handover_row(frappe.get_doc(HO, pending), True) if pending else None,
	}


def _push(user, title, body, data):
	from upande_security.api.notifications import _resolve_owner_push_token, _send_expo_push

	try:
		token = _resolve_owner_push_token(user)
		if token:
			_send_expo_push([{"to": token, "sound": "default", "title": title, "body": body[:180], "data": data}])
	except Exception:
		frappe.log_error(title="Handover push failed")


def _note(user, subject, body, name):
	try:
		frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "document_type": HO,
			"document_name": name, "subject": subject, "email_content": body}).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="Handover notification failed")


def _parse_items(items):
	if isinstance(items, str):
		items = json.loads(items or "[]")
	out = []
	for i in items or []:
		item = (i.get("item") or "").strip()
		if not item:
			continue
		cond = i.get("condition") if i.get("condition") in ("Good", "Needs Attention", "Missing") else "Good"
		out.append({"item": item[:140], "expected_qty": cint(i.get("expected_qty")), "qty": cint(i.get("qty")),
			"condition": cond, "remark": (i.get("remark") or "")[:140]})
	return out


@frappe.whitelist(methods=["POST"])
def submit_handover(incoming_user, items=None, notes=None, post=None):
	"""The outgoing guard hands the post over to incoming_user. post is what the
	guard keyed in when the roster gives them none; a rostered post wins."""
	require_feature(FEATURE)
	user = frappe.session.user
	if not incoming_user or incoming_user == user or not frappe.db.get_value("User", incoming_user, "enabled"):
		frappe.throw(_("Choose the guard taking over."))
	typed_post = (post or "").strip()[:140]
	shift = _my_shift(user)
	farm, post = _where(user, shift)
	if not farm:
		frappe.throw(_(NO_FARM))
	post = post or typed_post or None
	if frappe.db.exists(HO, {"outgoing_user": user, "status": "Pending",
			"handed_over_at": [">=", now_datetime() - timedelta(hours=12)]}):
		frappe.throw(_("Your handover is already waiting for the next guard. Cancel it first to hand over to someone else."))
	start = shift.start if shift else now_datetime() - timedelta(hours=12)
	end = min(shift.end, now_datetime()) if shift else now_datetime()
	summary = _summary(user, farm, start, end)
	incoming_shift = next((c["shift"] for c in _candidates(user, shift, farm, post) if c["user"] == incoming_user), None)
	parsed = _parse_items(items)
	h = frappe.get_doc({
		"doctype": HO,
		"status": "Pending",
		"farm": farm,
		"post": post,
		"handed_over_at": now_datetime(),
		"outgoing_user": user,
		"outgoing_name": _name(user),
		"outgoing_shift": shift.name if shift else None,
		"incoming_user": incoming_user,
		"incoming_name": _name(incoming_user),
		"incoming_shift": incoming_shift,
		"notes": (notes or "").strip()[:4000],
		"summary": _summary_text(summary),
		"summary_json": json.dumps(summary),
		"shift_start": start,
		"shift_end": shift.end if shift else None,
		"items": parsed,
	})
	h.flags.ignore_links = True
	h.insert(ignore_permissions=True)
	short = [f"{i['item']} x{i['qty']}" + ("" if i["condition"] == "Good" else f" ({i['condition']})") for i in parsed]
	_add_entry(user, farm, post, "Handover",
		f"Post handed over to {h.incoming_name}." + (" Items: " + ", ".join(short) + "." if short else "")
		+ (f" Notes: {h.notes}" if h.notes else ""),
		h.outgoing_shift, handover=h.name)
	_push(incoming_user, "Shift handover waiting", f"{h.outgoing_name} has handed {post or farm} over to you. Check and accept it.",
		{"type": "shift_handover", "name": h.name})
	_note(incoming_user, f"Handover from {h.outgoing_name} waiting for you", h.summary, h.name)
	return _handover_row(h, True)


# --- Security Head to Security Head -------------------------------------------


def _is_head(user):
	return bool(frappe.db.exists("Has Role", {"parent": user, "parenttype": "User", "role": HEAD_ROLE}))


def _head_farms(user):
	"""The farms a Security Head covers (all farms when unrestricted)."""
	farms = _review_farms(user)
	if farms is None:
		farms = frappe.get_all("Farm", pluck="name", order_by="name asc")
	return sorted(farms)


def _require_head(user):
	if not _is_head(user):
		frappe.throw(_("Only a Security Head can hand over Security Head duty."), frappe.PermissionError)


def _head_since(user):
	"""Start of the head's duty: when they last took it over (accepted head
	handover to them), else the last 24 hours."""
	last = frappe.get_all(HO, filters={"incoming_user": user, "handover_type": HEAD_TYPE, "status": "Accepted",
		"responded_at": [">=", now_datetime() - timedelta(days=7)]}, pluck="responded_at", order_by="responded_at desc",
		limit=1)
	return last[0] if last else now_datetime() - timedelta(hours=24)


def _head_summary(farms, since):
	"""Per farm: visitors and people still inside, open incidents, guard
	handovers pending or disputed since the head's duty began."""
	from upande_security.api.security_api import _VISIT_FARM_SQL

	rows, open_incidents = [], []
	for f in farms:
		visitors = frappe.db.sql(
			"SELECT COUNT(*) FROM `tabAppointment` a WHERE a.workflow_state = 'Visitor Checked In' AND "
			+ _VISIT_FARM_SQL.format(a="a") + " = %s", (f,))[0][0]
		inside = frappe.db.count("Gate Movement", [["farm", "=", f], ["movement_date", ">=", frappe.utils.add_days(frappe.utils.nowdate(), -1)],
			["time_in", "is", "set"], ["time_out", "is", "not set"]])
		incidents = frappe.get_all("Incident Report", filters={"farm": f, "status": ["in", ["Open", "In Progress"]]},
			fields=["name", "nature_of_incident", "severity", "status"], order_by="creation desc", limit_page_length=20)
		guard_ho = frappe.get_all(HO, filters=[["farm", "=", f], ["handover_type", "!=", HEAD_TYPE],
			["status", "in", ["Pending", "Disputed"]], ["handed_over_at", ">=", since]], pluck="status")
		row = {"farm": f, "visitors_inside": cint(visitors), "still_inside": cint(inside), "open_incidents": len(incidents),
			"pending_handovers": guard_ho.count("Pending"), "disputed_handovers": guard_ho.count("Disputed")}
		if any(v for k, v in row.items() if k != "farm"):
			rows.append(row)
		open_incidents += [{"name": i.name, "farm": f, "what": i.nature_of_incident or "Incident",
			"severity": i.severity or "", "status": i.status or ""} for i in incidents]
	rows.sort(key=lambda r: (-r["disputed_handovers"], -r["open_incidents"], r["farm"]))
	return {"farms": rows, "farms_covered": len(farms), "open_incidents": open_incidents[:50]}


def _head_summary_text(s):
	lines = [f"Farms covered: {s['farms_covered']}"]
	for r in s["farms"]:
		bits = []
		if r["open_incidents"]:
			bits.append(f"{r['open_incidents']} open incident(s)")
		if r["disputed_handovers"]:
			bits.append(f"{r['disputed_handovers']} disputed handover(s)")
		if r["pending_handovers"]:
			bits.append(f"{r['pending_handovers']} handover(s) not yet accepted")
		if r["visitors_inside"]:
			bits.append(f"{r['visitors_inside']} visitor(s) inside")
		if r["still_inside"]:
			bits.append(f"{r['still_inside']} staff/others signed in")
		lines.append(f"{r['farm']}: " + ", ".join(bits))
	if s["open_incidents"]:
		lines.append("Open incidents: " + "; ".join(f"{i['name']} {i['what']} at {i['farm']} ({i['status']})"
			for i in s["open_incidents"][:15]))
	return "\n".join(lines)


def _head_equipment(farms):
	"""Items listed for the post "Security Head" in Security Ops Settings."""
	rows = frappe.get_all("Security Post Equipment",
		filters={"parent": "Security Ops Settings", "parenttype": "Security Ops Settings", "farm": ["in", farms or [""]]},
		fields=["post", "item", "qty"], order_by="idx asc")
	out, seen = [], set()
	for r in rows:
		if (r.post or "").strip().lower() != "security head" or r.item in seen:
			continue
		seen.add(r.item)
		out.append({"item": r.item, "expected_qty": cint(r.qty) or 1})
	return out


def _head_candidates(user, farms):
	"""Other Security Heads, those covering the same farms first."""
	from upande_security.api.watchlist import _security_heads

	mine = set(farms)
	out = []
	for u in _security_heads():
		if u == user:
			continue
		theirs = _review_farms(u)
		covers = mine if theirs is None else mine & set(theirs)
		if not covers:
			continue
		out.append({"user": u, "name": _name(u), "shared": len(covers),
			"farms": "All farms" if theirs is None else ", ".join(sorted(theirs)[:6]) + ("..." if len(theirs) > 6 else "")})
	out.sort(key=lambda c: (-c["shared"], c["name"].lower()))
	return out


def _pending_mine(user):
	return frappe.db.get_value(HO, {"outgoing_user": user, "status": "Pending",
		"handed_over_at": [">=", now_datetime() - timedelta(hours=12)]}, "name")


@frappe.whitelist()
def prepare_head_handover():
	"""The Security Head's Hand Over Duty screen, pre-filled."""
	require_feature(FEATURE)
	user = frappe.session.user
	_require_head(user)
	farms = _head_farms(user)
	since = _head_since(user)
	pending = _pending_mine(user)
	return {
		"farms": farms,
		"since": str(since),
		"equipment": _head_equipment(farms),
		"summary": _head_summary(farms, since),
		"candidates": _head_candidates(user, farms),
		"pending": _handover_row(frappe.get_doc(HO, pending), True) if pending else None,
	}


@frappe.whitelist(methods=["POST"])
def submit_head_handover(incoming_user, items=None, notes=None):
	"""A Security Head hands their duty over to another Security Head."""
	require_feature(FEATURE)
	user = frappe.session.user
	_require_head(user)
	if not incoming_user or incoming_user == user or not frappe.db.get_value("User", incoming_user, "enabled") \
			or not _is_head(incoming_user):
		frappe.throw(_("Choose the Security Head taking over."))
	farms = _head_farms(user)
	if not farms:
		frappe.throw(_("You cover no farms, so there is no duty to hand over."))
	if _pending_mine(user):
		frappe.throw(_("Your handover is already waiting. Cancel it first to hand over to someone else."))
	since = _head_since(user)
	summary = _head_summary(farms, since)
	parsed = _parse_items(items)
	h = frappe.get_doc({
		"doctype": HO,
		"handover_type": HEAD_TYPE,
		"status": "Pending",
		"farm": farms[0],
		"farms": "\n".join(farms),
		"post": HEAD_POST,
		"handed_over_at": now_datetime(),
		"outgoing_user": user,
		"outgoing_name": _name(user),
		"incoming_user": incoming_user,
		"incoming_name": _name(incoming_user),
		"notes": (notes or "").strip()[:4000],
		"summary": _head_summary_text(summary),
		"summary_json": json.dumps(summary),
		"shift_start": since,
		"items": parsed,
	})
	h.flags.ignore_links = True
	h.insert(ignore_permissions=True)
	_push(incoming_user, "Security Head handover waiting",
		f"{h.outgoing_name} has handed Security Head duty over to you. Check and accept it.",
		{"type": "shift_handover", "name": h.name})
	_note(incoming_user, f"Security Head handover from {h.outgoing_name} waiting for you", h.summary, h.name)
	return _handover_row(h, True)


@frappe.whitelist(methods=["POST"])
def cancel_handover(name):
	"""The outgoing guard withdraws a handover nobody has taken yet."""
	require_feature(FEATURE)
	h = frappe.get_doc(HO, name)
	if h.outgoing_user != frappe.session.user or h.status != "Pending":
		frappe.throw(_("Only your own handover that is still waiting can be cancelled."))
	h.db_set("status", "Cancelled")
	if h.get("handover_type") != HEAD_TYPE:
		_add_entry(h.outgoing_user, h.farm, h.post, "Handover", f"Handover to {h.incoming_name} cancelled.",
			h.outgoing_shift, handover=h.name)
	return _handover_row(h)


@frappe.whitelist()
def my_handovers():
	"""For the guard's screen: handovers waiting for them to take over, and
	their own recent ones (to see whether the next guard accepted)."""
	require_feature(FEATURE)
	user = frappe.session.user
	since = now_datetime() - timedelta(days=2)
	incoming = frappe.get_all(HO, filters={"incoming_user": user, "status": "Pending", "handed_over_at": [">=", since]},
		pluck="name", order_by="handed_over_at desc")
	mine = frappe.get_all(HO, filters={"outgoing_user": user, "handed_over_at": [">=", since]},
		pluck="name", order_by="handed_over_at desc", limit_page_length=5)
	return {
		"to_take_over": [_handover_row(frappe.get_doc(HO, n), True) for n in incoming],
		"mine": [_handover_row(frappe.get_doc(HO, n)) for n in mine],
	}


@frappe.whitelist()
def get_handover(name):
	require_feature(FEATURE)
	user = frappe.session.user
	h = frappe.get_doc(HO, name)
	party = user in (h.outgoing_user, h.incoming_user)
	reviewer = bool(REVIEW_ROLES & set(frappe.get_roles(user))) and _can_review(user, h.farm)
	if not (party or reviewer):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	return _handover_row(h, True)


def _heads_for(farm):
	from upande_security.api.watchlist import _security_heads

	return [u for u in _security_heads() if _can_review(u, farm)]


@frappe.whitelist(methods=["POST"])
def respond_handover(name, accept, items=None, note=None):
	"""The incoming guard takes the post over (accept) or disputes it. A
	dispute, or any item not received, goes to the farm's Security Heads."""
	require_feature(FEATURE)
	user = frappe.session.user
	h = frappe.get_doc(HO, name)
	if h.incoming_user != user:
		frappe.throw(_("This handover is for {0}.").format(h.incoming_name), frappe.PermissionError)
	if h.status != "Pending":
		frappe.throw(_("This handover was already {0}.").format(h.status.lower()))
	accept = cint(accept) == 1 or accept is True or str(accept).lower() == "true"
	note = (note or "").strip()[:2000]
	got = {}
	if items:
		for i in json.loads(items) if isinstance(items, str) else items:
			got[(i.get("item") or "").strip()] = i
	short = []
	for row in h.items:
		g = got.get(row.item)
		row.received = 1 if (g is None and accept) or (g and g.get("received")) else 0
		if g and g.get("remark"):
			row.remark = (g.get("remark") or "")[:140]
		if not row.received:
			short.append(row.item)
	if not accept and not note:
		frappe.throw(_("Say what is wrong with the handover."))
	h.status = "Accepted" if accept and not short else "Disputed"
	h.responded_at = now_datetime()
	h.response_note = note or (("Not received: " + ", ".join(short)) if short else "")
	h.flags.ignore_links = True
	h.save(ignore_permissions=True)
	if h.get("handover_type") == HEAD_TYPE:
		what = "Security Head duty taken over" if h.status == "Accepted" else "Security Head handover disputed"
		text = f"{what}." + (f" Not received: {', '.join(short)}." if short else "") + (f" {note}" if note else "")
		_push(h.outgoing_user, f"Handover {h.status.lower()}", f"{h.incoming_name}: {text}", {"type": "shift_handover", "name": h.name})
		return _handover_row(h, True)
	shift = _my_shift(user)
	if h.status == "Accepted":
		text = f"Post taken over from {h.outgoing_name}. Everything received." + (f" {note}" if note else "")
	else:
		text = f"Handover from {h.outgoing_name} disputed." + (f" Not received: {', '.join(short)}." if short else "") + (f" {note}" if note else "")
	_add_entry(user, h.farm, h.post, "Takeover", text, shift.name if shift else h.incoming_shift, handover=h.name)
	_push(h.outgoing_user, f"Handover {h.status.lower()}", f"{h.incoming_name}: {text}", {"type": "shift_handover", "name": h.name})
	if h.status == "Disputed":
		for head in _heads_for(h.farm):
			_note(head, f"Disputed handover at {h.post or h.farm}", f"{h.outgoing_name} -> {h.incoming_name}. {h.response_note}", h.name)
			_push(head, "Disputed shift handover", f"{h.post or h.farm}: {h.outgoing_name} -> {h.incoming_name}. {h.response_note}",
				{"type": "shift_handover", "name": h.name})
	return _handover_row(h, True)


@frappe.whitelist()
def handover_board(farm=None, date=None, status=None, limit=100):
	"""Security Heads: handovers at their farms - for a day, or the last 2 days."""
	require_feature(FEATURE)
	user = frappe.session.user
	if not REVIEW_ROLES & set(frappe.get_roles(user)):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	farms = _review_farms(user)
	filters = []
	or_filters = None
	if farm:
		if farms is not None and farm not in farms:
			frappe.throw(_("Not permitted for this farm."), frappe.PermissionError)
		# A Security Head handover covers several farms; it is filed under the first.
		or_filters = [["farm", "=", farm], ["farms", "like", f"%{farm}%"]]
	elif farms is not None:
		if not farms:
			return []
		filters.append(["farm", "in", farms])
	if status:
		filters.append(["status", "=", status])
	if date:
		day = frappe.utils.getdate(date)
		filters.append(["handed_over_at", "between", [f"{day} 00:00:00", f"{day} 23:59:59"]])
	else:
		filters.append(["handed_over_at", ">=", now_datetime() - timedelta(days=2)])
	names = frappe.get_all(HO, filters=filters, or_filters=or_filters, pluck="name", order_by="handed_over_at desc",
		limit_page_length=min(cint(limit) or 100, 300))
	rows = [_handover_row(frappe.get_doc(HO, n)) for n in names]
	if farm:
		rows = [r for r in rows if r.get("farm") == farm or farm in (r.get("farms") or [])]
	return rows


@frappe.whitelist(methods=["POST"])
def review_handover(name, note):
	"""A Security Head settles a disputed handover: what was found and done.
	The guards involved are told, and it goes in the farm's book."""
	require_feature(FEATURE)
	user = frappe.session.user
	h = frappe.get_doc(HO, name)
	if not (REVIEW_ROLES & set(frappe.get_roles(user)) and _can_review(user, h.farm)):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	if h.status != "Disputed":
		frappe.throw(_("Only a disputed handover is reviewed."))
	if h.get("review_note"):
		frappe.throw(_("This handover was already reviewed by {0}.").format(_name(h.reviewed_by)))
	note = (note or "").strip()[:2000]
	if len(note) < 3:
		frappe.throw(_("Say how it was settled."))
	h.reviewed_by = user
	h.reviewed_at = now_datetime()
	h.review_note = note
	h.flags.ignore_links = True
	h.save(ignore_permissions=True)
	_add_entry(user, h.farm, h.post, "Correction", f"Disputed handover {h.outgoing_name} -> {h.incoming_name} reviewed by {_name(user)}: {note}",
		None, handover=h.name)
	for u in {h.outgoing_user, h.incoming_user} - {None, ""}:
		_push(u, "Handover reviewed", f"{_name(user)}: {note}", {"type": "shift_handover", "name": h.name})
	return _handover_row(h, True)


# --- incidents write the book -------------------------------------------------
# An Incident Report is the record of an incident; the book logs it so the
# two never disagree: one entry when it is reported, one when it is resolved
# or closed. Details stay on the report (injuries, names, anonymity); the book
# only says what, how serious, where, and links the report. Never raises into
# the incident's own save.


def _incident_line(doc):
	what = doc.nature_of_incident or "Incident"
	bits = [f"{doc.name}: {what}"]
	if doc.severity:
		bits[0] += f" ({doc.severity})"
	if doc.location:
		bits.append(f"at {doc.location}")
	return " ".join(bits)


def _log_incident(doc, category, details, user):
	from upande_security.api.feature_flags import is_feature_enabled

	if not doc.farm or not is_feature_enabled(FEATURE):
		return
	try:
		shift = _my_shift(user) if user else None
		post = None
		if shift and shift.farm == doc.farm:
			post = shift.block
		_add_entry(None if doc.is_anonymous else user, doc.farm, post or doc.location, category, details[:4000],
			shift.name if shift and shift.farm == doc.farm else None, incident=doc.name)
	except Exception:
		frappe.log_error(title=f"Occurrence Book: could not log {doc.name}")


def on_incident_insert(doc, method=None):
	if frappe.db.exists(OB, {"incident": doc.name, "category": "Incident"}):
		return
	user = doc.reported_by or doc.owner
	who = "anonymous" if doc.is_anonymous else _name(user)
	_log_incident(doc, "Incident", f"Incident reported by {who} - {_incident_line(doc)}.", user)


def on_incident_update(doc, method=None):
	before = doc.get_doc_before_save()
	if not before or before.status == doc.status or doc.status not in ("Resolved", "Closed"):
		return
	user = frappe.session.user
	_log_incident(doc, "Incident", f"{doc.name} {doc.status.lower()} by {_name(user)}.", user)
