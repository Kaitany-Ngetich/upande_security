import frappe


def execute():
	"""Arrival SMS (an "SMS on Arrival" tick on Appointment Notification
	Recipients) became Gate SMS, with its own table. Carry over anyone who
	had it ticked, so nobody stops getting texts.

	Also stores the new "Gate SMS" switch as on: a Single's new Check has no
	stored value, and the first save of the settings would write it as 0 -
	silently switching off the texts someone had just set up."""
	frappe.db.set_single_value("Security Ops Settings", "feature_gate_sms", 1)
	table = "tabAppointment Notification Recipient"
	if not frappe.db.has_column("Appointment Notification Recipient", "sms_on_arrival"):
		return
	rows = frappe.db.sql(
		"SELECT employee, farm, whatsapp_no, enabled FROM `{0}` "
		"WHERE parent = 'Security Ops Settings' AND sms_on_arrival = 1".format(table),
		as_dict=True,
	)
	if not rows:
		return
	settings = frappe.get_single("Security Ops Settings")
	have = {(r.employee, r.mobile_no) for r in settings.get("gate_sms_recipients") or []}
	for r in rows:
		if (r.employee, r.whatsapp_no) in have:
			continue
		settings.append("gate_sms_recipients", {
			"employee": r.employee,
			"farm": r.farm,
			"mobile_no": r.whatsapp_no,
			"enabled": r.enabled,
		})
	settings.flags.ignore_permissions = True
	settings.flags.ignore_mandatory = True
	settings.save()
