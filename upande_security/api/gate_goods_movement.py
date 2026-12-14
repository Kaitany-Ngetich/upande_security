# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Goods leaving the gate other than on a Delivery Note: farm-to-farm
transfers and purchase returns.

Both reuse the Dispatch Checks machinery (api/gate_dispatch.py) and its
record, Gate Dispatch Verification, told apart by movement_type:

* Farm Transfer - goods leaving one farm for another. Scanned out at the
  sending farm's gate (direction Exit) and in at the receiving farm's
  (direction Arrival, linked to its exit). A transfer whose two ends are on
  the same farm never passes a gate and is refused. An exit with no arrival
  after Security Ops Settings > transfer_overdue_hours is reported to the
  receiving farm's Security Heads (check_overdue_transfers, every 15 min).
* Purchase Return - goods going back to a supplier, on the return receipt.
  Scanned out once.

Which documents count, and which field the gate scans, are rows in Security
Ops Settings (farm_transfer_sources, purchase_return_sources), each a
Dispatch Source like the Delivery Note dispatch uses; a farm field there may
name a Farm or a Warehouse (the warehouse's farm is used). Read-only against
the source document, as dispatch is.

At the gate the guard also records who is carrying the goods (name, ID,
phone) and how (mode of transport, vehicle). Any item short of the paperwork
opens an Incident Report, as on dispatch.
"""

import urllib.parse

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from upande_security.api.feature_flags import is_feature_enabled, require_feature
from upande_security.api.gate_dispatch import (
	_auto_file_shortfall_incident,
	_gate_for_this_guard,
	_lookup_in_source,
)

GDV = "Gate Dispatch Verification"
TRANSFER, RETURN = "Farm Transfer", "Purchase Return"
KINDS = {
	TRANSFER: ("feature_farm_transfers", "farm_transfer_sources"),
	RETURN: ("feature_purchase_returns", "purchase_return_sources"),
}
MODES = ("Company Vehicle", "Supplier Vehicle", "Hired Vehicle", "Tractor", "Motorbike", "On Foot", "Courier", "Other")


def _enabled_kinds():
	return [k for k, (flag, _t) in KINDS.items() if is_feature_enabled(flag)]


def _sources(kind):
	settings = frappe.get_cached_doc("Security Ops Settings")
	return [r for r in settings.get(KINDS[kind][1]) or [] if r.enabled]


def _as_farm(value):
	"""A farm from a Farm or a Warehouse value."""
	if not value:
		return None
	if frappe.db.exists("Farm", value):
		return value
	return frappe.db.get_value("Warehouse", value, "custom_farm")


def _item_warehouse_farm(source, name, fieldname):
	"""The farm of the first item row's warehouse (s_warehouse / t_warehouse)
	when the document's own header field is blank - a Stock Entry with
	mixed warehouses keeps them only on its rows."""
	if not source.items_child_table:
		return None
	for row in frappe.get_doc(source.source_doctype, name).get(source.items_child_table) or []:
		farm = _as_farm(row.get(fieldname))
		if farm:
			return farm
	return None


def _farms(source, name, match):
	values = frappe.db.get_value(source.source_doctype, name,
		[f for f in (source.farm_field, source.to_farm_field) if f] or ["name"], as_dict=True) or {}
	from_farm = _as_farm(values.get(source.farm_field)) if source.farm_field else None
	to_farm = _as_farm(values.get(source.to_farm_field)) if source.to_farm_field else None
	from_farm = from_farm or _item_warehouse_farm(source, name, "s_warehouse") or _as_farm(match.get("farm"))
	to_farm = to_farm or _item_warehouse_farm(source, name, "t_warehouse")
	return from_farm, to_farm


def _verified(kind, doctype, name, direction):
	return frappe.db.get_value(GDV,
		{"movement_type": kind, "reference_doctype": doctype, "reference_name": name,
		 "direction": direction, "gate_verification_status": "Verified"},
		["name", "gate", "gate_verified_by", "gate_exit_time", "farm", "to_farm", "driver_name", "vehicle_no"],
		order_by="creation desc", as_dict=True)


def _find(reference):
	"""(kind, source, match) for the first enabled source holding reference."""
	for kind in _enabled_kinds():
		for source in _sources(kind):
			try:
				match = _lookup_in_source(source, reference)
			except Exception:
				frappe.log_error("gate_goods_movement lookup: " + source.source_doctype)
				continue
			if match:
				return kind, source, match
	return None, None, None


def _guard_farm():
	from upande_security.api.gate_vehicle import _resolve_checking_farm
	return _resolve_checking_farm(frappe.session.user)


def _who(user):
	return frappe.db.get_value("User", user, "full_name") or user


def _scanned_name(reference):
	"""A document number from a scan or typing. Gate copies carry the
	document's Desk link in their QR (.../app/stock-entry/<name>)."""
	reference = (reference or "").strip()
	if "/app/" in reference:
		tail = reference.split("/app/", 1)[1].split("?", 1)[0].split("#", 1)[0].strip("/")
		if "/" in tail:
			reference = urllib.parse.unquote(tail.split("/", 1)[1])
	return reference


def _resolve(reference):
	"""Everything the gate needs to decide, or {"error": ...}."""
	reference = _scanned_name(reference)
	if not reference:
		return {"error": _("Scan or type the document number.")}
	if not _enabled_kinds():
		return {"error": _("Farm transfers and purchase returns are not switched on.")}
	kind, source, match = _find(reference)
	if not match:
		return {"error": _("No farm transfer or purchase return found for {0}.").format(reference)}

	doctype, name = match["reference_doctype"], match["reference_name"]
	meta = frappe.get_meta(doctype)
	if meta.is_submittable and frappe.db.get_value(doctype, name, "docstatus") != 1:
		return {"error": _("{0} {1} is not submitted yet - goods cannot leave on a draft.").format(_(doctype), name)}
	if not match.get("is_authorized"):
		return {"error": _("{0} {1} is not a {2} ({3}).").format(_(doctype), name, kind.lower(), match.get("source_status") or "-")}

	out = {
		"movement_type": kind, "reference_doctype": doctype, "reference_name": name,
		"source_status": match.get("source_status"), "expected_items": match.get("expected_items") or [],
		"vehicle_no": match.get("vehicle_no"), "driver_name": match.get("driver_name"),
		"items_summary": match.get("items_summary"), "dispatch_datetime": match.get("dispatch_datetime"),
	}
	here = _guard_farm()
	exit_rec = _verified(kind, doctype, name, "Exit")

	if kind == RETURN:
		# Returns carry negative quantities in ERPNext; the gate counts goods.
		for it in out["expected_items"]:
			it["qty"] = abs(flt(it.get("qty")))
		out["from_farm"] = (_as_farm(match.get("farm")) or _item_warehouse_farm(source, name, "warehouse")
			or _item_warehouse_farm(source, name, "s_warehouse") or here)
		if exit_rec:
			return {"error": _("Return {0} already left through {1} at {2} ({3}).").format(
				name, exit_rec.gate or "the gate", frappe.utils.format_datetime(exit_rec.gate_exit_time), _who(exit_rec.gate_verified_by))}
		out["direction"] = "Exit"
		return out

	from_farm, to_farm = _farms(source, name, match)
	out.update(from_farm=from_farm, to_farm=to_farm)
	if not (from_farm and to_farm):
		return {"error": _("Cannot tell which farms transfer {0} is between - check its warehouses.").format(name)}
	if from_farm == to_farm:
		return {"error": _("Transfer {0} stays inside {1}; it does not pass a gate.").format(name, from_farm)}

	if not exit_rec:
		if here and here != from_farm:
			return {"error": _("Transfer {0} leaves from {1}; it has not been scanned out there yet.").format(name, from_farm)}
		out["direction"] = "Exit"
		return out

	arrived = _verified(kind, doctype, name, "Arrival")
	if arrived:
		return {"error": _("Transfer {0} already arrived at {1} at {2}.").format(
			name, to_farm, frappe.utils.format_datetime(arrived.gate_exit_time))}
	if here and here != to_farm:
		return {"error": _("Transfer {0} left {1} at {2} for {3}; scan it in at {3}.").format(
			name, from_farm, frappe.utils.format_datetime(exit_rec.gate_exit_time), to_farm)}
	out.update(direction="Arrival", exit_record=exit_rec.name, left_at=exit_rec.gate_exit_time,
		left_gate=exit_rec.gate, carried_by=exit_rec.driver_name, left_vehicle=exit_rec.vehicle_no)
	return out


@frappe.whitelist()
def search_goods_movement(reference=None):
	"""What a scanned transfer or return receipt is, and whether it is
	leaving here or arriving here."""
	return _resolve(reference)


@frappe.whitelist(methods=["POST"])
def record_goods_movement(reference=None, gate_verification_status="Verified", item_checks=None, carried_by=None,
		carrier_id_number=None, carrier_phone=None, mode_of_transport=None, vehicle_no=None, remarks=None,
		gate=None, gate_arrival_time=None):
	"""The guard's record of the goods passing the gate, as resolved fresh
	from the document (never what the client cached)."""
	r = _resolve(reference)
	if r.get("error"):
		frappe.throw(r["error"])
	require_feature(KINDS[r["movement_type"]][0])
	status = (gate_verification_status or "").strip()
	if status not in ("Verified", "Rejected"):
		frappe.throw(_("Choose Verified or Rejected."))
	carried_by = (carried_by or "").strip() or (r.get("carried_by") if r["direction"] == "Arrival" else "") or (r.get("driver_name") or "")
	if status == "Verified" and not carried_by:
		frappe.throw(_("Enter who is carrying the goods."))
	if mode_of_transport and mode_of_transport not in MODES:
		frappe.throw(_("Unknown mode of transport {0}.").format(mode_of_transport))

	actual = {}
	if item_checks:
		for row in frappe.parse_json(item_checks) if isinstance(item_checks, str) else item_checks:
			if row.get("row_id"):
				actual[row["row_id"]] = row.get("actual_qty")

	doc = frappe.new_doc(GDV)
	doc.update({
		"movement_type": r["movement_type"], "direction": r["direction"],
		"reference_doctype": r["reference_doctype"], "reference_name": r["reference_name"],
		"farm": r.get("from_farm"), "to_farm": r.get("to_farm"), "exit_record": r.get("exit_record"),
		"vehicle_no": (vehicle_no or "").strip() or r.get("left_vehicle") or r.get("vehicle_no"),
		"driver_name": carried_by, "carrier_id_number": (carrier_id_number or "").strip() or None,
		"carrier_phone": (carrier_phone or "").strip() or None, "mode_of_transport": mode_of_transport or None,
		"dispatch_datetime": r.get("dispatch_datetime"), "items_summary": r.get("items_summary"),
		"source_status": r.get("source_status"), "gate_verification_status": status,
		"gate_verified_by": frappe.session.user, "gate": _gate_for_this_guard(gate),
		"gate_exit_time": now_datetime(), "remarks": remarks,
	})
	if gate_arrival_time:
		t = frappe.utils.get_datetime(gate_arrival_time)
		if t.tzinfo is not None:
			t = frappe.utils.convert_utc_to_system_timezone(t).replace(tzinfo=None)
		doc.gate_arrival_time = t
	for e in r["expected_items"]:
		exp = flt(e.get("qty"), 2)
		got = actual.get(e.get("row_id"))
		got = None if got in (None, "") else flt(got, 2)
		st = "Not Checked" if got is None else ("Matches" if got == exp else ("Short" if got < exp else "Over"))
		doc.append("item_checks", {"item_code": e["item_code"], "item_name": e.get("item_name"), "uom": e.get("uom"),
			"expected_qty": exp, "actual_qty": got, "match_status": st})
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	incident = None
	if status == "Verified":
		# A short arrival was found at the receiving farm: file it there.
		target = doc
		if doc.direction == "Arrival" and doc.to_farm:
			target = frappe._dict(doc.as_dict(), farm=doc.to_farm, item_checks=doc.item_checks)
		incident = _auto_file_shortfall_incident(target)
	return {"name": doc.name, "movement_type": doc.movement_type, "direction": doc.direction,
		"gate_verification_status": status, "shortfall_incident": incident,
		"from_farm": doc.farm, "to_farm": doc.to_farm,
		# Same shape as verify_dispatch_at_gate, so the guard app's dispatch
		# screen shows the result card unchanged.
		"reference_name": doc.reference_name, "is_authorized": True,
		"item_checks": [{"item_code": r.item_code, "item_name": r.item_name, "expected_qty": r.expected_qty,
			"actual_qty": r.actual_qty, "match_status": r.match_status} for r in doc.item_checks]}


@frappe.whitelist()
def transfers_in_transit(farm=None):
	"""Transfers scanned out and not yet in, newest first - for the dashboard."""
	rows = frappe.get_all(GDV,
		filters={"movement_type": TRANSFER, "direction": "Exit", "gate_verification_status": "Verified",
			**({"to_farm": farm} if farm else {})},
		fields=["name", "reference_doctype", "reference_name", "farm", "to_farm", "driver_name", "vehicle_no",
			"mode_of_transport", "gate", "gate_exit_time", "overdue_alerted_on"],
		order_by="gate_exit_time desc", limit_page_length=500)
	if not rows:
		return []
	arrived = set(frappe.get_all(GDV, filters={"movement_type": TRANSFER, "direction": "Arrival",
		"gate_verification_status": "Verified", "exit_record": ["in", [r.name for r in rows]]}, pluck="exit_record"))
	hours = cint(frappe.db.get_single_value("Security Ops Settings", "transfer_overdue_hours")) or 24
	now = now_datetime()
	out = []
	for r in rows:
		if r.name in arrived:
			continue
		r["hours_in_transit"] = round((now - r.gate_exit_time).total_seconds() / 3600, 1) if r.gate_exit_time else None
		r["overdue"] = bool(r["hours_in_transit"] and r["hours_in_transit"] >= hours)
		out.append(r)
	return out


def check_overdue_transfers():
	"""Scheduler (every 15 min): a transfer out longer than
	transfer_overdue_hours with no arrival - tell the receiving farm's
	Security Heads, once."""
	if not is_feature_enabled("feature_farm_transfers"):
		return
	from upande_security.api.occurrence_book import _heads_for

	hours = cint(frappe.db.get_single_value("Security Ops Settings", "transfer_overdue_hours")) or 24
	cutoff = frappe.utils.add_to_date(now_datetime(), hours=-hours)
	exits = frappe.get_all(GDV,
		filters={"movement_type": TRANSFER, "direction": "Exit", "gate_verification_status": "Verified",
			"gate_exit_time": ["<", cutoff], "overdue_alerted_on": ["is", "not set"]},
		fields=["name", "reference_doctype", "reference_name", "farm", "to_farm", "driver_name", "vehicle_no",
			"carrier_phone", "mode_of_transport", "gate", "gate_exit_time"], limit_page_length=200)
	for e in exits:
		if frappe.db.exists(GDV, {"exit_record": e.name, "direction": "Arrival", "gate_verification_status": "Verified"}):
			frappe.db.set_value(GDV, e.name, "overdue_alerted_on", now_datetime(), update_modified=False)
			continue
		try:
			heads = _heads_for(e.to_farm)
			subject = _("Transfer {0} from {1} has not reached {2}").format(e.reference_name, e.farm, e.to_farm)
			body = (
				f"<p>{_('Transfer')} <b>{e.reference_name}</b> {_('left')} {e.farm} ({e.gate or '-'}) "
				f"{_('at')} {frappe.utils.format_datetime(e.gate_exit_time)} {_('for')} <b>{e.to_farm}</b> "
				f"{_('and has not been scanned in there after {0} hours.').format(hours)}</p>"
				f"<p>{_('Carried by')}: {e.driver_name or '-'}{' (' + e.carrier_phone + ')' if e.carrier_phone else ''}<br>"
				f"{_('Transport')}: {e.mode_of_transport or '-'} {e.vehicle_no or ''}</p>"
			)
			if heads:
				frappe.sendmail(recipients=heads, subject=subject, message=body,
					reference_doctype=GDV, reference_name=e.name)
				for u in heads:
					frappe.get_doc({"doctype": "Notification Log", "for_user": u, "type": "Alert",
						"subject": subject, "email_content": body,
						"document_type": GDV, "document_name": e.name}).insert(ignore_permissions=True)
			frappe.db.set_value(GDV, e.name, "overdue_alerted_on", now_datetime(), update_modified=False)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error("check_overdue_transfers " + e.name)
