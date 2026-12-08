"""A guard's farm follows the roster.

A guard's login is held to one farm by a Farm User Permission (and the farm's
Company), and the Security Guard record names that farm too. When a Security
Head rosters the guard at another farm, everything the guard then records
there - gate movements, patrols, incidents - is refused by that User
Permission. So the farm on the record and on the login is moved to the farm
of the shift the guard is on, or about to start: when a shift is saved, and
every 15 minutes so a shift planned ahead takes over as it comes up.

Only External Guards (Security Guard records) are moved; Internal Guards'
farms belong to HR's Employee record. A login that is also a Security Head or
System Manager is left alone - those cover several farms on purpose.
"""

import datetime

import frappe
from frappe.utils import add_days, getdate, now_datetime

from upande_security.upande_security.doctype.security_guard_shift_assignment.security_guard_shift_assignment import (
	combine_date_time,
)

SHIFT = "Security Guard Shift Assignment"
# How long before a shift starts the guard is moved to its farm, so they can
# sign in and record on arrival.
LEAD = datetime.timedelta(hours=3)
MULTI_FARM_ROLES = {"Security Head", "System Manager", "Administrator"}


def _shift_windows(guards, now):
	"""{guard: [(start, end, farm, shift name)]} for shifts around now."""
	today = getdate(now)
	rows = frappe.get_all(
		SHIFT,
		filters={
			"external_guard": ["in", list(guards)],
			"status": ["!=", "Cancelled"],
			"farm": ["is", "set"],
			"start_date": ["between", [add_days(today, -1), add_days(today, 1)]],
		},
		fields=["name", "external_guard", "farm", "start_date", "start_time", "end_date", "end_time"],
		limit_page_length=0,
	)
	out = {}
	for r in rows:
		start = combine_date_time(r.start_date, r.start_time)
		end = combine_date_time(r.end_date or r.start_date, r.end_time)
		if not start or not end:
			continue
		if end <= start:  # night shift saved with one date
			end += datetime.timedelta(days=1)
		out.setdefault(r.external_guard, []).append((start, end, r.farm, r.name))
	return out


def _posting(windows, now):
	"""(farm, shift) the guard should be at now: the shift they are on, else
	the next one starting within LEAD. None when neither."""
	current = [w for w in windows if w[0] <= now <= w[1]]
	if current:
		return max(current)[2:]
	upcoming = [w for w in windows if now < w[0] <= now + LEAD]
	if upcoming:
		return min(upcoming)[2:]
	return None


def _set_permissions(user, allow, value):
	"""Leave the user with exactly one User Permission of this kind: value. A
	login with none of this kind isn't held to one, so nothing is refused and
	nothing is added."""
	existing = frappe.get_all(
		"User Permission", filters={"user": user, "allow": allow}, fields=["name", "for_value"]
	)
	if not existing or [e.for_value for e in existing] == [value]:
		return False
	for e in existing:
		if e.for_value != value:
			frappe.delete_doc("User Permission", e.name, ignore_permissions=True)
	if value not in {e.for_value for e in existing}:
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": allow, "for_value": value, "apply_to_all_doctypes": 1}
		).insert(ignore_permissions=True)
	return True


def _move_guard(guard, farm, shift):
	g = frappe.db.get_value("Security Guard", guard, ["name", "farm", "company", "user", "status"], as_dict=True)
	if not g or g.status in ("Left", "Inactive"):
		return False
	company = frappe.db.get_value("Farm", farm, "company") or g.company
	moved = False
	if g.farm != farm or g.company != company:
		frappe.db.set_value("Security Guard", guard, {"farm": farm, "company": company})
		frappe.get_doc("Security Guard", guard).add_comment(
			"Info", "Farm changed from {0} to {1} to match shift {2}.".format(g.farm or "-", farm, shift)
		)
		moved = True
	if g.user and frappe.db.get_value("User", g.user, "enabled"):
		if not MULTI_FARM_ROLES.intersection(frappe.get_roles(g.user)):
			changed = _set_permissions(g.user, "Farm", farm)
			changed = _set_permissions(g.user, "Company", company) or changed
			if changed:
				frappe.clear_cache(user=g.user)
				moved = True
	return moved


def sync_guard(guard, now=None):
	now = now or now_datetime()
	posting = _posting(_shift_windows([guard], now).get(guard, []), now)
	return _move_guard(guard, *posting) if posting else False


def on_shift_update(doc, method=None):
	"""Security Guard Shift Assignment on_update: a shift saved for now or the
	next few hours moves the guard straight away."""
	if doc.external_guard:
		sync_guard(doc.external_guard)


def sync_all_guards():
	"""Every 15 minutes: move each rostered guard to their shift's farm."""
	now = now_datetime()
	guards = frappe.get_all(
		SHIFT,
		filters={
			"external_guard": ["is", "set"],
			"status": ["!=", "Cancelled"],
			"start_date": ["between", [add_days(getdate(now), -1), add_days(getdate(now), 1)]],
		},
		pluck="external_guard",
		distinct=True,
		limit_page_length=0,
	)
	if not guards:
		return {"moved": 0}
	windows = _shift_windows(set(guards), now)
	moved = 0
	for guard, ws in windows.items():
		posting = _posting(ws, now)
		if not posting:
			continue
		try:
			if _move_guard(guard, *posting):
				moved += 1
				frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="Guard farm sync failed: " + guard)
	return {"moved": moved}
