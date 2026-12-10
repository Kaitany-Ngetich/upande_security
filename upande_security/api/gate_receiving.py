# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Gate-side identity/paperwork check for inbound supplier deliveries against
Purchase Order, mirroring how Gate Dispatch Verification (api/gate_dispatch.py)
checks outbound trucks against Dispatch Form.

This is deliberately narrow in scope: confirm a PO exists for an active
supplier, and log vehicle + driver. The guard never inspects or judges
cargo contents — that's the stock team's job at receiving (Purchase
Receipt), a separate step this never touches.

Unlike dispatch, kept single-doctype and hardcoded to Purchase Order rather
than config-driven across a Security Ops Settings child table — there's
exactly one clear source of inbound delivery authorization in this system,
not several competing ones to plan a config layer around.

Read-only against Purchase Order. Security's own record of having checked a
delivery lives entirely in Gate Receiving Verification, a doctype this app
owns outright.
"""

import urllib.parse

import frappe

from upande_security.utils.live import live_update
from frappe import _

from upande_security.api.feature_flags import is_feature_enabled, require_feature
from upande_security.api.gate_belongings import clean_items, item_rows, mark_exit, replace_items
from upande_security.api.security_alerts import log_unauthorized_access
from upande_security.utils.notifications import resolve_notification_users

# PO statuses where goods are still genuinely expected to arrive — anything
# else (Draft, To Bill, Completed, Cancelled, Closed, Delivered) means either
# nothing was formally/fully ordered yet, or there's nothing left to check
# at the gate for this PO.
AUTHORIZED_PO_STATUSES = ("To Receive", "To Receive and Bill")


# Which site a delivery is for. Karen Roses receives at Karen (Nairobi) and at
# Ravine (Kapkolia and the farms around it) - one company, so company alone
# does not keep a Karen PO off the Ravine gate. A farm's site is its
# Farm.farm_location (Torongo, Simotwo, Kaptumbo... -> Kapkolia; Karen ->
# Karen). A PO's farms come from its Farm, its warehouse and its lines'
# warehouses (Warehouse.custom_farm, up the warehouse tree), else the farm a
# cost centre is named after ("Kaptumbo GH2 - KR"). A PO for both sites shows
# at both; one with no farm at all shows everywhere rather than being lost.


def _site_of_farm(farm):
	if not farm:
		return None
	return frappe.db.get_value("Farm", farm, "farm_location", cache=True) or farm


def _gate_site():
	"""The site of the gate the calling guard is at; None = can't tell, no filter."""
	return _site_of_farm(_farm_for_this_guard())


def _warehouse_farm(warehouse, seen=None):
	# custom_farm comes from upande_kaitet; a site without it has no answer here.
	if not frappe.get_meta("Warehouse").has_field("custom_farm"):
		return None
	seen = seen or set()
	while warehouse and warehouse not in seen:
		seen.add(warehouse)
		row = frappe.db.get_value("Warehouse", warehouse, ["custom_farm", "parent_warehouse"], as_dict=True, cache=True)
		if not row:
			return None
		if row.custom_farm:
			return row.custom_farm
		warehouse = row.parent_warehouse
	return None


def _po_sites(po_names):
	"""{PO name: set of sites it delivers to} - empty set when unknown."""
	if not po_names:
		return {}
	po_names = list(po_names)
	# Purchase Order.farm is a custom field some sites don't have.
	head_fields = ["name", "set_warehouse", "cost_center"]
	if frappe.get_meta("Purchase Order").has_field("farm"):
		head_fields.append("farm")
	heads = frappe.get_all(
		"Purchase Order",
		filters={"name": ["in", po_names]},
		fields=head_fields,
		limit_page_length=0,
	)
	lines = frappe.get_all(
		"Purchase Order Item",
		filters={"parent": ["in", po_names], "parenttype": "Purchase Order"},
		fields=["parent", "warehouse", "cost_center"],
		limit_page_length=0,
	)
	farms = {}
	cost_centres = {}
	for h in heads:
		farms[h.name] = {h.farm} if h.get("farm") else set()
		if h.set_warehouse:
			farms[h.name].add(_warehouse_farm(h.set_warehouse))
		cost_centres[h.name] = {h.cost_center} if h.cost_center else set()
	for ln in lines:
		if ln.warehouse:
			farms.setdefault(ln.parent, set()).add(_warehouse_farm(ln.warehouse))
		if ln.cost_center:
			cost_centres.setdefault(ln.parent, set()).add(ln.cost_center)
	farm_names = None
	out = {}
	for name in po_names:
		found = {f for f in farms.get(name, set()) if f}
		if not found and cost_centres.get(name):
			if farm_names is None:
				farm_names = sorted(frappe.get_all("Farm", pluck="name"), key=len, reverse=True)
			for cc in cost_centres[name]:
				f = next((f for f in farm_names if cc.lower().startswith(f.lower())), None)
				if f:
					found.add(f)
		out[name] = {_site_of_farm(f) for f in found}
	return out


def _at_this_gate(po_names, site=None):
	"""The POs (order kept) a guard at this gate may see. site: the gate's
	site, already worked out by the caller; looked up when omitted."""
	site = site if site is not None else _gate_site()
	if not site:
		return list(po_names)
	sites = _po_sites(po_names)
	return [n for n in po_names if not sites.get(n) or site in sites[n]]


def _other_site_error(po_name, site=None):
	"""The refusal for a PO another site receives, else None."""
	if _at_this_gate([po_name], site):
		return None
	where = ", ".join(sorted(_po_sites([po_name]).get(po_name) or []))
	return po_name + " is for delivery at " + where + ", not this gate."


