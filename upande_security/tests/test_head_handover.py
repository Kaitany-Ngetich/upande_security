# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Security Head to Security Head handover (api/occurrence_book): who can be
chosen, what is checked, and that it stays out of the gate Occurrence Book."""

import json
from datetime import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe

from upande_security.api import occurrence_book as ob

D = frappe._dict
NOW = datetime(2026, 12, 17, 12, 0)

FARMS = {
	"head.a@x.com": ["Lokitela", "Vale"],
	"head.b@x.com": ["Vale", "Saboti"],
	"head.c@x.com": ["Kapkolia"],
	"head.all@x.com": None,  # unrestricted
}


class TestHeadCandidates(unittest.TestCase):
	def test_overlapping_heads_only_most_shared_first(self):
		with (
			patch("upande_security.api.watchlist._security_heads", return_value=list(FARMS)),
			patch.object(ob, "_review_farms", side_effect=lambda u: FARMS[u]),
			patch.object(ob, "_name", side_effect=lambda u: u.split("@")[0]),
		):
			res = ob._head_candidates("head.a@x.com", ["Lokitela", "Vale"])
		self.assertEqual([c["user"] for c in res], ["head.all@x.com", "head.b@x.com"])
		self.assertEqual(res[0]["farms"], "All farms")


class TestHeadEquipment(unittest.TestCase):
	def test_only_security_head_rows_once_each(self):
		rows = [D(post="Security Head", item="Master keys", qty=1), D(post="Main Gate", item="Torch", qty=2),
			D(post="security head ", item="Master keys", qty=1), D(post="", item="Radio", qty=1),
			D(post="Security Head", item="Radio", qty=0)]
		with patch.object(frappe, "get_all", return_value=rows):
			self.assertEqual(ob._head_equipment(["Vale"]),
				[{"item": "Master keys", "expected_qty": 1}, {"item": "Radio", "expected_qty": 1}])


class TestSubmitHeadHandover(unittest.TestCase):
	def submit(self, me, incoming, heads=("head.a@x.com", "head.b@x.com")):
		with (
			patch.object(ob, "require_feature"),
			patch.object(frappe, "session", D(user=me)),
			patch.object(ob, "_is_head", side_effect=lambda u: u in heads),
			patch.object(frappe.db, "get_value", return_value=1),
			patch.object(ob, "_head_farms", return_value=["Lokitela", "Vale"]),
			patch.object(ob, "_pending_mine", return_value=None),
			patch.object(ob, "_head_since", return_value=NOW),
			patch.object(ob, "_head_summary", return_value={"farms": [], "farms_covered": 2, "open_incidents": []}),
			patch.object(ob, "_name", side_effect=lambda u: u),
			patch.object(ob, "_push") as push,
			patch.object(ob, "_note"),
			patch.object(ob, "_add_entry") as add_entry,
			patch.object(ob, "_handover_row", return_value={}),
			patch.object(ob, "now_datetime", return_value=NOW),
			patch.object(frappe, "get_doc") as get_doc,
		):
			doc = MagicMock()
			get_doc.return_value = doc
			ob.submit_head_handover(incoming, json.dumps([{"item": "Master keys", "qty": 1}]), "All quiet")
			return get_doc.call_args[0][0], push, add_entry

	def test_guard_cannot_hand_over_head_duty(self):
		with self.assertRaises(frappe.PermissionError):
			self.submit("guard@x.com", "head.b@x.com")

	def test_incoming_must_be_a_security_head(self):
		with self.assertRaises(frappe.ValidationError):
			self.submit("head.a@x.com", "guard@x.com")

	def test_creates_head_handover_pushes_and_skips_the_ob(self):
		fields, push, add_entry = self.submit("head.a@x.com", "head.b@x.com")
		self.assertEqual(fields["handover_type"], ob.HEAD_TYPE)
		self.assertEqual(fields["farm"], "Lokitela")
		self.assertEqual(fields["farms"], "Lokitela\nVale")
		self.assertEqual(fields["post"], ob.HEAD_POST)
		self.assertEqual(fields["items"][0]["item"], "Master keys")
		self.assertEqual(push.call_args[0][0], "head.b@x.com")
		add_entry.assert_not_called()


class TestRespondHeadHandover(unittest.TestCase):
	def test_accepting_head_duty_writes_no_ob_entry_and_escalates_nobody(self):
		h = MagicMock()
		h.incoming_user = "head.b@x.com"
		h.status = "Pending"
		h.items = []
		h.get.side_effect = lambda k, d=None: {"handover_type": ob.HEAD_TYPE}.get(k, d)
		with (
			patch.object(ob, "require_feature"),
			patch.object(frappe, "session", D(user="head.b@x.com")),
			patch.object(frappe, "get_doc", return_value=h),
			patch.object(ob, "_handover_row", return_value={}),
			patch.object(ob, "_add_entry") as add_entry,
			patch.object(ob, "_heads_for") as heads_for,
			patch.object(ob, "_push") as push,
			patch.object(ob, "now_datetime", return_value=NOW),
		):
			ob.respond_handover("HO-1", 1)
		self.assertEqual(h.status, "Accepted")
		add_entry.assert_not_called()
		heads_for.assert_not_called()
		push.assert_called_once()
