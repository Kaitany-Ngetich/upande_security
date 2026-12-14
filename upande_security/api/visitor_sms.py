# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Visitor-facing SMS: a visit code sent to the visitor's own phone when a
visit is booked (send_booking_code), a welcome code at check-in for visits
that never got one (walk-ins - send_checkin_otp), and a thank-you SMS at
check-out.

A booked visitor shows their code at the gate and the guard finds the visit
by it (search_visitor_appointment matches custom_visitor_otp exactly). One
code per visit: check-in only sends a code when the visit has none, so a
booked visitor is never sent a second, different one. A reschedule resends
the same code with the new date.

Gate-created appointments (walk-ins, contractor check-ins and their
notify-host variants) set doc.flags.skip_booking_sms: the visitor is
standing at the gate, and gets the welcome code at check-in instead.

Reuses Frappe's own generic SMS gateway (SMS Settings, through
send_system_sms below) rather than a
bespoke HTTP call to one specific provider - this app has no opinion on
which SMS gateway a given Kaitet Group instance wires up, and send_sms()
already no-ops cleanly (a msgprint, not an exception) if Security Ops
Settings' host site hasn't configured "SMS Settings" yet.

Called two different ways, deliberately:

1. Directly, by name, from every mobile check-in/check-out Server Script
   ("Check In Visitor", "Create Walk In", "Check Out Visitor") - all three
   write straight to the DB (frappe.db.set_value, or doc.insert() without a
   workflow_state-driven save), so there is no single on_update transition
   that reliably covers every one of them. Calling send_checkin_otp/
   send_checkout_thankyou directly from each is what actually works, same
   reason visitor_badge_qr.py's release_badge_on_checkout is called both
   from a hook AND directly inside check_out_visitor.py.

2. Via on_appointment_update (an Appointment on_update doc_event) - covers
   the Desk-only path, a host/secretary manually flipping workflow_state
   through Frappe's own workflow engine (apply_workflow -> a real
   doc.save()), which none of the mobile scripts above ever touch.