def _build_items_summary(po_name):
	items = frappe.get_all(
		"Purchase Order Item",
		filters={"parent": po_name},
		fields=["item_code", "item_name", "qty", "uom", "received_qty"],
		order_by="idx asc",
	)
	parts = []
	for it in items:
		pending = (it.qty or 0) - (it.received_qty or 0)
		label = it.item_name or it.item_code
		parts.append(label + " (" + str(pending) + " " + (it.uom or "") + " pending)")
	return ", ".join(parts)


def _resolve_purchase_order(reference):
	"""reference may be the PO number itself (what the driver's paperwork
	usually carries), or a supplier name/fragment when it doesn't — falls
	back to that supplier's most recent still-open PO."""
	if frappe.db.exists("Purchase Order", reference):
		return reference

	supplier = frappe.db.get_value(
		"Supplier",
		{"disabled": 0, "supplier_name": ["like", "%" + reference + "%"]},
		"name",
	)
	if not supplier:
		return None

	po = frappe.get_all(
		"Purchase Order",
		filters={
			"supplier": supplier,
			"status": ["in", list(AUTHORIZED_PO_STATUSES)],
			"docstatus": 1,
		},
		order_by="transaction_date desc",
		pluck="name",
		limit=50,
	)
	po = _at_this_gate(po)
	return po[0] if po else None


def _lookup(reference):
	po_name = _resolve_purchase_order(reference)
	if not po_name:
		return None

	po = frappe.db.get_value(
		"Purchase Order",
		po_name,
		["name", "supplier", "supplier_name", "status", "docstatus", "transaction_date", "schedule_date"],
		as_dict=True,
	)
	if not po:
		return None

	supplier_active = not frappe.db.get_value("Supplier", po.supplier, "disabled")
	authorized = po.docstatus == 1 and po.status in AUTHORIZED_PO_STATUSES and supplier_active

	return {
		"purchase_order": po.name,
		"supplier": po.supplier,
		"supplier_name": po.supplier_name,
		"po_status": po.status,
		"supplier_active": supplier_active,
		"transaction_date": str(po.transaction_date) if po.transaction_date else None,
		"schedule_date": str(po.schedule_date) if po.schedule_date else None,
		"items_summary": _build_items_summary(po.name),
		"is_authorized": authorized,
	}


@frappe.whitelist()
def search_receiving_for_gate(reference):
	"""Guard types/scans the PO number off the delivery paperwork, or the
	supplier's name if that's all they have. Read-only — never touches the
	Purchase Order."""
	require_feature("feature_gate_receiving")
	reference = (reference or "").strip()
	if not reference:
		frappe.response["message"] = {"found": False, "error": "A PO number or supplier name is required."}
		return

	try:
		match = _lookup(reference)
	except Exception as e:
		frappe.log_error("search_receiving_for_gate", str(e))
		match = None

	wrong_site = match and _other_site_error(match["purchase_order"])
	if wrong_site:
		frappe.response["message"] = {"found": False, "error": wrong_site}
	elif match:
		match["found"] = True
		frappe.response["message"] = match
	else:
		frappe.response["message"] = {
			"found": False,
			"error": "No active Purchase Order found for that reference.",
		}


@frappe.whitelist()
def supplier_matches(query=None):
	"""Type-ahead for the receiving check: active suppliers whose name starts
	with what the guard typed (then those that only contain it), each with
	how many open Purchase Orders it has - so the guard picks the right
	supplier instead of the server guessing the first name that matches."""
	require_feature("feature_gate_receiving")
	query = (query or "").strip()
	if len(query) < 2:
		return []
	esc = query.replace("%", "").replace("_", "\\_")
	rows = frappe.db.sql(
		"""
		SELECT s.name AS supplier, s.supplier_name,
			(s.supplier_name LIKE %(starts)s OR s.name LIKE %(starts)s) AS starts
		FROM `tabSupplier` s
		WHERE s.disabled = 0 AND (s.supplier_name LIKE %(contains)s OR s.name LIKE %(contains)s)
		ORDER BY starts DESC, s.supplier_name ASC
		LIMIT 20
		""",
		{"contains": "%" + esc + "%", "starts": esc + "%"},
		as_dict=True,
	)
	# Open POs counted only where this gate receives them.
	open_pos = frappe.get_all(
		"Purchase Order",
		filters={
			"supplier": ["in", [r.supplier for r in rows] or [""]],
			"docstatus": 1,
			"status": ["in", list(AUTHORIZED_PO_STATUSES)],
		},
		fields=["name", "supplier"],
		limit_page_length=0,
	)
	here = set(_at_this_gate([p.name for p in open_pos]))
	counts = {}
	for p in open_pos:
		if p.name in here:
			counts[p.supplier] = counts.get(p.supplier, 0) + 1
	for r in rows:
		r["open_pos"] = counts.get(r.supplier, 0)
		del r["starts"]
	return sorted(
		rows,
		key=lambda r: (
			not (r.supplier_name or "").lower().startswith(query.lower()) and not r.supplier.lower().startswith(query.lower()),
			-r.open_pos,
			(r.supplier_name or "").lower(),
		),
	)


@frappe.whitelist()
def supplier_purchase_orders(supplier=None):
	"""Every open (authorised) Purchase Order of one supplier, newest first,
	with what is still to be delivered on each - the guard matches the
	goods on the truck to the right PO."""
	require_feature("feature_gate_receiving")
	if not supplier:
		return []
	pos = frappe.get_all(
		"Purchase Order",
		filters={"supplier": supplier, "docstatus": 1, "status": ["in", list(AUTHORIZED_PO_STATUSES)]},
		fields=["name", "supplier_name", "status", "transaction_date", "schedule_date", "company"],
		order_by="transaction_date desc, creation desc",
		limit=200,
	)
	here = set(_at_this_gate([p.name for p in pos]))
	pos = [p for p in pos if p.name in here][:50]
	for po in pos:
		po["transaction_date"] = str(po.transaction_date) if po.transaction_date else None
		po["schedule_date"] = str(po.schedule_date) if po.schedule_date else None
		po["items_summary"] = _build_items_summary(po.name)
	return pos


