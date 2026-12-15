# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Gate SMS (api/gate_sms): who is texted about what, what it says, which
record changes fire it, and that each event is texted once."""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from upande_security.api import gate_sms as g


def row(**kw):
	base = {
		"enabled": 1, "farm": None, "mobile_no": None, "employee": None, "exits_too": 1,
		"visitors": 1, "contractors": 1, "deliveries": 1, "dispatches": 1, "company_vehicles": 1, "staff": 0,
	}
	base.update(kw)
	return frappe._dict(base)


def settings(rows):
	return frappe._dict({g.TABLE: rows})


class FakeCache:
	def __init__(self):
		self.store = {}

	def get_value(self, key):
		return self.store.get(key)

	def set_value(self, key, value, expires_in_sec=None):
		self.store[key] = value


class TestRecipients(unittest.TestCase):
	def recipients(self, rows, category=g.VISITORS, farm="Altura Blooms", exit=False):
		with patch.object(frappe, "get_single", return_value=settings(rows)):
			return g.recipients(category, farm, exit=exit)

	def test_enabled_rows_for_this_farm(self):
		rows = [
			row(mobile_no="0723732452"),  # every farm
			row(mobile_no="0700000002", enabled=0),
			row(mobile_no="0700000003", farm="Other Farm"),
			row(mobile_no="254700000004", farm="Altura Blooms"),
		]
		self.assertEqual(self.recipients(rows), ["254723732452", "254700000004"])

	def test_each_person_picks_what_they_get(self):
		rows = [row(mobile_no="0700000001", deliveries=0), row(mobile_no="0700000002")]
		self.assertEqual(self.recipients(rows, g.DELIVERIES), ["254700000002"])

	def test_staff_is_off_unless_ticked(self):
		rows = [row(mobile_no="0700000001"), row(mobile_no="0700000002", staff=1)]
		self.assertEqual(self.recipients(rows, g.STAFF), ["254700000002"])

	def test_exits_only_for_rows_that_want_them(self):
		rows = [row(mobile_no="0700000001", exits_too=0), row(mobile_no="0700000002")]
		self.assertEqual(self.recipients(rows, g.VISITORS, exit=True), ["254700000002"])
		# Exits Too is about people leaving; a company vehicle out is always texted.
		self.assertEqual(self.recipients(rows, g.VEHICLES, exit=True), ["254700000001", "254700000002"])

	def test_number_from_employee_and_no_duplicates(self):
		rows = [row(employee="HR-EMP-1"), row(mobile_no="+254 723 732 452")]
		with patch(
			"upande_security.upande_security.doctype.appointment_notification_recipient."
			"appointment_notification_recipient.employee_contact",
			return_value=("gm@example.com", "0723732452"),
		):
			self.assertEqual(self.recipients(rows), ["254723732452"])

	def test_row_without_a_number_is_skipped(self):
		self.assertEqual(self.recipients([row()]), [])


class TestMessages(unittest.TestCase):
	def test_visitor_in(self):
		msg = g.visit_message(frappe._dict(
			customer_name="Kenneth Koome", custom_visitor_type="Visitor", custom_farmunit="Altura Blooms",
			custom_entry_gate="Main Gate", custom_check_in_time="2026-12-09 10:18:00",
			custom_meet_with_name="Nicholas Otieno", custom_vehicles_number_plate="KDQ778Y",
		))
		self.assertEqual(
			msg, "Altura Blooms gate IN 10:18: Kenneth Koome (Visitor) at Main Gate to see Nicholas Otieno. Vehicle KDQ778Y."
		)

	def test_visitor_out(self):
		msg = g.visit_message(frappe._dict(
			customer_name="Kenneth Koome", custom_visitor_type="Visitor", custom_farmunit="Altura Blooms",
			custom_exit_gate="Main Gate", custom_check_out_time="2026-12-09 12:40:00", custom_meet_with_name="Nicholas Otieno",
		), exit=True)
		self.assertEqual(msg, "Altura Blooms gate OUT 12:40: Kenneth Koome (Visitor) at Main Gate.")

	def test_other_visit_shows_its_kind_and_company(self):
		msg = g.visit_message(frappe._dict(
			customer_name="Pius Mugambi", custom_visitor_type="Other Visit", custom_other_visit_type="Service Provider",
			customer_organization="Multiplex", custom_farmunit="Altura Blooms", custom_check_in_time="2026-12-09 12:21:37",
		))
		self.assertEqual(msg, "Altura Blooms gate IN 12:21: Pius Mugambi (Service Provider, Multiplex).")

	def test_contractor_names_the_team_leader(self):
		msg = g.visit_message(
			frappe._dict(customer_name="IRRICO INTERNATIONAL LIMITED", custom_visitor_type="Contractor",
				custom_farmunit="Altura Blooms", custom_entry_gate="Main Gate", custom_check_in_time="2026-12-09 12:21:16"),
			team_leader="Ayub Musa",
		)
		self.assertEqual(msg, "Altura Blooms gate IN 12:21: IRRICO INTERNATIONAL LIMITED (Contractor, Ayub Musa) at Main Gate.")

	def test_staff(self):
		self.assertEqual(
			g.staff_message("Altura Blooms", "Jane Wanjiru", "07:02", "Main Gate", exit=True, plate="KCA111A"),
			"Altura Blooms gate OUT 07:02: Jane Wanjiru (Staff) at Main Gate. Vehicle KCA111A.",
		)

	def test_company_vehicle(self):
		out = g.vehicle_message(frappe._dict(vehicle_no="KDA 123B", from_farm="Altura Blooms", gate_exit_time="2026-12-09 09:10:00",
			exit_gate="Main Gate", driver_name="Peter Kip", destination="Naivasha"), exit=True)
		self.assertEqual(out, "Altura Blooms gate OUT 09:10: KDA 123B (Company vehicle) at Main Gate. Driver Peter Kip, to Naivasha.")
		back = g.vehicle_message(frappe._dict(vehicle_no="KDA 123B", from_farm="Altura Blooms", gate_entry_time="2026-12-09 15:30:00",
			goods_status="Short"), exit=False)
		self.assertEqual(back, "Altura Blooms gate IN 15:30: KDA 123B (Company vehicle). goods short.")

	def test_delivery(self):
		msg = g.delivery_message(frappe._dict(farm="Altura Blooms", supplier="IRRICO INTERNATIONAL LIMITED", gate="Main Gate",
			gate_arrival_time="2026-12-09 11:02:00", vehicle_no="KBY143T", driver_name="Ayub Musa"))
		self.assertEqual(
			msg, "Altura Blooms gate IN 11:02: delivery from IRRICO INTERNATIONAL LIMITED at Main Gate. Vehicle KBY143T, driver Ayub Musa."
		)

	def test_dispatch_trims_long_item_lists(self):
		msg = g.dispatch_message(frappe._dict(farm="Altura Blooms", gate_exit_time="2026-12-09 14:05:00", vehicle_no="KBC 9",
			items_summary="Roses " * 40))
		self.assertTrue(msg.startswith("Altura Blooms gate OUT 14:05: dispatch. Vehicle KBC 9. Roses Roses"))
		self.assertTrue(msg.endswith("..."))


class Doc(frappe._dict):
	"""A stand-in record: has_value_changed() is true for `changed` fields."""

	def __init__(self, doctype, changed=(), **kw):
		super().__init__(doctype=doctype, name=kw.pop("name", "REC-1"), **kw)
		self._changed = set(changed)

	def has_value_changed(self, field):
		return field in self._changed

	def as_dict(self):
		return dict(self)


class TestEvents(unittest.TestCase):
	"""Which record changes send what - _send is mocked, so no settings or SMS."""

	def handle(self, doc, method):
		with patch.object(g, "_send") as send, patch.object(frappe.db, "get_value", return_value=None):
			g._handle(doc, method)
		return [(c.args[0], c.kwargs.get("exit", False)) for c in send.call_args_list]

	def test_visit_created_already_checked_in(self):
		doc = Doc("Appointment", custom_check_in_time="2026-12-09 10:00:00", custom_visitor_type="Visitor")
		self.assertEqual(self.handle(doc, "after_insert"), [(g.VISITORS, False)])

	def test_booked_visit_texts_nothing_until_check_in(self):
		self.assertEqual(self.handle(Doc("Appointment"), "after_insert"), [])
		doc = Doc("Appointment", changed={"custom_check_in_time"}, custom_check_in_time="2026-12-09 10:00:00",
			custom_visitor_type="Contractor")
		self.assertEqual(self.handle(doc, "on_update"), [(g.CONTRACTORS, False)])

	def test_desk_check_out(self):
		doc = Doc("Appointment", changed={"custom_check_out_time"}, custom_check_in_time="2026-12-09 10:00:00",
			custom_check_out_time="2026-12-09 12:00:00")
		self.assertEqual(self.handle(doc, "on_update"), [(g.VISITORS, True)])

	def test_other_saves_of_a_visit_text_nothing(self):
		doc = Doc("Appointment", custom_check_in_time="2026-12-09 10:00:00")
		self.assertEqual(self.handle(doc, "on_update"), [])

	def test_staff_gate_sign_in_only(self):
		self.assertEqual(self.handle(Doc("Attendance", status="Present", custom_gate_app_entry=1), "after_insert"), [(g.STAFF, False)])
		self.assertEqual(self.handle(Doc("Attendance", status="Present"), "after_insert"), [])

	def test_contractor_crew_movements_are_not_texted(self):
		self.assertEqual(self.handle(Doc("Gate Movement", party_type="Staff", time_in="07:00:00"), "after_insert"), [(g.STAFF, False)])
		self.assertEqual(self.handle(Doc("Gate Movement", party_type="Contractor", time_in="07:00:00"), "after_insert"), [])

	def test_company_vehicle_out_then_back(self):
		self.assertEqual(self.handle(Doc("Gate Vehicle Verification", gate_exit_time="x"), "after_insert"), [(g.VEHICLES, False)])
		back = Doc("Gate Vehicle Verification", changed={"gate_entry_time"}, gate_exit_time="x", gate_entry_time="y")
		self.assertEqual(self.handle(back, "on_update"), [(g.VEHICLES, False)])

	def test_delivery_verified_now_or_later_but_never_rejected(self):
		self.assertEqual(self.handle(Doc("Gate Receiving Verification", gate_verification_status="Verified"), "after_insert"),
			[(g.DELIVERIES, False)])
		self.assertEqual(self.handle(Doc("Gate Receiving Verification", gate_verification_status="Rejected"), "after_insert"), [])
		later = Doc("Gate Receiving Verification", changed={"gate_verification_status"}, gate_verification_status="Verified")
		self.assertEqual(self.handle(later, "on_update"), [(g.DELIVERIES, False)])

	def test_dispatch(self):
		self.assertEqual(self.handle(Doc("Gate Dispatch Verification", gate_verification_status="Verified"), "after_insert"),
			[(g.DISPATCHES, False)])


class TestSending(unittest.TestCase):
	def setUp(self):
		self.cache = FakeCache()
		self.rows = [row(mobile_no="0723732452")]

	def send(self, *args, **kw):
		with patch.object(frappe, "get_single", return_value=settings(self.rows)), \
				patch.object(frappe, "cache", return_value=self.cache), \
				patch.object(frappe, "enqueue") as enqueue:
			g._send(*args, **kw)
		return enqueue

	def test_queued_after_commit(self):
		enqueue = self.send(g.VISITORS, "Altura Blooms", "hello", "Appointment:A1:in")
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.kwargs["numbers"], ["254723732452"])
		self.assertTrue(enqueue.call_args.kwargs["enqueue_after_commit"])

	def test_same_event_texted_once(self):
		self.send(g.VISITORS, "Altura Blooms", "hello", "Appointment:A1:in")
		self.send(g.VISITORS, "Altura Blooms", "hello", "Appointment:A1:in").assert_not_called()
		self.send(g.VISITORS, "Altura Blooms", "bye", "Appointment:A1:out", exit=True).assert_called_once()

	def test_nobody_to_text_does_not_use_up_the_event(self):
		self.rows = []
		self.send(g.VISITORS, "Altura Blooms", "hello", "Appointment:A1:in").assert_not_called()
		self.rows = [row(mobile_no="0723732452")]
		self.send(g.VISITORS, "Altura Blooms", "hello", "Appointment:A1:in").assert_called_once()


class TestEntryPoints(unittest.TestCase):
	def test_switch_off_sends_nothing(self):
		with patch.object(g, "is_feature_enabled", return_value=False), patch.object(g, "_handle") as handle:
			g.on_doc_event(Doc("Appointment"), "after_insert")
		handle.assert_not_called()

	def test_never_raises(self):
		with patch.object(g, "_active", return_value=True), patch.object(g, "_handle", side_effect=RuntimeError("boom")), \
				patch.object(frappe, "log_error") as log:
			g.on_doc_event(Doc("Appointment"), "after_insert")
			log.assert_called_once()

	def test_track_reads_exit_from_the_event_name(self):
		doc = Doc("Appointment", custom_check_in_time="a", custom_check_out_time="b")
		with patch.object(g, "_active", return_value=True), patch.object(frappe, "get_doc", return_value=doc), \
				patch.object(g, "_visit") as visit:
			g.track("Appointment", "A1", "Contractor Check-out")
			g.track("Appointment", "A1", "Visitor Check-in")
		self.assertEqual([c.args[1] for c in visit.call_args_list], [True, False])

	def test_track_check_out_needs_a_check_out_time(self):
		doc = Doc("Appointment", custom_check_in_time="a")
		with patch.object(g, "_active", return_value=True), patch.object(frappe, "get_doc", return_value=doc), \
				patch.object(g, "_visit") as visit:
			g.track("Appointment", "A1", "Visitor Check-out")
		visit.assert_not_called()


class TestStaffSummary(unittest.TestCase):
	def test_message_by_department_biggest_first(self):
		import datetime

		when = datetime.datetime(2026, 12, 15, 9, 0)
		msg = g.staff_summary_message("Altura Blooms", {"Admin": 8, "Production": 120, "Packhouse": 45}, when)
		self.assertEqual(msg, "Altura Blooms staff in by 09:00 (15 Dec): Production 120, Packhouse 45, Admin 8. Total 173.")
		self.assertEqual(g.staff_summary_message("Altura Blooms", {}, when),
			"Altura Blooms staff in by 09:00 (15 Dec): none signed in at the gate yet.")

	def test_each_person_counted_once_across_both_logs(self):
		def get_all(doctype, filters=None, fields=None, pluck=None):
			if doctype == "Attendance":
				return [frappe._dict(employee="E1", department="PROD - AB"), frappe._dict(employee="E2", department="PROD - AB")]
			return [frappe._dict(employee="E2", department="PROD - AB"), frappe._dict(employee="E3", department=None)]

		with patch.object(frappe, "get_all", side_effect=get_all), \
				patch.object(frappe.db, "get_value", return_value="Production"):
			self.assertEqual(g.staff_counts("Altura Blooms", "2026-12-15"), {"Production": 2, "No department": 1})

	def run_summary(self, rows, now="2026-12-15 09:05:00", sent_on=None, time="09:00:00"):
		s = frappe._dict({g.TABLE: rows, g.SUMMARY_TIME: time, g.SUMMARY_SENT_ON: sent_on})
		with patch.object(g, "is_feature_enabled", return_value=True), \
				patch.object(frappe, "get_single", return_value=s), \
				patch.object(frappe.utils, "now_datetime", return_value=frappe.utils.get_datetime(now)), \
				patch.object(frappe.db, "set_single_value") as claim, patch.object(frappe.db, "commit"), \
				patch.object(frappe, "get_all", return_value=["Altura Blooms"]), \
				patch.object(g, "staff_counts", return_value={"Production": 3}), \
				patch.object(frappe, "enqueue") as enqueue:
			g.send_staff_summaries()
		return claim, enqueue

	def test_sent_once_after_the_time(self):
		rows = [row(mobile_no="0723732452", staff_summary=1), row(mobile_no="0700000002", staff_summary=0)]
		claim, enqueue = self.run_summary(rows)
		claim.assert_called_once()
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.kwargs["numbers"], ["254723732452"])
		self.assertIn("Production 3. Total 3.", enqueue.call_args.kwargs["message"])

	def test_not_before_the_time_nor_twice_a_day(self):
		rows = [row(mobile_no="0723732452", staff_summary=1)]
		self.assertFalse(self.run_summary(rows, now="2026-12-15 08:55:00")[1].called)
		self.assertFalse(self.run_summary(rows, sent_on="2026-12-15")[1].called)
