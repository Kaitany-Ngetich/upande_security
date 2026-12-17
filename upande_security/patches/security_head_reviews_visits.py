"""Security Heads review visits like a Visit Approver: approve on behalf of
the host, reject, reschedule, redirect, forward - on the active Appointment
workflow, from the app's Command Center. Adds the Security Head to every
transition out of the review states that Visit Approver has, and gives the
role write on Appointment (workflow actions save the visit)."""

import frappe

ROLE = "Security Head"
FROM_ROLE = "Visit Approver"
REVIEW_STATES = ("Pending Host Review", "Pending Secretary Review")


def execute():
	if not frappe.db.exists("Role", ROLE) or not frappe.db.exists("DocType", "Appointment"):
		return
	for name in frappe.get_all("Workflow", filters={"document_type": "Appointment", "is_active": 1}, pluck="name"):
		wf = frappe.get_doc("Workflow", name)
		have = {(t.state, t.action, t.next_state, t.allowed) for t in wf.transitions}
		added = 0
		for t in list(wf.transitions):
			if t.state in REVIEW_STATES and t.allowed == FROM_ROLE and (t.state, t.action, t.next_state, ROLE) not in have:
				row = {k: t.get(k) for k in ("state", "action", "next_state", "condition", "allow_self_approval")}
				row["allowed"] = ROLE
				wf.append("transitions", row)
				have.add((t.state, t.action, t.next_state, ROLE))
				added += 1
		if added:
			wf.flags.ignore_permissions = True
			wf.save()

	from frappe.permissions import add_permission, update_permission_property

	if not frappe.db.exists("Custom DocPerm", {"parent": "Appointment", "role": ROLE, "permlevel": 0}):
		add_permission("Appointment", ROLE, 0)
	update_permission_property("Appointment", ROLE, 0, "read", 1)
	update_permission_property("Appointment", ROLE, 0, "write", 1)
	frappe.clear_cache(doctype="Appointment")
