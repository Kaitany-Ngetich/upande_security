# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""The security report: the period's patrols (the dashboard's guard
ranking), incidents and watch list, emailed with a PDF attached - on demand
from the Security Dashboard, or on a schedule to the people in Security Ops
Settings' Security Reports table. The guard ranking on its own can also be
downloaded as Excel, CSV or PDF.

Nothing here is tied to one site: farms, companies and people come from the
site's own records, the incident types left out come from Security Ops
Settings (SOS by default), and links point at the site's own URL.

Patrol figures come from patrol_ranking.get_guard_ranking, so the report
says what the dashboard says. Run from the dashboard, everything is limited
to what the sender may see; the scheduled job runs as Administrator and is
narrowed by each subscription's company / farm instead.

The watch list is covert (see watchlist.py): it goes only to recipients
whose login holds Security Head or System Manager - the roles that can open
it in Desk. Everyone else on the same send gets the report without it, and
an address with no login never gets it.
"""

import csv
import datetime
import hashlib
import io
import re

import frappe
from frappe import _

from upande_security.api.patrol_ranking import (
	day_start,
	half_windows,
	get_guard_ranking,
	resolve_period,
	resolve_window,
	security_today,
	window_label,
)
from upande_security.api.security_dashboard import _farms_of_company, hidden_incident_types
from upande_security.utils.visitor_types import DRIVE_IN_MODES

# Who may email the report from the dashboard. Downloading the ranking only
# needs what viewing it needs.
SEND_ROLES = ("System Manager", "Security Head", "Security Manager")
WATCHLIST_ROLES = ("System Manager", "Security Head")
# In the order the report shows them. Each subscription (and each send from
# the dashboard) picks which go out.
SECTIONS = ("exceptions", "visitors", "contractors", "staff", "vehicles", "shifts", "patrols", "coverage", "incidents", "watchlist")
SECTION_LABELS = {
	"exceptions": "Outsourced guard exceptions",
	"visitors": "Visitors",
	"contractors": "Contractors",
	"staff": "Staff movements",
	"vehicles": "Vehicles",
	"shifts": "Shift attendance",
	"patrols": "Patrols",
	"coverage": "Patrol coverage maps",
	"incidents": "Incidents",
	"watchlist": "Watch list",
}
# A subscription row's Covers: the whole security day, or its day or night
# half (day start to +12 h, +12 h to the next day start - 06:00-18:00 and
# 18:00-06:00 by default). Halves are for daily reports only.
HALF_OF_COVERS = {"Day": "day", "Night": "night"}
# Covers "Day and night": two reports a day to the same people - the day
# half at Send At, the night half at Night Report At, each sent once a day.
BOTH_HALVES = "Day and night"
EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
OPEN_STATUSES = ("Open", "In Progress")
SEVERITY_ORDER = ("Critical", "High", "Medium", "Low")
# The most incidents / watch list transactions listed in one email; the
# summary counts always cover all of them.
LIST_LIMIT = 300
# Doctypes a subscription cannot pick as "other records": raw or private
# data (GPS fixes, device tokens, people's messages), and the covert watch
# list, which has its own section that only Security Heads receive.
EXCLUDED_DOCTYPES = {
	"Patrol GPS Log", "Guard Device Token", "Security Conversation", "Security Message",
	"Security Watchlist", "Watchlist Activity", "Security Ops Settings",
}
# Columns that hold no value worth a report cell.
_NO_VALUE_TYPES = {"Table", "Table MultiSelect", "HTML", "Button", "Image", "Attach Image", "Signature",
	"Geolocation", "Code", "Text Editor", "HTML Editor", "Markdown Editor", "JSON", "Password"}

COLUMNS = [
	("farm", "Farm"),
	("rank", "Rank"),
	("name", "Guard"),
	("kind", "Type"),
	("score", "Score"),
	("area_ha", "Area patrolled (ha)"),
	("coverage_pct", "Coverage (%)"),
	("cells", "Grid cells"),
	("distance_km", "Distance (km)"),
	("patrol_hours", "Patrol time (h)"),
	("patrols", "Patrols"),
	("valid_scans", "Valid scans"),
	("scans", "All scans"),
	("shifts", "Shifts"),
	("incidents_scored", "Incidents on shift (scored)"),
	("incidents", "Incidents on shift (all)"),
	("incidents_serious", "Serious incidents"),
]



# --- data ----------------------------------------------------------------------

def _ranking(period=None, from_date=None, to_date=None, farm=None, company=None, half="all", with_cells=False):
	return get_guard_ranking(
		period=period or "this_week", from_date=from_date, to_date=to_date, farm=farm, company=company, half=half,
		with_cells=bool(with_cells),
	)


def _scope_label(farm=None, company=None):
	return farm or company or "All farms"


def _scope_farms(farm=None, company=None):
	"""Farm names the report covers, or None for every farm."""
	if farm:
		return [farm]
	if company:
		return _farms_of_company(company)
	return None


def _user_of(email):
	"""The enabled login behind an address, if any."""
	return frappe.db.get_value("User", {"email": email, "enabled": 1}, "name") or (
		frappe.db.get_value("User", {"name": email, "enabled": 1}, "name"))


def allowed_farms(user):
	"""The farms this login may see, from its User Permissions - their Farm
	rows if any (as Desk applies them), else every farm of their Company
	rows - or None when they are not limited at all."""
	perms = frappe.get_all("User Permission", filters={"user": user, "allow": ["in", ["Company", "Farm"]]},
		fields=["allow", "for_value"])
	farms = {p.for_value for p in perms if p.allow == "Farm"}
	companies = [p.for_value for p in perms if p.allow == "Company"]
	if farms:
		if companies:
			farms &= set(frappe.get_all("Farm", filters={"company": ["in", companies]}, pluck="name"))
		return farms
	if companies:
		return set(frappe.get_all("Farm", filters={"company": ["in", companies]}, pluck="name"))
	return None


def covers(user, farm=None, company=None):
	"""True when a report on farm / company (both blank: every farm) holds
	nothing this login is not allowed to see. An address with no login is
	not limited by anything - who gets what is then the sender's call."""
	if not user:
		return True
	allowed = allowed_farms(user)
	if allowed is None:
		return True
	wanted = _scope_farms(farm, company)
	if wanted is None:
		return False
	return set(wanted) <= allowed and bool(allowed)


def default_scope(user):
	"""(farm, company) to fill in for a limited login whose row left both
	blank: their one farm, else their one company. (None, None) when they
	are not limited, or limited to more than one company."""
	allowed = allowed_farms(user)
	if not allowed:
		return None, None
	if len(allowed) == 1:
		return next(iter(allowed)), None
	companies = {frappe.db.get_value("Farm", f, "company") for f in allowed}
	if len(companies) == 1:
		company = companies.pop()
		if set(_farms_of_company(company)) == allowed:
			return None, company
	return None, None


def _incidents(start, end, farm=None, company=None):
	"""Incidents from start up to end, minus the types left out, as the
	person running the report may see them (get_list)."""
	filters = [["incident_datetime", ">=", str(start)], ["incident_datetime", "<", str(end)]]
	farms = _scope_farms(farm, company)
	if farms is not None:
		filters.append(["farm", "in", farms])
	hidden = hidden_incident_types()
	if hidden:
		filters.append(["nature_of_incident", "not in", hidden])
	rows = frappe.get_list(
		"Incident Report",
		filters=filters,
		fields=["name", "incident_datetime", "farm", "location", "nature_of_incident", "severity",
			"status", "reporter_name", "assigned_to", "description"],
		order_by="incident_datetime desc",
		limit_page_length=0,
	)

	def count(key):
		out = {}
		for r in rows:
			k = r.get(key) or "Not set"
			out[k] = out.get(k, 0) + 1
		return out

	return {
		"rows": rows,
		"total": len(rows),
		"open": sum(1 for r in rows if r.status in OPEN_STATUSES),
		"serious": sum(1 for r in rows if r.severity in ("High", "Critical")),
		"by_type": sorted(count("nature_of_incident").items(), key=lambda x: -x[1]),
		"by_severity": sorted(count("severity").items(),
			key=lambda x: SEVERITY_ORDER.index(x[0]) if x[0] in SEVERITY_ORDER else 9),
		"by_status": count("status"),
		"by_farm": sorted(count("farm").items(), key=lambda x: -x[1]),
		"hidden": list(hidden),
	}


def _watchlist(start, end, farm=None, company=None):
	"""Active watches, the window's transactions by watched people, and the
	watches opened or closed in it. A watch restricted to a company only
	appears in reports for that company (or all farms)."""
	start, end = str(start), str(end)
	report_company = company or (frappe.db.get_value("Farm", farm, "company") if farm else None)
	fields = ["name", "full_name", "person_type", "status", "incident", "restrict_to_company", "reason",
		"added_on", "closed_on", "activity_count", "last_activity_on"]
	entries = frappe.get_all(
		"Security Watchlist",
		filters=[["status", "=", "Active"]],
		or_filters=None,
		fields=fields,
		order_by="added_on desc",
		limit_page_length=0,
	)
	closed = frappe.get_all(
		"Security Watchlist",
		filters=[["status", "=", "Inactive"], ["closed_on", ">=", start], ["closed_on", "<", end]],
		fields=fields,
		order_by="closed_on desc",
		limit_page_length=0,
	)

	def in_scope(e):
		return not report_company or not e.restrict_to_company or e.restrict_to_company == report_company

	entries = [e for e in entries if in_scope(e)]
	closed = [e for e in closed if in_scope(e)]
	act_filters = [["occurred_at", ">=", start], ["occurred_at", "<", end]]
	farms = _scope_farms(farm, company)
	if farms is not None:
		act_filters.append(["farm", "in", farms])
	activity = frappe.get_all(
		"Watchlist Activity",
		filters=act_filters,
		fields=["watchlist", "person", "activity_type", "occurred_at", "matched_on", "farm", "gate",
			"reference_doctype", "reference_name"],
		order_by="occurred_at desc",
		limit_page_length=0,
	)
	keep = {e.name for e in entries} | {e.name for e in closed}
	activity = [a for a in activity if a.watchlist in keep]
	per_entry = {}
	for a in activity:
		per_entry[a.watchlist] = per_entry.get(a.watchlist, 0) + 1
	for e in entries + closed:
		e.period_activity = per_entry.get(e.name, 0)
	return {
		"active": entries,
		"closed": closed,
		"opened": sum(1 for e in entries + closed if e.added_on and start <= str(e.added_on) < end),
		"activity": activity,
	}


