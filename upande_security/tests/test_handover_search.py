# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Hand over to someone the roster doesn't list (api/occurrence_book.
search_handover_guards): farms without a roster search for the person taking
over. Only enabled logins, never the caller, the farm's own people first."""

import unittest
from unittest.mock import patch

import frappe

from upande_security.api import occurrence_book as ob

D = frappe._dict

EMPLOYEES = [
	D(name="500206", employee_name="Winny Chebet Kiboi", user_id="wchebet@x.com", designation="Guard", custom_farm="Lokitela"),
	D(name="500300", employee_name="Winnie Vale", user_id="wvale@x.com", designation="Guard", custom_farm="Vale"),
	D(name="500301", employee_name="Winston Off", user_id="woff@x.com", designation="Guard", custom_farm="Lokitela"),
	D(name="500999", employee_name="Me Myself", user_id="me@x.com", designation="Guard", custom_farm="Lokitela"),
]
GUARDS = [
	D(name="SG-1", full_name="Winfred Contract", user="wcontract@x.com", farm="", status="Active"),
	D(name="SG-2", full_name="Winona Left", user="wleft@x.com", farm="Lokitela", status="Left"),
]


class FakeMeta:
	def has_field(self, name):
		return True


def fake_get_all(doctype, filters=None, or_filters=None, fields=None, pluck=None, **kw):
	if doctype == "Employee" and pluck:
		return [e.user_id for e in EMPLOYEES]
	if doctype == "Employee":
		return [D(e) for e in EMPLOYEES]
	if doctype == "Security Guard":
		return [D(g) for g in GUARDS]
	if doctype == "Has Role":
		return ["wunlinked@x.com", "wforeign@other.com", "wchebet@x.com"]
	if doctype == "User" and fields:
		# Guard logins linked to no Employee / Security Guard record.
		return [D(name="wunlinked@x.com", full_name="Winrose Unlinked"),
			D(name="wforeign@other.com", full_name="Winter Foreign"),
			D(name="wchebet@x.com", full_name="Winny Chebet Kiboi")]
	if doctype == "User":
		return [u for u in filters["name"][1] if u != "woff@x.com"]
	if doctype == "User Permission":
		if fields:  # Farm / Company permissions of one unlinked login: none
			return []
		# Winfred (contract guard, no farm on record) is allowed on Lokitela.
		return [u for u in filters["user"][1] if u == "wcontract@x.com"]
	return []


class TestSearchHandoverGuards(unittest.TestCase):
	def search(self, query, farm="Lokitela"):
		frappe.flags.pop("handover_domains", None)
		with (
			patch.object(ob, "require_feature"),
			patch.object(ob, "_my_shift", return_value=None),
			patch.object(ob, "_where", return_value=(farm, None)),
			patch.object(frappe, "get_all", side_effect=fake_get_all),
			patch.object(frappe, "get_meta", return_value=FakeMeta()),
			patch.object(frappe.db, "get_value", return_value="Kaitet Ltd."),
			patch.object(frappe, "session", D(user="me@x.com")),
		):
			return ob.search_handover_guards(query)

	def test_short_query_returns_nothing(self):
		self.assertEqual(self.search("w"), [])

	def test_farm_people_first_then_others_without_self_or_disabled(self):
		res = self.search("win")
		self.assertEqual(
			[(r["user"], r["same_farm"]) for r in res],
			[("wcontract@x.com", True), ("wchebet@x.com", True), ("wvale@x.com", False), ("wunlinked@x.com", False)],
		)

	def test_permission_on_farm_counts_as_same_farm(self):
		res = {r["user"]: r for r in self.search("win")}
		self.assertEqual(res["wcontract@x.com"]["farm"], "Lokitela")
		self.assertEqual(res["wvale@x.com"]["farm"], "Vale")

	def test_unlinked_guard_login_found_within_company_domain_only(self):
		res = {r["user"]: r for r in self.search("win")}
		self.assertEqual(res["wunlinked@x.com"]["designation"], "Guard")
		self.assertNotIn("wforeign@other.com", res)
		# A login with an Employee record keeps its Employee details.
		self.assertEqual(res["wchebet@x.com"]["ref"], "500206")

	def test_left_guard_is_skipped(self):
		self.assertNotIn("wleft@x.com", [r["user"] for r in self.search("win")])

	def test_no_farm_refuses(self):
		with self.assertRaises(frappe.ValidationError):
			self.search("win", farm=None)
