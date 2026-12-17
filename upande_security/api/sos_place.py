# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Where exactly is the SOS - and who is coming.

A raw GPS point tells a responder little on a farm. sos_place reads it
against what is already mapped: the Farm boundary, Farm Map Features (blocks,
gates, stores... drawn in Desk) and Security Checkpoints, and answers
"Inside Block 12, Saboti - 40 m SW of Pump House checkpoint", with the
shapes nearby for the responder's map. Given the incident, it also returns
the distressed guard's latest position (their phone keeps pinging) and who
else is responding.

respond_to_sos records a responder (responding / arrived / stopped) on the
incident and tells the farm's Security Heads.
"""

import json
import math

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from upande_security.api.feature_flags import require_feature

FEATURE = "feature_sos_alert"
NEAR_M = 300  # features / checkpoints worth naming
DRAW_M = 600  # shapes sent for the responder's map
FARM_NEAR_M = 2000
CACHE_KEY = "sos_place_shapes"
CACHE_SECONDS = 600
RESPONDERS_KEY = "sos_responders:"
RESPONDERS_SECONDS = 12 * 3600
STATUSES = ("Responding", "Arrived", "Stopped")
DIRS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


# --- geometry (local metres around the SOS point) -----------------------------


def _proj(lat0, lng0):
	kx = 111320.0 * math.cos(math.radians(lat0))
	ky = 110540.0
	return lambda lng, lat: ((lng - lng0) * kx, (lat - lat0) * ky)


def _rings(geom):
	"""Polygon rings / line paths / points of a GeoJSON geometry, as lists of
	[lng, lat], tagged by kind."""
	t = (geom or {}).get("type")
	c = (geom or {}).get("coordinates") or []
	if t == "Polygon":
		return [("poly", c)]
	if t == "MultiPolygon":
		return [("poly", p) for p in c]
	if t == "LineString":
		return [("line", [c])]
	if t == "MultiLineString":
		return [("line", [l]) for l in c]
	if t == "Point":
		return [("point", [[c]])]
	if t == "MultiPoint":
		return [("point", [[p]]) for p in c]
	return []


def _geometries(raw):
	try:
		g = json.loads(raw) if isinstance(raw, str) else raw
	except Exception:
		return []
	if not g:
		return []
	if g.get("type") == "FeatureCollection":
		return [f.get("geometry") for f in g.get("features") or [] if f.get("geometry")]
	if g.get("type") == "Feature":
		return [g.get("geometry")] if g.get("geometry") else []
	return [g]


def _inside(pt, ring):
	x, y = pt
	inside = False
	n = len(ring)
	for i in range(n):
		x1, y1 = ring[i]
		x2, y2 = ring[(i + 1) % n]
		if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
			inside = not inside
	return inside


def _seg_nearest(p, a, b):
	ax, ay = a
	bx, by = b
	dx, dy = bx - ax, by - ay
	L = dx * dx + dy * dy
	t = 0 if L == 0 else max(0, min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
	return (ax + t * dx, ay + t * dy)


def _measure(geoms, pr):
	"""(inside, distance_m, nearest (x, y)) of the origin to these geometries."""
	best, near, inside = None, None, False
	for g in geoms:
		for kind, parts in _rings(g):
			for idx, path in enumerate(parts):
				pts = [pr(c[0], c[1]) for c in path if isinstance(c, (list, tuple)) and len(c) >= 2]
				if not pts:
					continue
				if kind == "poly" and idx == 0 and len(pts) >= 3 and _inside((0, 0), pts):
					inside = True
				if kind == "point" or len(pts) == 1:
					cands = [pts[0]]
				else:
					segs = list(zip(pts, pts[1:] + ([pts[0]] if kind == "poly" else [])))
					cands = [_seg_nearest((0, 0), a, b) for a, b in segs]
				for q in cands:
					d = math.hypot(q[0], q[1])
					if best is None or d < best:
						best, near = d, q
	return inside, best, near


def _direction(near):
	"""Compass direction FROM the feature TO the SOS point (origin)."""
	if not near:
		return ""
	ang = (math.degrees(math.atan2(-near[0], -near[1])) + 360) % 360
	return DIRS[int((ang + 22.5) // 45) % 8]


# --- data ----------------------------------------------------------------------


def _shapes():
	"""Active Farm Map Features and Farm boundaries, parsed once per 10 min."""
	cached = frappe.cache().get_value(CACHE_KEY)
	if cached:
		return cached
	features = []
	for f in frappe.get_all("Farm Map Feature", filters={"active": 1},
			fields=["name", "feature_name", "feature_type", "farm", "colour", "location"]):
		geoms = _geometries(f.location)
		if geoms:
			features.append({"name": f.feature_name or f.name, "type": f.feature_type or "", "farm": f.farm or "",
				"colour": f.colour or "", "geoms": geoms})
	farms = []
	for f in frappe.get_all("Farm", fields=["name", "location"]):
		geoms = _geometries(f.location)
		if geoms:
			farms.append({"name": f.name, "geoms": geoms})
	data = {"features": features, "farms": farms}
	frappe.cache().set_value(CACHE_KEY, data, expires_in_sec=CACHE_SECONDS)
	return data


def describe_place(lat, lng):
	"""Farm, the features the point is inside, and named places nearby."""
	lat, lng = flt(lat), flt(lng)
	pr = _proj(lat, lng)
	data = _shapes()

	farm, farm_d = None, None
	for f in data["farms"]:
		ins, d, _n = _measure(f["geoms"], pr)
		if ins:
			farm, farm_d = f["name"], 0
			break
		if d is not None and d <= FARM_NEAR_M and (farm_d is None or d < farm_d):
			farm, farm_d = f["name"], d

	inside, nearby, shapes = [], [], []
	for f in data["features"]:
		ins, d, near = _measure(f["geoms"], pr)
		if d is None:
			continue
		if ins:
			inside.append({"name": f["name"], "type": f["type"], "farm": f["farm"]})
		elif d <= NEAR_M:
			nearby.append({"name": f["name"], "type": f["type"], "farm": f["farm"], "distance_m": round(d),
				"direction": _direction(near)})
		if ins or d <= DRAW_M:
			shapes.append({"name": f["name"], "type": f["type"], "colour": f["colour"], "inside": ins,
				"distance_m": 0 if ins else round(d), "geometries": f["geoms"]})
	nearby.sort(key=lambda x: x["distance_m"])
	shapes.sort(key=lambda x: x["distance_m"])

	checkpoints = []
	for c in frappe.get_all("Security Checkpoint", filters={"active": 1, "latitude": ["!=", 0], "longitude": ["!=", 0]},
			fields=["name", "checkpoint_name", "farm", "latitude", "longitude", "location_hint"]):
		x, y = pr(flt(c.longitude), flt(c.latitude))
		d = math.hypot(x, y)
		if d <= NEAR_M:
			checkpoints.append({"name": c.checkpoint_name or c.name, "farm": c.farm or "", "hint": c.location_hint or "",
				"distance_m": round(d), "direction": _direction((x, y)), "latitude": flt(c.latitude),
				"longitude": flt(c.longitude)})
	checkpoints.sort(key=lambda x: x["distance_m"])

	# Smallest containing feature first (a block inside a section, say).
	if len(inside) > 1:
		area = {s["name"]: _area(s["geometries"], pr) for s in shapes if s["inside"]}
		inside.sort(key=lambda x: area.get(x["name"], 0))

	return {
		"latitude": lat,
		"longitude": lng,
		"farm": farm,
		"farm_distance_m": round(farm_d) if farm_d else 0,
		"inside": inside,
		"nearby": nearby[:6],
		"checkpoints": checkpoints[:4],
		"shapes": shapes[:60],
		"text": _text(farm, farm_d, inside, nearby, checkpoints),
	}


def _area(geoms, pr):
	total = 0.0
	for g in geoms:
		for kind, parts in _rings(g):
			if kind != "poly" or not parts:
				continue
			pts = [pr(c[0], c[1]) for c in parts[0]]
			total += abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))) / 2
	return total


def _text(farm, farm_d, inside, nearby, checkpoints):
	parts = []
	if inside:
		parts.append("Inside " + inside[0]["name"] + (f" ({farm})" if farm else ""))
	elif farm and not farm_d:
		parts.append(f"{farm} farm")
	elif farm:
		parts.append(f"Outside {farm} farm, {round(farm_d)} m from its boundary")
	else:
		parts.append("Outside any mapped farm")
	ref = None
	if checkpoints and (not nearby or checkpoints[0]["distance_m"] <= nearby[0]["distance_m"]):
		ref = (checkpoints[0]["distance_m"], checkpoints[0]["direction"], checkpoints[0]["name"] + " checkpoint")
	elif nearby:
		ref = (nearby[0]["distance_m"], nearby[0]["direction"], nearby[0]["name"])
	if ref:
		parts.append(f"{ref[0]} m {ref[1]} of {ref[2]}" if ref[0] >= 5 else f"at {ref[2]}")
	return ". ".join(parts) + "."


# --- the distressed guard and the responders ----------------------------------


def _victim(incident):
	"""Latest position of the guard who raised the SOS, when their phone has
	pinged since the incident was filed."""
	owner, created = frappe.db.get_value("Incident Report", incident, ["owner", "creation"]) or (None, None)
	if not owner:
		return None
	row = frappe.db.get_value("Guard Device Token", {"login_user": owner},
		["last_seen_lat", "last_seen_lng", "updated_at"], as_dict=True, order_by="updated_at desc")
	if row and row.last_seen_lat and row.last_seen_lng and row.updated_at and row.updated_at >= created:
		return {"latitude": flt(row.last_seen_lat), "longitude": flt(row.last_seen_lng), "at": str(row.updated_at)}
	return None


def _responders(incident):
	return frappe.cache().get_value(RESPONDERS_KEY + incident) or {}


@frappe.whitelist()
def sos_place(latitude=None, longitude=None, incident=None):
	"""Where the SOS is, for the alert and responder screens. With incident,
	the guard's latest position (when newer) replaces the one sent."""
	require_feature(FEATURE)
	victim = None
	if incident and frappe.db.exists("Incident Report", incident):
		victim = _victim(incident)
		if victim:
			latitude, longitude = victim["latitude"], victim["longitude"]
	if latitude in (None, "") or longitude in (None, ""):
		frappe.throw(_("No location for this SOS."))
	out = describe_place(latitude, longitude)
	out["moved"] = bool(victim)
	out["position_at"] = victim["at"] if victim else None
	out["responders"] = sorted(_responders(incident).values(), key=lambda r: r.get("at") or "") if incident else []
	return out