def _may_see_watchlist(email):
	"""True when this address belongs to an enabled login holding Security
	Head or System Manager."""
	user = frappe.db.get_value("User", {"email": email, "enabled": 1}, "name") or (
		frappe.db.get_value("User", {"name": email, "enabled": 1}, "name"))
	if not user:
		return False
	return bool(set(WATCHLIST_ROLES) & set(frappe.get_roles(user)))


def _fmt_mins(m):
	m = int(m or 0)
	return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def _hhmm(v):
	return frappe.utils.format_datetime(v, "HH:mm") if v else ""


def _in_farms(expr, farms, params):
	"""SQL fragment limiting `expr` to the report's farms (all when None)."""
	if farms is None:
		return ""
	params["farms"] = tuple(farms) or ("__no_farm__",)
	return f" AND {expr} IN %(farms)s"


# How far back "most regular visitor" looks, from the end of the report.
REGULAR_DAYS = 30


def _department_sql(emp_alias, dep_alias):
	"""JOIN fragment adding the department's own name (Department.name carries
	the company abbreviation: "HR - MO")."""
	return f" LEFT JOIN `tabDepartment` {dep_alias} ON {dep_alias}.name = {emp_alias}.department"


def _visit_scope(farm, company, contractors, params):
	who = "a.custom_visitor_type = 'Contractor'" if contractors else "COALESCE(a.custom_visitor_type, '') <> 'Contractor'"
	return who + _in_farms("COALESCE(NULLIF(a.custom_farmunit, ''), a.custom_meet_with_farm)", _scope_farms(farm, company), params)


def _is_drive_in(r):
	"""Mode of Transport decides: On Foot is a walk-in; Vehicle, Motorcycle
	or Taxi a drive-in."""
	return (r.mode or "") in DRIVE_IN_MODES


def _vehicle_cell(r):
	"""KDW079D · white · +3 passengers (a motorcycle or taxi says so)."""
	parts = [r.plate or ("taxi" if r.mode == "Taxi" else "no plate")]
	if r.mode in ("Motorcycle", "Taxi") and r.plate:
		parts.append(r.mode.lower())
	if r.colour:
		parts.append(r.colour.lower())
	if r.passengers:
		parts.append(f"+{r.passengers} passenger{'' if r.passengers == 1 else 's'}")
	return " · ".join(parts)


def _counted(values):
	"""[(value, count)] most first, then alphabetical."""
	counts = {}
	for v in values:
		counts[v] = counts.get(v, 0) + 1
	return sorted(counts.items(), key=lambda x: (-x[1], x[0]))


def _visit_totals(end, farm, company, contractors):
	"""(visits recorded up to the end of the report, (name, visits) of the
	most regular visitor in the REGULAR_DAYS before it, or None)."""
	params = {"end": str(end), "since": str(frappe.utils.add_days(end, -REGULAR_DAYS))}
	scope = _visit_scope(farm, company, contractors, params)
	total = frappe.db.sql(
		f"""SELECT COUNT(*) FROM `tabAppointment` a
		WHERE {scope} AND a.custom_check_in_time IS NOT NULL AND a.custom_check_in_time < %(end)s""",
		params,
	)[0][0]
	# One person: their ID number, else their phone, else their name.
	top = frappe.db.sql(
		f"""SELECT COALESCE(NULLIF(a.custom_id_number, ''), NULLIF(a.customer_phone_number, ''), a.customer_name) AS person,
			COUNT(*) AS visits, MAX(a.custom_check_in_time) AS latest
		FROM `tabAppointment` a
		WHERE {scope} AND a.custom_check_in_time >= %(since)s AND a.custom_check_in_time < %(end)s
		GROUP BY person HAVING COUNT(*) > 1
		ORDER BY visits DESC, latest DESC LIMIT 1""",
		params,
		as_dict=True,
	)
	regular = None
	if top and top[0].person:
		t = top[0]
		name = frappe.db.sql(
			f"""SELECT a.customer_name FROM `tabAppointment` a
			WHERE {scope} AND a.custom_check_in_time = %(latest)s
			  AND COALESCE(NULLIF(a.custom_id_number, ''), NULLIF(a.customer_phone_number, ''), a.customer_name) = %(person)s
			LIMIT 1""",
			dict(params, latest=t.latest, person=t.person),
		)
		regular = ((name[0][0] if name else t.person) or t.person, t.visits)
	return total, regular


def _visits(start, end, farm=None, company=None, contractors=False):
	"""Visitors (or contractors) checked in during the window at the
	report's farms: figures, visits by type and by department visited,
	walk-ins and drive-ins listed apart, and overstays."""
	params = {"start": str(start), "end": str(end)}
	scope = _visit_scope(farm, company, contractors, params)
	# An Other Visit counts under its own kind (Service Provider, Mechanic...).
	kind = "NULLIF(a.custom_other_visit_type, '')" if frappe.db.has_column("Appointment", "custom_other_visit_type") else "NULL"
	rows = frappe.db.sql(
		f"""
		SELECT a.name, a.customer_name, a.customer_organization,
			COALESCE({kind}, NULLIF(a.custom_visitor_type, ''), 'Visitor') AS visitor_type,
			COALESCE(NULLIF(e.employee_name, ''), NULLIF(a.custom_meet_with_name, ''), a.custom_meet_with) AS host,
			COALESCE(NULLIF(d.department_name, ''), e.department) AS department,
			COALESCE(NULLIF(a.custom_visit_purpose, ''), a.customer_details) AS purpose,
			a.custom_mode_of_transport AS mode, a.custom_vehicles_number_plate AS plate,
			a.custom_vehicles_colour AS colour, a.custom_number_of_passengers AS passengers,
			COALESCE(NULLIF(a.custom_farmunit, ''), a.custom_meet_with_farm) AS farm,
			a.custom_check_in_time AS time_in, a.custom_check_out_time AS time_out, a.workflow_state
		FROM `tabAppointment` a LEFT JOIN `tabEmployee` e ON e.name = a.custom_meet_with{_department_sql("e", "d")}
		WHERE {scope}
		  AND a.custom_check_in_time >= %(start)s AND a.custom_check_in_time < %(end)s
		ORDER BY a.custom_check_in_time
		""",
		params,
		as_dict=True,
	)
	now = frappe.utils.now_datetime()
	out_count, mins, overstays, still_inside = 0, [], [], 0
	many_farms = len({r.farm for r in rows}) > 1
	walk, drive = [], []
	for r in rows:
		inside = not r.time_out and r.workflow_state == "Visitor Checked In"
		still_inside += inside
		if r.time_out:
			out_count += 1
			mins.append(frappe.utils.time_diff_in_seconds(r.time_out, r.time_in) / 60)
		stay = frappe.utils.time_diff_in_seconds(r.time_out or now, r.time_in) / 60
		if inside and stay > 8 * 60:
			overstays.append({"label": f"{r.customer_name} · {r.host or '—'}", "detail": f"{_fmt_mins(stay)} inside"})
		visiting = " · ".join(x for x in (r.department, r.host) if x) or "—"
		out = _hhmm(r.time_out) if r.time_out else ("inside" if inside else "not recorded")
		head = [_hhmm(r.time_in)] + ([r.farm or ""] if many_farms else []) + [r.customer_name or "", r.customer_organization or ""]
		purpose = (r.purpose or "").strip()[:60]
		if _is_drive_in(r):
			drive.append(head + [_vehicle_cell(r), visiting, purpose, out])
		else:
			walk.append(head + [visiting, purpose, out, _fmt_mins(stay)])

	who = "Contractor" if contractors else "Visitor"
	head_cols = [("In", "left")] + ([("Farm", "left")] if many_farms else []) + [(who, "left"), ("Organisation", "left")]
	tables = []
	for title, items, cols in (
		("Walk-in visits", walk, [("Visiting", "left"), ("Purpose", "left"), ("Out", "left"), ("Stay", "right")]),
		("Drive-in visits", drive, [("Vehicle", "left"), ("Visiting", "left"), ("Purpose", "left"), ("Out", "left")]),
	):
		tables.append({"title": title, "columns": head_cols + cols, "rows": items[:LIST_LIMIT],
			"count": len(items), "more": max(0, len(items) - LIST_LIMIT)})

	summaries = []
	if rows:
		if not contractors:
			summaries.append({"title": "Visits by visitor type", "columns": [("Visitor type", "left"), ("Visits", "right")],
				"rows": [list(x) for x in _counted(r.visitor_type for r in rows)]})
		summaries.append({"title": "Visits by department", "columns": [("Department", "left"), ("Visits", "right")],
			"rows": [list(x) for x in _counted(r.department or "No department" for r in rows)]})

	total, regular = _visit_totals(end, farm, company, contractors)
	return {
		"title": SECTION_LABELS["contractors" if contractors else "visitors"],
		"kpis": [
			("Checked in", len(rows), None),
			("Checked out", out_count, None),
			("Still inside", still_inside, None),
			("Average visit", _fmt_mins(sum(mins) / len(mins)) if mins else "—", None),
		],
		"kpis_more": [
			("Walk-in", len(walk), None),
			("Drive-in", len(drive), None),
			("Visits to date", f"{total:,}", None),
			(f"Most regular · {regular[1]} visits in {REGULAR_DAYS} days" if regular else "Most regular visitor",
				regular[0] if regular else "—", None),
		],
		"summaries": summaries,
		"tables": tables,
		"watch": [{"title": "Inside more than 8 hours", "tone": "danger", "rows": overstays}] if overstays else [],
		"empty": "No contractor visits in this period." if contractors else "No visitors in this period.",
	}


def _staff_registered(farm=None, company=None):
	"""Active employees in the report's scope: a farm's by their Farm, a
	company's by their Company."""
	filters = {"status": "Active"}
	if farm:
		if not frappe.get_meta("Employee").has_field("custom_farm"):
			return None
		filters["custom_farm"] = farm
	elif company:
		filters["company"] = company
	return frappe.db.count("Employee", filters)