@frappe.whitelist()
def search_receiving_by_supplier_badge(reference):
	"""Guard scans a Supplier Badge's QR instead of typing a PO number.
	Unlike search_receiving_for_gate (which resolves to that supplier's
	single most-recent open PO for a quick manual reference lookup), this
	returns EVERY currently open PO for the badge's supplier - a badge
	holder can easily have more than one delivery in flight at once, and
	the guard needs to pick the right one for the truck actually at the
	gate, not have one silently guessed for them."""
	require_feature("feature_gate_receiving")
	require_feature("feature_supplier_badges")
	reference = (reference or "").strip()
	if not reference:
		frappe.response["message"] = {"found": False, "error": "A badge reference is required."}
		return

	# A badge's printed QR now encodes a public info-page URL (see
	# supplier_badge_qr.py) rather than the bare doctype name, so a scan
	# from either the gate app's own scanner or someone's plain camera
	# resolves the same badge. Pull the "badge" query param back out if
	# that's what we got; fall through to treating it as a bare name
	# otherwise, for any badge printed before this change.
	if "supplier-badge?" in reference:
		parsed = urllib.parse.urlparse(reference)
		qs = urllib.parse.parse_qs(parsed.query)
		reference = (qs.get("badge") or [reference])[0]

	badge = frappe.db.get_value(
		"Gate Badge", {"name": reference, "badge_type": "Supplier"}, ["name", "status", "supplier"], as_dict=True
	)
	if not badge:
		log_unauthorized_access(
			"Invalid Badge Scan",
			reference,
			"Supplier Badge scan at gate receiving found no Supplier Badge record for '" + reference + "'.",
		)
		frappe.response["message"] = {"found": False, "error": "No Supplier Badge found for that reference."}
		return
	if badge.status != "Issued" or not badge.supplier:
		log_unauthorized_access(
			"Invalid Badge Scan",
			badge.name,
			"Supplier Badge " + badge.name + " scanned at gate receiving is not Issued/assigned to a supplier (status: "
			+ (badge.status or "Available") + ").",
		)
		frappe.response["message"] = {
			"found": False,
			"error": "This badge is not currently assigned to a supplier (status: " + (badge.status or "Available") + ").",
		}
		return

	po_names = frappe.get_all(
		"Purchase Order",
		filters={
			"supplier": badge.supplier,
			"status": ["in", list(AUTHORIZED_PO_STATUSES)],
			"docstatus": 1,
		},
		order_by="transaction_date desc",
		pluck="name",
	)

	matches = []
	for name in _at_this_gate(po_names):
		try:
			m = _lookup(name)
		except Exception as e:
			frappe.log_error("search_receiving_by_supplier_badge", str(e))
			m = None
		if m:
			matches.append(m)

	supplier_name = frappe.db.get_value("Supplier", badge.supplier, "supplier_name") or badge.supplier
	frappe.response["message"] = {
		"found": bool(matches),
		"badge": badge.name,
		"supplier": badge.supplier,
		"supplier_name": supplier_name,
		"matches": matches,
		"error": None if matches else "No open Purchase Orders for " + supplier_name + " right now.",
	}


def _resolve_receiving_recipients(warehouse):
	"""Who to tell that a PO's delivery just cleared the gate. The target
	Warehouse's own contact email (a native ERPNext field, Warehouse ->
	Contact Info -> Email Address) is the accurate, specific signal when
	it's set - and it only gets more accurate over time as stores fill
	theirs in, with zero code change needed here. Falls back to whoever
	Security Ops Settings' Notification Rules configure for "receiving"
	(Stock User role, if left unconfigured) when the PO has no target
	warehouse set, or that warehouse has no contact email configured yet -
	real PO data checked on this site shows both cases happen regularly
	(~30% of open POs have no set_warehouse at all), so this can't be the
	only path."""
	if warehouse:
		email = frappe.db.get_value("Warehouse", warehouse, "email_id")
		if email:
			return [email]

	return resolve_notification_users("receiving")


def _notify_receiving_team(doc, match):
	"""Best-effort - a notification failure must never undo or block the
	gate verification that already happened; the audit record is what
	matters most, this is a courtesy heads-up on top of it."""
	try:
		warehouse = frappe.db.get_value("Purchase Order", doc.purchase_order, "set_warehouse")
		recipients = _resolve_receiving_recipients(warehouse)
		if not recipients:
			return

		# Every value below is guard-entered or supplier-controlled free
		# text (vehicle_no/driver_name are plain, unvalidated Data fields)
		# landing directly in an HTML email - escape_html on all of them,
		# same convention the wider Frappe/ERPNext codebase already uses
		# for exactly this (e.g. erpnext/stock/reorder_item.py) - unescaped
		# string concatenation here would let anyone who can call this
		# whitelisted method inject arbitrary HTML into every recipient's
		# inbox (a phishing link, a tracking pixel, or just broken markup).
		# Every value here is guard-entered or supplier-controlled free text;
		# the branded template (api/email_branding.py) escapes all of it.
		from upande_security.api.email_branding import render

		supplier_name = match.get("supplier_name") or doc.supplier
		po_name = doc.purchase_order
		company = frappe.db.get_value("Purchase Order", po_name, "company")
		farm = _warehouse_farm(warehouse) if warehouse else None

		subject = "Incoming delivery: " + po_name + " from " + supplier_name
		body = render(
			company,
			farm,
			eyebrow="Incoming Delivery",
			title="A Delivery Has Cleared the Gate",
			banner_label="Headed to " + warehouse if warehouse else "Cleared the gate",
			banner_title=supplier_name,
			banner_sub=po_name,
			intro=supplier_name + " has cleared the gate for " + po_name
			+ (" and is headed to " + warehouse + "." if warehouse else "."),
			rows_title="Delivery Details",
			rows=[
				{"label": "Supplier", "value": supplier_name, "strong": True},
				("Purchase Order", po_name),
				("Headed to", warehouse),
				("Vehicle", doc.vehicle_no),
				("Driver", doc.driver_name),
				("Gate record", doc.name),
			],
			note_label="Items",
			note=doc.items_summary,
			cta_label="Open Purchase Order",
			cta_url=frappe.utils.get_url_to_form("Purchase Order", po_name),
			reference=doc.name,
			sent_by="gate",
		)

		# Queued (not now=True) deliberately - the guard's verify request
		# shouldn't wait on a live SMTP round-trip, and queuing degrades
		# gracefully (retried by Frappe's own scheduler) instead of a
		# synchronous send failure right here if the outgoing mail server
		# is briefly unreachable.
		frappe.sendmail(recipients=recipients, subject=subject, message=body)
	except Exception as e:
		frappe.log_error("gate_receiving _notify_receiving_team failed for " + doc.name, str(e))


