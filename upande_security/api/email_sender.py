"""Send each company's visitor emails from that company's own mailbox.

Appointment emails reach the queue two ways: the "Visitor at Reception -
Host Alert" Notification (a fixture, one rule for every company, so it
cannot name a per-company sender) and frappe.sendmail calls in this app
(appointment_recipients, security_api). Neither names a sender, so all of
them went out from the site's default outgoing account - Karen Roses' -
even for Kaitet Ltd. visits.

Email Queue before_insert is the one place both pass through. For an email
about an Appointment that is about to go out from the default account, it
switches to the account set for the visit's company (Security Ops Settings
> company / farm branding > Send Emails From): the queue row's account and
sender, and the From line of the message already built. An email that names
its own account is left alone, as is any other document's email.
"""

import re
from email.utils import formataddr

import frappe

DOCTYPES = ("Appointment",)


def _company_account(doc_name):
	from upande_security.api.badge_branding import _company_badge_details
	from upande_security.api.email_branding import visit_company_farm

	visit = frappe.db.get_value(
		"Appointment", doc_name,
		["custom_company", "custom_meet_with_company", "custom_farmunit", "custom_meet_with_farm"], as_dict=True,
	)
	if not visit:
		return None
	company, farm = visit_company_farm(visit)
	if not company:
		return None
	name = _company_badge_details(company, farm, ("email_account",)).email_account
	if not name:
		return None
	acc = frappe.db.get_value("Email Account", name, ["name", "email_id", "enable_outgoing"], as_dict=True)
	return acc if acc and acc.enable_outgoing and acc.email_id else None


def _replace_from(message, new_from):
	"""The message's From header (with any folded lines) swapped for
	new_from; the body and every other header untouched."""
	head, sep, body = message.partition("\n\n")
	if not sep:
		head, sep, body = message.partition("\r\n\r\n")
	nl = "\r\n" if "\r\n" in head else "\n"
	lines, out, skipping = head.split(nl), [], False
	for line in lines:
		if re.match(r"(?i)^from:", line):
			out.append("From: " + new_from)
			skipping = True
			continue
		if skipping and line[:1] in (" ", "\t"):
			continue
		skipping = False
		out.append(line)
	return nl.join(out) + sep + body


def use_company_account(doc, method=None):
	"""Email Queue before_insert (hooks.py)."""
	try:
		if doc.reference_doctype not in DOCTYPES or not doc.reference_name:
			return
		default = frappe.db.get_value("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}, "name")
		if doc.email_account and doc.email_account != default:
			return  # the email chose its own account
		acc = _company_account(doc.reference_name)
		if not acc or acc.name == doc.email_account:
			return
		new_from = formataddr((acc.name, acc.email_id))
		doc.email_account = acc.name
		doc.sender = new_from
		if doc.message:
			doc.message = _replace_from(doc.message, new_from)
	except Exception:
		# Never stop an email over its sender: it goes from the default as before.
		frappe.log_error("email_sender.use_company_account")
