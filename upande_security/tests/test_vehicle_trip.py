# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""A company vehicle's trip at the gate (api/gate_vehicle): the task picked
from the source's task list, the driver, and the mileage out and back in.

Uses ERPNext's Task as a Vehicle Task Source, set up and rolled back here."""

import unittest
from unittest.mock import patch

import frappe

from upande_security.api import gate_vehicle as gv


class TestVehicleTrip(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.farm = frappe.db.get_value("Farm", {}, "name")
		self.employee = frappe.db.get_value("Employee", {"status": "Active"}, ["name", "employee_name"], as_dict=True)
		if not (self.farm and self.employee):
			self.skipTest("Needs a Farm and an Employee")
		frappe.db.set_single_value("Security Ops Settings", "feature_vehicle_gate_tracking", 1)
		self._flag(True)
		frappe.get_doc({
			"doctype": "Vehicle Task Source", "parent": "Security Ops Settings", "parenttype": "Security Ops Settings",
			"parentfield": "vehicle_task_sources", "source_doctype": "Task", "enabled": 1, "reference_field": "subject",
			"vehicle_field": "subject",
			"description_field": "subject", "status_field": "status", "authorized_status_values": "Open, Working",
			"name": frappe.generate_hash(length=10),
		}).db_insert()
		frappe.clear_document_cache("Security Ops Settings", "Security Ops Settings")
		self.task_a = self._task("KDA 001A plough block 4")
		self.task_b = self._task("Spray pivot 2")
		self.done = self._task("Old job", status="Completed")
		self.patches = [
			patch.object(gv, "_resolve_checking_farm", return_value=self.farm),
			patch.object(frappe.db, "commit"),
		]
		for p in self.patches:
			p.start()

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.db.rollback()
		frappe.clear_document_cache("Security Ops Settings", "Security Ops Settings")
		if hasattr(frappe.local, "security_feature_flags"):
			del frappe.local.security_feature_flags

	def _flag(self, on):
		frappe.db.set_single_value("Security Ops Settings", "feature_vehicle_trip_details", 1 if on else 0)
		if hasattr(frappe.local, "security_feature_flags"):
			del frappe.local.security_feature_flags

	def test_flag_off_changes_nothing(self):
		self._flag(False)
		hit = self._search("KDA 001A plough block 4")
		self.assertNotIn("tasks", hit)  # the app shows no trip fields
		out = self._verify("KDA 001A plough block 4", "Exit", task_doctype="Task", task_name=self.task_b,
			driver_name="Someone", mileage=500)
		leg = frappe.get_doc("Gate Vehicle Verification", out["name"])
		self.assertEqual(leg.reference_name, self.task_a)  # the scanned task, as before
		self.assertFalse(leg.exit_mileage or leg.driver_name)

	def _task(self, subject, status="Open"):
		doc = frappe.get_doc({"doctype": "Task", "subject": subject, "status": status})
		doc.flags.ignore_validate = True
		doc.insert(ignore_permissions=True)
		return doc.name

	def _search(self, reference):
		gv.search_vehicle_task_for_gate(reference)
		return frappe.response["message"]

	def _verify(self, reference, movement, **kw):
		gv.verify_vehicle_task_at_gate(reference, movement, kw.pop("status", "Verified"), **kw)
		return frappe.response["message"]

	def test_task_list_only_open_tasks(self):
		hit = self._search("KDA 001A plough block 4")
		self.assertTrue(hit["found"])
		names = [t["reference_name"] for t in hit["tasks"]]
		self.assertEqual(names[0], self.task_a)  # the scanned task first
		self.assertIn(self.task_b, names)
		self.assertNotIn(self.done, names)  # not an authorized status

	def test_round_trip(self):
		ref = "KDA 001A plough block 4"
		# Leaves on the task the guard picked, driven by a staff member.
		out = self._verify(ref, "Exit", task_doctype="Task", task_name=self.task_b,
			driver=self.employee.name, mileage="1000")
		leg = frappe.get_doc("Gate Vehicle Verification", out["name"])
		self.assertEqual((leg.reference_name, leg.task_description), (self.task_b, "Spray pivot 2"))
		self.assertEqual(leg.vehicle_no, ref)  # still the vehicle that was scanned
		self.assertEqual((leg.driver, leg.driver_name, leg.exit_mileage), (self.employee.name, self.employee.employee_name, 1000))

		hit = self._search(ref)
		self.assertEqual(hit["open_leg"]["name"], out["name"])
		self.assertEqual(hit["last_mileage"], 1000)

		# Back below the mileage out: refused.
		with self.assertRaises(frappe.ValidationError):
			self._verify(ref, "Entry", mileage=990)
		back = self._verify(ref, "Entry", mileage=1042.5, driver_name="Peter Outsider")
		leg.reload()
		self.assertEqual((leg.entry_mileage, leg.distance_km), (1042.5, 42.5))
		self.assertIn("Returned by Peter Outsider", leg.remarks)
		self.assertTrue(back["leg_complete"])

		# Next trip below the last reading: recorded, but flagged.
		again = self._verify(ref, "Exit", mileage=900, driver_name="Peter Outsider")
		self.assertTrue(again["mileage_warning"])
		self.assertIsNone(frappe.db.get_value("Gate Vehicle Verification", again["name"], "driver"))

	def test_old_app_still_works(self):
		out = self._verify("KDA 001A plough block 4", "Exit")
		leg = frappe.get_doc("Gate Vehicle Verification", out["name"])
		self.assertEqual(leg.reference_name, self.task_a)
		self.assertFalse(leg.exit_mileage)  # no reading: an empty Float is 0

	def test_bad_input(self):
		with self.assertRaises(frappe.ValidationError):
			self._verify("KDA 001A plough block 4", "Exit", mileage="lots")
		with self.assertRaises(frappe.ValidationError):
			self._verify("KDA 001A plough block 4", "Exit", task_doctype="ToDo", task_name="x")
		with self.assertRaises(frappe.ValidationError):
			self._verify("KDA 001A plough block 4", "Exit", driver="NO-SUCH-EMP")

	def test_driver_of(self):
		meta = frappe.get_meta("Task")
		self.assertEqual(gv._driver_of(meta, "subject", "Jane Driver"), (None, "Jane Driver"))
		self.assertEqual(gv._driver_of(meta, "subject", self.employee.name),
			(self.employee.name, self.employee.employee_name))
		self.assertEqual(gv._driver_of(meta, "subject", None), (None, None))
