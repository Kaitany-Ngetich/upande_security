"""Drop Staff Vehicle Sticker Request: stickers are now issued straight from
the V2 dashboard (Add sticker), so the request form, its review queue, the
approval email and the public Request a Sticker page are gone. Fixtures do not
delete records that leave them, so remove them here."""

import frappe

DT = "Staff Vehicle Sticker Request"


def execute():
	for doctype, name in (
		("Notification", "Staff Vehicle Sticker Approved - Employee Email"),
		("Web Page", "request-a-sticker"),
		("Client Script", "Staff Vehicle Sticker Request - Gate Picker"),
		("Client Script", "Staff Vehicle Sticker Request Approve Reject"),
	):
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	frappe.db.delete("Workspace Shortcut", {"link_to": DT})
	frappe.db.delete("Workspace Link", {"link_to": DT})
	if frappe.db.exists("DocType", DT):
		frappe.db.delete(DT)
		frappe.delete_doc("DocType", DT, force=True, ignore_permissions=True)