def _farm_for_this_guard():
	from upande_security.api.gate_vehicle import _resolve_checking_farm

	return _resolve_checking_farm(frappe.session.user)


def _supplier_party(doc, match):
	"""Who a delivery's carried items belong to: the driver, for the supplier."""
	return {
		"party_type": "Supplier",
		"carried_by": doc.driver_name or match.get("supplier_name") or doc.supplier,
		"supplier": doc.supplier,
		"farm": doc.farm,
		"company": (frappe.db.get_value("Farm", doc.farm, "company") if doc.farm else None)
		or frappe.db.get_value("Purchase Order", doc.purchase_order, "company"),
	}


def _gate_for_this_guard(gate):
	"""The gate picked in the app, else the calling guard's farm's main gate,
	else "Main Gate"."""
	from upande_security.api.gate_movement import resolve_gate
	from upande_security.api.gate_vehicle import _resolve_checking_farm

	return resolve_gate(gate, _resolve_checking_farm(frappe.session.user))


def _verify_receiving_one(
	reference,
	gate_verification_status,
	vehicle_no=None,
	driver_name=None,
	remarks=None,
	gate=None,
	items=None,
	delivery_group=None,
	purpose=None,
):
	"""Core single-PO verification: creates the actual audit record — a NEW
	Gate Receiving Verification document, never an edit to the Purchase
	Order. Re-resolves the PO fresh (rather than trusting whatever the
	client cached from the search call) so the snapshot reflects the
	document at the moment of the actual gate decision, not whenever the
	guard first looked it up.

	Returns a result dict rather than writing frappe.response directly, so
	both the single-PO and bulk (multi-PO, one badge scan) verify endpoints
	share this exact logic instead of drifting apart over time."""
	match = _lookup(reference)
	if not match:
		return {"reference": reference, "error": "No active Purchase Order found for that reference."}
	wrong_site = _other_site_error(match["purchase_order"])
	if wrong_site:
		return {"reference": reference, "error": wrong_site}

	doc = frappe.new_doc("Gate Receiving Verification")
	doc.purchase_order = match["purchase_order"]
	doc.supplier = match["supplier"]
	doc.po_status = match["po_status"]
	doc.supplier_active = 1 if match["supplier_active"] else 0
	doc.items_summary = match["items_summary"]
	doc.vehicle_no = vehicle_no
	doc.driver_name = driver_name
	doc.gate_verification_status = gate_verification_status
	doc.gate_verified_by = frappe.session.user
	doc.gate = _gate_for_this_guard(gate)
	doc.farm = _farm_for_this_guard()
	doc.gate_arrival_time = frappe.utils.now_datetime()
	doc.remarks = remarks
	if purpose and frappe.get_meta("Gate Receiving Verification").has_field("visit_purpose"):
		doc.visit_purpose = (purpose or "").strip() or None
	doc.delivery_group = delivery_group
	doc.insert(ignore_permissions=True)
	if not doc.delivery_group:
		doc.db_set("delivery_group", doc.name, update_modified=False)
	rows = clean_items(items) if items and is_feature_enabled("feature_carried_items") else []
	if rows:
		replace_items("Gate Receiving Verification", doc.name, rows, _supplier_party(doc, match))
	frappe.db.commit()

	# Only a genuinely cleared truck is worth telling the store about - a
	# Rejected one never reaches them, there's nothing incoming to expect.
	if gate_verification_status == "Verified":
		_notify_receiving_team(doc, match)
	elif gate_verification_status == "Rejected":
		# Best-effort, never raises - see log_unauthorized_access's own
		# docstring. Farm is resolved best-effort via the PO's own target
		# Warehouse -> Warehouse.custom_farm (an upande_kaitet custom
		# field, not native ERPNext) - Purchase Order itself carries no
		# direct Farm link, so this is a real gap when set_warehouse is
		# blank or its Warehouse has no farm set (real PO data on this site
		# shows both cases happen - see _resolve_receiving_recipients'
		# own docstring on the ~30% figure).
		company = frappe.db.get_value("Purchase Order", doc.purchase_order, "company")
		farm = None
		warehouse = frappe.db.get_value("Purchase Order", doc.purchase_order, "set_warehouse")
		if warehouse:
			farm = frappe.db.get_value("Warehouse", warehouse, "custom_farm")
		detail = (
			"Gate Receiving Verification " + doc.name + " for Purchase Order " + doc.purchase_order
			+ " (supplier " + (match.get("supplier_name") or doc.supplier or "") + ") was rejected at the gate."
		)
		if doc.po_status:
			detail = detail + " PO status at verification: " + doc.po_status + "."
		if remarks:
			detail = detail + " Remarks: " + remarks
		log_unauthorized_access("Gate Receiving Rejected", doc.purchase_order, detail, company, farm)

	return {
		"name": doc.name,
		"purchase_order": doc.purchase_order,
		"gate_verification_status": doc.gate_verification_status,
		"is_authorized": match.get("is_authorized"),
		"supplier": doc.supplier,
		"supplier_name": match.get("supplier_name"),
		# Whether this supplier already has a badge in circulation - drives
		# the mobile "Issue a badge for next time" prompt after a Verified
		# decision. Always true for a bulk (badge-scan-originated) verify,
		# since reaching that path already required an Issued badge.
		"has_badge": bool(
			frappe.db.exists("Gate Badge", {"badge_type": "Supplier", "supplier": doc.supplier, "status": "Issued"})
		),
	}