def _gate_attendance(start, end, farm=None, company=None):
	"""Staff signed in through the gate app where the company marks HR
	Attendance instead of keeping a movement log (Security Ops Settings >
	Staff Gate Mode) - the same shape as the Gate Movement rows."""
	if not frappe.db.has_column("Attendance", "custom_gate_app_entry"):
		return []
	params = {"start": str(start), "end": str(end)}
	farm_sql = _in_farms("a.custom_farm", _scope_farms(farm, company), params)
	has = lambda col: frappe.db.has_column("Attendance", col)
	cat = "a.custom_staff_category" if has("custom_staff_category") else "NULL"
	dept = "a.custom_gate_department" if has("custom_gate_department") else "NULL"
	gate = "a.custom_entry_gate" if has("custom_entry_gate") else "NULL"
	plate = "a.custom_vehicle_number_plate" if has("custom_vehicle_number_plate") else "NULL"
	return frappe.db.sql(
		f"""
		SELECT 'Staff' AS party_type, a.employee, COALESCE(NULLIF(a.employee_name, ''), a.employee) AS who,
			{cat} AS staff_category, COALESCE(NULLIF({dept}, ''), e.department) AS department_id,
			e.employment_type, a.custom_farm AS farm, {gate} AS entry_gate, {plate} AS vehicle_plate,
			a.in_time AS time_in, a.out_time AS time_out
		FROM `tabAttendance` a LEFT JOIN `tabEmployee` e ON e.name = a.employee
		WHERE a.custom_gate_app_entry = 1 AND a.docstatus < 2{farm_sql}
		  AND a.in_time >= %(start)s AND a.in_time < %(end)s
		""",
		params,
		as_dict=True,
	)


def _staff_moves(start, end, farm=None, company=None):
	"""Staff through the gate in the window at the report's farms - Gate
	Movement rows (and drivers or others logged the same way) plus gate-app
	HR Attendance - with each staff member's category (Permanent or Casual)
	and the department they signed in under."""
	from upande_security.api.feature_flags import is_feature_enabled
	from upande_security.utils.staff_category import category_of

	# Permanent / Casual only where the site keeps staff categories.
	categories = is_feature_enabled("feature_staff_categories")
	params = {"start": str(start), "end": str(end)}
	farm_sql = _in_farms("m.farm", _scope_farms(farm, company), params)
	has = lambda col: frappe.db.has_column("Gate Movement", col)
	cat = "m.staff_category" if has("staff_category") else "NULL"
	dept = "m.department" if has("department") else "NULL"
	rows = frappe.db.sql(
		f"""
		SELECT m.party_type, m.employee, COALESCE(NULLIF(m.employee_name, ''), m.employee, m.id_number) AS who,
			{cat} AS staff_category, COALESCE(NULLIF({dept}, ''), e.department) AS department_id,
			e.employment_type, m.farm, m.entry_gate, m.vehicle_plate,
			TIMESTAMP(m.movement_date, m.time_in) AS time_in,
			IF(m.time_out IS NULL, NULL, TIMESTAMP(m.movement_date, m.time_out)) AS time_out
		FROM `tabGate Movement` m LEFT JOIN `tabEmployee` e ON e.name = m.employee
		WHERE m.docstatus < 2{farm_sql}
		  AND TIMESTAMP(m.movement_date, COALESCE(m.time_in, m.time_out)) >= %(start)s
		  AND TIMESTAMP(m.movement_date, COALESCE(m.time_in, m.time_out)) < %(end)s
		""",
		params,
		as_dict=True,
	) + _gate_attendance(start, end, farm, company)
	rows.sort(key=lambda r: str(r.time_in or ""))

	labels = {}
	for d in frappe.get_all("Department", fields=["name", "department_name"], limit_page_length=0):
		labels[d.name] = d.department_name or d.name
	for r in rows:
		# Sign-ins from before categories were kept: the employee's category now.
		if not categories:
			r.staff_category = None
		elif r.party_type == "Staff" and r.employee and not r.staff_category:
			r.staff_category = category_of(r.employment_type, r.employee)
		r.department = labels.get(r.department_id, r.department_id) if r.department_id else ""
		r.kind = r.staff_category if r.party_type == "Staff" and r.staff_category else (r.party_type or "Other")

	by_type = {}
	for r in rows:
		by_type[r.kind] = by_type.get(r.kind, 0) + 1
	still_in = [r for r in rows if r.time_in and not r.time_out]
	registered = _staff_registered(farm, company)

	# Department x category counts for staff, everyone else in Total only.
	dept_rows = {}
	for r in rows:
		d = dept_rows.setdefault(r.department or "No department", [0, 0, 0])
		d[0] += r.kind == "Permanent"
		d[1] += r.kind == "Casual"
		d[2] += 1
	summary = [[k, v[0], v[1], v[2]] for k, v in sorted(dept_rows.items(), key=lambda x: (-x[1][2], x[0]))]
	return {
		"title": SECTION_LABELS["staff"],
		"kpis": [
			("Movements", len(rows), None),
			("People", len({r.who for r in rows}), None),
			("Still inside", len(still_in), None),
			("With a vehicle", sum(1 for r in rows if r.vehicle_plate), None),
		],
		"kpis_more": ([
			("Permanent", by_type.get("Permanent", 0), None),
			("Casual", by_type.get("Casual", 0), None),
		] if categories else []) + ([("Staff registered", f"{registered:,}", None)] if registered is not None else []),
		"breakdown": [("By type", sorted(by_type.items(), key=lambda x: -x[1]))],
		"summaries": [{"title": "Movements by department",
			"columns": [("Department", "left"), ("Permanent", "right"), ("Casual", "right"), ("Total", "right")]
				if categories else [("Department", "left"), ("Movements", "right")],
			"rows": summary if categories else [[r[0], r[3]] for r in summary]}] if rows else [],
		"tables": [{
			"title": "Movements",
			"columns": [("In", "left"), ("Who", "left"), ("Type", "left"), ("Department", "left"), ("Farm / gate", "left"),
				("Out", "left"), ("Vehicle", "left")],
			"rows": [[_hhmm(r.time_in), r.who or "", r.kind, r.department or "",
				" · ".join(x for x in (r.farm, r.entry_gate) if x), _hhmm(r.time_out) or "inside", r.vehicle_plate or ""]
				for r in rows][:LIST_LIMIT],
			"more": max(0, len(rows) - LIST_LIMIT),
		}],
		"watch": [],
		"empty": "No staff gate movements in this period.",
	}


def _trip_km(r):
	"""Distance when both readings are in; else the one reading there is."""
	if r.distance_km is not None and r.entry_mileage:
		return f"{r.distance_km:,.0f}"
	if r.exit_mileage:
		return f"out {r.exit_mileage:,.0f}"
	if r.entry_mileage:
		return f"in {r.entry_mileage:,.0f}"
	return ""


def _vehicles(start, end, farm=None, company=None):
	"""Company vehicles through the gate (Gate Vehicle Verification): exits
	and returns in the window at the report's farms, rejections, and any
	still out."""
	params = {"start": str(start), "end": str(end)}
	farms = _scope_farms(farm, company)
	farm_sql = ""
	if farms is not None:
		params["farms"] = tuple(farms) or ("__no_farm__",)
		farm_sql = " AND (v.from_farm IN %(farms)s OR v.to_farm IN %(farms)s)"
	from upande_security.api.feature_flags import is_feature_enabled

	# Driver and mileage only where the site records vehicle trip details.
	trips = is_feature_enabled("feature_vehicle_trip_details")
	has = lambda col: trips and frappe.db.has_column("Gate Vehicle Verification", col)
	trip = ", ".join(f"v.{c}" if has(c) else f"NULL AS {c}"
		for c in ("driver_name", "exit_mileage", "entry_mileage", "distance_km", "destination"))
	rows = frappe.db.sql(
		f"""
		SELECT v.vehicle_no, v.from_farm, v.to_farm, v.task_description, v.gate_exit_time, v.gate_exit_status,
			v.gate_entry_time, v.gate_entry_status, v.exit_gate, v.entry_gate, {trip}
		FROM `tabGate Vehicle Verification` v
		WHERE ((v.gate_exit_time >= %(start)s AND v.gate_exit_time < %(end)s)
		    OR (v.gate_entry_time >= %(start)s AND v.gate_entry_time < %(end)s)){farm_sql}
		ORDER BY COALESCE(v.gate_exit_time, v.gate_entry_time)
		""",
		params,
		as_dict=True,
	)
	rejected = [r for r in rows if r.gate_exit_status == "Rejected" or r.gate_entry_status == "Rejected"]
	out_now = [r for r in rows if r.gate_exit_time and r.gate_exit_status == "Verified" and not r.gate_entry_time]
	return {
		"title": SECTION_LABELS["vehicles"],
		"kpis": [
			("Exits", sum(1 for r in rows if r.gate_exit_time), None),
			("Returns", sum(1 for r in rows if r.gate_entry_time), None),
			("Still out", len(out_now), "#ba7517" if out_now else None),
			("Rejected", len(rejected), "#a32d2d" if rejected else None),
		] + ([("Distance", f"{sum(r.distance_km or 0 for r in rows):,.0f} km", None)] if trips else []),
		"tables": [{
			"title": "Vehicle movements",
			"columns": [("Vehicle", "left")] + ([("Driver", "left")] if trips else []) + [("Task", "left")]
				+ ([("To", "left")] if trips else []) + [("Out", "left"),
				("Back", "left")] + ([("Km", "right")] if trips else []) + [("Status", "left")],
			"rows": [[r.vehicle_no or ""] + ([r.driver_name or ""] if trips else []) + [(r.task_description or "")[:60]]
				+ ([(r.destination or "")[:40]] if trips else []) + [
				_hhmm(r.gate_exit_time), _hhmm(r.gate_entry_time) or ("still out" if r.gate_exit_time else "")]
				+ ([_trip_km(r)] if trips else []) + ["Rejected" if r in rejected else "Verified"] for r in rows][:LIST_LIMIT],
			"more": max(0, len(rows) - LIST_LIMIT),
		}],
		"watch": [{"title": "Rejected at the gate", "tone": "danger",
			"rows": [{"label": r.vehicle_no or "", "detail": (r.task_description or "")[:80]} for r in rejected]}] if rejected else [],
		"empty": "No company vehicles through the gate in this period.",
	}


