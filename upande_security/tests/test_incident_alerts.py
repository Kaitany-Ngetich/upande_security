# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Incident alert list (api/incident_notify): who on Security Ops Settings >
Who Gets Incident Alerts is added to a new incident's Notify table, that they
always get an SMS as well as the email, and that anonymous reports never name
the reporter."""

import unittest
from unittest.mock import patch

import frappe

from upande_security.api import incident_notify as n


def alert_row(employee, incident_type=None, enabled=1):
	return frappe._dict(employee=employee, incident_type=incident_type, enabled=enabled)


class FakeIncident(frappe._dict):
	def append(self, field, value):
		self.setdefault(field, []).append(frappe._dict(value))


def incident(**kw):
	base = dict(
		name="INC-2026-00001", nature_of_incident="Theft", severity="High", location="Gate 1",
		farm="Saboti", description="Two crates missing", reporter_name="Allan Koech",
		reported_by="akoech@example.com", is_anonymous=0, status="Open", notify_persons=[],
	)
	base.update(kw)
	return FakeIncident(base)


class TestAddAlertRecipients(unittest.TestCase):
	def run_hook(self, rows, doc):
		with patch.object(frappe, "get_single", return_value=frappe._dict(incident_alert_recipients=rows)):
			n.add_alert_recipients(doc)
		return {r.employee: r.get("from_alert_list") for r in doc.notify_persons}

	def test_matching_type_and_blank_type_are_added(self):
		rows = [
			alert_row("EMP-ALL"),  # every type
			alert_row("EMP-THEFT", "Theft"),
			alert_row("EMP-FIRE", "Fire"),
			alert_row("EMP-OFF", enabled=0),
		]
		self.assertEqual(self.run_hook(rows, incident()), {"EMP-ALL": 1, "EMP-THEFT": 1})

	def test_several_rows_for_one_person_add_them_once(self):
		rows = [alert_row("EMP-1", "Theft"), alert_row("EMP-1", "Fire"), alert_row("EMP-1")]
		doc = incident()
		self.run_hook(rows, doc)
		self.assertEqual(len(doc.notify_persons), 1)

	def test_person_the_reporter_picked_keeps_their_row_and_gets_the_flag(self):
		doc = incident(notify_persons=[frappe._dict(employee="EMP-1"), frappe._dict(employee="EMP-2")])
		self.assertEqual(self.run_hook([alert_row("EMP-1")], doc), {"EMP-1": 1, "EMP-2": None})

	def test_empty_list_changes_nothing(self):
		doc = incident()
		self.assertEqual(self.run_hook([], doc), {})

	def test_a_settings_failure_never_stops_the_report(self):
		with patch.object(frappe, "get_single", side_effect=Exception("boom")), patch.object(frappe, "log_error"):
			n.add_alert_recipients(incident())


class TestDelivery(unittest.TestCase):
	def deliver(self, always_sms):
		emp = frappe._dict(prefered_email="gm@example.com", company_email=None, personal_email=None)
		with patch.object(frappe.db, "get_value", return_value=emp), \
			patch.object(frappe.db, "get_single_value", return_value="https://sms.example"), \
			patch.object(frappe, "sendmail") as mail, patch.object(frappe, "enqueue") as sms, \
			patch.object(n, "_email_html", return_value="<p>x</p>"), \
			patch.object(n, "_mobile", return_value="254723732452"):
			via = n._notify_one(incident(), "EMP-1", None, "subject", "body", always_sms=always_sms)
		return via, mail.called, sms.called

	def test_alert_list_people_get_email_and_sms(self):
		self.assertEqual(self.deliver(True), (["Email", "SMS"], True, True))

	def test_people_picked_by_hand_get_sms_only_when_nothing_else_reached_them(self):
		self.assertEqual(self.deliver(False), (["Email"], True, False))


class TestAnonymous(unittest.TestCase):
	def test_messages_never_name_an_anonymous_reporter(self):
		doc = incident(is_anonymous=1)
		subject, body = n._message(doc)
		for text in (subject, body, n._sms_text(doc)):
			self.assertNotIn("Allan", text)
		self.assertIn("anonymous", body.lower())

	def test_named_reporter_still_shown(self):
		self.assertIn("Allan Koech", n._message(incident())[1])
		self.assertIn("Allan Koech", n._sms_text(incident()))