@frappe.whitelist()
def verify_receiving_at_gate(
	reference, gate_verification_status, vehicle_no=None, driver_name=None, remarks=None, gate=None, items=None,
	purpose=None,
):
	require_feature("feature_gate_receiving")
	reference = (reference or "").strip()
	gate_verification_status = (gate_verification_status or "").strip()
	if gate_verification_status not in ("Verified", "Rejected"):
		frappe.throw(_("gate_verification_status must be 'Verified' or 'Rejected'."))

	frappe.response["message"] = _verify_receiving_one(
		reference, gate_verification_status, vehicle_no, driver_name, remarks, gate, items=items, purpose=purpose
	)


@frappe.whitelist()
def verify_receiving_at_gate_bulk(
	references, gate_verification_status, vehicle_no=None, driver_name=None, remarks=None, gate=None, items=None,
	purpose=None,
):
	"""Same as verify_receiving_at_gate, but for every PO the guard selected
	off one Supplier Badge scan in one action — one driver can be carrying
	goods for several open POs, so instead of scanning/verifying each PO
	one at a time, the guard picks all of them and this releases the lot
	together against the one truck/driver at the gate.

	Each PO still gets its OWN Gate Receiving Verification record — the
	full per-PO audit trail is unchanged, this only collapses the guard's
	taps, not the underlying data model."""
	require_feature("feature_gate_receiving")
	gate_verification_status = (gate_verification_status or "").strip()
	if gate_verification_status not in ("Verified", "Rejected"):
		frappe.throw(_("gate_verification_status must be 'Verified' or 'Rejected'."))

	if isinstance(references, str):
		try:
			references = frappe.parse_json(references)
		except Exception:
			references = [references]

	if not references:
		frappe.response["message"] = {"results": [], "error": "At least one reference is required."}
		return

	# One truck: its items go on the first record, and every record shares
	# that record's name as delivery_group so they leave together.
	results = []
	group = None
	for ref in references:
		ref = (ref or "").strip()
		if not ref:
			continue
		try:
			result = _verify_receiving_one(
				ref,
				gate_verification_status,
				vehicle_no,
				driver_name,
				remarks,
				gate,
				items=None if group else items,
				delivery_group=group,
				purpose=purpose,
			)
			if not group and result.get("name"):
				group = result["name"]
			results.append(result)
		except Exception as e:
			frappe.log_error("verify_receiving_at_gate_bulk for " + str(ref), str(e))
			results.append({"reference": ref, "error": str(e)})

	frappe.response["message"] = {"results": results}


def _delivery_records(name):
	"""Every Gate Receiving Verification released together with this one off
	the same truck (same delivery_group), this one included."""
	group = frappe.db.get_value("Gate Receiving Verification", name, "delivery_group")
	if not group:
		return [name] if frappe.db.exists("Gate Receiving Verification", name) else []
	return frappe.get_all(
		"Gate Receiving Verification", filters={"delivery_group": group}, pluck="name", order_by="creation asc"
	)


def _delivery_items(names):
	return item_rows("Gate Receiving Verification", names)


@frappe.whitelist()
def list_receivings_awaiting_departure():
	"""Supplier trucks checked in (Verified) at this guard's farm in the last
	7 days and not yet departed - one entry per truck. Read from the server,
	so whichever guard is at the gate when the truck leaves sees it."""
	require_feature("feature_gate_receiving")
	farm = _farm_for_this_guard()
	filters = {
		"gate_verification_status": "Verified",
		"gate_departure_time": ["is", "not set"],
		"creation": [">=", frappe.utils.add_days(frappe.utils.now_datetime(), -7)],
	}
	if farm:
		filters["farm"] = farm
	rows = frappe.get_all(
		"Gate Receiving Verification",
		filters=filters,
		fields=["name", "purchase_order", "supplier", "vehicle_no", "driver_name", "gate_arrival_time", "delivery_group"],
		order_by="gate_arrival_time desc",
	)
	trucks = {}
	for r in rows:
		key = r.delivery_group or r.name
		t = trucks.setdefault(
			key,
			{
				"name": key,
				"purchase_orders": [],
				"supplier": r.supplier,
				"supplier_name": frappe.db.get_value("Supplier", r.supplier, "supplier_name") or r.supplier,
				"vehicle_no": r.vehicle_no,
				"driver_name": r.driver_name,
				"arrived_at": str(r.gate_arrival_time or ""),
			},
		)
		t["purchase_orders"].append(r.purchase_order)
	for key, t in trucks.items():
		t["items_inside"] = len(
			[i for i in _delivery_items(_delivery_records(key)) if i.exit_status == "Inside"]
		)
	return list(trucks.values())


def _receipt_name(reference):
	"""A receipt from a scan (the gate copy's QR is .../app/purchase-receipt/<name>)
	or a typed number."""
	reference = (reference or "").strip()
	if "/purchase-receipt/" in reference:
		reference = urllib.parse.unquote(reference.split("/purchase-receipt/", 1)[1].split("?", 1)[0].strip("/"))
	return reference


