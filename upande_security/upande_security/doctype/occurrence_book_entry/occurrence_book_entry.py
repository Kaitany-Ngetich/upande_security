# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class OccurrenceBookEntry(Document):
	def before_insert(self):
		# Each farm's book runs from 1 every year. MAX + 1 under the farm's
		# row lock, so two guards saving at once never share a number.
		year = frappe.utils.getdate(self.entry_time or frappe.utils.now_datetime()).year
		frappe.db.sql("SELECT name FROM `tabFarm` WHERE name = %s FOR UPDATE", self.farm)
		top = frappe.db.sql(
			"""SELECT MAX(ob_number) FROM `tabOccurrence Book Entry`
			WHERE farm = %s AND YEAR(entry_time) = %s""",
			(self.farm, year),
		)[0][0]
		self.ob_number = int(top or 0) + 1

	def validate(self):
		# Like the paper book: what is written stays written. Corrections are
		# new entries (correction_of); only a System Manager can change one.
		if not self.is_new() and "System Manager" not in frappe.get_roles():
			before = self.get_doc_before_save()
			if before and any(before.get(f) != self.get(f) for f in ("entry_time", "category", "details", "farm", "post", "photo")):
				frappe.throw("Occurrence Book entries cannot be changed. Add a correction entry instead.")
