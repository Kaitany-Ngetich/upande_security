# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Farm Map Features - parking, canteens, gates, roads, fences... - for the maps.

Each feature is drawn in its Geolocation field - a marker for a spot, a
line for a route, a shape or circle for an area - and comes back here as
GeoJSON with its name, type and colour. frappe.get_list applies the
user's permissions, so a user limited to some farms sees only those
farms' features."""

import math

import frappe

from upande_security.upande_security.doctype.farm_map_feature.farm_map_feature import _shapes

# Default colour and Font Awesome icon per type; a feature's own colour wins.
TYPE_STYLE = {
	"Parking": ("#2563eb", "fa-square-parking"),
	"Canteen": ("#ea580c", "fa-utensils"),
	"Office": ("#7c3aed", "fa-building"),
	"Gate": ("#0f766e", "fa-door-open"),
	"Guard Post": ("#b91c1c", "fa-shield-halved"),
	"Store": ("#a16207", "fa-warehouse"),
	"Cold Store": ("#0891b2", "fa-snowflake"),
	"Packhouse": ("#65a30d", "fa-box"),
	"Greenhouse": ("#16a34a", "fa-seedling"),
	"Workshop": ("#475569", "fa-screwdriver-wrench"),
	"Fuel Station": ("#dc2626", "fa-gas-pump"),
	"Water Point": ("#0284c7", "fa-droplet"),
	"Assembly Point": ("#16a34a", "fa-people-group"),
	"Clinic": ("#e11d48", "fa-kit-medical"),
	"Housing": ("#9333ea", "fa-house"),
	"Dumpsite": ("#78716c", "fa-trash"),
	"Road": ("#facc15", "fa-road"),
	"Footpath": ("#d6d3d1", "fa-person-walking"),
	"Fence": ("#f97316", "fa-border-all"),
	"Perimeter Wall": ("#ef4444", "fa-border-all"),
	"Pipeline": ("#06b6d4", "fa-water"),
	"Drainage": ("#3b82f6", "fa-water"),
	"Power Line": ("#eab308", "fa-bolt"),
	"Other": ("#334155", "fa-location-dot"),
}


@frappe.whitelist()
def get_map_features(farm=None):
	"""{success, features: [{name, feature_name, feature_type, farm, colour,
	icon, description, shapes: [GeoJSON Feature]}]} - active features the
	user may read, one farm's or all."""
	if not frappe.db.table_exists("Farm Map Feature") or not frappe.has_permission("Farm Map Feature", "read"):
		return {"success": True, "features": []}
	filters = {"active": 1}
	if farm:
		filters["farm"] = farm
	rows = frappe.get_list(
		"Farm Map Feature",
		filters=filters,
		fields=["name", "feature_name", "feature_type", "farm", "colour", "description", "location"],
		order_by="farm asc, feature_name asc",
		limit_page_length=2000,
	)
	out = []
	for r in rows:
		shapes = _shapes(r.location)
		if not shapes:
			continue
		colour, icon = TYPE_STYLE.get(r.feature_type) or TYPE_STYLE["Other"]
		out.append({
			"name": r.name,
			"feature_name": r.feature_name,
			"feature_type": r.feature_type,
			"farm": r.farm,
			"colour": r.colour or colour,
			"icon": icon,
			"description": r.description,
			"shapes": shapes,
		})
	return {"success": True, "features": out}


def farm_features(farm):
	"""[{feature_type, colour, shapes}] - one farm's active features with the
	patrol map's colours, for pictures drawn on the server (the security
	report's coverage map). Not filtered by user: the report has already
	decided which farms its reader may see."""
	if not farm or not frappe.db.table_exists("Farm Map Feature"):
		return []
	out = []
	for r in frappe.get_all(
		"Farm Map Feature",
		filters={"farm": farm, "active": 1},
		fields=["feature_type", "colour", "location"],
		order_by="feature_name asc",
	):
		shapes = _shapes(r.location)
		if shapes:
			colour = r.colour or (TYPE_STYLE.get(r.feature_type) or TYPE_STYLE["Other"])[0]
			out.append(frappe._dict(feature_type=r.feature_type or "Other", colour=colour, shapes=shapes))
	return out


@frappe.whitelist()
def farm_centre(farm):
	"""{lat, lng, zoom} - the middle of the farm's boundary, so the drawing
	map opens on the farm. None when it has no boundary."""
	frappe.has_permission("Farm", "read", farm, throw=True)
	from upande_security.api.patrol_coverage import _load_farm_polygon

	try:
		poly = _load_farm_polygon(farm)
	except Exception:
		poly = None
	if poly is None or poly.is_empty:
		return None
	minx, miny, maxx, maxy = poly.bounds
	# Zoom that fits the farm's longer side in ~800 px (Web Mercator).
	span_m = max((maxx - minx) * 111320 * math.cos(math.radians((miny + maxy) / 2)), (maxy - miny) * 110540, 50)
	zoom = max(12, min(18, int(math.log2(156543 * math.cos(math.radians((miny + maxy) / 2)) * 800 / span_m))))
	return {"lat": (miny + maxy) / 2, "lng": (minx + maxx) / 2, "zoom": zoom}