def _check_receipt(names, reference):
	"""The Purchase Receipt the driver shows on the way out, checked against
	this truck: it must exist, not be cancelled, be for this supplier, cover
	one of the truck's purchase orders and be dated on or after its arrival.
	Returns its summary, or throws saying what is wrong."""
	receipt = _receipt_name(reference)
	if not receipt:
		frappe.throw(_("Scan or enter the receipt note number."))
	pr = frappe.db.get_value(
		"Purchase Receipt", receipt, ["name", "supplier", "supplier_name", "docstatus", "posting_date"], as_dict=True
	)
	if not pr:
		frappe.throw(_("No goods receipt {0} found.").format(frappe.bold(receipt)))
	if pr.docstatus == 2:
		frappe.throw(_("Goods receipt {0} was cancelled.").format(frappe.bold(pr.name)))
	records = frappe.get_all(
		"Gate Receiving Verification",
		filters={"name": ["in", names]},
		fields=["name", "purchase_order", "supplier", "gate_arrival_time"],
	)
	supplier = records[0].supplier if records else None
	if supplier and pr.supplier != supplier:
		frappe.throw(
			_("Goods receipt {0} is for {1}, not {2}.").format(
				frappe.bold(pr.name),
				frappe.db.get_value("Supplier", pr.supplier, "supplier_name") or pr.supplier,
				frappe.db.get_value("Supplier", supplier, "supplier_name") or supplier,
			)
		)
	orders = set(
		frappe.get_all("Purchase Receipt Item", filters={"parent": pr.name}, pluck="purchase_order")
	)
	matched = [r for r in records if r.purchase_order in orders]
	if not matched:
		frappe.throw(
			_("Goods receipt {0} is not for this truck's order ({1}).").format(
				frappe.bold(pr.name), ", ".join(sorted({r.purchase_order for r in records}))
			)
		)
	arrived = min(frappe.utils.getdate(r.gate_arrival_time) for r in matched if r.gate_arrival_time) if any(
		r.gate_arrival_time for r in matched
	) else None
	if arrived and frappe.utils.getdate(pr.posting_date) < arrived:
		frappe.throw(
			_("Goods receipt {0} is dated {1}, before this truck arrived ({2}).").format(
				frappe.bold(pr.name), frappe.utils.formatdate(pr.posting_date), frappe.utils.formatdate(arrived)
			)
		)
	return {
		"receipt": pr.name,
		"supplier_name": pr.supplier_name or pr.supplier,
		"posting_date": str(pr.posting_date),
		"submitted": pr.docstatus == 1,
		"purchase_orders": sorted({r.purchase_order for r in matched}),
		"records": [r.name for r in matched],
		"items": frappe.db.count("Purchase Receipt Item", {"parent": pr.name}),
	}


@frappe.whitelist()
def check_receiving_receipt(name, receipt):
	"""Preview for the exit screen: does this receipt note belong to this
	truck? Soft-fails with {error} so the guard can rescan."""
	require_feature("feature_gate_receiving")
	try:
		return _check_receipt(_delivery_records(name), receipt)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		return {"error": frappe.utils.strip_html(str(e))}


@frappe.whitelist()
def get_receiving_departure(name):
	"""What the exit check needs for one truck: its delivery records and the
	items declared at entry that are still inside."""
	require_feature("feature_gate_receiving")
	names = _delivery_records(name)
	if not names:
		frappe.throw(_("Gate Receiving Verification {0} not found.").format(name))
	first = frappe.db.get_value(
		"Gate Receiving Verification", names[0], ["supplier", "vehicle_no", "driver_name", "gate_departure_time"], as_dict=True
	)
	items = _delivery_items(names) if is_feature_enabled("feature_carried_items") else []
	return {
		"name": names[0],
		"records": names,
		"supplier_name": frappe.db.get_value("Supplier", first.supplier, "supplier_name") or first.supplier,
		"vehicle_no": first.vehicle_no,
		"driver_name": first.driver_name,
		"departed": bool(first.gate_departure_time),
		"items": [i for i in items if i.exit_status == "Inside"],
		# The exit check also asks for the goods receipt (or why there is none).
		"receipt_required": True,
	}


