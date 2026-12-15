# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class GateSMSRecipient(Document):
	# Rows are checked by Security Ops Settings.fill_gate_sms_recipients -
	# Frappe never calls a child table's own validate().
	pass
