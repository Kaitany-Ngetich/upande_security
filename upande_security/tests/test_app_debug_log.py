# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Gate app debug log (api/app_devices.report_app_debug_log): what a phone's
entries become, the per-call cap, and that bad input never raises."""

import json
import unittest
from unittest.mock import MagicMock, patch

import frappe

from upande_security.api import app_devices as a


class TestReportAppDebugLog(unittest.TestCase):
	def report(self, entries, **kw):
		docs = []

		def new_doc(doctype, **kw):
			d = MagicMock()
			d.values = {}
			d.update.side_effect = d.values.update
			docs.append(d)
			return d

		with patch.object(frappe, "new_doc", side_effect=new_doc), \
			patch.object(frappe.db, "commit"), \
			patch.object(a, "_resolve_calling_guard", return_value=("Internal Guard", "SG-1", "Allan Koech")):
			out = a.report_app_debug_log(entries=entries, app_version="1.3.36", device_model="TECNO", **kw)
		return out, [d.values for d in docs]

	def test_entry_becomes_a_row(self):
		entry = {
			"at": 1765875600000, "last_at": 1765875660000, "count": 3, "kind": "timeout", "method": "POST",
			"path": "/api/method/x", "status": 0, "code": "ECONNABORTED", "duration_ms": 30012,
			"network": "cellular", "internet": 0, "message": "timeout of 30000ms exceeded",
		}
		out, rows = self.report(json.dumps([entry]))
		self.assertEqual(out, {"saved": 1})
		r = rows[0]
		self.assertEqual((r["kind"], r["count"], r["path"], r["duration_ms"]), ("timeout", 3, "/api/method/x", 30012))
		self.assertEqual((r["network"], r["internet_reachable"]), ("cellular", "No"))
		self.assertEqual((r["guard_name"], r["app_version"], r["device_model"]), ("Allan Koech", "1.3.36", "TECNO"))
		self.assertLess(r["occurred_at"], r["last_at"])

	def test_unknown_kind_and_bad_numbers_are_tolerated(self):
		out, rows = self.report([{"kind": "weird", "count": "x", "at": "nope", "internet": None}])
		self.assertEqual(out, {"saved": 1})
		self.assertEqual((rows[0]["kind"], rows[0]["count"], rows[0]["internet_reachable"]), ("no_response", 1, "Unknown"))

	def test_at_most_200_rows_per_call(self):
		out, rows = self.report([{"kind": "slow"}] * 250)
		self.assertEqual((out["saved"], len(rows)), (200, 200))

	def test_garbage_never_raises(self):
		self.assertEqual(self.report("not json")[1], [])
		self.assertEqual(self.report(json.dumps({"a": 1}))[0], {"saved": 0})
		self.assertEqual(self.report(json.dumps(["x", 5]))[0], {"saved": 0})