@frappe.whitelist()
def confirm_receiving_departure(
	name, items_out=None, extra_items=None, receipts=None, no_receipt_reason=None, supplier_delivery_note=None
):
	"""Confirms the truck has left after dropping off goods — offloading
	takes time, so this is a separate call from verify_receiving_at_gate,
	not a field set at arrival. name here is the Gate Receiving
	Verification record's own name, not the Purchase Order's. Every record
	released with it off the same truck departs too.

	Exit check (feature_carried_items) - sent by app builds that have it;
	an older build sends neither and items stay as they were:
	- items_out: the declared items the guard saw leave. Every other
	  declared item still Inside becomes "Not seen leaving".
	- extra_items: anything leaving that was NOT declared at entry -
	  [{item, qty?, serial_notes?, supporting_document?, supporting_document_file?}].
	  Each needs a supporting document (a reference, a file, or both);
	  without one the departure is refused, so nothing leaves unaccounted.

	Goods receipt - also sent only by app builds that have it:
	- receipts: the Purchase Receipt(s) the driver shows (scanned QR or
	  number), each checked against this truck (_check_receipt) and saved on
	  the delivery record of the order it covers.
	- supplier_delivery_note: stores have not posted the receipt yet (on live
	  about 1 in 4 is posted a day or more later) - the number on the
	  driver's delivery note is kept, and match_pending_receipts links the
	  receipt once stores post it with that number, or alerts security if
	  none turns up within RECEIPT_GRACE_DAYS.
	- no_receipt_reason: why there is none (load rejected, nothing
	  offloaded...) - reported to security as Delivery Without Receipt."""
	require_feature("feature_gate_receiving")
	names = _delivery_records(name)
	if not names:
		frappe.response["message"] = {"error": "Gate Receiving Verification " + str(name) + " not found."}
		return

	if isinstance(items_out, str):
		items_out = frappe.parse_json(items_out) if items_out.strip() else None
	if isinstance(extra_items, str):
		extra_items = frappe.parse_json(extra_items) if extra_items.strip() else None
	if isinstance(receipts, str):
		receipts = frappe.parse_json(receipts) if receipts.strip().startswith("[") else ([receipts] if receipts.strip() else None)
	no_receipt_reason = (no_receipt_reason or "").strip()
	supplier_delivery_note = (supplier_delivery_note or "").strip()

	# Proof of delivery first - nothing is written if it does not hold up.
	receipt_by_record = {}
	if receipts:
		for reference in receipts:
			checked = _check_receipt(names, reference)
			for record in checked["records"]:
				receipt_by_record.setdefault(record, checked["receipt"])
	elif receipts is not None or no_receipt_reason or supplier_delivery_note:
		if not no_receipt_reason and not supplier_delivery_note:
			frappe.throw(_("Scan the goods receipt note, enter the supplier's delivery note number, or say why there is none."))

	now = frappe.utils.now_datetime()
	not_seen = []
	recorded_extra = []
	if is_feature_enabled("feature_carried_items") and (items_out is not None or extra_items):
		extras = []
		for it in extra_items or []:
			item = str(it.get("item") or "").strip()
			if not item:
				continue
			doc_ref = str(it.get("supporting_document") or "").strip()
			doc_file = str(it.get("supporting_document_file") or "").strip()
			if not doc_ref and not doc_file:
				frappe.throw(
					_("{0} was not declared on the way in. Record its supporting document (reference or photo) before the truck leaves.").format(
						frappe.bold(item)
					)
				)
			try:
				qty = max(int(it.get("qty") or 1), 1)
			except (TypeError, ValueError):
				qty = 1
			extras.append((item, qty, str(it.get("serial_notes") or "").strip(), doc_ref, doc_file))

		if items_out is not None:
			not_seen = [r.item for r in mark_exit(_delivery_items(names), items_out)]

		if extras:
			grv = frappe.get_doc("Gate Receiving Verification", names[0])
			party = _supplier_party(grv, {"supplier_name": frappe.db.get_value("Supplier", grv.supplier, "supplier_name")})
			for item, qty, notes, doc_ref, doc_file in extras:
				extra = frappe.new_doc("Registered Personal Item")
				extra.update({k: v for k, v in party.items() if v})
				extra.update(
					{
						"reference_doctype": "Gate Receiving Verification",
						"reference_name": grv.name,
						"item": item,
						"qty": qty,
						"serial_notes": notes,
						"declared_at": "Exit",
						"entry_time": now,
						"recorded_by": frappe.session.user,
						"exit_status": "Left with document",
						"exit_time": now,
						"exit_checked_by": frappe.session.user,
						"supporting_document": doc_ref,
						"supporting_document_file": doc_file,
					}
				)
				extra.insert(ignore_permissions=True)
				recorded_extra.append(item)

	for record in names:
		grv = frappe.db.get_value("Gate Receiving Verification", record, ["name", "supplier_badge"], as_dict=True)
		updates = {"gate_departure_time": now}
		if record in receipt_by_record:
			updates["purchase_receipt"] = receipt_by_record[record]
		elif supplier_delivery_note:
			updates["supplier_delivery_note"] = supplier_delivery_note
		elif no_receipt_reason:
			updates["no_receipt_reason"] = no_receipt_reason
		frappe.db.set_value("Gate Receiving Verification", record, updates)
		live_update("Gate Receiving Verification", record)
		# Release any badge issued for this delivery back into the pool, same
		# mechanic as Contractor Gate Checkout releasing a Supplier Badge on
		# the contractor side - reusable across many different suppliers, not
		# permanently tied to this one.
		if grv.supplier_badge:
			frappe.db.set_value(
				"Gate Badge",
				grv.supplier_badge,
				{"status": "Available", "current_receiving": None, "supplier": None},
			)

	if supplier_delivery_note and not receipt_by_record:
		# Stores may have posted it already, with that delivery note number.
		match_pending_receipts(names)
	if no_receipt_reason and not receipt_by_record and not supplier_delivery_note:
		first = frappe.db.get_value(
			"Gate Receiving Verification", names[0], ["supplier", "farm", "purchase_order", "vehicle_no"], as_dict=True
		)
		log_unauthorized_access(
			"Delivery Without Receipt",
			names[0],
			"Supplier truck "
			+ (first.vehicle_no or "")
			+ " ("
			+ (frappe.db.get_value("Supplier", first.supplier, "supplier_name") or first.supplier or "")
			+ ", PO "
			+ ", ".join(sorted({frappe.db.get_value("Gate Receiving Verification", n, "purchase_order") for n in names}))
			+ ") left without a goods receipt. Reason: "
			+ no_receipt_reason,
			frappe.db.get_value("Farm", first.farm, "company") if first.farm else None,
			first.farm,
		)

	frappe.db.commit()
	frappe.response["message"] = {
		"name": name,
		"records": names,
		"purchase_receipts": sorted(set(receipt_by_record.values())),
		"gate_departure_time": str(now),
		"not_seen_leaving": not_seen,
		"left_with_document": recorded_extra,
	}