def _guard_place(r, cache):
	"""(company, farm) a shift row is listed under: its farm and that farm's
	company; a shift with no farm goes under its guard's farm or company."""
	farm = r.get("farm") or ""
	if not farm and r.get("guard_key"):
		kind, _sep, gid = r["guard_key"].partition("::")
		key = ("guard", r["guard_key"])
		if key not in cache:
			if kind == "employee":
				cache[key] = (frappe.db.get_value("Employee", gid, "company"), None)
			else:
				g = frappe.db.get_value("Security Guard", gid, ["company", "farm"], as_dict=True) or {}
				cache[key] = (g.get("company"), g.get("farm"))
		company, farm = cache[key][0], cache[key][1] or ""
		if company:
			return company, farm or _("No farm")
	if ("farm", farm) not in cache:
		cache[("farm", farm)] = frappe.db.get_value("Farm", farm, "company") if farm else None
	return cache[("farm", farm)] or _("No company"), farm or _("No farm")


def _grouped_table(title, columns, items, farm_headings=True):
	"""A report table whose rows are grouped by company, then farm, each
	group under a heading row ({"group": ..., "level": 1 | 2}). items are
	(source row, cells). Without farm_headings only the companies get a
	heading - for a table with a row per farm."""
	cache = {}
	placed = sorted(((_guard_place(src, cache), cells) for src, cells in items),
		key=lambda x: (x[0][0], x[0][1], [str(c) for c in x[1]]))
	rows, last_company, last_farm = [], None, None
	for (company, farm), cells in placed:
		if company != last_company:
			rows.append({"group": company, "level": 1})
			last_company, last_farm = company, None
		if farm != last_farm and farm_headings:
			rows.append({"group": farm, "level": 2})
			last_farm = farm
		rows.append(cells)
	return {"title": title, "columns": columns, "rows": rows, "count": len(items), "more": 0}


def _guard_exceptions(first, last, farm=None, company=None, window=None):
	"""The daily exceptions report on outsourced (External) guards, from
	the gate biometric punches the Shift Assignments tab reads: per farm,
	shifts expected and how many were missed, late or left early, then who.
	Only shifts that have started count; left early only once a shift has
	ended (send a daily report an hour or two after the night shift ends,
	so its last punches have synced)."""
	from upande_security.api.security_dashboard import BIOMETRIC_GRACE_MIN, _fetch_shifts_tab

	data = _fetch_shifts_tab(first, last, farm=farm, company=company)
	rows = [r for r in data.get("rows") or []
		if r.get("status") != "Cancelled" and r.get("guard_type") == "External Guard" and r.get("start_date")]
	if window:
		a, b = window
		rows = [r for r in rows if a <= frappe.utils.get_datetime(r["start_date"]) < b]
	now = frappe.utils.now_datetime()
	rows = [r for r in rows if frappe.utils.get_datetime(r["start_date"]) <= now]

	def when(r):
		return _hhmm(r["start_date"]) + "-" + _hhmm(r.get("end_date"))

	absent, late, early, punch, no_bio = [], [], [], [], []
	per_farm = {}
	for r in rows:
		bio = r.get("biometric")
		f = per_farm.setdefault(r.get("farm") or "", {"src": r, "expected": 0, "in": 0, "absent": 0, "late": 0, "early": 0, "punch": 0})
		f["expected"] += 1
		if not bio:
			no_bio.append(r)
			continue
		res = bio.get("result")
		if res in ("On time", "Late", "No clock-in"):
			f["in"] += 1
		if res == "Absent":
			absent.append(r)
			f["absent"] += 1
		if res == "Late":
			late.append(r)
			f["late"] += 1
		if bio.get("departure") == "Left early":
			early.append(r)
			f["early"] += 1
		if res == "No clock-in" or bio.get("departure") == "No clock-out":
			punch.append(r)
			f["punch"] += 1

	tables = []
	if per_farm:
		tables.append(_grouped_table("Summary by farm", [("Farm", "left"), ("Shifts expected", "right"), ("Clocked in", "right"),
			("Did not clock in", "right"), ("Late", "right"), ("Left early", "right"), ("Missed a punch", "right")],
			[(f["src"], [name or _("No farm"), f["expected"], f["in"], f["absent"], f["late"], f["early"], f["punch"]])
				for name, f in per_farm.items()], farm_headings=False))
		tables[-1]["red_from"] = 3
	if absent:
		tables.append(_grouped_table("Expected but did not clock in", [("Guard", "left"), ("Shift", "left"), ("Time", "left")],
			[(r, [r.get("guard_name") or "", r.get("shift_type") or "", when(r)]) for r in absent]))
	if late:
		tables.append(_grouped_table("Came late", [("Guard", "left"), ("Shift", "left"), ("Shift start", "left"),
			("Clocked in", "left"), ("Minutes late", "right")],
			[(r, [r.get("guard_name") or "", r.get("shift_type") or "", _hhmm(r["start_date"]),
				_hhmm(r["biometric"].get("clock_in")), r["biometric"].get("late_min") or ""]) for r in late]))
	if early:
		tables.append(_grouped_table("Left early", [("Guard", "left"), ("Shift", "left"), ("Shift end", "left"),
			("Clocked out", "left"), ("Minutes early", "right")],
			[(r, [r.get("guard_name") or "", r.get("shift_type") or "", _hhmm(r.get("end_date")),
				_hhmm(r["biometric"].get("clock_out")), r["biometric"].get("early_min") or ""]) for r in early]))
	if punch:
		tables.append(_grouped_table("Missed a punch", [("Guard", "left"), ("Shift", "left"), ("Time", "left"),
			("Clocked in", "left"), ("Clocked out", "left")],
			[(r, [r.get("guard_name") or "", r.get("shift_type") or "", when(r),
				_hhmm(r["biometric"].get("clock_in")) or "not recorded", _hhmm(r["biometric"].get("clock_out")) or "not recorded"])
				for r in punch]))
	watch = []
	if no_bio:
		watch.append({"title": "No biometric record to check", "tone": "warning",
			"rows": [{"label": r.get("guard_name") or "", "detail": f"{r.get('farm') or 'No farm'} · {r.get('shift_type') or ''} {when(r)}"} for r in no_bio]})
	present = sum(f["in"] for f in per_farm.values())
	return {
		"title": SECTION_LABELS["exceptions"],
		"subtitle": _("Outsourced guards' shifts that started in this period, checked against the gate biometric punches. "
			"Late and left early allow {0} minutes.").format(BIOMETRIC_GRACE_MIN),
		"kpis": [
			("Shifts expected", len(rows), None),
			("Did not clock in", len(absent), "#a32d2d" if absent else None),
			("Came late", len(late), "#a32d2d" if late else None),
			("Left early", len(early), "#a32d2d" if early else None),
		],
		"breakdown": [(_("Clocked in"), [(_("shifts"), f"{present} of {len(rows)}")])] if rows else [],
		"tables": tables,
		"watch": watch,
		"empty": "No outsourced guard shifts in this period.",
	}


def _shift_attendance(first, last, farm=None, company=None, window=None):
	"""Outsourced guards' shifts (Security Guard Shift Assignment, External
	Guard). Internal guards are employees whose attendance HR manages, so
	their shifts are left out here, as in the exceptions section. Who was on
	duty: shifts starting in the security days first to last, checked in
	(biometric where the guard punches one, else the app's shift check-in),
	late, not in, and who was off without cover. `window`
	(start, end) keeps only shifts starting in it - a day or night report;
	off days are dated, not timed, so they go with the day half."""
	from upande_security.api.security_dashboard import _fetch_shifts_tab

	data = _fetch_shifts_tab(first, last, farm=farm, company=company)
	rows = [r for r in data.get("rows") or []
		if r.get("status") != "Cancelled" and r.get("guard_type") == "External Guard"]
	if window:
		a, b = window
		rows = [r for r in rows if r.get("start_date") and a <= frappe.utils.get_datetime(r["start_date"]) < b]
		if (b - a) < datetime.timedelta(hours=13) and a.time() != day_start():
			data["off_days"] = []
	now = frappe.utils.now_datetime()

	def state(r):
		bio = r.get("biometric") or {}
		res = bio.get("result")
		if res in ("On time", "Late", "Absent", "No clock-in"):
			return res
		if r.get("checked_in"):
			return "Checked in"
		start = frappe.utils.get_datetime(r["start_date"]) if r.get("start_date") else None
		return "Not checked in" if start and start <= now else "Upcoming"

	states = [(r, state(r)) for r in rows]
	# A guard who punched out but not in was there: present, as in the
	# exceptions section (which lists them under missed a punch).
	present = [x for x in states if x[1] in ("On time", "Late", "Checked in", "No clock-in")]
	missing = [x for x in states if x[1] in ("Absent", "Not checked in")]
	late = [x for x in states if x[1] == "Late"]
	off = data.get("off_days") or []
	uncovered = [o for o in off if not o.get("covered_by")]

	def row_of(r, st):
		bio = r.get("biometric") or {}
		return [r.get("guard_name") or "", r.get("shift_type") or "",
			_hhmm(r.get("start_date")) + "-" + _hhmm(r.get("end_date")),
			st + (f" {bio.get('late_min')}m" if st == "Late" and bio.get("late_min") else "")]

	cols = [("Guard", "left"), ("Shift", "left"), ("Time", "left"), ("Status", "left")]
	tables = []
	if missing:
		tables.append(_grouped_table("Not checked in", cols, [(r, row_of(r, st)) for r, st in missing]))
	if late:
		tables.append(_grouped_table("Late", cols, [(r, row_of(r, st)) for r, st in late]))
	if off:
		tables.append(_grouped_table("Off", [("Date", "left"), ("Guard", "left"), ("Cover", "left")],
			[(o, [o["date"], o["guard_name"], o.get("covered_by") or "No cover"]) for o in off]))
	return {
		"title": SECTION_LABELS["shifts"],
		"kpis": [
			("Shifts", len(rows), None),
			("Checked in", len(present), "#3b6d11"),
			("Not checked in", len(missing), "#a32d2d" if missing else None),
			("Off · no cover", f"{len(off)} · {len(uncovered)}", "#a32d2d" if uncovered else None),
		],
		"tables": tables,
		"watch": [],
		"empty": "No outsourced guard shifts in this period.",
	}


