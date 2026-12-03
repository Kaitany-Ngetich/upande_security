# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Permanent and Casual staff at the gate (utils/staff_category): the
category from the HR Employment Type, the department a sign-in is stored
under, both staff gate modes, and the report's staff section.

The database tests sign real employees in on today's date and roll back."""

import datetime
import unittest
from unittest.mock import patch

import frappe

from upande_security.api import security_api as api
from upande_security.api import security_report as sr
from upande_security.utils import staff_category as sc


def set_flag(name, on):
	"""Switch a Security Ops Settings feature flag for this test (rolled back)."""
	frappe.db.set_single_value("Security Ops Settings", name, 1 if on else 0)
	if hasattr(frappe.local, "security_feature_flags"):
		del frappe.local.security_feature_flags


class TestCategory(unittest.TestCase):
	def test_category_of(self):
		with patch.object(sc, "_settings", return_value=({"casual", "seasonal"}, "Permanent", {})):
			self.assertEqual(sc.category_of("Casual"), "Casual")
			self.assertEqual(sc.category_of(" seasonal "), "Casual")
			self.assertEqual(sc.category_of("Contract"), "Permanent")
			self.assertEqual(sc.category_of(None), "Permanent")
		with patch.object(sc, "_settings", return_value=({"casual"}, "Casual", {})):
			# Staff HR has not classified follow the setting.
			self.assertEqual(sc.category_of(""), "Casual")
			self.assertEqual(sc.category_of("Permanent"), "Permanent")

	def test_category_by_employee_id_prefix(self):
		# Altura: HR-TSK-... are casuals, with no Employment Type in HR.
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {"Casual": ("HR-TSK-",), "Permanent": ()})):
			self.assertEqual(sc.category_of(None, "HR-TSK-KFL-0078"), "Casual")
			self.assertEqual(sc.category_of(None, "hr-tsk-kfl-0078"), "Casual")
			# The prefix wins over the Employment Type.
			self.assertEqual(sc.category_of("Full-time", "HR-TSK-KFL-0078"), "Casual")
			# Anyone else goes by Employment Type as before.
			self.assertEqual(sc.category_of(None, "HR-EMP-KFL-0012"), "Permanent")
			self.assertEqual(sc.category_of("Casual", "HR-EMP-KFL-0012"), "Casual")
			self.assertEqual(sc.category_of("Contract"), "Permanent")
		# Both lists: the ID decides either way, whatever the Employment Type.
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {"Casual": ("HR-TSK-",), "Permanent": ("HR-EMP-",)})):
			self.assertEqual(sc.category_of("Casual", "HR-EMP-KFL-0012"), "Permanent")
			self.assertEqual(sc.category_of("Full-time", "HR-TSK-KFL-0078"), "Casual")
			self.assertEqual(sc.category_of("Casual", "OTHER-001"), "Casual")
		# The longer prefix wins when one contains the other.
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {"Casual": ("HR-",), "Permanent": ("HR-EMP-",)})):
			self.assertEqual(sc.category_of(None, "HR-EMP-1"), "Permanent")
			self.assertEqual(sc.category_of(None, "HR-TSK-1"), "Casual")
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {})):
			# No prefixes: the ID plays no part.
			self.assertEqual(sc.category_of(None, "HR-TSK-KFL-0078"), "Permanent")


