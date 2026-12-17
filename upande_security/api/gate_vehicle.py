# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Gate-side lookup and verification for company vehicle/tractor tasks —
replaces the old Tractor Daily Task gate flow (create_gate_timesheet /
submit_gate_timesheet / mark_vehicle_task_completed), which was built
against custom_gate_entry_time / custom_gate_exit_time / custom_gate_status
/ custom_completion_note fields that were never actually added to Tractor
Daily Task. That's the root cause "the vehicles feature in the mobile app"
has never worked.

Mirrors api/gate_dispatch.py's architecture closely — config-driven via
Security Ops Settings' `vehicle_task_sources` child table (Vehicle Task
Source), read-only against the source, a dedicated audit-trail doctype
(Gate Vehicle Verification) rather than writing back to the source. Only
scoped down (no per-item content checks, no bulk/related-by-vehicle
grouping) — these are internal company vehicles, not external trucks
carrying goods under someone else's paperwork, so none of that
goods-shipment machinery applies here.

One Gate Vehicle Verification record per LEG of a trip, not per single
gate event: the exiting guard's scan CREATES the record (from_farm, exit
time/verifier/status); the entering guard's later scan at a DIFFERENT
gate — possibly hours later, possibly a different farm than anyone
expected, always a different login — finds that same open record (exit
recorded, entry still blank) and COMPLETES it (to_farm, entry time/
verifier/status), rather than creating a second record. A vehicle's full
round trip (Farm A -> Farm B -> back to Farm A) is therefore exactly two
records, each showing its own departure and arrival side by side.

WHAT THE GUARD CAN SCAN (two kinds of reference, either works):
- An Asset's QR label (the "Asset QR Label" print format encodes
  https://<site>/app/asset/<name>). Every vehicle and machine is an Asset,
  but not every one leaving a farm has a task. The asset's open task is
  looked up in the configured sources (via the source's Link-to-Asset
  field, e.g. Tractor Task.tractor); with none, the movement is still
  logged against the Asset itself, marked "No task assigned".
- A task's own reference (its name, its QR URL, or the source's configured
  Reference Field).
- The vehicle's number plate, typed or read: the Asset whose Asset Name is
  that plate (spaces, dashes and case ignored), then its open task.
When an Asset is known, legs are keyed on it, so a vehicle that left on a
task scan can come back on an asset-label scan and still close its leg.

This is the gate's MOVEMENT log. Patrol sightings of assets (is it still
there?) go to Asset Scan Log via security_api.scan_asset instead - the two
are separate on purpose: one records a vehicle crossing a gate, the other
records an asset seen in place.

