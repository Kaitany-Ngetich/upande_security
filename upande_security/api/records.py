# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Setup records for the v2 dashboard: list, open, add, change and delete the
reference data a security team keeps (incident categories, zones, patrol
routes, emergency contacts...), drawn from each doctype's own fields so the
dashboard needs no Desk.

Only the doctypes in REGISTERS are served. Every read and write goes through
Frappe's own permission checks (get_list, check_permission, doc.save), so a
user sees and changes exactly what Desk would let them.
"""

import frappe
from frappe import _

from upande_security.api.dashboard_v2 import _NOT_EDITABLE, _field_meta
from upande_security.api.terms import get_terms

# doctype -> list columns (first is the title), search fields, group shown in
# the page's menu, read_only for logs written by the apps themselves.
REGISTERS = {
	"Incident Category": {"group": "Incidents", "cols": ["category_name", "default_severity", "is_active"]},
	"Other Visit Type": {"group": "Gate", "cols": ["type_name", "enabled", "description"]},
	"Security Emergency Contact": {"group": "Gate", "cols": ["contact_name", "contact_phone", "contact_label", "company", "enabled"]},
	"Security Asset": {"group": "Patrols", "cols": ["asset_name", "asset_code", "category", "farm", "last_status", "last_seen_at"]},
	"Patrol Route": {"group": "Patrols", "cols": ["route_name", "farm", "active", "personel"]},
	"Security Zone": {"group": "Map", "cols": ["zone_name", "farm", "severity", "default_access", "active"]},
	"Security Block": {"group": "Map", "cols": ["block_name", "farm", "description"]},
	"Farm Map Feature": {"group": "Map", "cols": ["feature_name", "feature_type", "farm", "active"]},
	"Security Guard Off Days": {"group": "Guards", "cols": ["external_guard"]},
	"Asset Scan Log": {"group": "Patrols", "read_only": True,
		"cols": ["asset_name", "scan_type", "status", "condition", "scanned_at", "checkpoint_name"]},
	"Guard Location Change": {"group": "Guards", "read_only": True,
		"cols": ["guard_name", "status", "rostered_farm", "farm", "started_at", "ended_at"]},
}

_DATES = ("Date", "Datetime", "Time")


def _spec(doctype):
	spec = REGISTERS.get(doctype)
	if not spec or not frappe.db.exists("DocType", doctype):
		frappe.throw(_("{0} is not managed from the dashboard.").format(doctype))
	return spec


def _plain(v, fieldtype):
	return str(v) if fieldtype in _DATES and v is not None else v


@frappe.whitelist()
def registers():
	"""The setup records this user may open, with what they may do to each."""
	out = []
	for dt, spec in REGISTERS.items():
		if not frappe.db.exists("DocType", dt) or not frappe.has_permission(dt, "read"):
			continue
		ro = spec.get("read_only")
		out.append({
			"doctype": dt, "group": spec["group"], "read_only": bool(ro),
			"can_create": not ro and frappe.has_permission(dt, "create"),
			"count": frappe.db.count(dt),
		})
	return {"registers": out}


@frappe.whitelist()
def register_list(doctype, search=None, start=0, page_length=50):
	spec = _spec(doctype)
	if not frappe.has_permission(doctype, "read"):
		frappe.throw(_("You do not have permission to view {0}.").format(_(doctype)), frappe.PermissionError)
	meta = frappe.get_meta(doctype)
	cols = [c for c in spec["cols"] if meta.has_field(c)]
	terms = get_terms()
	or_filters = None
	term = (search or "").strip()
	if term:
		like = f"%{term}%"
		text = [c for c in cols if meta.get_field(c).fieldtype in ("Data", "Link", "Small Text", "Select", "Text")]
		or_filters = [[c, "like", like] for c in text] + [["name", "like", like]]
	start = max(0, frappe.utils.cint(start))
	total = len(frappe.get_list(doctype, or_filters=or_filters, pluck="name", limit_page_length=0))
	order = "modified desc"
	rows = frappe.get_list(doctype, or_filters=or_filters, fields=["name", "modified", *cols], order_by=order,
		limit_start=start, limit_page_length=min(max(1, frappe.utils.cint(page_length) or 50), 200))
	for r in rows:
		for c in cols:
			r[c] = _plain(r.get(c), meta.get_field(c).fieldtype)
		r["modified"] = str(r.modified)
	return {
		"columns": [_field_meta(meta.get_field(c), terms) for c in cols],
		"rows": rows, "total": total, "start": start,
		"read_only": bool(spec.get("read_only")),
		"can_create": not spec.get("read_only") and frappe.has_permission(doctype, "create"),
	}


def _form_meta(meta, terms):
	fields = [_field_meta(df, terms) for df in meta.fields if not df.hidden]
	children = {}
	for df in meta.fields:
		if df.fieldtype in ("Table", "Table MultiSelect"):
			cmeta = frappe.get_meta(df.options)
			children[df.options] = [_field_meta(c, terms) for c in cmeta.fields if not c.hidden]
	return fields, children


def _values(doc):
	values = {}
	for df in doc.meta.fields:
		if df.fieldtype in ("Table", "Table MultiSelect"):
			cmeta = frappe.get_meta(df.options)
			keep = [c for c in cmeta.fields if c.fieldtype not in _NOT_EDITABLE]
			values[df.fieldname] = [{"name": r.name, **{c.fieldname: _plain(r.get(c.fieldname), c.fieldtype) for c in keep}}
				for r in doc.get(df.fieldname) or []]
		elif df.fieldtype not in _NOT_EDITABLE:
			values[df.fieldname] = _plain(doc.get(df.fieldname), df.fieldtype)
	return values


@frappe.whitelist()
def register_form(doctype, name=None):
	"""Fields, child-table columns and values for one record (a blank one, with
	the doctype's defaults, when name is not given)."""
	spec = _spec(doctype)
	terms = get_terms()
	meta = frappe.get_meta(doctype)
	if name:
		doc = frappe.get_doc(doctype, name)
		doc.check_permission("read")
		can_write = not spec.get("read_only") and doc.has_permission("write")
		can_delete = not spec.get("read_only") and doc.has_permission("delete")
	else:
		if spec.get("read_only") or not frappe.has_permission(doctype, "create"):
			frappe.throw(_("You cannot add {0}.").format(_(doctype)), frappe.PermissionError)
		doc = frappe.new_doc(doctype)
		can_write, can_delete = True, False
	fields, children = _form_meta(meta, terms)
	return {
		"doctype": doctype, "name": doc.name if name else None,
		"title": (doc.get(meta.title_field) if meta.title_field else None) or (doc.name if name else None),
		"fields": fields, "children": children, "values": _values(doc),
		"modified": str(doc.modified) if name else None,
		"can_write": can_write, "can_delete": can_delete,
	}


@frappe.whitelist(methods=["POST"])
def register_save(doctype, values, name=None, modified=None):
	"""Add (no name) or change a record. Child tables are sent whole. Refused if
	someone else saved it after this form loaded it."""
	spec = _spec(doctype)
	if spec.get("read_only"):
		frappe.throw(_("{0} is written by the apps and cannot be changed here.").format(_(doctype)))
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	if name:
		doc = frappe.get_doc(doctype, name)
		doc.check_permission("write")
		if modified and str(doc.modified) != str(modified):
			return {"error": _("Someone else saved this while you were editing. Reopen it to see their changes.")}
	else:
		doc = frappe.new_doc(doctype)
	for df in doc.meta.fields:
		if df.fieldname not in values or df.fieldtype in _NOT_EDITABLE or (df.read_only and name):
			continue
		if df.fieldtype in ("Table", "Table MultiSelect"):
			cmeta = frappe.get_meta(df.options)
			keep = {c.fieldname for c in cmeta.fields if c.fieldtype not in _NOT_EDITABLE}
			rows = []
			for r in values[df.fieldname] or []:
				row = {k: v for k, v in r.items() if k in keep}
				if r.get("name") and not str(r["name"]).startswith("new-"):
					row["name"] = r["name"]
				rows.append(row)
			doc.set(df.fieldname, rows)
		else:
			doc.set(df.fieldname, values[df.fieldname])
	if name:
		doc.save()
	else:
		doc.insert()
	frappe.db.commit()
	return {"ok": True, "name": doc.name, "modified": str(doc.modified)}


@frappe.whitelist(methods=["POST"])
def register_delete(doctype, name):
	spec = _spec(doctype)
	if spec.get("read_only"):
		frappe.throw(_("{0} is written by the apps and cannot be deleted here.").format(_(doctype)))
	frappe.delete_doc(doctype, name)  # checks delete permission and links
	frappe.db.commit()
	return {"ok": True}