def parse_doctypes(value):
	"""The doctypes a subscription row picked (one per line or comma), in
	order, without repeats."""
	out = []
	for part in re.split(r"[\n,]+", value or ""):
		dt = part.strip()
		if dt and dt not in out:
			out.append(dt)
	return out


def doctype_problem(dt, user=None):
	"""Why dt cannot be a report section (for this user), or None."""
	if dt in EXCLUDED_DOCTYPES:
		return _("{0} cannot be sent in a report.").format(dt)
	row = frappe.db.get_value("DocType", dt, ["istable", "issingle", "is_virtual"], as_dict=True)
	if not row:
		return _("{0} is not a doctype on this site.").format(dt)
	if row.istable or row.issingle or row.is_virtual:
		return _("{0} has no records of its own to list.").format(dt)
	if user and not frappe.has_permission(dt, "read", user=user):
		return _("{0} cannot read {1}.").format(user, dt)
	return None


@frappe.whitelist()
def report_doctype_options():
	"""For the Choose records to include picker: every doctype on the site
	that can be a report section - not a child table, single or virtual
	doctype, not excluded, readable by the person picking - with its module
	and how a report narrows it to a company or farm (its Farm field, else
	its Company field, else not at all). Upande Security's own come first."""
	if not set(SEND_ROLES) & set(frappe.get_roles()):
		return []
	own = set(frappe.get_all("Module Def", filters={"app_name": "upande_security"}, pluck="name"))
	links = {"Farm": set(), "Company": set()}
	for target in links:
		links[target] |= set(frappe.get_all("DocField", filters={"fieldtype": "Link", "options": target, "parenttype": "DocType"}, pluck="parent"))
		links[target] |= set(frappe.get_all("Custom Field", filters={"fieldtype": "Link", "options": target}, pluck="dt"))
	out = []
	for d in frappe.get_all("DocType", filters={"istable": 0, "issingle": 0, "is_virtual": 0}, fields=["name", "module"]):
		if d.name in EXCLUDED_DOCTYPES or not frappe.has_permission(d.name, "read"):
			continue
		scope = "farm" if d.name in links["Farm"] else ("company" if d.name in links["Company"] else None)
		out.append({"doctype": d.name, "module": d.module, "scope": scope, "own": d.module in own})
	out.sort(key=lambda o: (not o["own"], o["doctype"].lower()))
	return out


def _link_field(meta, target):
	for f in meta.fields:
		if f.fieldtype == "Link" and f.options == target:
			return f.fieldname
	return None


def _cell(v):
	if v is None or v == "":
		return ""
	if isinstance(v, datetime.datetime):
		return frappe.utils.format_datetime(v, "d MMM HH:mm")
	if isinstance(v, datetime.date):
		return frappe.utils.format_date(v, "d MMM yyyy")
	text = " ".join(frappe.utils.strip_html(str(v)).split())
	return text if len(text) <= 80 else text[:77] + "…"


def _doctype_section(dt, start, end, farm=None, company=None):
	"""A report section listing dt's records created in start..end, narrowed
	to the report's farms by the doctype's own Farm (else Company) field.
	Read through get_list, so a report sent from the dashboard holds only
	what the sender may see."""
	meta = frappe.get_meta(dt)
	label = _(dt)
	section = {"title": label, "kpis": [], "tables": [], "watch": [], "empty": f"No {label} records in this period."}
	filters = [["creation", ">=", start], ["creation", "<", end]]
	farms = _scope_farms(farm, company)
	if farms is not None:
		farm_f, company_f = _link_field(meta, "Farm"), _link_field(meta, "Company")
		if farm_f:
			filters.append([farm_f, "in", farms or [""]])
		elif company_f:
			companies = [company] if company else list({frappe.db.get_value("Farm", f, "company") for f in farms})
			filters.append([company_f, "in", companies or [""]])
		else:
			section["empty"] = f"{label} records have no farm or company, so they are left out of a report on {_scope_label(farm, company)}."
			return section
	cols = [f for f in meta.fields if f.in_list_view and f.fieldtype not in _NO_VALUE_TYPES][:5]
	if meta.title_field and meta.title_field not in [f.fieldname for f in cols] and meta.has_field(meta.title_field):
		cols = [meta.get_field(meta.title_field)] + cols[:4]
	total = frappe.get_list(dt, filters=filters, fields=[{"COUNT": "*", "as": "n"}])[0].n
	rows = frappe.get_list(dt, filters=filters, fields=["name", "creation"] + [f.fieldname for f in cols],
		order_by="creation desc", limit_page_length=LIST_LIMIT)
	section["kpis"] = [("Records", total, None)]
	if rows:
		section["tables"] = [{
			"title": label,
			"columns": [("Created", "left"), ("ID", "left")] + [(_(f.label), "left") for f in cols],
			"rows": [[_cell(r.creation), r.name] + [_cell(r.get(f.fieldname)) for f in cols] for r in rows],
			"more": max(0, total - len(rows)),
		}]
	return section


SUMMARY_DAYS = 7


def _daily_area(first, last, farm=None, company=None):
	"""{farm: each day's patrolled hectares added up} - ground walked on
	several days counts each day, as the farm is meant to be covered daily."""
	total = {}
	day = frappe.utils.getdate(first)
	while day <= frappe.utils.getdate(last):
		for f, ha in _day_area(day, farm, company).items():
			total[f] = total.get(f, 0) + ha
		day = frappe.utils.add_days(day, 1)
	return {k: round(v, 2) for k, v in total.items()}


DAY_AREA_TTL = 40 * 24 * 3600


def _day_area(day, farm=None, company=None):
	"""{farm: hectares patrolled} for one security day. A security day runs
	06:00 to 06:00, so it is never a whole cached calendar day and costs a
	full geometry pass; a finished day never changes, so it is worked out
	once and kept (40 days) - each day's report then only adds the newest
	day instead of recomputing the whole week for every subscriber group."""
	day = frappe.utils.getdate(day)
	finished = day < security_today()
	key = f"upande_security:report_day_area:{day}:{farm or ''}:{company or ''}"
	if finished:
		cached = frappe.cache.get_value(key)
		if cached is not None:
			return cached
	area = {f["farm"]: f["covered_ha"] for f in _ranking("custom", str(day), str(day), farm, company).get("farms") or []
		if f.get("covered_ha") is not None}
	if finished:
		frappe.cache.set_value(key, area, expires_in_sec=DAY_AREA_TTL)
	return area


def _week_summary(last, farm=None, company=None):
	"""The patrol summary at the top of the report: the last SUMMARY_DAYS
	security days up to the report's last day, whole days whatever half the
	report covers. Each farm's guards, distance, time, hectares (counted
	once over the week) and incidents."""
	first_w, last_w, start_w, end_w = resolve_window("custom", str(frappe.utils.add_days(last, 1 - SUMMARY_DAYS)), str(last))
	ranking = _ranking("custom", str(first_w), str(last_w), farm, company)
	incidents = dict(_incidents(start_w, end_w, farm, company)["by_farm"])
	# Each day's covered hectares added up: the farm is meant to be covered
	# every day, so over the week the target is its area times the days.
	daily_ha = _daily_area(first_w, last_w, farm, company)
	return {"from_date": str(first_w), "to_date": str(last_w), "start": str(start_w), "end": str(end_w),
		"period_text": window_label(start_w, end_w), "farms": ranking.get("farms") or [], "incidents": incidents,
		"sweep_offset_m": ranking.get("sweep_offset_m"), "days": SUMMARY_DAYS, "daily_ha": daily_ha}


def build_report(first, last, farm=None, company=None, sections=SECTIONS, half="all", doctypes=()):
	"""Everything the report shows for the security days first to last
	(each running from the day start, 06:00 unless changed, to the same time
	next day), worked out once and shared by every recipient of one send.
	half "day" / "night" narrows a one-day report to that half of the day."""
	# An empty list is a report of picked doctypes only; None is every section.
	sections = [s for s in SECTIONS if s in (SECTIONS if sections is None else sections)]
	first, last, start, end = resolve_window("custom", str(first), str(last))
	half = half if half in ("day", "night") and first == last else "all"
	window = None
	if half != "all":
		start, end = half_windows(first, last, start, end, half)[0]
		window = (start, end)
	report = {"from_date": str(first), "to_date": str(last), "start": str(start), "end": str(end),
		"period_text": window_label(start, end), "scope": _scope_label(farm, company), "half": half,
		"doctypes": list(doctypes or []),
		"sections": sections, "brand": _brand(farm, company), "farm": farm, "company": company,
		# A report of the exceptions alone is Robert's daily one: named for it.
		"title": "Guard exceptions report" if sections == ["exceptions"] and not doctypes else "Security report"}
	if half != "all":
		report["period_text"] += " · " + ("day" if half == "day" else "night")
	# The gate and shift sections share one shape (figures, tables, watch
	# lists) and one template block.
	gate = []
	if "exceptions" in sections:
		gate.append(_guard_exceptions(first, last, farm, company, window))
	if "visitors" in sections:
		gate.append(_visits(start, end, farm, company))
	if "contractors" in sections:
		gate.append(_visits(start, end, farm, company, contractors=True))
	if "staff" in sections:
		gate.append(_staff_moves(start, end, farm, company))
	if "vehicles" in sections:
		gate.append(_vehicles(start, end, farm, company))
	if "shifts" in sections:
		gate.append(_shift_attendance(first, last, farm, company, window))
	for dt in doctypes or []:
		if doctype_problem(dt):
			continue
		try:
			gate.append(_doctype_section(dt, start, end, farm, company))
		except Exception:
			frappe.log_error(f"Security report: {dt} section failed")
	report["gate_sections"] = gate
	if "patrols" in sections or "coverage" in sections:
		ranking = _ranking("custom", str(first), str(last), farm, company, half=half, with_cells="coverage" in sections)
		if "patrols" in sections:
			report["ranking"] = {k: v for k, v in ranking.items() if k != "covered_cells"}
		if "coverage" in sections:
			from upande_security.api.coverage_map import farm_coverage_maps

			# The farms in scope that have a usable boundary.
			farms_with_grid = list(ranking.get("covered_cells") or {})
			report["coverage_maps"] = farm_coverage_maps(farms_with_grid, start, end, ranking.get("farms"))
	if "patrols" in sections or "coverage" in sections:
		report["week"] = _week_summary(last, farm, company)
	if "incidents" in sections:
		report["incidents"] = _incidents(start, end, farm, company)
	if "watchlist" in sections:
		report["watchlist"] = _watchlist(start, end, farm, company)
	return report


