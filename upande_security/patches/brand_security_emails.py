"""Security emails now share one layout branded per company
(api/email_branding.py). Gives Karen Roses and Kaitet Ltd. the look their
hand-made "Visitor at Reception" alerts had, and switches those copies off -
the shipped alert covers every company now, and both would fire.

Only fills branding fields a company has left blank, and only for companies
on this site; other companies start from their badge colour."""

import frappe

# The colours, wording and icons of the two hand-made alerts on kaitet-group.
LOOKS = {
	"Karen Roses": {
		"email_name": "Karen Roses Limited",
		"email_colour": "#7A1F3D",
		"email_accent": "#C0396B",
		"email_tagline": "Grown with Care",
		"email_icon": "🌸",
		"email_footer": "🌹 Premium Roses • Kenya",
	},
	"Kaitet Ltd.": {
		"email_name": "Kaitet Ltd.",
		"email_colour": "#2D4A1E",
		"email_accent": "#4A7C2E",
		"email_tagline": "Growing Together",
		"email_icon": "🌿",
		"email_footer": "🥑 Premium Avocados • Kenya",
	},
}


def execute():
	# The new branding columns are fixture-free doctype fields: make sure the
	# child table has them before writing.
	frappe.reload_doc("upande_security", "doctype", "security_badge_emergency_contact")
	frappe.reload_doc("upande_security", "doctype", "security_ops_settings")

	settings = frappe.get_single("Security Ops Settings")
	changed = False
	for company, look in LOOKS.items():
		if not frappe.db.exists("Company", company):
			continue
		row = next((r for r in settings.badge_emergency_contacts if r.company == company and not r.farm), None)
		if not row:
			row = settings.append("badge_emergency_contacts", {"company": company})
		for field, value in look.items():
			if not row.get(field):
				row.set(field, value)
				changed = True
	if changed:
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)

	for name in frappe.get_all(
		"Notification",
		filters={"document_type": "Appointment", "name": ["like", "Visitor at Reception - Host Alert (%"], "enabled": 1},
		pluck="name",
	):
		frappe.db.set_value("Notification", name, "enabled", 0)
