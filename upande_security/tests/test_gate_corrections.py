# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Security Heads correcting gate records inside the window
(api/gate_corrections): what is listed, what may change, the window, the
farm scope, the audit comment and the feature flag. Rolled back."""

import datetime
import unittest

import frappe

from upande_security.api import gate_corrections as gc


def set_flag(name, on):
	frappe.db.set_single_value("Security Ops Settings", name, 1 if on else 0)
	if hasattr(frappe.local, "security_feature_flags"):
		del frappe.local.security_feature_flags


class TestGateCorrections(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		farms = frappe.get_all("Farm", pluck="name", limit=2)
		if len(farms) < 2:
			self.skipTest("Needs two farms")
		self.farm, self.other_farm = farms
		set_flag(gc.FEATURE, True)
		set_flag("feature_vehicle_trip_details", True)
		frappe.db.set_single_value("Security Ops Settings", "gate_correction_window_minutes", 40)
		self.now = frappe.utils.now_datetime()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		if hasattr(frappe.local, "security_feature_flags"):
			del frappe.local.security_feature_flags

	def _visit(self, minutes_ago, farm=None, name="Jon Typo"):
		t = self.now - datetime.timedelta(minutes=minutes_ago)
		doc = frappe.get_doc({
			"doctype": "Appointment", "customer_name": name, "custom_visitor_type": "Visitor",
			"customer_phone_number": "0700000003", "custom_vehicles_number_plate": "KAA 11A",
			"custom_mode_of_transport": "Vehicle", "scheduled_time": t, "status": "Open",
			"custom_check_in_time": t, "workflow_state": "Visitor Checked In", "custom_farmunit": farm or self.farm,
		})
		doc.name = "TEST-CORR-" + frappe.generate_hash(length=8)
		doc.db_insert()
		return doc.name

	def _listed(self):
		return {(r["kind"], r["name"]): r for r in gc.list_correctable()["records"]}

	def test_visit_inside_window(self):
		name = self._visit(10)
		rec = self._listed()[("visit", name)]
		self.assertIn("customer_name", [f["fieldname"] for f in rec["fields"]])
		self.assertNotIn("custom_check_in_time", [f["fieldname"] for f in rec["fields"]])

		r = gc.save_correction("visit", name, {"customer_name": "John Typo", "custom_vehicles_number_plate": "KAA 111A"})
		self.assertEqual(sorted(r["changed"]), ["custom_vehicles_number_plate", "customer_name"])
		doc = frappe.get_doc("Appointment", name)
		self.assertEqual((doc.customer_name, doc.custom_vehicles_number_plate), ("John Typo", "KAA 111A"))
		comment = frappe.get_all("Comment", filters={"reference_doctype": "Appointment", "reference_name": name,
			"comment_type": "Edit"}, pluck="content")
		self.assertTrue(comment and "Jon Typo → John Typo" in comment[0], comment)

	def test_window_closed(self):
		name = self._visit(50)
		self.assertNotIn(("visit", name), self._listed())
		with self.assertRaises(frappe.ValidationError):
			gc.save_correction("visit", name, {"customer_name": "Late"})
		# The window is a setting.
		frappe.db.set_single_value("Security Ops Settings", "gate_correction_window_minutes", 60)
		self.assertIn(("visit", name), self._listed())

	def test_only_typed_details(self):
		name = self._visit(5)
		for field in ("workflow_state", "custom_check_in_time", "owner"):
			with self.assertRaises(frappe.ValidationError):
				gc.save_correction("visit", name, {field: "x"})
		with self.assertRaises(frappe.ValidationError):
			gc.save_correction("visit", name, {"custom_mode_of_transport": "Helicopter"})
		with self.assertRaises(frappe.ValidationError):
			gc.save_correction("visit", name, {"custom_number_of_passengers": "many"})

	def test_vehicle_mileage_still_checked(self):
		leg = frappe.get_doc({"doctype": "Gate Vehicle Verification", "vehicle_no": "KTCB 1", "from_farm": self.farm,
			"reference_doctype": "Farm", "reference_name": self.farm,
			"to_farm": self.farm, "gate_exit_time": self.now - datetime.timedelta(minutes=30),
			"gate_exit_status": "Verified", "gate_entry_time": self.now - datetime.timedelta(minutes=5),
			"gate_entry_status": "Verified", "exit_mileage": 100, "entry_mileage": 150})
		leg.insert(ignore_permissions=True)
		self.assertIn(("vehicle", leg.name), self._listed())
		with self.assertRaises(frappe.ValidationError):
			gc.save_correction("vehicle", leg.name, {"entry_mileage": 90})
		gc.save_correction("vehicle", leg.name, {"entry_mileage": 142})
		self.assertEqual(frappe.db.get_value("Gate Vehicle Verification", leg.name, "distance_km"), 42)

	def test_head_sees_only_their_farms(self):
		mine, theirs = self._visit(5), self._visit(5, farm=self.other_farm, name="Elsewhere")
		user = frappe.get_doc({"doctype": "User", "email": "corr-head@example.com", "first_name": "Head",
			"send_welcome_email": 0, "roles": [{"role": "Security Head"}]}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "User Permission", "user": user.name, "allow": "Farm",
			"for_value": self.farm}).insert(ignore_permissions=True)
		frappe.set_user(user.name)
		listed = self._listed()
		self.assertIn(("visit", mine), listed)
		self.assertNotIn(("visit", theirs), listed)
		with self.assertRaises(frappe.PermissionError):
			gc.save_correction("visit", theirs, {"customer_name": "Nope"})

	def test_guard_cannot_correct(self):
		user = frappe.get_doc({"doctype": "User", "email": "corr-guard@example.com", "first_name": "Guard",
			"send_welcome_email": 0, "roles": [{"role": "Security Guard"}]}).insert(ignore_permissions=True)
		frappe.set_user(user.name)
		with self.assertRaises(frappe.PermissionError):
			gc.list_correctable()

	def test_flag_off(self):
		set_flag(gc.FEATURE, False)
		with self.assertRaises(frappe.PermissionError):
			gc.list_correctable()
