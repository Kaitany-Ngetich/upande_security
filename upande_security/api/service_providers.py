# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Service providers at the gate - the Other Visit flow.

A guard registering an Other Visit searches the PROVIDER (the company that
sent the mechanic, the cleaners...), not the person. Two places to find one:

- the Supplier list, for providers the company buys from;
- providers keyed in on earlier Other Visits that are not suppliers. Those
  are never added to Supplier: the name lives only on the visits
  (Appointment.customer_organization), and this search finds it there next
  time.

Each result carries what the gate fills in from the provider's last visits:
the kind of visit and the people they sent, so a returning technician is one
tap away instead of retyped.
"""

import frappe
from frappe import _

OTHER_VISIT = "Other Visit"
# How many past visits are read per provider for its people and visit kind.
PAST_VISITS = 30
MAX_PEOPLE = 6

_GATE_ROLES = {"Gate Guard", "Gate Security", "Security Guard", "Security Head", "Security Manager", "System Manager"}


def _past_visits(provider):
	"""This provider's latest Other Visits, newest first."""
	return frappe.get_all(
		"Appointment",
		filters={"custom_visitor_type": OTHER_VISIT, "customer_organization": provider},
		fields=["customer_name", "customer_phone_number", "custom_id_number", "custom_other_visit_type", "creation"],
		order_by="creation desc",
		limit_page_length=PAST_VISITS,
	)


def _people_and_kind(provider):
	"""(people sent before, the kind of their last visit, last visit time)."""
	people, seen = [], set()
	kind = last = None
	for v in _past_visits(provider):
		kind = kind or v.custom_other_visit_type
		last = last or v.creation
		key = (v.custom_id_number or "").strip().lower() or (v.customer_name or "").strip().lower()
		if not key or key in seen:
			continue
		seen.add(key)
		people.append({
			"name": v.customer_name or "",
			"phone": v.customer_phone_number or "",
			"id_number": v.custom_id_number or "",
		})
		if len(people) >= MAX_PEOPLE:
			break
	return people, kind, (str(last) if last else None)


@frappe.whitelist()
def search_service_providers(query=None):
	"""Providers matching `query`: [{provider, source: "supplier"|"previous",
	supplier, other_visit_type, people: [{name, phone, id_number}],
	last_visit}], suppliers first. An empty list means "not known - register
	them as a new provider"."""
	if not set(frappe.get_roles()) & _GATE_ROLES:
		frappe.throw(_("Only gate and security staff can search service providers."), frappe.PermissionError)
	query = (query or "").strip()
	if len(query) < 2:
		return []
	like = "%" + query + "%"

	out, names = [], set()
	supplier_filters = {"disabled": 0} if frappe.get_meta("Supplier").has_field("disabled") else {}
	for s in frappe.get_all(
		"Supplier",
		filters=supplier_filters,
		or_filters={"supplier_name": ["like", like], "name": ["like", like]},
		fields=["name", "supplier_name"],
		order_by="supplier_name asc",
		limit_page_length=10,
	):
		provider = s.supplier_name or s.name
		names.add(provider.lower())
		names.add(s.name.lower())
		people, kind, last = _people_and_kind(provider)
		out.append({"provider": provider, "source": "supplier", "supplier": s.name,
			"other_visit_type": kind, "people": people, "last_visit": last})

	for r in frappe.db.sql(
		"""SELECT customer_organization AS provider, MAX(creation) AS last_visit
		FROM `tabAppointment`
		WHERE custom_visitor_type = %s AND IFNULL(customer_organization, '') != ''
		  AND customer_organization LIKE %s
		GROUP BY customer_organization
		ORDER BY MAX(creation) DESC
		LIMIT 10""",
		(OTHER_VISIT, like),
		as_dict=True,
	):
		if r.provider.lower() in names:
			continue
		names.add(r.provider.lower())
		people, kind, last = _people_and_kind(r.provider)
		out.append({"provider": r.provider, "source": "previous", "supplier": None,
			"other_visit_type": kind, "people": people, "last_visit": last})
	return out