# --- rendering -----------------------------------------------------------------

def _fmt_hours(h):
	m = int(round((h or 0) * 60))
	return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def _fmt_ha(x):
	if x is None:
		return "—"
	return f"{x:.0f} ha" if x >= 100 else (f"{x:.1f} ha" if x >= 10 else f"{x:.2f} ha")


def _period_text(first, last):
	return str(first) if str(first) == str(last) else f"{first} to {last}"


def _dt(v):
	return frappe.utils.format_datetime(v, "dd MMM yyyy HH:mm") if v else ""


def _brand(farm=None, company=None):
	"""Whose report this is, for its heading: the company of the report's
	scope. A report on every farm spans companies, so it says so."""
	if company:
		return company
	if farm:
		c = frappe.db.get_value("Farm", farm, "company")
		if c:
			return c
	return _("All companies")


NEUTRAL_ACCENT = "#1f1f1c"
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _mix(hex_colour, other, share):
	"""hex_colour moved `share` of the way towards other."""
	a = [int(hex_colour[i:i + 2], 16) for i in (1, 3, 5)]
	b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
	return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(a, b))


def _luminance(hex_colour):
	def ch(c):
		c = c / 255
		return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
	r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
	return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _logo_src(path, for_pdf):
	"""The logo for an <img>: the public URL for email (mail clients block
	inline data), the file itself inlined for the PDF (the PDF renderer
	cannot always reach the site's own URL)."""
	if not path:
		return None
	if not for_pdf:
		return None if path.startswith("/private/") else frappe.utils.get_url(path)
	try:
		import base64
		import mimetypes

		f = frappe.get_doc("File", {"file_url": path})
		mime = mimetypes.guess_type(path)[0] or "image/png"
		return f"data:{mime};base64," + base64.b64encode(f.get_content()).decode()
	except Exception:
		return None


def _theme(report, for_pdf=False):
	"""Each company's report in its own colour: the company's colour (and
	logo) from Security Ops Settings > Badges per Company - the same one its
	badges print in, a farm's own row winning over the company's. A report
	spanning companies stays neutral. Red / green / severity colours are
	never themed, so they read the same in every company's report."""
	farm, company = report.get("farm"), report.get("company")
	if farm and not company:
		company = frappe.db.get_value("Farm", farm, "company")
	accent, logo = NEUTRAL_ACCENT, None
	if company:
		from upande_security.api.badge_branding import get_badge_branding

		b = get_badge_branding(company, farm)
		if b.badge_colour and HEX_RE.match(b.badge_colour):
			accent = b.badge_colour
		logo = b.logo
	dark = _luminance(accent) < 0.4
	return frappe._dict(
		accent=accent,
		soft=_mix(accent, "#ffffff", 0.88),
		on_accent="#ffffff" if dark else "#1f1f1c",
		on_accent_muted=_mix("#ffffff" if dark else "#1f1f1c", accent, 0.3),
		logo=_logo_src(logo, for_pdf),
	)


# Coverage status in the patrol summary, by the share of the farm patrolled.
COVERAGE_STATUS = ((60, "High coverage", "#3b6d11"), (40, "Half covered", "#ba7517"), (0, "Needs attention", "#a32d2d"))


def _coverage_status(pct):
	if pct is None:
		return None
	for floor, label, colour in COVERAGE_STATUS:
		if pct >= floor:
			return frappe._dict(label=label, colour=colour)


def _companies(r, farm_rows=None, incidents=None):
	"""The report's farms grouped by company, companies in alphabetical
	order: [{company, farms: [{farm, guards, distance_km, patrol_hours,
	area_ha, covered_ha, coverage_pct, remaining_ha, status, map}]}]. A farm
	is in it when it has patrols or a coverage map (a farm nobody patrolled
	still has a map, at 0%). Feeds the patrol summary table and the
	company-by-company details."""
	ranking = r.get("ranking") or {}
	if farm_rows is None:
		farm_rows = ranking.get("farms") or []
	else:
		ranking = {"farms": farm_rows}
	maps = {m.farm: m for m in r.get("coverage_maps") or []}
	farms = {}
	for f in farm_rows:
		farms[f["farm"]] = frappe._dict(f)
	for name, m in maps.items():
		if name not in farms:
			none = 0 if ranking else None  # without the Patrols section the guard figures are unknown
			farms[name] = frappe._dict(farm=name, guards=none, distance_km=none, patrol_hours=none, patrols=none,
				area_ha=m.area_ha, covered_ha=m.covered_ha, coverage_pct=m.coverage_pct)
			if incidents is not None and m.covered_ha is not None:
				# Not patrolled all week: nothing covered.
				farms[name].update(covered_ha=0.0, coverage_pct=0.0)
	groups = {}
	for name, f in farms.items():
		f.map = maps.get(name)
		f.incidents = (incidents or {}).get(name, 0)
		if incidents is not None and f.covered_ha is not None and not f.area_ha and f.map:
			f.area_ha = f.map.area_ha
		if f.covered_ha is None and f.map and f.map.covered_ha is not None and incidents is None:
			f.area_ha, f.covered_ha, f.coverage_pct = f.map.area_ha, f.map.covered_ha, f.map.coverage_pct
		f.remaining_ha = max(0, (f.area_ha or 0) - f.covered_ha) if f.covered_ha is not None else None
		f.status = _coverage_status(f.coverage_pct if f.covered_ha is not None else None)
		company = frappe.db.get_value("Farm", name, "company") or _("No company")
		groups.setdefault(company, []).append(f)
	return [
		frappe._dict(company=c, farms=sorted(groups[c], key=lambda f: (-(f.coverage_pct or 0), f.farm)))
		for c in sorted(groups)
	]


def render_html(report, note=None, with_watchlist=False, for_pdf=False):
	"""The report through templates/security_report.html - the email body
	and, through get_pdf, the PDF (for_pdf inlines the logo)."""
	r = frappe._dict(report)
	r.period_text = r.get("period_text") or _period_text(r.from_date, r.to_date)
	if r.get("ranking"):
		by_farm = {}
		for g in r.ranking.get("rows") or []:
			by_farm.setdefault(g["farm"], []).append(frappe._dict(g))
		r.guards_by_farm = by_farm
		r.ranking = frappe._dict(r.ranking, farms=[frappe._dict(f) for f in r.ranking.get("farms") or []])
		measured = [f for f in r.ranking.farms if f.get("covered_ha") is not None]
		r.area_total = frappe._dict(
			covered=sum(f.covered_ha for f in measured), area=sum(f.area_ha or 0 for f in measured)
		) if measured else None
	if r.get("incidents"):
		for i in r.incidents["rows"]:
			text = " ".join(frappe.utils.strip_html(i.description or "").split())
			i.summary = text if len(text) <= 240 else text[:237].rsplit(" ", 1)[0] + "…"
		r.incidents = frappe._dict(r.incidents)
	if r.get("watchlist"):
		r.watchlist = frappe._dict(r.watchlist)
	if r.get("coverage_maps"):
		r.coverage_maps = [frappe._dict(m) for m in r.coverage_maps]
	r.companies = _companies(r)
	if r.get("week"):
		r.week = frappe._dict(r.week)
		r.week_companies = _companies(r, r.week.farms, r.week.incidents)
		days, daily = r.week.get("days") or SUMMARY_DAYS, r.week.get("daily_ha") or {}
		for c in r.week_companies:
			for f in c.farms:
				# Only farms with a boundary have an area to aim for.
				f.expected_ha = f.area_ha * days if f.area_ha and f.covered_ha is not None else None
				f.daily_ha = round(daily.get(f.farm, 0), 2) if f.expected_ha else None
				f.expected_pct = round(100 * f.daily_ha / f.expected_ha, 1) if f.expected_ha else None
	# The at-a-glance hectares match the summary table: every measured farm,
	# an unpatrolled one included.
	measured = [f for c in r.companies for f in c.farms if f.covered_ha is not None]
	if measured:
		r.area_total = frappe._dict(covered=sum(f.covered_ha for f in measured), area=sum(f.area_ha or 0 for f in measured))
	return frappe.render_template(
		"upande_security/templates/security_report.html",
		{
			"r": r,
			"theme": _theme(report, for_pdf),
			"with_watchlist": with_watchlist,
			"note": note,
			"for_pdf": for_pdf,
			"brand": r.get("brand") or _brand(),
			"generated": frappe.utils.format_datetime(frappe.utils.now_datetime(), "dd MMM yyyy HH:mm"),
			"dashboard_url": frappe.utils.get_url("/security-dashboard"),
			"list_limit": LIST_LIMIT,
			"ha": _fmt_ha,
			"hours": _fmt_hours,
			"dt": _dt,
			"pct": lambda x: f"{round((x or 0) * 100)}%",
			"form_url": frappe.utils.get_url_to_form,
		},
	)


def _pdf(html):
	from frappe.utils.pdf import get_pdf

	page = "<!doctype html><html><head><meta charset='utf-8'></head><body style='margin:0'>" + html + "</body></html>"
	return get_pdf(page, {"orientation": "Portrait", "page-size": "A4", "margin-top": "12mm", "margin-bottom": "12mm", "margin-left": "10mm", "margin-right": "10mm"})


def _filename(prefix, first, last, scope):
	slug = re.sub(r"[^A-Za-z0-9]+", "-", scope).strip("-") or "all"
	return f"{prefix}-{slug}-{first}-to-{last}"


# --- downloads -----------------------------------------------------------------

def _table_rows(data):
	"""The ranking as rows for Excel and CSV: header, one row per guard,
	then each farm's total row."""
	out = [[label for _k, label in COLUMNS]]
	by_farm = {}
	for r in data.get("rows") or []:
		by_farm.setdefault(r["farm"], []).append(r)
	for f in data.get("farms") or []:
		for r in by_farm.get(f["farm"], []):
			out.append([r.get(k) for k, _l in COLUMNS])
		out.append([
			f["farm"], "", "Farm total", f"{f['guards']} guards", "",
			f.get("covered_ha"), f.get("coverage_pct"), "",
			f.get("distance_km"), f.get("patrol_hours"), f.get("patrols"),
			f.get("valid_scans"), f.get("scans"), "", "", "", "",
		])
	return out


