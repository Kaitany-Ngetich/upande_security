# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class IncidentAlertRecipient(Document):
	# A row of Security Ops Settings > Who Gets Incident Alerts, read by
	# api/incident_notify.add_alert_recipients.
	pass
