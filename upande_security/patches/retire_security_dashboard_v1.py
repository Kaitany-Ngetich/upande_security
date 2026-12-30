import frappe


def execute():
	"""The React Security Dashboard moved from /security-dashboard-v2 to
	/security-dashboard (www/security-dashboard.html).

	* Unpublish the v1 Web Page on that route. Frappe serves a published Web
	  Page before a www page, so while it stays published it keeps the
	  address. It is kept (not deleted) and has left the app's fixtures, so a
	  migrate no longer republishes it.
	* Remove any Website Settings route redirect from /security-dashboard
	  (on kaitet-group one sent it to /security-dashboard-v2 while V2 was
	  trialled). With the app's own redirect from -v2 back here, the two
	  would send the browser round in a loop.
	"""
	for name in frappe.get_all("Web Page", filters={"route": "security-dashboard", "published": 1}, pluck="name"):
		frappe.db.set_value("Web Page", name, "published", 0, update_modified=False)

	if frappe.db.exists("DocType", "Website Route Redirect"):
		for row in frappe.get_all(
			"Website Route Redirect",
			filters={"parent": "Website Settings"},
			fields=["name", "source"],
		):
			if (row.source or "").strip("/ ") == "security-dashboard":
				frappe.db.delete("Website Route Redirect", row.name)

	frappe.cache.delete_value("website_redirects")
	from frappe.website.utils import clear_cache

	clear_cache()
