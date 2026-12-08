# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class CCTVViewer(Document):
	def validate(self):
		if self.enabled and not (self.allow_live or self.allow_playback):
			frappe.throw("Tick Live View, Recordings or both.")
		if self.enabled and not (self.all_sites or self.farms or self.cameras):
			frappe.throw("Choose the sites (or cameras) they may watch, or tick All Sites.")
