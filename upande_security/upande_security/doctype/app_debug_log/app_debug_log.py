# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class AppDebugLog(Document):
	# Written by upande_security.api.app_devices.report_app_debug_log;
	# rows older than 30 days are deleted daily (purge_app_debug_logs).
	pass