@frappe.whitelist()
def export_ranking(fmt="xlsx", period=None, from_date=None, to_date=None, farm=None, company=None, half="all"):
	"""Download what the dashboard shows: the guard ranking as Excel, CSV or
	PDF, or ("report") the whole security report as a PDF - its watch list
	included only for a Security Head or System Manager."""
	from frappe.desk.utils import provide_binary_file

	scope = _scope_label(farm, company)
	if fmt == "report":
		first, last = resolve_period(period, from_date, to_date)
		report = build_report(first, last, farm, company)
		html = render_html(report, with_watchlist=bool(set(WATCHLIST_ROLES) & set(frappe.get_roles())), for_pdf=True)
		provide_binary_file(_filename("security-report", first, last, scope), "pdf", _pdf(html))
		return
	data = _ranking(period, from_date, to_date, farm, company, half)
	name = _filename("guard-ranking" + ("-" + half if half in ("day", "night") else ""), data["from_date"], data["to_date"], scope)
	if fmt == "pdf":
		report = {"from_date": data["from_date"], "to_date": data["to_date"], "scope": scope,
			"sections": ["patrols"], "ranking": data, "brand": _brand(farm, company), "farm": farm, "company": company,
			"period_text": data.get("window_label")}
		provide_binary_file(name, "pdf", _pdf(render_html(report, for_pdf=True)))
	elif fmt == "csv":
		buf = io.StringIO()
		csv.writer(buf).writerows(_table_rows(data))
		provide_binary_file(name, "csv", buf.getvalue().encode("utf-8-sig"))
	else:
		from frappe.utils.xlsxutils import make_xlsx

		provide_binary_file(name, "xlsx", make_xlsx(_table_rows(data), "Guard ranking").getvalue())


# --- sending -------------------------------------------------------------------

def _clean_emails(recipients):
	if isinstance(recipients, str):
		try:
			parsed = frappe.parse_json(recipients)
			recipients = parsed if isinstance(parsed, list) else recipients
		except Exception:
			pass
	if isinstance(recipients, str):
		recipients = re.split(r"[,;\s]+", recipients)
	out, seen = [], set()
	for e in recipients or []:
		e = (e or "").strip()
		if e and e.lower() not in seen:
			if not EMAIL_RE.match(e):
				frappe.throw(_("{0} is not a valid email address.").format(frappe.bold(e)))
			seen.add(e.lower())
			out.append(e)
	return out


def _clean_sections(sections):
	if isinstance(sections, str):
		try:
			sections = frappe.parse_json(sections)
		except Exception:
			sections = sections.split(",")
	out = [s for s in SECTIONS if s in (sections or [])]
	return out or list(SECTIONS)


def deliver(recipients, report, note=None):
	"""Email the report. Recipients who may see the watch list get it;
	the rest get the same report without it, in a separate email so it
	never reaches them even as a Cc."""
	with_wl = "watchlist" in report["sections"]
	groups = {True: [], False: []}
	for e in recipients:
		groups[with_wl and _may_see_watchlist(e)].append(e)
	subject = f"{report.get('title') or 'Security report'} · {report['scope']} · {report.get('period_text') or _period_text(report['from_date'], report['to_date'])}"
	fname = _filename("security-report", report["from_date"], report["to_date"], report["scope"]) + ".pdf"
	for show_wl, people in groups.items():
		if not people:
			continue
		html = render_html(report, note, with_watchlist=show_wl)
		pdf = _pdf(render_html(report, note, with_watchlist=show_wl, for_pdf=True))
		frappe.sendmail(
			recipients=people,
			subject=subject,
			message=html,
			attachments=[{"fname": fname, "fcontent": pdf}],
			now=False,
		)