@frappe.whitelist()
def issue_supplier_badge_for_receiving(name, badge_number):
	"""Issues/assigns a Supplier Badge to the supplier behind an already-
	verified Gate Receiving Verification record, so a future delivery from
	the same supplier can be found by scanning the badge instead of typing
	the PO/name again (see search_receiving_by_supplier_badge). Mirrors
	Issue Supplier Badge's contractor-side logic exactly, but keyed to a
	Gate Receiving Verification record instead of an Appointment - there is
	no Appointment anywhere in this flow.

	Released back to Available by confirm_receiving_departure above,
	exactly like Contractor Gate Checkout releases the contractor-side
	one."""
	require_feature("feature_gate_receiving")
	require_feature("feature_supplier_badges")
	name = (name or "").strip()
	if not name:
		frappe.response["message"] = {"error": "name is required"}
		return

	try:
		badge_number = int(badge_number)
	except Exception:
		frappe.response["message"] = {"error": "badge_number must be a number"}
		return

	grv = frappe.db.get_value(
		"Gate Receiving Verification",
		name,
		["name", "supplier", "purchase_order", "supplier_badge"],
		as_dict=True,
	)
	if not grv:
		frappe.response["message"] = {"error": "Gate Receiving Verification " + name + " not found"}
		return
	if grv.supplier_badge:
		frappe.response["message"] = {
			"error": "A badge is already issued for this delivery (" + grv.supplier_badge + ")"
		}
		return

	company = frappe.db.get_value("Purchase Order", grv.purchase_order, "company")
	if not company:
		frappe.response["message"] = {
			"error": "Could not determine the company for this Purchase Order"
		}
		return

	badge = frappe.db.get_value(
		"Gate Badge",
		{"badge_type": "Supplier", "company": company, "badge_number": badge_number},
		["name", "status", "current_receiving"],
		as_dict=True,
	)
	if not badge:
		frappe.response["message"] = {
			"error": "Badge " + str(badge_number) + " does not exist for " + company
		}
		return
	if badge.status == "Issued" and badge.current_receiving != name:
		frappe.response["message"] = {
			"error": "Badge " + str(badge_number) + " (" + company + ") is already issued elsewhere"
		}
		return

	# Same optimistic-concurrency protection as issue_supplier_badge /
	# issue_visitor_badge - load + save, not a raw set_value.
	badge_doc = frappe.get_doc("Gate Badge", badge.name)
	badge_doc.status = "Issued"
	badge_doc.current_receiving = name
	badge_doc.current_appointment = None
	badge_doc.supplier = grv.supplier
	try:
		badge_doc.save(ignore_permissions=True)
	except frappe.TimestampMismatchError:
		frappe.response["message"] = {
			"error": "Badge "
			+ str(badge_number)
			+ " ("
			+ company
			+ ") was just issued elsewhere - rescan or pick a different badge."
		}
		return

	frappe.db.set_value("Gate Receiving Verification", name, "supplier_badge", badge.name)
	live_update("Gate Receiving Verification", name)
	frappe.db.commit()

	supplier_name = frappe.db.get_value("Supplier", grv.supplier, "supplier_name") or grv.supplier
	frappe.response["message"] = {
		"badge_number": badge_number,
		"company": company,
		"supplier": grv.supplier,
		"supplier_name": supplier_name,
	}


# Goods receipts posted after the truck left -------------------------------

RECEIPT_GRACE_DAYS = 3


def match_pending_receipts(names=None):
	"""Link deliveries that left on the supplier's delivery note number to the
	Purchase Receipt stores post with that number (same supplier; the one for
	the delivery's order when there are several). A delivery still without a
	receipt RECEIPT_GRACE_DAYS after it left is reported to security, once.
	Hourly (hooks.py), and straight away when a truck leaves on a delivery
	note number."""
	filters = {
		"gate_departure_time": ["is", "set"],
		"purchase_receipt": ["is", "not set"],
		"supplier_delivery_note": ["is", "set"],
	}
	if names:
		filters["name"] = ["in", names]
	for grv in frappe.get_all(
		"Gate Receiving Verification",
		filters=filters,
		fields=["name", "supplier", "purchase_order", "supplier_delivery_note", "gate_departure_time", "receipt_alerted", "farm", "vehicle_no"],
	):
		receipts = frappe.db.sql(
			"""
			SELECT pr.name, MAX(pri.purchase_order = %(po)s) AS same_order
			FROM `tabPurchase Receipt` pr
			LEFT JOIN `tabPurchase Receipt Item` pri ON pri.parent = pr.name
			WHERE pr.supplier = %(supplier)s AND pr.docstatus < 2
			  AND TRIM(LOWER(pr.supplier_delivery_note)) = TRIM(LOWER(%(dn)s))
			GROUP BY pr.name
			ORDER BY same_order DESC, pr.creation ASC
			""",
			{"po": grv.purchase_order, "supplier": grv.supplier, "dn": grv.supplier_delivery_note},
			as_dict=True,
		)
		if receipts:
			frappe.db.set_value("Gate Receiving Verification", grv.name, "purchase_receipt", receipts[0].name, update_modified=False)
			continue
		overdue = frappe.utils.add_days(grv.gate_departure_time, RECEIPT_GRACE_DAYS) < frappe.utils.now_datetime()
		if overdue and not grv.receipt_alerted:
			log_unauthorized_access(
				"Delivery Without Receipt",
				grv.name,
				"No goods receipt posted "
				+ str(RECEIPT_GRACE_DAYS)
				+ " days after supplier truck "
				+ (grv.vehicle_no or "")
				+ " ("
				+ (frappe.db.get_value("Supplier", grv.supplier, "supplier_name") or grv.supplier or "")
				+ ", PO "
				+ (grv.purchase_order or "")
				+ ") left on delivery note "
				+ grv.supplier_delivery_note
				+ ".",
				frappe.db.get_value("Farm", grv.farm, "company") if grv.farm else None,
				grv.farm,
			)
			frappe.db.set_value("Gate Receiving Verification", grv.name, "receipt_alerted", 1, update_modified=False)
	frappe.db.commit()
