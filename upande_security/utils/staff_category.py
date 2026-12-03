"""Permanent or Casual staff at the gate, and the department they sign in under.

Both kinds are Employees in HR. Which one a person is:
- their Employee ID, where a site numbers staff that way: an ID that
  starts with one of Security Ops Settings > Casual Employee ID Prefixes
  (e.g. HR-TSK-) is Casual, one that starts with a Permanent Employee ID
  Prefix (e.g. HR-EMP-) is Permanent - whatever HR has as their Employment
  Type, so the gate gets it right without anyone editing employee records;
- otherwise their Employment Type: the types listed in Casual Employment
  Types are Casual, and staff with no Employment Type count as Settings >
  "Staff with no Employment Type count as" (Permanent by default).

The department:
- Permanent staff sign in under their HR department. When HR has none, the
  guard picks one for that sign-in (HR itself is left alone).
- Casuals work wherever they are sent that day, so the guard picks the
  department, starting from the one they signed in under last time.
"""

import frappe

PERMANENT, CASUAL = "Permanent", "Casual"


def _settings():
	s = frappe.get_cached_doc("Security Ops Settings")
	types = [t.strip().lower() for t in (s.get("casual_employment_types") or "Casual").splitlines() if t.strip()]
	prefixes = {
		CASUAL: _prefixes(s.get("casual_employee_id_prefixes")),
		PERMANENT: _prefixes(s.get("permanent_employee_id_prefixes")),
	}
	return set(types), (s.get("unclassified_staff_category") or PERMANENT), prefixes


def _prefixes(text):
	return tuple(p.strip().upper() for p in (text or "").splitlines() if p.strip())


def _by_id(employee, prefixes):
	"""Casual or Permanent from the Employee ID's prefix, None when no prefix
	matches. The longer matching prefix wins, should one contain the other."""
	eid = str(employee or "").strip().upper()
	if not eid or not prefixes:
		return None
	hits = [(len(p), cat) for cat, ps in prefixes.items() for p in ps if eid.startswith(p)]
	return max(hits)[1] if hits else None


def category_of(employment_type, employee=None):
	"""Permanent or Casual for one employee: by their ID when it starts with
	a Casual or Permanent Employee ID Prefix, else by Employment Type (None
	or blank: the setting for unclassified staff)."""
	casual_types, unclassified, prefixes = _settings()
	by_id = _by_id(employee, prefixes)
	if by_id:
		return by_id
	if not (employment_type or "").strip():
		return CASUAL if unclassified == CASUAL else PERMANENT
	return CASUAL if employment_type.strip().lower() in casual_types else PERMANENT


def department_label(name):
	"""A Department's own name, without the company abbreviation ("HR - MO" -> "HR")."""
	if not name:
		return ""
	return frappe.db.get_value("Department", name, "department_name") or name


def last_gate_department(employee):
	"""The department this employee last signed in under at the gate."""
	rows = []
	if frappe.db.has_column("Gate Movement", "department"):
		rows += frappe.db.sql(
			"""SELECT department, TIMESTAMP(movement_date, COALESCE(time_in, '00:00:00')) AS at
			FROM `tabGate Movement` WHERE employee = %s AND IFNULL(department, '') <> ''
			ORDER BY movement_date DESC, time_in DESC LIMIT 1""",
			employee, as_dict=True)
	if frappe.db.has_column("Attendance", "custom_gate_department"):
		rows += frappe.db.sql(
			"""SELECT custom_gate_department AS department, COALESCE(in_time, attendance_date) AS at
			FROM `tabAttendance` WHERE employee = %s AND IFNULL(custom_gate_department, '') <> '' AND docstatus < 2
			ORDER BY attendance_date DESC, in_time DESC LIMIT 1""",
			employee, as_dict=True)
	rows = [r for r in rows if r.department and frappe.db.exists("Department", r.department)]
	if not rows:
		return None
	return max(rows, key=lambda r: str(r.at or "")).department


def gate_rule(emp):
	"""What the gate shows and asks for one employee (a dict with name,
	employment_type, department): {staff_category, hr_department,
	hr_department_label, pick_department, suggested_department,
	suggested_department_label}."""
	category = category_of(emp.get("employment_type"), emp.get("name"))
	hr = emp.get("department") or ""
	if category == CASUAL:
		suggested = last_gate_department(emp.get("name")) or hr
	else:
		suggested = hr or last_gate_department(emp.get("name")) or ""
	return {
		"staff_category": category,
		"hr_department": hr,
		"hr_department_label": department_label(hr),
		# Permanent staff with an HR department need nothing from the guard.
		"pick_department": category == CASUAL or not hr,
		"suggested_department": suggested or "",
		"suggested_department_label": department_label(suggested),
	}


def resolve_department(emp, picked=None):
	"""(staff_category, department) to store on a sign-in. A picked
	department only counts where the guard may pick (casuals, and permanent
	staff with no HR department); an app too old to send one gets the
	suggestion."""
	rule = gate_rule(emp)
	picked = (picked or "").strip()
	if picked and not frappe.db.exists("Department", picked):
		frappe.throw(frappe._("Department {0} not found").format(picked))
	if not rule["pick_department"]:
		return rule["staff_category"], rule["hr_department"]
	return rule["staff_category"], picked or rule["suggested_department"] or None


@frappe.whitelist()
def list_departments(company=None):
	"""Departments the gate can pick from: the company's (default: the
	signed-in guard's), leaves only, by name. [{name, label}]"""
	from upande_security.api.security_api import _guard_scope

	company = company or _guard_scope()[0]
	filters = {"is_group": 0}
	if company:
		filters["company"] = company
	if frappe.get_meta("Department").has_field("disabled"):
		filters["disabled"] = 0
	rows = frappe.get_all("Department", filters=filters, fields=["name", "department_name"],
		order_by="department_name asc", limit_page_length=0)
	return [{"name": r.name, "label": r.department_name or r.name} for r in rows]