from_farm/to_farm are resolved from the CALLING GUARD's own company/farm
(same resolution order as get_security_head_contact.py / issue_visitor_
badge.py: Employee linked to this login first, then Security Guard
matched by full name) — never from the source document's own farm field,
which only describes the task's "home" farm and would be identical
regardless of which gate is actually doing the check."""

import urllib.parse

import frappe

from upande_security.api.guard_lookup import guard_filters
from frappe import _

from upande_security.api.feature_flags import is_feature_enabled, require_feature
from upande_security.api.gate_movement import resolve_gate
from upande_security.api.security_alerts import log_unauthorized_access

_RETIRED_ASSET_STATUSES = ("Sold", "Scrapped", "Cancelled")


def _enabled_vehicle_task_sources():
	settings = frappe.get_single("Security Ops Settings")
	return [row for row in settings.vehicle_task_sources if row.enabled]


def _resolve_checking_farm(current_user, linked_only=False):
	"""Which farm's gate the CALLING guard is physically stationed at -
	same resolution order as issue_visitor_badge.py / get_security_head_
	contact.py: Employee linked to this login first, then Security Guard
	matched by full name (Security Guard has no user_id field), then the
	login's single Farm User Permission, then - unless linked_only - the farm
	the guard chose in the app
	(gate_movement.requested_farm), for logins linked to no farm at all.

	Today's roster shift comes first: guards are moved between farms, so
	the shift says where they are now, not the static farm on their record."""
	from upande_security.api.gate_movement import guard_post

	rostered_farm = guard_post(current_user)[0]
	if rostered_farm:
		return rostered_farm
	employee = frappe.db.get_value("Employee", {"user_id": current_user}, "custom_farm")
	if employee:
		return employee
	# Linked by login first (guard_filters), so a login with no full name
	# still finds its guard; the name only matters for unlinked guards.
	user_full = frappe.db.get_value("User", current_user, "full_name") or ""
	filters = guard_filters(current_user, user_full)
	if filters.get("name") or user_full:
		guard_farm = frappe.db.get_value("Security Guard", filters, "farm")
		if guard_farm:
			return guard_farm
	# A login linked to no Employee or Security Guard record (common for heads
	# and guards on farms without a roster) may still be given exactly one Farm
	# by User Permission - that is their farm.
	permitted = _permitted_farm(current_user)
	if permitted:
		return permitted
	if linked_only:
		return None
	from upande_security.api.gate_movement import requested_farm

	return requested_farm()


def _permitted_farm(user):
	"""The one Farm this login is restricted to by User Permission, else None
	(none, or several - then the guard chooses on the Gate screen)."""
	farms = set(frappe.get_all("User Permission", filters={"user": user, "allow": "Farm"}, pluck="for_value"))
	return farms.pop() if len(farms) == 1 else None


def _parse_scan(reference):
	"""(doctype or None, name) from what the camera read.

	A Desk URL (https://<site>/app/<doctype-slug>/<name>) names its own
	doctype; anything else is a bare reference with no doctype implied.
	"""
	reference = (reference or "").strip()
	if "/app/" in reference:
		path = reference.split("/app/", 1)[1].split("?", 1)[0].split("#", 1)[0].strip("/")
		parts = path.split("/")
		if len(parts) >= 2:
			doctype = frappe.unscrub(parts[0])
			return doctype, urllib.parse.unquote(parts[1]).strip()
	return None, reference


def _asset_link_field(source):
	"""The source doctype's field that links to Asset - its configured Vehicle
	Field when that is one, else the first Link-to-Asset field (Tractor
	Task.tractor). None when the source has no such field."""
	meta = frappe.get_meta(source.source_doctype)
	if source.vehicle_field:
		df = meta.get_field(source.vehicle_field)
		if df and df.fieldtype == "Link" and df.options == "Asset":
			return df.fieldname
	for df in meta.fields:
		if df.fieldtype == "Link" and df.options == "Asset":
			return df.fieldname
	return None


def _valid_field(meta, fieldname):
	"""fieldname if it is a real column on this doctype, else None - a
	mistyped setting (e.g. a field's label instead of its name) is skipped
	rather than failing every lookup."""
	if fieldname and (fieldname == "name" or meta.has_field(fieldname)):
		return fieldname
	return None


def _task_match(source, name):
	"""Normalised match dict for one source document."""
	meta = frappe.get_meta(source.source_doctype)
	vehicle_field = _valid_field(meta, source.vehicle_field)
	status_field = _valid_field(meta, source.status_field)
	description_field = _valid_field(meta, source.description_field)
	driver_field = _valid_field(meta, source.get("driver_field"))
	asset_field = _asset_link_field(source)

	fields = ["name"] + [f for f in (vehicle_field, status_field, description_field, driver_field, asset_field) if f]
	values = frappe.db.get_value(source.source_doctype, name, list(dict.fromkeys(fields)), as_dict=True)
	if not values:
		return None

	status_value = values.get(status_field) if status_field else None
	authorized = True
	if status_field and source.authorized_status_values:
		allowed = [v.strip() for v in source.authorized_status_values.split(",") if v.strip()]
		authorized = str(status_value) in allowed

	asset = values.get(asset_field) if asset_field else None
	vehicle_no = values.get(vehicle_field) if vehicle_field else None
	if not vehicle_no and asset:
		vehicle_no = frappe.db.get_value("Asset", asset, "asset_name") or asset

	driver, driver_name = _driver_of(meta, driver_field, values.get(driver_field) if driver_field else None)
	summary = _task_summary(source.source_doctype, values.name)
	description = values.get(description_field) if description_field else None
	if not description and summary:
		# No Description Field set: say what the task is from its own fields.
		description = summary["title"]
	return {
		"reference_doctype": source.source_doctype,
		"reference_name": values.name,
		"asset": asset,
		"has_task": True,
		"vehicle_no": vehicle_no or values.name,
		"task_description": description,
		"source_status": status_value,
		"is_authorized": authorized,
		"driver": driver,
		"driver_name": driver_name,
		"summary": summary,
	}


# What a task says it is for, read from the fields a task doctype commonly
# has (Tractor Task has them all); a doctype without them gets less.
SUMMARY_FIELDS = (
	("work_description", "To do"),
	("implement_name", "Implement"),
	("operator_name", "Operator"),
	("farm", "Farm"),
	("block", "Block"),
	("work_date", "Date"),
	("planned_hours", "Planned hours"),
	("planned_qty", "Planned qty"),
	("fuel_litres", "Fuel issued (L)"),
)


def _task_summary(doctype, name):
	"""{"title", "lines": [[label, value]], "implement", "implement_name",
	"work_date", "vehicle"} for one task, or None. Never raises."""
	try:
		meta = frappe.get_meta(doctype)
		wanted = [f for f, _l in SUMMARY_FIELDS] + ["task_subject", "task", "implement", "uom", "tractor_name", "tractor", "status"]
		fields = [f for f in wanted if meta.has_field(f)]
		if not fields:
			return None
		v = frappe.db.get_value(doctype, name, fields, as_dict=True) or frappe._dict()
		subject = v.get("task_subject") or v.get("task")
		title = " - ".join(x for x in (subject, v.get("work_description")) if x) or name
		lines = []
		for f, label in SUMMARY_FIELDS:
			val = v.get(f)
			if val in (None, "", 0, 0.0):
				continue
			if f == "planned_qty" and v.get("uom"):
				val = f"{val:g} {v.uom}"
			elif isinstance(val, float):
				val = f"{val:g}"
			lines.append([label, str(val)])
		if meta.has_field("blocks"):
			table = meta.get_field("blocks")
			if table.fieldtype == "Table":
				blocks = frappe.get_all(table.options, filters={"parent": name, "parenttype": doctype},
					pluck="block", order_by="idx")
				blocks = [b for b in blocks if b]
				if blocks:
					lines.append(["Blocks", ", ".join(blocks)])
		places = []
		if meta.has_field("blocks") and meta.get_field("blocks").fieldtype == "Table":
			places = [b for b in frappe.get_all(meta.get_field("blocks").options, filters={"parent": name, "parenttype": doctype},
				pluck="block", order_by="idx") if b]
		if not places and v.get("block"):
			places = [v.block]
		where = v.get("farm") or (frappe.db.get_value(doctype, name, "location") if meta.has_field("location") else None)
		if where and where not in places:
			places.append(where)
		return {
			"title": title,
			"lines": lines,
			# Where the task says the work is: the gate starts the destination from it.
			"destination": ", ".join(places) or None,
			"implement": v.get("implement"),
			"implement_name": v.get("implement_name") or v.get("implement"),
			"work_date": str(v.get("work_date")) if v.get("work_date") else None,
			"vehicle": v.get("tractor_name") or v.get("tractor"),
		}
	except Exception:
		frappe.log_error(title="vehicle gate task summary: " + str(doctype))
		return None


def _driver_of(meta, fieldname, value):
	"""(Employee, name) from a task's driver field - an Employee link, or
	just a name."""
	if not value:
		return None, None
	df = meta.get_field(fieldname) if fieldname != "name" else None
	if df and df.fieldtype == "Link" and df.options == "Employee":
		return value, frappe.db.get_value("Employee", value, "employee_name") or value
	if frappe.db.exists("Employee", value):
		return value, frappe.db.get_value("Employee", value, "employee_name") or value
	return None, str(value)


# --- the trip: which task, who drives, the mileage --------------------------------
# The gate used to take whatever task the scan resolved to. The guard now
# sees the vehicle's open tasks and picks the one it is leaving on, names the
# driver, and reads the odometer out and back in.

TASK_CHOICES = 20


def _task_rank(m):
	"""Sort key for a vehicle's tasks: today's first, In Progress before
	Planned, then the latest work date."""
	summary = m.get("summary") or {}
	day = frappe.utils.getdate(summary["work_date"]) if summary.get("work_date") else None
	return (day != frappe.utils.getdate(), m.get("source_status") != "In Progress", -(day.toordinal() if day else 0))


def _task_choices(match, farm=None):
	"""Tasks the guard can pick for this trip. First this vehicle's own open
	tasks (its Asset link) - today's first, In Progress before Planned - then
	the farm's other open tasks for today, each saying which machine it was
	given to, for a vehicle that is in fact going to do one of those. Limited
	to each source's Authorized Status Values when set."""
	out, seen = [], set()
	today = frappe.utils.getdate()

	def add(m, other=False):
		key = (m["reference_doctype"], m["reference_name"])
		if m.get("has_task") and key not in seen:
			seen.add(key)
			row = {k: m.get(k) for k in ("reference_doctype", "reference_name", "task_description",
				"source_status", "is_authorized", "driver", "driver_name", "summary")}
			summary = m.get("summary") or {}
			row["other_vehicle"] = (summary.get("vehicle") or m.get("vehicle_no")) if other else None
			out.append(row)

	own, others = [], []
	for source in _enabled_vehicle_task_sources():
		try:
			meta = frappe.get_meta(source.source_doctype)
			asset_field = _asset_link_field(source)
			status_field = _valid_field(meta, source.status_field)
			base = {}
			if status_field and source.authorized_status_values:
				allowed = [v.strip() for v in source.authorized_status_values.split(",") if v.strip()]
				base[status_field] = ["in", allowed]
			if meta.is_submittable:
				base["docstatus"] = ["<", 2]
			if asset_field and match.get("asset"):
				for name in frappe.get_all(source.source_doctype, filters={**base, asset_field: match["asset"]},
						pluck="name", order_by="modified desc", limit_page_length=TASK_CHOICES):
					m = _task_match(source, name)
					if m:
						own.append(m)
			elif not asset_field:
				for name in frappe.get_all(source.source_doctype, filters=base, pluck="name",
						order_by="modified desc", limit_page_length=TASK_CHOICES):
					m = _task_match(source, name)
					if m:
						own.append(m)
			# The farm's other open tasks for today.
			farm_field = _valid_field(meta, source.farm_field) or ("farm" if meta.has_field("farm") else None)
			if farm and farm_field and asset_field:
				filters = {**base, farm_field: farm}
				if meta.has_field("work_date"):
					filters["work_date"] = today
				if match.get("asset"):
					filters[asset_field] = ["!=", match["asset"]]
				for name in frappe.get_all(source.source_doctype, filters=filters, pluck="name",
						order_by="modified desc", limit_page_length=TASK_CHOICES):
					m = _task_match(source, name)
					if m:
						others.append(m)
		except Exception as e:
			frappe.log_error("vehicle gate task list: " + source.source_doctype, str(e))

	# The scanned task leads only when it is one of today's (it used to lead
	# always, which put yesterday's finished job first).
	if match.get("has_task"):
		own.append(match)
	for m in sorted(own, key=_task_rank):
		add(m)
	for m in others:
		add(m, other=True)
	return out[: TASK_CHOICES + 10]


def _picked_task(task_doctype, task_name):
	"""The task the guard picked, as a match dict - only from an enabled source."""
	for source in _enabled_vehicle_task_sources():
		if source.source_doctype == task_doctype:
			if not frappe.db.exists(task_doctype, task_name):
				break
			return _task_match(source, task_name)
	frappe.throw(_("{0} {1} is not a task the gate can use.").format(task_doctype, task_name))


def _last_mileage(match):
	"""The vehicle's last odometer reading at a gate: (km, when) or (None, None)."""
	rows = frappe.get_all(
		"Gate Vehicle Verification",
		filters=dict(_leg_filters(match)),
		or_filters={"exit_mileage": [">", 0], "entry_mileage": [">", 0]},
		fields=["exit_mileage", "entry_mileage", "gate_exit_time", "gate_entry_time"],
		order_by="creation desc",
		limit_page_length=1,
	)
	if not rows:
		return None, None
	r = rows[0]
	if r.entry_mileage:
		return r.entry_mileage, r.gate_entry_time
	return r.exit_mileage, r.gate_exit_time


def _clean_mileage(value):
	if value in (None, ""):
		return None
	try:
		km = float(value)
	except (TypeError, ValueError):
		frappe.throw(_("Mileage must be a number of km."))
	if km < 0:
		frappe.throw(_("Mileage cannot be negative."))
	return km


def _clean_driver(driver=None, driver_name=None):
	"""(Employee or None, name or None). An Employee must exist; a name alone
	is someone not on staff."""
	driver = (driver or "").strip() or None
	driver_name = (driver_name or "").strip() or None
	if driver:
		name = frappe.db.get_value("Employee", driver, "employee_name")
		if name is None:
			frappe.throw(_("Employee {0} not found.").format(driver))
		driver_name = driver_name or name
	return driver, driver_name


def _lookup_in_source(source, doctype_hint, name):
	"""Find `name` in this one source: as the document's own name, then by the
	configured Reference Field. A URL for a different doctype is skipped."""
	if doctype_hint and doctype_hint != source.source_doctype:
		return None
	if frappe.db.exists(source.source_doctype, name):
		return _task_match(source, name)
	if doctype_hint:
		return None
	meta = frappe.get_meta(source.source_doctype)
	reference_field = _valid_field(meta, source.reference_field)
	if not reference_field or reference_field == "name":
		return None
	found = frappe.db.get_value(source.source_doctype, {reference_field: name}, "name")
	return _task_match(source, found) if found else None


def _open_task_for_asset(source, asset):
	"""This asset's most recent task in one source. Restricted to the source's
	Authorized Status Values when those are configured, so a finished task
	is not picked up for today's trip."""
	asset_field = _asset_link_field(source)
	if not asset_field:
		return None
	meta = frappe.get_meta(source.source_doctype)
	filters = {asset_field: asset}
	status_field = _valid_field(meta, source.status_field)
	if status_field and source.authorized_status_values:
		allowed = [v.strip() for v in source.authorized_status_values.split(",") if v.strip()]
		filters[status_field] = ["in", allowed]
	names = frappe.get_all(source.source_doctype, filters=filters, pluck="name", order_by="modified desc", limit_page_length=20)
	matches = [m for m in (_task_match(source, n) for n in names) if m]
	# Today's task, running before planned - not merely the last one edited,
	# which put a finished or future job on the vehicle going out now.
	return min(matches, key=_task_rank) if matches else None


def _asset_only_match(asset):
	"""A vehicle with no task: the movement is logged against the Asset."""
	status_label = "Cancelled" if asset.docstatus == 2 else asset.status
	return {
		"reference_doctype": "Asset",
		"reference_name": asset.name,
		"asset": asset.name,
		"has_task": False,
		"vehicle_no": asset.asset_name or asset.name,
		"task_description": "No task assigned",
		"source_status": status_label,
		"is_authorized": not (asset.docstatus == 2 or asset.status in _RETIRED_ASSET_STATUSES),
	}


def _resolve_vehicle(reference):
	"""Asset label, task reference or number plate -> match dict, or None."""
	doctype_hint, name = _parse_scan(reference)
	if not name:
		return None
	sources = _enabled_vehicle_task_sources()

	if doctype_hint in (None, "Asset"):
		asset = frappe.db.get_value(
			"Asset", name, ["name", "asset_name", "status", "docstatus"], as_dict=True
		)
		if asset:
			for source in sources:
				try:
					match = _open_task_for_asset(source, asset.name)
				except Exception as e:
					frappe.log_error("vehicle gate task-for-asset lookup: " + source.source_doctype, str(e))
					continue
				if match:
					return match
			return _asset_only_match(asset)
		if doctype_hint == "Asset":
			return None

	for source in sources:
		try:
			match = _lookup_in_source(source, doctype_hint, name)
		except Exception as e:
			frappe.log_error("vehicle gate source lookup: " + source.source_doctype, str(e))
			continue
		if match:
			return match

	# Last, the number plate: a vehicle's Asset Name is its plate, often
	# followed by a description ("KTCB 997Q John Deere ..."). Of the assets it
	# names, the one with an open task wins - a plate scan gives the tractor's
	# task, exactly as scanning its asset label does.
	if doctype_hint is None:
		assets = _assets_by_plate(name)
		for asset in assets:
			for source in sources:
				try:
					match = _open_task_for_asset(source, asset.name)
				except Exception as e:
					frappe.log_error("vehicle gate task-for-asset lookup: " + source.source_doctype, str(e))
					continue
				if match:
					return match
		if assets:
			return _asset_only_match(assets[0])
	return None


def _plate_key(value):
	"""A plate as compared at the gate: capitals, no spaces or dashes, so
	"ktcb490l", "KTCB 490 L" and "KTCB-490L" are the same vehicle."""
	return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def _plate_prefix(asset_name, key):
	"""True when asset_name starts with the plate `key` (case, spaces and
	dashes ignored) and the plate ends there - "KTCB 997Q John Deere" is plate
	KTCB997Q, but "KTCB 490 L" is not plate KTCB49."""
	i = 0
	for pos, ch in enumerate(asset_name or ""):
		if not ch.isalnum():
			continue
		if i == len(key):
			# The plate is used up: what follows must be a new word, and not a
			# lone letter - that is the plate's own last letter ("KTCB 490 L").
			if asset_name[pos - 1].isalnum():
				return False
			word = ""
			for c in asset_name[pos:]:
				if not c.isalnum():
					break
				word += c
			return len(word) > 1
		if ch.upper() != key[i]:
			return False
		i += 1
	return i == len(key)


def _assets_by_plate(text):
	"""Assets whose Asset Name is - or starts with - this plate. Live assets
	before retired ones, exact names before longer ones, latest first. []
	when too short to be a plate."""
	key = _plate_key(text)
	if len(key) < 4:
		return []
	rows = frappe.db.sql(
		"""SELECT name, asset_name, status, docstatus, modified FROM `tabAsset`
		WHERE REPLACE(REPLACE(REPLACE(UPPER(asset_name), ' ', ''), '-', ''), '.', '') LIKE %s
		ORDER BY modified DESC LIMIT 20""",
		(key + "%",),
		as_dict=True,
	)
	rows = [r for r in rows if _plate_prefix(r.asset_name, key)]
	rows.sort(key=lambda r: (r.docstatus == 2 or r.status in _RETIRED_ASSET_STATUSES, _plate_key(r.asset_name) != key))
	return rows


def _leg_filters(match):
	"""Legs belong to the vehicle: its Asset when one is known - so a vehicle
	that left on a task scan and returns on its asset label is the same trip -
	else its plate / serial (vehicle_no, the task's own name when the source
	names no vehicle). Not to the task: the guard may pick a different task
	than the scan resolved to, and the return scan must still find the trip."""
	if match.get("asset"):
		return {"asset": match["asset"]}
	# Keyed on the plate only where the guard can pick the task (trip
	# details); elsewhere the scanned task is the trip, as it always was.
	if match.get("vehicle_no") and is_feature_enabled("feature_vehicle_trip_details"):
		return {"vehicle_no": match["vehicle_no"]}
	return {"reference_doctype": match["reference_doctype"], "reference_name": match["reference_name"]}


def _recent_legs(match, limit=5):
	"""Most recent Gate Vehicle Verification legs for this vehicle, newest
	first - the guard's view into "where has this vehicle actually been"."""
	return frappe.db.get_all(
		"Gate Vehicle Verification",
		filters=_leg_filters(match),
		fields=[
			"name", "from_farm", "to_farm", "task_description",
			"gate_exit_time", "gate_exit_verified_by", "gate_exit_status",
			"gate_entry_time", "gate_entry_verified_by", "gate_entry_status",
			"creation",
		],
		order_by="creation desc",
		limit_page_length=limit,
	)


def _open_leg(match):
	"""The most recent leg with an exit recorded but no entry yet - what an
	Entry scan should complete. None if every leg is already closed."""
	filters = dict(_leg_filters(match))
	filters["gate_entry_time"] = ["is", "not set"]
	return frappe.db.get_value("Gate Vehicle Verification", filters, "name", order_by="creation desc")


# --- goods out and back ---------------------------------------------------------
# What a vehicle takes out (the implement, inputs, tools) is listed on the
# Exit; on the return the guard says how much of each came back and adds
# anything brought in. Something that should come back and is short marks the
# trip and goes to the Security Heads.

def _parse_json_list(value):
	import json

	if not value:
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			frappe.throw(_("Goods could not be read."))
	return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _parse_goods(value):
	out = []
	for g in _parse_json_list(value)[:50]:
		item = (g.get("item") or "").strip()[:140]
		if not item:
			continue
		out.append({
			"item": item,
			"qty": max(frappe.utils.flt(g.get("qty")), 0),
			"uom": (g.get("uom") or "").strip()[:40],
			"comes_back": 1 if g.get("comes_back") else 0,
			"remark": (g.get("remark") or "").strip()[:140],
		})
	return out


def _check_goods_back(doc, goods_back, goods_in):
	"""Entry closing a leg: record what came back of each Out row and add the
	In rows. Sets goods_status / goods_note; returns the short rows."""
	for g in goods_in:
		doc.append("goods", {**g, "direction": "In"})
	out_rows = [r for r in doc.goods if r.direction == "Out"]
	expected = [r for r in out_rows if r.comes_back]
	if goods_back is None:
		# An app that predates the goods check: nothing was confirmed.
		if expected:
			doc.goods_status = "Not Checked"
		return []
	by_idx = {cint_or_none(b.get("idx")): b for b in goods_back if b.get("idx") is not None}
	by_item = {(b.get("item") or "").strip().lower(): b for b in goods_back}
	for r in out_rows:
		b = by_idx.get(r.idx) or by_item.get((r.item or "").strip().lower())
		if b is None:
			continue
		r.returned_qty = max(frappe.utils.flt(b.get("returned_qty")), 0)
		if b.get("remark"):
			r.remark = ((r.remark + "; ") if r.remark else "") + str(b.get("remark"))[:140]
	short = [r for r in expected if frappe.utils.flt(r.returned_qty) < frappe.utils.flt(r.qty or 1)]
	if expected:
		doc.goods_status = "Short" if short else "All Back"
	if short:
		doc.goods_note = "Did not come back: " + "; ".join(
			f"{r.item} ({frappe.utils.flt(r.returned_qty):g} of {frappe.utils.flt(r.qty or 1):g}"
			+ (f" {r.uom}" if r.uom else "") + ")" + (f" - {r.remark}" if r.remark else "")
			for r in short
		)
		doc.remarks = ((doc.remarks + "\n") if doc.remarks else "") + doc.goods_note
	return short


def cint_or_none(v):
	try:
		return int(v)
	except (TypeError, ValueError):
		return None


def _alert_goods_short(doc, short):
	"""Tell the Security Heads of the farms the vehicle left and came back to.
	Best-effort: a failed alert never undoes the gate record."""
	try:
		from upande_security.api.notifications import _resolve_owner_push_token, _send_expo_push
		from upande_security.api.occurrence_book import _heads_for

		heads = set()
		for farm in {doc.from_farm, doc.to_farm} - {None, ""}:
			heads.update(_heads_for(farm))
		subject = f"{doc.vehicle_no or doc.asset or 'Vehicle'} came back short at {doc.to_farm or 'the gate'}"
		messages = []
		for user in heads:
			frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert",
				"document_type": "Gate Vehicle Verification", "document_name": doc.name,
				"subject": subject, "email_content": doc.goods_note}).insert(ignore_permissions=True)
			token = _resolve_owner_push_token(user)
			if token:
				messages.append({"to": token, "sound": "default", "title": subject, "body": (doc.goods_note or "")[:180],
					"data": {"type": "vehicle_goods_short", "name": doc.name}})
		_send_expo_push(messages)
	except Exception:
		frappe.log_error(title="Vehicle goods short alert failed: " + doc.name)