@frappe.whitelist(methods=["POST"])
def respond_to_sos(incident, status="Responding", latitude=None, longitude=None, sos_latitude=None, sos_longitude=None):
	"""A guard answers an SOS: Responding, Arrived or Stopped. Recorded on the
	incident; the farm's Security Heads are told."""
	require_feature(FEATURE)
	if status not in STATUSES:
		frappe.throw(_("Unknown status."))
	if not incident or not frappe.db.exists("Incident Report", incident):
		frappe.throw(_("SOS not found."))
	user = frappe.session.user
	name = frappe.db.get_value("User", user, "full_name") or user
	distance = None
	if latitude not in (None, "") and longitude not in (None, ""):
		target = _victim(incident)
		if not target and sos_latitude not in (None, "") and sos_longitude not in (None, ""):
			target = {"latitude": sos_latitude, "longitude": sos_longitude}
		if target:
			x, y = _proj(flt(target["latitude"]), flt(target["longitude"]))(flt(longitude), flt(latitude))
			distance = round(math.hypot(x, y))

	responders = _responders(incident)
	previous = (responders.get(user) or {}).get("status")
	responders[user] = {"user": user, "name": name, "status": status, "distance_m": distance,
		"at": str(now_datetime())}
	frappe.cache().set_value(RESPONDERS_KEY + incident, responders, expires_in_sec=RESPONDERS_SECONDS)

	if previous != status:
		line = {"Responding": "is responding", "Arrived": "has arrived", "Stopped": "has stopped responding"}[status]
		text = f"{name} {line}" + (f" ({distance} m away)" if distance is not None and status == "Responding" else "") + "."
		try:
			frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Incident Report",
				"reference_name": incident, "content": "SOS: " + text}).insert(ignore_permissions=True)
		except Exception:
			frappe.log_error("SOS responder comment")
		if status in ("Responding", "Arrived"):
			_tell_heads(incident, text)
	return {"ok": True, "status": status, "distance_m": distance, "responders": list(responders.values())}


def _tell_heads(incident, text):
	try:
		from upande_security.api.occurrence_book import _heads_for
		from upande_security.api.sos_alert import _send_expo_push
		from upande_security.api.notifications import _resolve_owner_push_token

		farm = frappe.db.get_value("Incident Report", incident, "farm")
		heads = _heads_for(farm) if farm else []
		messages = []
		for head in heads:
			frappe.get_doc({"doctype": "Notification Log", "for_user": head, "type": "Alert",
				"document_type": "Incident Report", "document_name": incident, "subject": "SOS " + incident + ": " + text}
			).insert(ignore_permissions=True)
			token = _resolve_owner_push_token(head)
			if token:
				messages.append({"to": token, "sound": "default", "title": "SOS " + incident, "body": text[:180],
					"data": {"type": "sos_responder", "incident_name": incident}})
		if messages:
			_send_expo_push(messages)
	except Exception:
		frappe.log_error("SOS responder notify heads")


def place_text(latitude, longitude):
	"""One line for the SOS push itself; never raises."""
	try:
		return describe_place(latitude, longitude)["text"]
	except Exception:
		frappe.log_error("SOS place")
		return ""
