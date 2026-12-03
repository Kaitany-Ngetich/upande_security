# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""The security report's visitor section: walk-ins and drive-ins listed
apart, visits counted by visitor type (an Other Visit by its own kind) and
department, the extra tiles - and the walk-in types the gate stores.

TestVisitsSection writes a few Appointments on a day nothing else uses and
rolls them back."""

import datetime
import unittest

import frappe

from upande_security.api import security_report as sr
from upande_security.utils.visitor_types import VISITOR_TYPES, walk_in_type


class TestVisitorTypes(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Other Visit Type", "Mechanic"):
			frappe.get_doc({"doctype": "Other Visit Type", "type_name": "Mechanic"}).insert()

	def tearDown(self):
		frappe.db.rollback()

	def test_walk_in_type(self):
		self.assertEqual(walk_in_type("Other Visit", "mechanic"), ("Other Visit", "Mechanic"))
		# The kind sent as the type itself is read the same way.
		self.assertEqual(walk_in_type("Mechanic"), ("Other Visit", "Mechanic"))
		# Older apps send nothing; a Contractor or Customer is not a walk-in.
		self.assertEqual(walk_in_type(None), ("Visitor", None))
		self.assertEqual(walk_in_type("Contractor"), ("Visitor", None))
		self.assertEqual(walk_in_type("Plumber"), ("Visitor", None))

	def test_other_visit_needs_a_known_kind(self):
		with self.assertRaises(frappe.ValidationError):
			walk_in_type("Other Visit", None)
		with self.assertRaises(frappe.ValidationError):
			walk_in_type("Other Visit", "Plumber")

	def test_field_offers_every_type(self):
		options = (frappe.get_meta("Appointment").get_field("custom_visitor_type").options or "").split("\n")
		self.assertTrue(set(VISITOR_TYPES) <= set(options), options)
		self.assertTrue(frappe.get_meta("Appointment").has_field("custom_other_visit_type"))


class TestHelpers(unittest.TestCase):
	def test_counted(self):
		self.assertEqual(sr._counted(["HR", "Stores", "HR", "Admin"]), [("HR", 2), ("Admin", 1), ("Stores", 1)])

	def test_vehicle_cell(self):
		r = frappe._dict(plate="KDW079D", mode="Vehicle", colour="White", passengers=3)
		self.assertEqual(sr._vehicle_cell(r), "KDW079D · white · +3 passengers")
		r = frappe._dict(plate="KMEE 962S", mode="Motorcycle", colour=None, passengers=1)
		self.assertEqual(sr._vehicle_cell(r), "KMEE 962S · motorcycle · +1 passenger")
		self.assertEqual(sr._vehicle_cell(frappe._dict(plate=None, mode="Taxi")), "taxi")

	def test_drive_in(self):
		for mode in ("Vehicle", "Motorcycle", "Taxi"):
			self.assertTrue(sr._is_drive_in(frappe._dict(mode=mode, plate=None)), mode)
		# The mode alone decides: a plate left on an On Foot visit is still a walk-in.
		self.assertFalse(sr._is_drive_in(frappe._dict(mode="On Foot", plate="KBW223M")))
		self.assertFalse(sr._is_drive_in(frappe._dict(mode=None, plate="")))


class TestVisitsSection(unittest.TestCase):
	DAY = datetime.datetime(2031, 3, 4, 6, 0)

	def setUp(self):
		self.host = frappe.db.get_value("Employee", {"department": ["is", "set"], "status": "Active"},
			["name", "department"], as_dict=True)
		if not self.host:
			self.skipTest("No employee with a department on this site")
		self.dept = frappe.db.get_value("Department", self.host.department, "department_name") or self.host.department

	def tearDown(self):
		frappe.db.rollback()

	def _visit(self, name, hour, vtype="Visitor", mode="On Foot", plate=None, id_no=None, out=True, kind=None):
		t = self.DAY + datetime.timedelta(hours=hour)
		doc = frappe.get_doc({
			"doctype": "Appointment", "customer_name": name, "custom_visitor_type": vtype, "custom_other_visit_type": kind,
			"custom_meet_with": self.host.name, "custom_mode_of_transport": mode,
			"custom_vehicles_number_plate": plate, "custom_id_number": id_no, "customer_organization": "Acme",
			"customer_details": "Delivery", "scheduled_time": t, "status": "Open",
			"custom_check_in_time": t, "custom_check_out_time": t + datetime.timedelta(hours=1) if out else None,
			"workflow_state": "Visitor Checked Out" if out else "Visitor Checked In",
		})
		doc.name = frappe.generate_hash(length=12)
		doc.db_insert()

	def test_section(self):
		for kind in ("Mechanic", "Service Provider"):
			if not frappe.db.exists("Other Visit Type", kind):
				frappe.get_doc({"doctype": "Other Visit Type", "type_name": kind}).insert()
		self._visit("Ann Mechanic", 1, "Other Visit", id_no="T-1", kind="Mechanic")
		self._visit("Ann Mechanic", 2, "Other Visit", id_no="T-1", kind="Mechanic")
		self._visit("Ben Driver", 3, "Other Visit", mode="Vehicle", plate="KAA111A", kind="Service Provider")
		self._visit("Cy Contractor", 4, "Contractor")
		v = sr._visits(self.DAY, self.DAY + datetime.timedelta(days=1))

		walk, drive = v["tables"]
		self.assertEqual((walk["title"], walk["count"]), ("Walk-in visits", 2))
		self.assertEqual((drive["title"], drive["count"]), ("Drive-in visits", 1))
		self.assertIn("KAA111A", drive["rows"][0])
		self.assertIn(f"{self.dept} · ", " ".join(drive["rows"][0]))

		by_type = dict(map(tuple, v["summaries"][0]["rows"]))
		self.assertEqual(by_type, {"Mechanic": 2, "Service Provider": 1})  # the contractor has its own section
		self.assertEqual(dict(map(tuple, v["summaries"][1]["rows"])).get(self.dept), 3)

		more = dict((k.split(" · ")[0], val) for k, val, _c in v["kpis_more"])
		self.assertEqual((more["Walk-in"], more["Drive-in"]), (2, 1))
		self.assertEqual(more["Most regular"], "Ann Mechanic")

		c = sr._visits(self.DAY, self.DAY + datetime.timedelta(days=1), contractors=True)
		self.assertEqual(c["tables"][0]["count"], 1)
		self.assertEqual([s["title"] for s in c["summaries"]], ["Visits by department"])
