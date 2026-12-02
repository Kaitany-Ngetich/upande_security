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
#
# The coverage ramp under the features runs green - yellow - orange - red, so
# no type may use those hues or a greenhouse reads as "patrolled". The five
# colours left that are bright and stay clear of the ramp (checked in OKLab,
# normal and red-green colour-blind vision):
GREENHOUSE = "#ff3df5"  # magenta - greenhouses (areas)
BUILDING = "#00e5ff"  # cyan - buildings, facilities, utilities
ROAD = "#ffffff"  # white - roads and footpaths, as on a printed map
WATER = "#1a79ff"  # blue - rivers, drains, pipes, water points
SECURITY = "#c084fc"  # violet - fences, walls, gates, posts, assembly points
# Magenta/blue and magenta/violet look alike to a colour-blind reader, so each
# of those families is also a different kind of mark (areas vs lines vs
# dashed lines and icons) - LINE_STYLE below.
TYPE_STYLE = {
	"Parking": (BUILDING, "fa-square-parking"),
	"Canteen": (BUILDING, "fa-utensils"),
	"Office": (BUILDING, "fa-building"),
	"Gate": (SECURITY, "fa-door-open"),
	"Guard Post": (SECURITY, "fa-shield-halved"),
	"Store": (BUILDING, "fa-warehouse"),
	"Cold Store": (BUILDING, "fa-snowflake"),
	"Packhouse": (BUILDING, "fa-box"),
	"Greenhouse": (GREENHOUSE, "fa-seedling"),
	"Workshop": (BUILDING, "fa-screwdriver-wrench"),
	"Fuel Station": (BUILDING, "fa-gas-pump"),
	"Water Point": (WATER, "fa-droplet"),
	"Assembly Point": (SECURITY, "fa-people-group"),
	"Clinic": (BUILDING, "fa-kit-medical"),
	"Housing": (BUILDING, "fa-house"),
	"Dumpsite": (BUILDING, "fa-trash"),
	"Road": (ROAD, "fa-road"),
	"Footpath": (ROAD, "fa-person-walking"),
	"Fence": (SECURITY, "fa-border-all"),
	"Perimeter Wall": (SECURITY, "fa-border-all"),
	"Pipeline": (WATER, "fa-water"),
	"Drainage": (WATER, "fa-water"),
	"Power Line": (BUILDING, "fa-bolt"),
	"Other": (ROAD, "fa-location-dot"),
}

# (line weight in screen px, dash pattern or None) per type; every feature is
# also drawn over a thin dark casing so a bright colour still shows on the
# pale yellow-green of the ramp. Types not listed: 2 px, solid.
LINE_STYLE = {
	"Greenhouse": (2, None),
	"Road": (4, None),
	"Footpath": (2, "4 4"),
	"Fence": (2.5, "8 5"),
	"Perimeter Wall": (3.5, None),
	"Power Line": (2.5, "1 5"),
	"Pipeline": (2.5, "8 5"),
	"Drainage": (3, None),
	"Other": (1.5, None),
}
CASING = "#111111"


def type_style(feature_type):
	"""(colour, icon, weight, dash) for a type, with the defaults."""
	colour, icon = TYPE_STYLE.get(feature_type) or TYPE_STYLE["Other"]
	weight, dash = LINE_STYLE.get(feature_type) or (2, None)
	return colour, icon, weight, dash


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
		colour, icon, weight, dash = type_style(r.feature_type)
		out.append({
			"name": r.name,
			"feature_name": r.feature_name,
			"feature_type": r.feature_type,
			"farm": r.farm,
			"colour": r.colour or colour,
			"icon": icon,
			"weight": weight,
			"dash": dash,
			"casing": CASING,
			"description": r.description,
			"shapes": shapes,
		})
	return {"success": True, "features": out}


def farm_features(farm):
	"""[{feature_type, colour, weight, dash, shapes}] - one farm's active
	features in the patrol map's styles, for pictures drawn on the server
	(the security report's coverage map). Not filtered by user: the report
	has already decided which farms its reader may see."""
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
			colour, _icon, weight, dash = type_style(r.feature_type)
			out.append(frappe._dict(feature_type=r.feature_type or "Other", colour=r.colour or colour,
				weight=weight, dash=dash, shapes=shapes))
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
