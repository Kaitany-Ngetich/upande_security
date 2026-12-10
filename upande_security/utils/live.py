"""Tell open V2 dashboards that a record changed.

doc.save()/insert()/delete() already publish Frappe's ``list_update`` to the
doctype's socket room; frappe.db.set_value does not. Call live_update after a
set_value on anything a dashboard shows, so the page refreshes at once instead
of on its next poll. Sent after commit, so a rolled-back change is never
announced.
"""

import frappe


def live_update(doctype, name=None):
	frappe.publish_realtime(
		"list_update",
		{"doctype": doctype, "name": name, "user": frappe.session.user},
		doctype=doctype,
		after_commit=True,
	)