class TestGateRule(unittest.TestCase):
	def setUp(self):
		self.depts = frappe.get_all("Department", filters={"is_group": 0}, pluck="name", limit=2)
		if len(self.depts) < 2:
			self.skipTest("Needs two departments")

	def tearDown(self):
		frappe.db.rollback()

	def _emp(self, employment_type, department):
		return frappe._dict(name="__no_such_employee__", employment_type=employment_type, department=department)

	def test_permanent_keeps_hr_department(self):
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {})):
			emp = self._emp("Permanent", self.depts[0])
			rule = sc.gate_rule(emp)
			self.assertEqual((rule["staff_category"], rule["pick_department"]), ("Permanent", False))
			# What the guard sends is ignored: HR decides.
			self.assertEqual(sc.resolve_department(emp, self.depts[1]), ("Permanent", self.depts[0]))

	def test_permanent_without_hr_department_picks(self):
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {})):
			emp = self._emp("Permanent", None)
			self.assertTrue(sc.gate_rule(emp)["pick_department"])
			self.assertEqual(sc.resolve_department(emp, self.depts[1]), ("Permanent", self.depts[1]))
			self.assertEqual(sc.resolve_department(emp, None), ("Permanent", None))

	def test_casual_picks_and_falls_back_to_hr(self):
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {})):
			emp = self._emp("Casual", self.depts[0])
			rule = sc.gate_rule(emp)
			self.assertEqual((rule["staff_category"], rule["pick_department"]), ("Casual", True))
			self.assertEqual(rule["suggested_department"], self.depts[0])
			self.assertEqual(sc.resolve_department(emp, self.depts[1]), ("Casual", self.depts[1]))
			# An app too old to send a department gets the suggestion.
			self.assertEqual(sc.resolve_department(emp, None), ("Casual", self.depts[0]))

	def test_unknown_department_refused(self):
		with patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {})):
			with self.assertRaises(frappe.ValidationError):
				sc.resolve_department(self._emp("Casual", None), "No Such Department - X")


