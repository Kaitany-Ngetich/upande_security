import frappe


def execute():
	"""Gate Dispatch Verification gained movement_type/direction (farm
	transfers and purchase returns share the record). Every record made
	before then is a Delivery Note style dispatch going out."""
	frappe.db.sql("""update `tabGate Dispatch Verification` set movement_type='Dispatch'
		where ifnull(movement_type, '') = ''""")
	frappe.db.sql("""update `tabGate Dispatch Verification` set direction='Exit'
		where ifnull(direction, '') = ''""")
