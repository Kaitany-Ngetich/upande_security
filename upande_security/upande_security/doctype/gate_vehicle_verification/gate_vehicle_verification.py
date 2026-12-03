# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class GateVehicleVerification(Document):
	def validate(self):
		if self.exit_mileage and self.entry_mileage:
			if self.entry_mileage < self.exit_mileage:
				frappe.throw(_("Mileage in ({0} km) is less than mileage out ({1} km).").format(
					frappe.format(self.entry_mileage), frappe.format(self.exit_mileage)), title=_("Check the Mileage"))
			self.distance_km = self.entry_mileage - self.exit_mileage
		else:
			self.distance_km = None
		rejected = self.gate_exit_status == "Rejected" or self.gate_entry_status == "Rejected"
		if rejected and not self.remarks:
			frappe.throw(
				_("Remarks are required when rejecting a vehicle at the gate — record why it didn't match."),
				title=_("Remarks Required"),
			)