class TestSignIn(unittest.TestCase):
	"""create_staff_attendance in both staff gate modes, then the report."""

	def setUp(self):
		frappe.set_user("Administrator")
		self.depts = frappe.get_all("Department", filters={"is_group": 0}, pluck="name", limit=2)
		used = set(frappe.get_all("Gate Movement", filters={"movement_date": frappe.utils.today()}, pluck="employee"))
		used |= set(frappe.get_all("Attendance", filters={"attendance_date": frappe.utils.today(), "docstatus": ["<", 2]},
			pluck="employee"))
		emps = [e for e in frappe.get_all("Employee", filters={"status": "Active", "company": ["is", "set"]},
			fields=["name", "company"], limit=200) if e.name not in used]
		if len(self.depts) < 2 or len(emps) < 2:
			self.skipTest("Needs two departments and two free employees")
		self.casual, self.permanent = emps[0], emps[1]
		frappe.db.set_value("Employee", self.casual.name, {"employment_type": None, "department": self.depts[0]})
		frappe.db.set_value("Employee", self.permanent.name, {"employment_type": None, "department": self.depts[1]})
		frappe.db.set_single_value("Security Ops Settings", "feature_staff_checkin", 1)
		set_flag("feature_staff_categories", True)
		self.settings = patch.object(sc, "_settings", return_value=({"casual"}, "Permanent", {}))
		self.settings.start()

	def tearDown(self):
		self.settings.stop()
		frappe.db.rollback()
		set_flag("feature_staff_categories", frappe.db.get_single_value("Security Ops Settings", "feature_staff_categories"))

	def _mode(self, company, mode):
		frappe.db.delete("Staff Gate Mode", {"parent": "Security Ops Settings", "company": company})
		frappe.get_doc({"doctype": "Staff Gate Mode", "parent": "Security Ops Settings", "parenttype": "Security Ops Settings",
			"parentfield": "staff_gate_modes", "company": company, "mode": mode}).db_insert()

	def _sign_in(self, emp, mode, department=None):
		self._mode(emp.company, mode)
		with patch.object(frappe.db, "commit"):
			r = api.create_staff_attendance(employee=emp.name, department=department)
		self.assertNotIn("error", r, r)
		return r

	def test_movement_log(self):
		if not frappe.db.exists("Employment Type", "Casual"):
			frappe.get_doc({"doctype": "Employment Type", "employee_type_name": "Casual"}).insert()
		frappe.db.set_value("Employee", self.casual.name, "employment_type", "Casual")
		# A copied site's naming series can lag its records; start past them.
		prefix = f"SGM-{datetime.date.today().year}-"
		last = frappe.db.sql("SELECT MAX(CAST(SUBSTRING(name, %s) AS UNSIGNED)) FROM `tabGate Movement` WHERE name LIKE %s",
			(len(prefix) + 1, prefix + "%"))[0][0] or 0
		frappe.db.sql("INSERT INTO `tabSeries` (name, current) VALUES (%s, %s) ON DUPLICATE KEY UPDATE current = GREATEST(current, %s)",
			(prefix, last, last))
		# A casual works where they are sent: the picked department, not HR's.
		r = self._sign_in(self.casual, "Movement Log Only", department=self.depts[1])
		self.assertEqual((r["staff_category"], r["department"]), ("Casual", self.depts[1]))
		mv = frappe.db.get_value("Gate Movement", r["name"], ["staff_category", "department"], as_dict=True)
		self.assertEqual((mv.staff_category, mv.department), ("Casual", self.depts[1]))
		# Next time the gate starts from that department.
		self.assertEqual(sc.last_gate_department(self.casual.name), self.depts[1])
		self.assertEqual(sc.gate_rule(frappe._dict(name=self.casual.name, employment_type="Casual",
			department=self.depts[0]))["suggested_department"], self.depts[1])

	def test_mark_attendance_and_report(self):
		# Permanent: the picked department is ignored, HR's is kept.
		r = self._sign_in(self.permanent, "Mark Attendance", department=self.depts[0])
		att = frappe.db.get_value("Attendance", r["name"], ["custom_staff_category", "custom_gate_department"], as_dict=True)
		self.assertEqual((att.custom_staff_category, att.custom_gate_department), ("Permanent", self.depts[1]))

		start = datetime.datetime.combine(datetime.date.today(), datetime.time())
		section = sr._staff_moves(start, start + datetime.timedelta(days=1))
		row = [x for x in section["tables"][0]["rows"] if x[1] == frappe.db.get_value("Employee", self.permanent.name, "employee_name")]
		self.assertTrue(row, "gate-app Attendance is in the staff section")
		self.assertEqual(row[0][2], "Permanent")
		self.assertEqual(row[0][3], sc.department_label(self.depts[1]))
		kpis = dict((k, v) for k, v, _c in section["kpis_more"])
		self.assertGreaterEqual(kpis["Permanent"], 1)


	def test_flag_off_changes_nothing(self):
		set_flag("feature_staff_categories", False)
		r = self._sign_in(self.permanent, "Mark Attendance", department=self.depts[0])
		self.assertIsNone(r["staff_category"])
		att = frappe.db.get_value("Attendance", r["name"], ["custom_staff_category", "custom_gate_department"], as_dict=True)
		self.assertFalse(att.custom_staff_category or att.custom_gate_department)
		self.assertNotIn("pick_department", api.get_employee(self.permanent.name))
		start = datetime.datetime.combine(datetime.date.today(), datetime.time())
		section = sr._staff_moves(start, start + datetime.timedelta(days=1))
		self.assertNotIn("Permanent", [k for k, _v, _c in section["kpis_more"]])
		self.assertEqual([c for c, _a in section["summaries"][0]["columns"]], ["Department", "Movements"])


class TestEmployeeLookups(unittest.TestCase):
	def test_optional_fields_left_out(self):
		with patch.object(frappe.get_meta("Employee"), "has_field", side_effect=lambda f: f != "employee_category"):
			self.assertNotIn("employee_category", api._employee_fields(["name", "employee_name", "employee_category"]))

	def tearDown(self):
		frappe.db.rollback()
		set_flag("feature_staff_categories", frappe.db.get_single_value("Security Ops Settings", "feature_staff_categories"))

	def test_get_employee_has_gate_rule(self):
		set_flag("feature_staff_categories", True)
		name = frappe.db.get_value("Employee", {"status": "Active"}, "name")
		if not name:
			self.skipTest("No active employee on this site")
		r = api.get_employee(name)
		self.assertNotIn("error", r, r)
		self.assertIn(r["staff_category"], ("Permanent", "Casual"))
		self.assertIn("pick_department", r)