@frappe.whitelist()
def search_vehicle_task_for_gate(reference):
	"""Guard scans an Asset's QR label, or a task's QR / plate / reference.
	Returns the vehicle's open task (or the Asset alone when it has none) plus
	its recent legs. Read-only."""
	require_feature("feature_vehicle_gate_tracking")
	reference = (reference or "").strip()
	if not reference:
		frappe.response["message"] = {"found": False, "error": "Scan the vehicle's asset label or its task."}
		return

	match = _resolve_vehicle(reference)
	if not match:
		frappe.response["message"] = {"found": False, "error": "No vehicle asset or task found for that reference."}
		return

	match["found"] = True
	match["recent_legs"] = _recent_legs(match)
	if not is_feature_enabled("feature_vehicle_trip_details"):
		# The app shows the trip fields (task pick, driver, mileage) only
		# when these come back.
		frappe.response["message"] = match
		return
	match["tasks"] = _task_choices(match, _resolve_checking_farm(frappe.session.user))
	open_name = _open_leg(match)
	match["open_leg"] = frappe.db.get_value(
		"Gate Vehicle Verification", open_name,
		["name", "reference_doctype", "reference_name", "task_description", "driver", "driver_name",
			"exit_mileage", "gate_exit_time", "from_farm"]
		+ (["destination"] if frappe.get_meta("Gate Vehicle Verification").has_field("destination") else []),
		as_dict=True,
	) if open_name else None
	match["last_mileage"], match["last_mileage_at"] = _last_mileage(match)
	# What went out on the trip it is on - the return checks it back in.
	match["goods_out"] = frappe.get_all(
		"Gate Vehicle Goods",
		filters={"parent": open_name, "parenttype": "Gate Vehicle Verification", "direction": "Out"},
		fields=["idx", "item", "qty", "uom", "comes_back", "remark"],
		order_by="idx",
	) if open_name else []
	frappe.response["message"] = match


