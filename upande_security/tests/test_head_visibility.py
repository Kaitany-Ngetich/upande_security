import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from upande_security.api import dashboard_v2 as dv
from upande_security.patches import security_head_reviews_visits as patch_mod


class TestStaffMovements(unittest.TestCase):
	@patch.object(dv.frappe.utils, "get_fullname", return_value="Guard One")
	@patch.object(dv, "_page")
	@patch.object(dv, "_group_counts", return_value={"Staff": 5, "Contractor": 2})
	@patch.object(dv.frappe, "get_list", return_value=["a", "b", "c"])
	@patch.object(dv.frappe, "has_permission", return_value=True)
	def test_filters_counts_inside(self, _perm, get_list, _counts, page, _fn):
		page.return_value = (1, 0, [frappe._dict(name="SGM-1", party_type="Staff", employee_name="Jane",
			recorded_by="g@x.com", movement_date="2026-12-17", time_in="07:00:00", time_out=None, contractor=None)])
		r = dv.staff_movements(from_date="2026-12-17", to_date="2026-12-17", farm="Saboti", party_type="Staff", inside=1)
		self.assertEqual(r["inside"], 3)
		self.assertEqual(r["counts"]["Staff"], 5)
		self.assertEqual(r["counts"]["Driver"], 0)
		self.assertEqual(r["rows"][0]["recorded_by_name"], "Guard One")
		filters = page.call_args[0][1]
		self.assertIn(["farm", "=", "Saboti"], filters)
		self.assertIn(["party_type", "=", "Staff"], filters)
		self.assertIn(["time_out", "is", "not set"], filters)

	@patch.object(dv.frappe, "has_permission", return_value=False)
	def test_needs_read(self, _perm):
		with self.assertRaises(frappe.PermissionError):
			dv.staff_movements()


class TestReviewPatch(unittest.TestCase):
	def _wf(self):
		rows = [
			SimpleNamespace(state="Pending Host Review", action="Approve on Behalf of Host", next_state="Approved by Host",
				allowed="Visit Approver", condition=None, allow_self_approval=1),
			SimpleNamespace(state="Pending Host Review", action="Approve on Behalf of Host", next_state="Approved by Host",
				allowed="System Manager", condition=None, allow_self_approval=1),
			SimpleNamespace(state="Open", action="Notify Host", next_state="Pending Host Review",
				allowed="Gate Guard", condition=None, allow_self_approval=1),
		]
		for r in rows:
			r.get = lambda k, r=r: getattr(r, k)
		wf = MagicMock()
		wf.transitions = rows
		wf.append.side_effect = lambda field, row: rows.append(SimpleNamespace(**row, get=lambda k: row.get(k)))
		return wf

	@patch("frappe.permissions.update_permission_property")
	@patch("frappe.permissions.add_permission")
	@patch.object(patch_mod.frappe, "clear_cache")
	@patch.object(patch_mod.frappe, "get_all", return_value=["Appointment Visitor Review"])
	@patch.object(patch_mod.frappe.db, "exists", side_effect=lambda dt, *a, **k: dt != "Custom DocPerm")
	def test_adds_head_once(self, _ex, _all, _cc, add_perm, upd):
		wf = self._wf()
		with patch.object(patch_mod.frappe, "get_doc", return_value=wf):
			patch_mod.execute()
			heads = [t for t in wf.transitions if t.allowed == "Security Head"]
			self.assertEqual(len(heads), 1)
			self.assertEqual(heads[0].action, "Approve on Behalf of Host")
			self.assertEqual(wf.save.call_count, 1)
			patch_mod.execute()  # second run adds nothing
			self.assertEqual(len([t for t in wf.transitions if t.allowed == "Security Head"]), 1)
			self.assertEqual(wf.save.call_count, 1)
		add_perm.assert_called_with("Appointment", "Security Head", 0)
		upd.assert_any_call("Appointment", "Security Head", 0, "write", 1)