"""

import random

import frappe

from upande_security.api.feature_flags import is_feature_enabled


def _normalize_kenyan_number(raw):
	"""Same normalization as the WhatsApp host-alert fix ("Appointment Host
	WA Number" Server Script) - most visitor phone numbers are typed in
	local format ("0707196203") but any real SMS gateway needs E.164-style
	international format ("254707196203")."""
	digits = "".join(ch for ch in (raw or "") if ch.isdigit())
	if not digits:
		return None
	if digits[0] == "0":
		digits = "254" + digits[1:]
	elif not digits.startswith("254"):
		digits = "254" + digits
	return digits


def send_system_sms(numbers, message):
	"""Send an SMS on the app's own behalf - visit codes, thank-yous, incident
	alerts - whoever's action triggered it.

	Frappe 16's whitelisted send_sms() refuses users who aren't System Manager
	or in SMS Settings' Allowed Roles, so a secretary booking a visit or a
	guard checking one in had their visitor's SMS refused ("You are not
	permitted to send SMS"). That check guards the public endpoint; these
	messages are server-composed, so they use the unchecked _send_sms() where
	this Frappe has it (16+), and send_sms() before that (15 has no check)."""
	from frappe.core.doctype.sms_settings import sms_settings

	send = sms_settings._send_sms if hasattr(sms_settings, "_send_sms") else sms_settings.send_sms
	send(numbers, message, success_msg=False)


def _send(number, message):
	send_system_sms([number], message)


def send_checkin_otp(appointment_name):
	"""Best-effort, self-contained: takes just the Appointment's name (not a
	loaded doc) so it's cheap to call directly from a Server Script right
	after a raw frappe.db.set_value/doc.insert() call, with no risk of
	acting on stale in-memory field values. Never resends for the same
	appointment (custom_visitor_otp already set is treated as "already
	handled"), so a second check-in-adjacent save is a safe no-op."""
	if not is_feature_enabled("feature_visitor_sms_otp"):
		return
	try:
		row = frappe.db.get_value(
			"Appointment",
			appointment_name,
			["customer_phone_number", "custom_visitor_otp", *PLACE_FIELDS],
			as_dict=True,
		)
		if not row or row.custom_visitor_otp:
			return
		number = _normalize_kenyan_number(row.customer_phone_number)
		if not number:
			return

		otp = str(random.randint(100000, 999999))
		frappe.db.set_value(
			"Appointment", appointment_name, "custom_visitor_otp", otp, update_modified=False
		)

		company = visit_place(row)
		message = "Welcome to " + company + "! Your visit code is " + otp + "."
		_send(number, message)
	except Exception as e:
		frappe.log_error("send_checkin_otp", str(e))


BOOKING_TEMPLATE = "Hello {visitor}, your visit to {company} on {date} is booked. Show this code at the gate: {code}"

PLACE_FIELDS = ("custom_meet_with_company", "custom_company", "custom_farmunit", "custom_meet_with_farm")


def visit_place(row):
	"""The name a visitor's SMS says they are visiting. The farm's own
	"Name on Emails" when the farm has a row of its own in Security Ops
	Settings > company / farm branding (e.g. Lokitela -> "Lokitela
	Orchards", rather than its company Kaitet Ltd.), else the company as
	before. The farm is where the visit happens (its gate), else the host's."""
	farm = row.get("custom_farmunit") or row.get("custom_meet_with_farm")
	if farm:
		for r in frappe.get_cached_doc("Security Ops Settings").get("badge_emergency_contacts") or []:
			if r.farm == farm and (r.email_name or "").strip():
				return r.email_name.strip()
	return row.get("custom_meet_with_company") or row.get("custom_company") or "us"


def on_appointment_insert(doc, method=None):
	"""Appointment after_insert: a scheduled visit gets its code by SMS.
	Queued to run after the commit, so a booking that rolls back sends
	nothing, and a slow SMS gateway never holds up the save."""
	if doc.flags.skip_booking_sms or not is_feature_enabled("feature_visitor_sms_otp"):
		return
	frappe.enqueue(
		"upande_security.api.visitor_sms.send_booking_code",
		appointment_name=doc.name,
		enqueue_after_commit=True,
	)


def send_booking_code(appointment_name, resend=False):
	"""Give the visit its code (once) and SMS it with the booked date.
	resend=True sends the existing code again - used after a reschedule."""
	if not is_feature_enabled("feature_visitor_sms_otp"):
		return
	try:
		row = frappe.db.get_value(
			"Appointment",
			appointment_name,
			["customer_name", "customer_phone_number", "custom_visitor_otp", "scheduled_time", "workflow_state",
			 *PLACE_FIELDS],
			as_dict=True,
		)
		if not row or (row.custom_visitor_otp and not resend):
			return
		if row.workflow_state in ("Visitor Checked In", "Visitor Checked Out"):
			return
		number = _normalize_kenyan_number(row.customer_phone_number)
		if not number:
			return

		code = row.custom_visitor_otp
		if not code:
			code = str(random.randint(100000, 999999))
			frappe.db.set_value("Appointment", appointment_name, "custom_visitor_otp", code, update_modified=False)

		try:
			template = frappe.db.get_single_value("Security Ops Settings", "visitor_booking_sms_template")
		except Exception:
			template = None  # a site not migrated to the template field yet
		template = template or BOOKING_TEMPLATE
		when = frappe.utils.format_datetime(row.scheduled_time, "d MMM yyyy, HH:mm") if row.scheduled_time else "your booked day"
		message = (
			template.replace("{visitor}", row.customer_name or "")
			.replace("{company}", visit_place(row))
			.replace("{date}", when)
			.replace("{code}", code)
		)
		_send(number, message)
		frappe.db.commit()
	except Exception as e:
		frappe.log_error("send_booking_code", str(e))


def send_checkout_thankyou(appointment_name):
	"""Same by-name, best-effort shape as send_checkin_otp."""
	if not is_feature_enabled("feature_visitor_sms_otp"):
		return
	try:
		row = frappe.db.get_value(
			"Appointment",
			appointment_name,
			["customer_phone_number", *PLACE_FIELDS],
			as_dict=True,
		)
		if not row:
			return
		number = _normalize_kenyan_number(row.customer_phone_number)
		if not number:
			return

		company = visit_place(row)
		message = "Thanks for visiting " + company + ", welcome again!"
		_send(number, message)
	except Exception as e:
		frappe.log_error("send_checkout_thankyou", str(e))


def on_appointment_update(doc, method=None):
	"""Appointment on_update doc_event - Desk-path parity only. The mobile
	Server Scripts call send_checkin_otp/send_checkout_thankyou directly
	(see module docstring); this exists so a host/secretary flipping
	workflow_state by hand in Desk still triggers the same SMS."""
	if (
		doc.has_value_changed("scheduled_time")
		and not doc.is_new()
		and doc.custom_visitor_otp
		and doc.workflow_state not in ("Visitor Checked In", "Visitor Checked Out")
	):
		# Rescheduled: the same code, the new date.
		frappe.enqueue(
			"upande_security.api.visitor_sms.send_booking_code",
			appointment_name=doc.name,
			resend=True,
			enqueue_after_commit=True,
		)
	if not doc.has_value_changed("workflow_state"):
		return
	if doc.workflow_state == "Visitor Checked In":
		send_checkin_otp(doc.name)
	elif doc.workflow_state == "Visitor Checked Out":
		send_checkout_thankyou(doc.name)
