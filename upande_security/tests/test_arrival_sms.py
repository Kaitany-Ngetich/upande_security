# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""SMS on arrival (api/arrival_sms): who is texted, what it says, and that a
visit or a lorry is texted once."""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from upande_security.api import arrival_sms as a


def row(**kw):
	base = {"enabled": 1, "sms_on_arrival": 1, "farm": None, "whatsapp_no": None, "employee": None}
	base.update(kw)
	return frappe._dict(base)


def settings(rows):
	return frappe._dict({"appointment_notification_recipients": rows})


class TestRecipients(unittest.TestCase):
	def recipients(self, rows, farm="Altura Blooms"):
		with patch.object(frappe, "get_single", return_value=settings(rows)):
			return a.sms_recipients(farm)

	def test_only_ticked_enabled_rows_for_this_farm(self):
		rows = [
			row(whatsapp_no="0723732452"),  # every farm
			row(whatsapp_no="0700000001", sms_on_arrival=0),  # email only
			row(whatsapp_no="0700000002", enabled=0),
			row(whatsapp_no="0700000003", farm="Other Farm"),
			row(whatsapp_no="254700000004", farm="Altura Blooms"),
		]
		self.assertEqual(self.recipients(rows), ["254723732452", "254700000004"])

	def test_number_from_employee_and_no_duplicates(self):
		rows = [row(employee="HR-EMP-1"), row(whatsapp_no="+254 723 732 452")]
		with patch(
			"upande_security.upande_security.doctype.appointment_notification_recipient."
			"appointment_notification_recipient.employee_contact",
			return_value=("gm@example.com", "0723732452"),
		):
			self.assertEqual(self.recipients(rows), ["254723732452"])

	def test_row_without_a_number_is_skipped(self):
		self.assertEqual(self.recipients([row()]), [])


class TestMessages(unittest.TestCase):
	def test_visitor(self):
		msg = a.visit_message(frappe._dict(
			customer_name="Kenneth Koome", custom_visitor_type="Visitor", custom_farmunit="Altura Blooms",
			custom_entry_gate="Main Gate", custom_check_in_time="2026-12-09 10:18:00",
			custom_meet_with_name="Nicholas Otieno", custom_vehicles_number_plate="KDQ778Y",
		))
		self.assertEqual(
			msg,
			"Altura Blooms gate: Kenneth Koome (Visitor) in at Main Gate 10:18 to see Nicholas Otieno. Vehicle KDQ778Y.",
		)

	def test_other_visit_shows_its_kind_and_company(self):
		msg = a.visit_message(frappe._dict(
			customer_name="Pius Mugambi", custom_visitor_type="Other Visit", custom_other_visit_type="Service Provider",
			customer_organization="Multiplex", custom_farmunit="Altura Blooms", custom_check_in_time="2026-12-09 12:21:37",
		))
		self.assertEqual(msg, "Altura Blooms gate: Pius Mugambi (Service Provider, Multiplex) in 12:21.")

	def test_contractor_names_the_team_leader(self):
		msg = a.visit_message(
			frappe._dict(customer_name="IRRICO INTERNATIONAL LIMITED", custom_visitor_type="Contractor",
				custom_farmunit="Altura Blooms", custom_entry_gate="Main Gate", custom_check_in_time="2026-12-09 12:21:16"),
			team_leader="Ayub Musa",
		)
		self.assertEqual(msg, "Altura Blooms gate: IRRICO INTERNATIONAL LIMITED (Contractor, Ayub Musa) in at Main Gate 12:21.")

	def test_delivery(self):
		msg = a.delivery_message(frappe._dict(
			farm="Altura Blooms", supplier="AMIRAN KENYA LIMITED", gate="Main Gate",
			gate_arrival_time="2026-12-09 11:02:00", vehicle_no="KBY143T", driver_name="Samuel Chege",
		))
		self.assertEqual(
			msg,
			"Altura Blooms gate: delivery from AMIRAN KENYA LIMITED in at Main Gate 11:02. Vehicle KBY143T, driver Samuel Chege.",
		)


class TestOnce(unittest.TestCase):
	def setUp(self):
		self.store = {}
		cache = MagicMock()
		cache.get_value.side_effect = lambda k: self.store.get(k)
		cache.set_value.side_effect = lambda k, v, expires_in_sec=None: self.store.__setitem__(k, v)
		self.cache = patch.object(frappe, "cache", return_value=cache)
		self.cache.start()

	def tearDown(self):
		self.cache.stop()

	def test_a_visit_is_texted_once(self):
		visit = frappe._dict(name="APMT-1", custom_check_in_time="2026-12-09 10:18:00", custom_visitor_type="Visitor",
			custom_farmunit="Altura Blooms", customer_name="Kenneth Koome")
		with patch.object(a, "is_feature_enabled", return_value=True), \
			patch.object(frappe.db, "get_value", return_value=visit), \
			patch.object(a, "sms_recipients", return_value=["254723732452"]), \
			patch.object(a, "_queue") as queue:
			a.visit_arrived("APMT-1")
			a.visit_arrived("APMT-1")
		self.assertEqual(queue.call_count, 1)

	def test_switched_off_sends_nothing(self):
		with patch.object(a, "is_feature_enabled", return_value=False), patch.object(a, "_queue") as queue:
			a.visit_arrived("APMT-1")
		queue.assert_not_called()

	def test_one_lorry_with_several_orders_is_one_sms_and_rejected_is_none(self):
		def grv(name, status="Verified"):
			d = MagicMock()
			data = {"name": name, "gate_verification_status": status, "farm": "Altura Blooms", "vehicle_no": "kby 143t",
				"supplier": "SUP00046", "gate": "Main Gate", "gate_arrival_time": "2026-12-09 11:02:00"}
			d.get.side_effect = data.get
			d.name = name
			d.as_dict.return_value = data
			return d

		with patch.object(a, "is_feature_enabled", return_value=True), \
			patch.object(a, "sms_recipients", return_value=["254723732452"]), \
			patch.object(frappe.db, "get_value", return_value="IRRICO INTERNATIONAL LIMITED"), \
			patch.object(a, "_queue") as queue:
			a.delivery_arrived(grv("GRV-1", "Rejected"))
			a.delivery_arrived(grv("GRV-2"))
			a.delivery_arrived(grv("GRV-3"))
		self.assertEqual(queue.call_count, 1)
		self.assertIn("IRRICO INTERNATIONAL LIMITED", queue.call_args[0][1])
