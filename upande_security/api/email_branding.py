# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""One branded layout for every security email.

Each company (or farm) sets its look once in Security Ops Settings >
Badge & Email Branding per Company: the name on its emails, main and accent
colours, tagline, icon and footer line. Logo and address come from the
Company, as on its badges (api/badge_branding.py). Anything a company has not
set falls back to its badge colour and then a plain default, so every company
- not only those someone hand-designed an email for - gets the same layout.

render() takes plain text everywhere; templates/emails/security_alert.html
escapes it. visitor_email() is the "Visitor at Reception" host alert's body
(also exposed to Jinja, so the Notification's message is one call), and the
gate's walk-in / arrival / contractor / new-appointment emails use it with
their own heading.
"""

import frappe
from frappe.utils import format_datetime, get_url, get_url_to_form, now_datetime

from upande_security.api.badge_branding import DEFAULT_BADGE_COLOUR, _address_line, _company_badge_details

TEMPLATE = "upande_security/templates/emails/security_alert.html"
EMAIL_FIELDS = (
	"badge_colour",
	"email_name",
	"email_colour",
	"email_accent",
	"email_tagline",
	"email_icon",
	"email_footer",
)


def _rgb(hex_colour):
	h = (hex_colour or "").strip().lstrip("#")
	if len(h) == 3:
		h = "".join(c * 2 for c in h)
	try:
		return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))
	except ValueError:
		return _rgb(DEFAULT_BADGE_COLOUR)


def _mix(hex_colour, towards, amount):
	"""hex_colour moved `amount` (0..1) of the way to `towards` (an RGB tuple)."""
	r, g, b = _rgb(hex_colour)
	t = towards
	return "#{:02X}{:02X}{:02X}".format(
		round(r + (t[0] - r) * amount), round(g + (t[1] - g) * amount), round(b + (t[2] - b) * amount)
	)


WHITE, BLACK = (255, 255, 255), (0, 0, 0)


def company_of_farm(farm):
	return frappe.db.get_value("Farm", farm, "company") if farm else None


def branding(company=None, farm=None):
	"""Names, logo and a full palette for one company (farm row over company
	row). Never raises: an email is worth more plain than not sent."""
	company = company or company_of_farm(farm)
	b = frappe._dict(name=company or "Security", tagline=None, icon=None, footer=None, logo=None, address=None)
	details = frappe._dict()
	if company:
		try:
			info = frappe.db.get_value("Company", company, ["company_name", "company_logo", "website"], as_dict=True)
			info = info or frappe._dict()
			details = _company_badge_details(company, farm, EMAIL_FIELDS)
			b.name = details.email_name or info.company_name or company
			b.tagline, b.icon, b.footer = details.email_tagline, details.email_icon, details.email_footer
			if info.company_logo:
				b.logo = info.company_logo if info.company_logo.startswith("http") else get_url(info.company_logo)
			b.address = _address_line(company, None, info.company_name or company, info.website)
			# _address_line leads with the company name - already in the footer.
			if b.address.startswith((info.company_name or company) + " · "):
				b.address = b.address.split(" · ", 1)[1]
			elif b.address == (info.company_name or company):
				b.address = None
		except Exception:
			frappe.log_error(title="Email branding lookup failed for " + str(company))

	primary = details.get("email_colour") or details.get("badge_colour") or DEFAULT_BADGE_COLOUR
	accent = details.get("email_accent") or _mix(primary, WHITE, 0.3)
	r, g, bl = _rgb(primary)
	b.update(
		primary=primary,
		accent=accent,
		deep=_mix(primary, BLACK, 0.25),
		pastel=_mix(accent, WHITE, 0.35),
		soft=_mix(accent, WHITE, 0.87),
		softer=_mix(accent, WHITE, 0.94),
		line=_mix(accent, WHITE, 0.8),
		page=_mix(accent, WHITE, 0.93),
		muted=_mix(primary, WHITE, 0.35),
		shadow="rgba({0},{1},{2},0.18)".format(r, g, bl),
	)
	return b


def render(
	company=None,
	farm=None,
	*,
	eyebrow,
	title,
	banner_label=None,
	banner_title=None,
	banner_chip=None,
	banner_sub=None,
	intro=None,
	rows=(),
	rows_title="Details",
	note_label=None,
	note=None,
	cta_label=None,
	cta_url=None,
	cta_caption=None,
	reference=None,
	sent_by="security",
):
	"""The branded email as HTML. rows: (label, value) pairs or dicts with
	label/value and optional strong/pill; empty values are left out."""
	clean = []
	for row in rows or ():
		if not isinstance(row, dict):
			row = {"label": row[0], "value": row[1]}
		if row.get("value") not in (None, ""):
			clean.append(frappe._dict(row, value=str(row["value"])))
	return frappe.render_template(
		TEMPLATE,
		{
			"brand": branding(company, farm),
			"eyebrow": eyebrow,
			"title": title,
			"banner_label": banner_label,
			"banner_title": banner_title,
			"banner_chip": banner_chip,
			"banner_sub": banner_sub,
			"intro": intro,
			"rows": clean,
			"rows_title": rows_title,
			"note_label": note_label,
			"note": note,
			"cta_label": cta_label or "Open",
			"cta_url": cta_url,
			"cta_caption": cta_caption,
			"reference": reference,
			"sent_by": sent_by,
			"sent_at": format_datetime(now_datetime()),
		},
	)


# --- Visits -----------------------------------------------------------------

# kind -> (eyebrow, title, banner label, CTA caption, CTA label)
VISIT_KINDS = {
	"reception": ("Visitor at Reception", "You Have a Visitor", "Now at Reception", "Approve their entry", "Review Visitor"),
	"walk_in": ("Walk-in Visitor", "A Visitor Is at the Gate", "At the gate now", "Approve, reschedule or reject", "Review Visit"),
	"gate_arrival": ("Gate Arrival", "A Visitor Is at the Gate", "At the gate now", "Approve, reschedule or reject", "Review Visit"),
	"contractor": ("Contractor at the Gate", "A Contractor Is at the Gate", "At the gate now", "Approve, reschedule or reject", "Review Visit"),
	"new_appointment": ("New Appointment", "A Visit Has Been Booked", "Booked visit", None, "Open Appointment"),
	"booked": ("Visit Booked", "A Visitor Is Expected", "Expected", None, "View Visit"),
}


def visitor_arrived(doc):
	"""Is the visitor at the gate now, or is this a visit booked for later?
	Arrived: registered at the gate (the gate flows set flags.at_gate, a walk-in
	from the app carries its request key) or already checked in."""
	flags = getattr(doc, "flags", None) or {}
	return bool(
		flags.get("at_gate") or flags.get("skip_booking_sms")
		or doc.get("custom_check_in_time") or doc.get("custom_idempotency_key")
		or doc.get("workflow_state") in ("Visitor Checked In", "Pending Host Review")
	)


def visitor_alert_subject(doc):
	"""Subject of the host's alert: "Visitor at Reception" only when they are."""
	who = doc.get("customer_name") or "Visitor"
	if visitor_arrived(doc):
		return f"Visitor at Reception: {who}"
	when = doc.get("scheduled_time")
	return f"Visit booked: {who}" + (f", {format_datetime(when, 'HH:mm, d MMM')}" if when else "")


def visit_company_farm(doc):
	"""(company, farm) a visit's emails are branded with: where it happens
	(the gate's farm), else the host's."""
	farm = doc.get("custom_farmunit") or doc.get("custom_meet_with_farm")
	company = doc.get("custom_company") or doc.get("custom_meet_with_company") or company_of_farm(farm)
	return company, farm


def visitor_email(doc, kind="reception", intro=None):
	"""Body of a visit's email. doc: Appointment (doc, dict or name)."""
	if isinstance(doc, str):
		doc = frappe.get_doc("Appointment", doc)
	# The host's alert goes out when a visit is created - at the gate when the
	# visitor is there, or ahead of time when it is booked. Say which.
	if kind == "reception" and not visitor_arrived(doc):
		kind = "booked"
	eyebrow, title, banner_label, cta_caption, cta_label = VISIT_KINDS.get(kind) or VISIT_KINDS["reception"]
	vtype = doc.get("custom_visitor_type") or "Visitor"
	if kind == "booked" and vtype != "Visitor":
		title = f"A {vtype} Is Expected"
	company, farm = visit_company_farm(doc)
	host = doc.get("custom_meet_with_name") or (
		frappe.db.get_value("Employee", doc.get("custom_meet_with"), "employee_name") if doc.get("custom_meet_with") else None
	)
	visitor = doc.get("customer_name") or "Visitor"

	if intro is None:
		if kind == "reception":
			intro = ("Hello {0}, a visitor has just arrived to see you. Please review and approve their entry.".format(host)
				if host else "A visitor has just arrived. Please review and approve their entry.")
		elif kind == "new_appointment":
			intro = "A new appointment has been registered."
		elif kind == "booked":
			when = doc.get("scheduled_time")
			intro = "{0}{1} is booked to see you{2}.".format(
				("Hello " + host + ", ") if host else "",
				visitor,
				(" on " + format_datetime(when, "d MMM yyyy 'at' HH:mm")) if when else "",
			)
		else:
			intro = "{0} has arrived at the gate{1}. Please approve, reschedule or reject this visit.".format(
				visitor, " to see " + host if host else ""
			)

	transport = doc.get("custom_mode_of_transport")
	if transport:
		bits = [transport]
		if doc.get("custom_vehicles_number_plate"):
			plate = doc.get("custom_vehicles_number_plate")
			if doc.get("custom_vehicles_colour"):
				plate += " (" + doc.get("custom_vehicles_colour") + ")"
			bits.append(plate)
		if doc.get("custom_number_of_passengers"):
			bits.append("{0} pax".format(doc.get("custom_number_of_passengers")))
		transport = " · ".join(bits)
	elif doc.get("custom_vehicles_number_plate"):
		transport = doc.get("custom_vehicles_number_plate")

	ahead = kind in ("new_appointment", "booked")
	when_label = "Expected" if kind == "booked" else ("Scheduled" if ahead else "Arrived")
	when = (
		doc.get("scheduled_time")
		if ahead
		else (doc.get("custom_check_in_time") or doc.get("scheduled_time") or doc.get("creation"))
	)
	return render(
		company,
		farm,
		eyebrow=eyebrow,
		title=title,
		banner_label=(f"Expected {format_datetime(doc.get('scheduled_time'), 'HH:mm, d MMM')}"
			if kind == "booked" and doc.get("scheduled_time") else banner_label),
		banner_title=visitor,
		banner_chip=doc.get("custom_visitor_type"),
		banner_sub=doc.get("customer_phone_number"),
		intro=intro,
		rows_title="Visitor Details",
		rows=[
			{"label": "Visitor", "value": visitor, "strong": True},
			("Phone", doc.get("customer_phone_number")),
			("ID Number", doc.get("custom_id_number")),
			("Visiting From", doc.get("customer_organization")),
			("Meeting With", host),
			("Company", doc.get("custom_meet_with_company") or company),
			("Farm / Unit", farm),
			("Transport", transport),
			(when_label, format_datetime(when) if when else None),
			{"label": "Status", "value": doc.get("workflow_state") or doc.get("status"), "pill": True},
		],
		note_label="Purpose of Visit",
		note=doc.get("custom_visit_purpose") or doc.get("customer_details"),
		cta_caption=cta_caption,
		cta_label=cta_label,
		cta_url=get_url_to_form("Appointment", doc.get("name")) if doc.get("name") else None,
		reference=doc.get("name"),
		sent_by="visitor",
	)