@frappe.whitelist(methods=["POST"])
def send_report(recipients, period=None, from_date=None, to_date=None, farm=None, company=None,
		sections=None, note=None):
	"""The dashboard's Send report button: email the security report for the
	period and scope on screen. Built in the background (a month of patrols
	and the PDF can take a while)."""
	if not set(SEND_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Only a Security Head or Security Manager can send the report."), frappe.PermissionError)
	emails = _clean_emails(recipients)
	if not emails:
		frappe.throw(_("Add at least one email address."))
	if len(emails) > 50:
		frappe.throw(_("Send to 50 people at most at a time."))
	outside = [e for e in emails if not covers(_user_of(e), farm, company)]
	if outside:
		frappe.throw(_("{0} cannot see everything in a report on {1}. Pick a narrower company or farm, or leave them out.").format(
			", ".join(outside), frappe.bold(_scope_label(farm, company))))
	sections = _clean_sections(sections)
	# Only someone who can read the watch list can send it.
	if "watchlist" in sections and not frappe.has_permission("Security Watchlist", ptype="read"):
		sections = [s for s in sections if s != "watchlist"]
	if {"patrols", "coverage"} & set(sections) and not frappe.has_permission("Patrol GPS Log", ptype="read"):
		frappe.throw(_("You do not have permission to view Patrol GPS Logs."), frappe.PermissionError)
	first, last = resolve_period(period, from_date, to_date)
	if frappe.utils.date_diff(last, first) > 92:
		frappe.throw(_("Pick a period of three months or less."))
	frappe.enqueue(
		"upande_security.api.security_report._send_now",
		queue="long",
		timeout=1500,
		recipients=emails,
		first=str(first),
		last=str(last),
		farm=farm or None,
		company=company or None,
		sections=sections,
		note=(note or "").strip()[:1000] or None,
	)
	return {"queued": True, "recipients": emails, "sections": sections}


def _send_now(recipients, first, last, farm=None, company=None, sections=SECTIONS, note=None):
	"""Background half of send_report - runs as the sender, so it holds
	only what they can see."""
	try:
		report = build_report(first, last, farm, company, sections)
		sender = frappe.utils.get_fullname(frappe.session.user)
		note = f"{note}\n\n— {sender}" if note else f"Sent by {sender} from the Security Dashboard."
		deliver(recipients, report, note)
	except Exception:
		frappe.log_error("Security report send failed")
		raise


@frappe.whitelist()
def report_recipient_options():
	"""For the Send report dialog: suggested people (the subscription list
	and everyone with a security role, marking who would get the watch
	list) and the incident types the report leaves out."""
	if not set(SEND_ROLES) & set(frappe.get_roles()):
		return {"people": [], "hidden_incident_types": []}
	people = {}
	for row in frappe.get_all(
		"Security Report Subscription", fields=["user", "email"], filters={"parenttype": "Security Ops Settings"}
	):
		if row.email:
			people[row.email.lower()] = {"email": row.email,
				"name": frappe.utils.get_fullname(row.user) if row.user else row.email}
	users = frappe.get_all(
		"Has Role",
		filters={"parenttype": "User", "role": ["in", ["Security Head", "Security Manager", "Security Supervisor"]]},
		pluck="parent",
		distinct=True,
	)
	for u in frappe.get_all("User", filters={"name": ["in", users or ["__none__"]], "enabled": 1},
			fields=["name", "full_name", "email"]):
		if u.email and u.email.lower() not in people:
			people[u.email.lower()] = {"email": u.email, "name": u.full_name or u.email}
	for p in people.values():
		p["watchlist"] = _may_see_watchlist(p["email"])
	return {
		"people": sorted(people.values(), key=lambda p: (p["name"] or "").lower()),
		"hidden_incident_types": list(hidden_incident_types()),
	}


# --- schedule --------------------------------------------------------------------

def _row_half(row):
	"""'day' / 'night' for a daily row covering half the security day, else 'all'."""
	if row.get("frequency") == "Daily":
		return HALF_OF_COVERS.get(row.get("covers") or "", "all")
	return "all"


def _row_jobs(row):
	"""The reports one subscription row sends: [{row, half, send_at,
	last_field}] - one, or two for a daily Day and night row (day half at
	Send At, night half at Night Report At), each with its own once-a-day
	marker."""
	if row.get("frequency") == "Daily" and row.get("covers") == BOTH_HALVES:
		return [
			frappe._dict(row=row, half="day", send_at=_time_or(row.send_at, DAY_REPORT_AT), last_field="last_sent_on"),
			frappe._dict(row=row, half="night", send_at=_time_or(row.get("night_send_at"), NIGHT_REPORT_AT),
				last_field="last_night_sent_on"),
		]
	return [frappe._dict(row=row, half=_row_half(row), send_at=_send_at(row), last_field="last_sent_on")]


def _due_period(row, today, now=None, half=None):
	"""(first, last) when this subscription is due today, else None.
	Daily: yesterday; Weekly: last week, on the chosen weekday; Monthly:
	last month, on the 1st. A daily Day row: the latest day half that has
	ended (today's from the half's end, 18:00 by default, else yesterday's);
	a daily Night row: the night that ended at this morning's day start."""
	if row.frequency == "Daily":
		y = frappe.utils.add_days(today, -1)
		if (half or _row_half(row)) == "day":
			now = now or frappe.utils.now_datetime()
			day_end = datetime.datetime.combine(today, day_start()) + datetime.timedelta(hours=12)
			return (today, today) if now >= day_end else (y, y)
		return y, y
	if row.frequency == "Weekly":
		if WEEKDAYS[today.weekday()] != (row.send_on or "Monday"):
			return None
		monday = frappe.utils.add_days(today, -today.weekday())
		return frappe.utils.add_days(monday, -7), frappe.utils.add_days(monday, -1)
	if row.frequency == "Monthly":
		if today.day != 1:
			return None
		last = frappe.utils.add_days(today, -1)
		return last.replace(day=1), last
	return None


def _row_sections(row):
	return tuple(sec for sec in SECTIONS if row.get("include_" + sec))


def _group_rows(jobs):
	"""{(farm, company, sections, half, doctypes): jobs} - jobs (see
	_row_jobs) asking for the same report share one build."""
	groups = {}
	for j in jobs:
		r = j.row
		sections = _row_sections(r)
		doctypes = tuple(parse_doctypes(r.get("doctypes")))
		if sections or doctypes:
			key = (r.farm or "", "" if r.farm else (r.company or ""), sections, j.half, doctypes)
			groups.setdefault(key, []).append(j)
	return groups


def _still_allowed(r):
	"""Access may have changed since the row was saved."""
	if covers(r.user or _user_of(r.email), r.farm, r.company):
		return True
	frappe.log_error(f"Security report not sent to {r.email}",
		f"{r.email} can no longer see everything in a report on {_scope_label(r.farm, r.company)}. "
		"Fix the row in Security Ops Settings > Security Reports.")
	return False


def _send_group(first, last, farm, company, sections, members, note, half="all", doctypes=()):
	report = build_report(first, last, farm or None, company or None, sections, half, doctypes)
	deliver(_clean_emails([m.row.email for m in members]), report, note)


DEFAULT_SEND_AT = datetime.time(7, 0)
DAY_REPORT_AT = datetime.time(18, 0)
NIGHT_REPORT_AT = datetime.time(6, 0)


def _time_or(value, default):
	try:
		return frappe.utils.get_time(value) if value else default
	except Exception:
		return default


def _send_at(row):
	return _time_or(row.send_at, DEFAULT_SEND_AT)


def send_scheduled_reports():
	"""Every 15 minutes (hooks cron): email each subscription whose Send At
	time has passed today and that has not gone out today. Daily covers the
	last finished security day; weekly and monthly the last finished week or
	month. Rows asking for the same report share one build and one email per
	audience; last_sent_on keeps it to once a day."""
	now = frappe.utils.now_datetime()
	today = now.date()
	# The security day it is now: a Send At before the day start (05:00)
	# reports on the day before the one still running.
	sec_today = security_today(now)
	settings = frappe.get_single("Security Ops Settings")
	rows = [r for r in (settings.get("security_report_subscriptions") or []) if r.enabled and r.email]
	due_rows = {}
	for r in rows:
		if not _still_allowed(r):
			continue
		for j in _row_jobs(r):
			last = r.get(j.last_field)
			if last and frappe.utils.getdate(last) == today:
				continue
			if now.time() < j.send_at:
				continue
			due = _due_period(r, sec_today, now, j.half)
			if due:
				due_rows.setdefault(due, []).append(j)
	# Each group is built and sent in its own long-queue job: one report can
	# take minutes (a week of patrol geometry), and in this 15-minute cron's
	# own job a few of them ran past the worker's 300 s limit - the job was
	# killed, nothing was marked sent, and every run after failed the same
	# way. The job id keeps a group from being queued again while it runs.
	for due, members_due in due_rows.items():
		first, last = due
		for (farm, company, sections, half, doctypes), members in _group_rows(members_due).items():
			freq = {m.row.frequency.lower() for m in members}
			kind = {"day": " day", "night": " night"}.get(half, "")
			key = "|".join([str(first), str(last), farm, company, ",".join(sections), half, ",".join(doctypes)])
			frappe.enqueue("upande_security.api.security_report._send_scheduled_group", queue="long",
				timeout=GROUP_TIMEOUT, job_id=f"security-report:{hashlib.sha1(key.encode()).hexdigest()[:16]}", deduplicate=True,
				first=str(first), last=str(last), farm=farm, company=company, sections=list(sections), half=half,
				doctypes=list(doctypes), members=[[m.row.name, m.last_field, m.row.email] for m in members],
				note=f"Your {' / '.join(sorted(freq))}{kind} security report.", today=str(today))


GROUP_TIMEOUT = 1500


def _send_scheduled_group(first, last, farm, company, sections, half, doctypes, members, note, today):
	"""One subscriber group's scheduled report (see send_scheduled_reports):
	build, email, then mark each member's row sent for today."""
	rows = [frappe._dict(row=frappe._dict(name=n, email=e), last_field=f) for n, f, e in members]
	# Sent already (an earlier run of this job finished)? Then nothing to do.
	if all(str(frappe.db.get_value("Security Report Subscription", m.row.name, m.last_field) or "") == today
			for m in rows):
		return
	try:
		_send_group(frappe.utils.getdate(first), frappe.utils.getdate(last), farm, company, tuple(sections), rows,
			note, half, tuple(doctypes))
		for m in rows:
			frappe.db.set_value("Security Report Subscription", m.row.name, m.last_field, today, update_modified=False)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(f"Security report for {_scope_label(farm, company)} failed")


@frappe.whitelist(methods=["POST"])
def send_to_subscribers_now(day=None):
	"""Email every enabled subscriber now, whatever their frequency, the
	report for one security day (default: the last full one - yesterday
	06:00 to today 06:00). Does not touch their schedule. For a Security
	Head or System Manager; built in the background."""
	if not set(WATCHLIST_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Only a Security Head or System Manager can send to every subscriber."), frappe.PermissionError)
	day = frappe.utils.getdate(day) if day else frappe.utils.add_days(security_today(), -1)
	if day >= security_today():
		frappe.throw(_("Pick a security day that has ended."))
	frappe.enqueue("upande_security.api.security_report._send_to_subscribers", queue="long", timeout=3000,
		day=str(day))
	return {"queued": True, "day": str(day)}


def _send_to_subscribers(day):
	settings = frappe.get_single("Security Ops Settings")
	rows = [r for r in (settings.get("security_report_subscriptions") or [])
		if r.enabled and r.email and _still_allowed(r)]
	jobs = [j for r in rows for j in _row_jobs(r)]
	for (farm, company, sections, half, doctypes), members in _group_rows(jobs).items():
		try:
			_send_group(day, day, farm, company, sections, members, "Your security report.", half, doctypes)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(f"Security report for {_scope_label(farm, company)} failed")


# --- dashboard schedule card -------------------------------------------------------
# The Security Dashboard's "Schedule delivery" card used to keep its schedules in
# the browser tab (setTimeout / setInterval): nothing went out unless that tab
# stayed open, a refresh lost them all, and two tabs sent twice. It now reads and
# writes Security Report Subscription rows on Security Ops Settings, the same rows
# send_scheduled_reports (cron, every 15 min) already delivers - and the same
# validation keeps each row inside its recipient's own farm / company access.

SCHEDULE_FREQUENCIES = ("Daily", "Weekly", "Monthly")


def _require_send_role():
	if not set(SEND_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Only a Security Head, Security Manager or System Manager can schedule reports."),
			frappe.PermissionError)


def _schedule_row(r):
	return {
		"name": r.name,
		"email": r.email,
		"recipient": frappe.utils.get_fullname(r.user) if r.user else r.email,
		"frequency": r.frequency,
		"send_on": r.send_on if r.frequency == "Weekly" else None,
		"send_at": frappe.utils.get_time(r.send_at).strftime("%H:%M") if r.send_at else "",
		"farm": r.farm,
		"company": r.company,
		"scope": _scope_label(r.farm, r.company),
		"enabled": bool(r.enabled),
		"last_sent_on": str(r.last_sent_on) if r.last_sent_on else None,
	}


@frappe.whitelist()
def list_report_schedules():
	"""Every scheduled security report (Security Ops Settings > Security Reports)."""
	_require_send_role()
	settings = frappe.get_single("Security Ops Settings")
	return [_schedule_row(r) for r in settings.get("security_report_subscriptions") or []]


@frappe.whitelist(methods=["POST"])
def add_report_schedule(recipients, frequency, send_at, send_on=None, farm=None, company=None):
	"""Schedule the report for each recipient email. A recipient who already has
	the same frequency, weekday and scope keeps one row, with the new time."""
	_require_send_role()
	recipients = frappe.parse_json(recipients) if isinstance(recipients, str) else recipients
	emails = []
	for r in recipients or []:
		email = (r.get("email") if isinstance(r, dict) else r) or ""
		email = email.strip()
		if email and email.lower() not in {e.lower() for e in emails}:
			emails.append(email)
	if not emails:
		frappe.throw(_("Add at least one recipient."))
	invalid = [e for e in emails if not frappe.utils.validate_email_address(e)]
	if invalid:
		frappe.throw(_("Not a valid email address: {0}").format(", ".join(invalid)))
	if frequency not in SCHEDULE_FREQUENCIES:
		frappe.throw(_("Frequency must be Daily, Weekly or Monthly."))
	if frequency == "Weekly" and send_on not in WEEKDAYS:
		frappe.throw(_("Pick the weekday a weekly report goes out on."))
	try:
		send_at = frappe.utils.get_time(send_at).strftime("%H:%M:00")
	except Exception:
		frappe.throw(_("Pick the time the report goes out."))
	send_on = send_on if frequency == "Weekly" else None
	farm = farm or None
	company = None if farm else (company or None)

	settings = frappe.get_single("Security Ops Settings")
	for email in emails:
		settings.append("security_report_subscriptions", {
			"user": _user_of(email),
			"email": email,
			"enabled": 1,
			"frequency": frequency,
			"send_on": send_on or "Monday",
			"send_at": send_at,
			"farm": farm,
			"company": company,
		})
	# The role check above stands in for write access on the settings single;
	# validate() still refuses any row reaching past its recipient's access.
	settings.save(ignore_permissions=True)

	# Saving fills a blank scope (validate's default_scope, the site's default
	# Company), so duplicates are judged on what was stored. The same person,
	# frequency, weekday and scope keeps its original row - and with it
	# last_sent_on, so today's report is not sent twice - at the new time.
	def key(r):
		return ((r.email or "").lower(), r.frequency, r.send_on if r.frequency == "Weekly" else None,
			r.farm or None, None if r.farm else (r.company or None))

	first = {}
	keep = []
	for r in settings.security_report_subscriptions:
		k = key(r)
		if k in first:
			first[k].send_at = r.send_at
			first[k].enabled = 1
		else:
			first[k] = r
			keep.append(r)
	if len(keep) != len(settings.security_report_subscriptions):
		settings.set("security_report_subscriptions", keep)
		settings.save(ignore_permissions=True)
	return list_report_schedules()


@frappe.whitelist(methods=["POST"])
def remove_report_schedule(name):
	"""Stop one scheduled report (deletes its Security Reports row)."""
	_require_send_role()
	settings = frappe.get_single("Security Ops Settings")
	rows = settings.get("security_report_subscriptions") or []
	keep = [r for r in rows if r.name != name]
	if len(keep) == len(rows):
		frappe.throw(_("That scheduled report no longer exists."))
	settings.set("security_report_subscriptions", keep)
	settings.save(ignore_permissions=True)
	return list_report_schedules()
