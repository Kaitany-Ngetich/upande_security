"""Staff Vehicle Stickers and Gate Badges are both named "<Company>-<n>" and
both saved their QR as "qr-<name>.png", so a badge created after a sticker of
the same name overwrote the sticker's QR on disk (Karen Roses-14..30 on
kaitet-group printed the supplier badge's link). Each now writes its own
prefix; this rebuilds the QR of every record whose qr_image path is shared
with another record, under that record's own file name. The QR content is the
same as each record always encoded, so stickers and badges already on the
ground keep scanning.

A sticker whose file was overwritten by a later Gate Badge is flagged
printed_badge_qr: copies printed since carry the badge's link, and the gate
accepts that link for the sticker (search_staff_vehicle_sticker) rather than
every such sticker being reprinted."""

import frappe

from upande_security.api.staff_vehicle_sticker_qr import generate_qr_for_sticker

DOCTYPES = ("Staff Vehicle Sticker", "Gate Badge")


def execute():
	# printed_badge_qr is a new fixture field, and fixtures sync after patches.
	from frappe.utils.fixtures import sync_fixtures

	sync_fixtures("upande_security")
	frappe.clear_cache(doctype="Staff Vehicle Sticker")

	rows = frappe.get_all(
		"File",
		filters={"attached_to_doctype": ["in", DOCTYPES], "attached_to_field": "qr_image"},
		fields=["name", "file_url", "attached_to_doctype", "attached_to_name", "creation"],
		limit_page_length=0,
	)
	by_url = {}
	for r in rows:
		by_url.setdefault(r.file_url, []).append(r)

	for files in by_url.values():
		if len({(f.attached_to_doctype, f.attached_to_name) for f in files}) < 2:
			continue
		# The last file written is what is on disk - and what was printed since.
		newest = max(files, key=lambda f: f.creation)
		if newest.attached_to_doctype == "Gate Badge":
			for f in files:
				if f.attached_to_doctype == "Staff Vehicle Sticker" and frappe.db.exists(f.attached_to_doctype, f.attached_to_name):
					frappe.db.set_value(f.attached_to_doctype, f.attached_to_name, "printed_badge_qr", 1, update_modified=False)
		for f in files:
			if not frappe.db.exists(f.attached_to_doctype, f.attached_to_name):
				continue
			# Drop the File row only - the file on disk is shared, so
			# File.delete() would remove it from under the other record.
			frappe.db.delete("File", {"name": f.name})
			frappe.db.set_value(f.attached_to_doctype, f.attached_to_name, "qr_image", None, update_modified=False)
			doc = frappe.get_doc(f.attached_to_doctype, f.attached_to_name)
			if doc.doctype == "Gate Badge":
				doc.generate_qr()
			else:
				generate_qr_for_sticker(doc)