@frappe.whitelist()
def verify_vehicle_task_at_gate(reference, movement_type, gate_verification_status, remarks=None, gate=None,
		task_doctype=None, task_name=None, driver=None, driver_name=None, mileage=None, goods=None, goods_back=None,
		destination=None):
	"""Exit: always creates a NEW leg record - from_farm, exit time/
	verifier/status set, everything on the entry side left blank.

	Entry: finds the most recent OPEN leg for this vehicle (exit recorded,
	entry still blank) and completes it in place - to_farm, entry time/
	verifier/status. If no open leg exists (the vehicle's exit was never
	scanned anywhere, or every leg on file is already closed), creates a new
	leg with only the entry side filled in rather than silently dropping the
	scan - an "arrived with no logged departure" leg is itself useful
	information, not an error to hide.

	Re-resolves the vehicle fresh each call (rather than trusting whatever the
	client cached from the search call) so the snapshot reflects the moment
	of the actual gate decision.

	The trip (older apps send none of these, and the leg is recorded as before):
	- task_doctype / task_name: the task the guard picked from the search's
	  `tasks` - on an Exit it replaces the one the scan resolved to.
	- driver (Employee) and/or driver_name (someone not on staff).
	- mileage: the odometer - Mileage Out on an Exit, Mileage In on an Entry,
	  which may not be below the leg's Mileage Out.
	- destination: on an Exit, where the vehicle is going (the guard's words;
	  the task's own blocks / farm when none is given).
	- goods (JSON list of {item, qty, uom, comes_back, remark}): on an Exit
	  what goes out, on an Entry what comes in that did not go out.
	- goods_back (JSON list of {idx or item, returned_qty, remark}): on an
	  Entry, how much of each thing that went out came back. Anything that
	  should come back and is short marks the trip Goods Short and tells the
	  Security Heads."""
	require_feature("feature_vehicle_gate_tracking")
	reference = (reference or "").strip()
	movement_type = (movement_type or "").strip()
	gate_verification_status = (gate_verification_status or "").strip()
	if movement_type not in ("Exit", "Entry"):
		frappe.throw(_("movement_type must be 'Exit' or 'Entry'."))
	if gate_verification_status not in ("Verified", "Rejected"):
		frappe.throw(_("gate_verification_status must be 'Verified' or 'Rejected'."))

	match = _resolve_vehicle(reference)
	if not match:
		frappe.response["message"] = {"reference": reference, "error": "No vehicle asset or task found for that reference."}
		return
	if not is_feature_enabled("feature_vehicle_trip_details"):
		task_doctype = task_name = driver = driver_name = mileage = goods = goods_back = destination = None
	goods = _parse_goods(goods)
	goods_back = _parse_json_list(goods_back) if goods_back is not None else None
	if task_doctype and task_name and movement_type == "Exit":
		picked = _picked_task(task_doctype.strip(), task_name.strip())
		# The vehicle is the one scanned; the task is the guard's pick.
		picked["asset"] = match.get("asset") or picked.get("asset")
		picked["vehicle_no"] = match.get("vehicle_no") or picked.get("vehicle_no")
		match = picked
	driver, driver_name = _clean_driver(driver, driver_name)
	if not driver and not driver_name and movement_type == "Exit":
		driver, driver_name = match.get("driver"), match.get("driver_name")
	km = _clean_mileage(mileage)
	mileage_note = ""

	farm = _resolve_checking_farm(frappe.session.user)
	if not farm:
		frappe.response["message"] = {
			"reference": reference,
			"error": "Could not determine which farm's gate you're checking at - no Employee or "
			"Security Guard record linked to this login with a farm set.",
		}
		return

	now = frappe.utils.now_datetime()
	gate_name = resolve_gate(gate, farm)
	note = remarks.strip() if remarks else ""
	stamped_note = (
		("[" + movement_type + " @ " + farm + ", " + frappe.utils.format_datetime(now) + "] " + note)
		if note else ""
	)

	def new_leg():
		doc = frappe.new_doc("Gate Vehicle Verification")
		doc.reference_doctype = match["reference_doctype"]
		doc.reference_name = match["reference_name"]
		doc.asset = match.get("asset")
		doc.vehicle_no = match.get("vehicle_no")
		doc.task_description = match.get("task_description")
		doc.source_status = match.get("source_status")
		return doc

	if movement_type == "Exit":
		last_km, _when = _last_mileage(match)
		if km is not None and last_km and km < last_km:
			mileage_note = f"Mileage out {km:g} km is below the last reading at a gate ({last_km:g} km)."
		doc = new_leg()
		doc.driver, doc.driver_name = driver, driver_name
		doc.exit_mileage = km
		if mileage_note:
			stamped_note = (stamped_note + " " + mileage_note).strip()
		doc.from_farm = farm
		doc.exit_gate = gate_name
		doc.gate_exit_time = now
		doc.gate_exit_verified_by = frappe.session.user
		doc.gate_exit_status = gate_verification_status
		doc.remarks = stamped_note
		doc.destination = (str(destination or "").strip()[:140]
			or ((match.get("summary") or {}).get("destination") or "")[:140] or None)
		for g in goods:
			doc.append("goods", {**g, "direction": "Out"})
		doc.insert(ignore_permissions=True)
		leg_result = {"name": doc.name, "leg_complete": False}
	else:
		open_leg = _open_leg(match)
		if open_leg:
			doc = frappe.get_doc("Gate Vehicle Verification", open_leg)
			if km is not None:
				doc.entry_mileage = km
			if driver or driver_name:
				returned_by = driver_name or driver
				if not (doc.driver or doc.driver_name):
					doc.driver, doc.driver_name = driver, driver_name
				elif returned_by not in (doc.driver_name, doc.driver):
					stamped_note = (stamped_note + " Returned by " + returned_by + ".").strip()
			doc.to_farm = farm
			doc.entry_gate = gate_name
			doc.gate_entry_time = now
			doc.gate_entry_verified_by = frappe.session.user
			doc.gate_entry_status = gate_verification_status
			if stamped_note:
				doc.remarks = ((doc.remarks + "\n") if doc.remarks else "") + stamped_note
			short = _check_goods_back(doc, goods_back, goods)
			doc.save(ignore_permissions=True)
			leg_result = {"name": doc.name, "leg_complete": True, "goods_status": doc.goods_status}
			if short:
				_alert_goods_short(doc, short)
		else:
			# Arrived with no logged departure anywhere - still record it,
			# as its own informative leg, rather than silently dropping
			# the scan or blocking the guard.
			doc = new_leg()
			doc.driver, doc.driver_name = driver, driver_name
			doc.entry_mileage = km
			doc.to_farm = farm
			doc.entry_gate = gate_name
			doc.gate_entry_time = now
			doc.gate_entry_verified_by = frappe.session.user
			doc.gate_entry_status = gate_verification_status
			doc.remarks = ("No matching Exit found on file for this arrival. " + stamped_note).strip()
			for g in goods:
				doc.append("goods", {**g, "direction": "In"})
			doc.insert(ignore_permissions=True)
			leg_result = {"name": doc.name, "leg_complete": False, "unmatched_entry": True}

	frappe.db.commit()

	if gate_verification_status == "Rejected":
		# Best-effort, never raises - see log_unauthorized_access's own
		# docstring. A guard actively turning a vehicle away at the gate is
		# the clearest "unauthorized access attempt" signal here.
		detail = (
			"Gate Vehicle Verification " + leg_result["name"] + " (" + movement_type + ") for "
			+ match["reference_doctype"] + " " + match["reference_name"] + " was rejected at the gate ("
			+ farm + ")."
		)
		if match.get("source_status"):
			detail = detail + " Source status: " + str(match["source_status"]) + "."
		if note:
			detail = detail + " Remarks: " + note
		log_unauthorized_access(
			"Gate Vehicle Rejected",
			match["reference_name"],
			detail,
			frappe.db.get_value("Farm", farm, "company") if farm else None,
			farm,
		)

	frappe.response["message"] = {
		"name": leg_result["name"],
		"reference_name": match["reference_name"],
		"asset": match.get("asset"),
		"has_task": match.get("has_task"),
		"farm": farm,
		"gate": gate_name,
		"movement_type": movement_type,
		"gate_verification_status": gate_verification_status,
		"is_authorized": match.get("is_authorized"),
		"leg_complete": leg_result["leg_complete"],
		"unmatched_entry": leg_result.get("unmatched_entry", False),
		"goods_status": leg_result.get("goods_status") or "",
		"destination": frappe.db.get_value("Gate Vehicle Verification", leg_result["name"], "destination") or "",
		"goods_note": frappe.db.get_value("Gate Vehicle Verification", leg_result["name"], "goods_note") or "",
		"task_description": doc.task_description,
		"driver_name": doc.driver_name,
		"exit_mileage": doc.exit_mileage,
		"entry_mileage": doc.entry_mileage,
		"distance_km": doc.distance_km,
		"mileage_warning": mileage_note or None,
	}
