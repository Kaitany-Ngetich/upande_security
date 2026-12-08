# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Short-lived viewing tokens for the site's media gateway (MediaMTX).

The browser never gets a camera URL or credential. It gets a gateway URL
for one path plus a signed token:

	live      live/<camera key>/<sub|main>
	playback  pb/<camera key>/<start>_<end>      (UTC, YYYYMMDDTHHMMSSZ)

MediaMTX is configured with authMethod: http pointing at the site agent,
which verifies the token (HS256, shared CCTV Settings > Gateway Token Secret)
and, for a playback path, starts the recorder's own playback stream for that
range. So no request ever comes back to ERPNext per view, and ERPNext never
has to reach into the site network.

Every token issued is a row in CCTV Live View Log / CCTV Playback Log.
"""

import hashlib
import hmac
import base64
import json
import time

import frappe
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime

from upande_security.cctv.settings import get_settings, is_on, require

# Who may watch: System Managers always (to set CCTV up); everyone else only
# through their own CCTV Viewer record - a role alone (Security Head, CCTV
# Operator, Gate Guard...) gives no access, so each person is chosen.
ADMIN_ROLES = {"System Manager"}


def _b64(data):
	return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign(claims, secret):
	header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
	body = _b64(json.dumps(claims, separators=(",", ":")).encode())
	sig = hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
	return f"{header}.{body}.{_b64(sig)}"


def verify(token, secret):
	"""For tests and for the agent's reference implementation."""
	header, body, sig = token.split(".")
	expected = _b64(hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
	if not hmac.compare_digest(expected, sig):
		raise ValueError("bad signature")
	claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
	if claims.get("exp", 0) < time.time():
		raise ValueError("expired")
	return claims


def camera_key(camera):
	return frappe.scrub(camera).replace("_", "-")


def viewer(user=None):
	"""The user's enabled CCTV Viewer record (with its sites and cameras), or None."""
	user = user or frappe.session.user
	name = frappe.db.get_value("CCTV Viewer", {"user": user, "enabled": 1})
	return frappe.get_cached_doc("CCTV Viewer", name) if name else None


def access(user=None):
	"""What this user may watch: {"live", "playback", "all_sites", "farms",
	"cameras"} - None when nothing at all."""
	user = user or frappe.session.user
	if user == "Administrator" or ADMIN_ROLES & set(frappe.get_roles(user)):
		return {"live": True, "playback": True, "all_sites": True, "farms": [], "cameras": []}
	v = viewer(user)
	if not v:
		return None
	return {
		"live": bool(v.allow_live),
		"playback": bool(v.allow_playback),
		"all_sites": bool(v.all_sites),
		"farms": [r.farm for r in v.farms or []],
		"cameras": [r.camera for r in v.cameras or []],
	}


def can_view(camera, scope="live", user=None):
	"""May this user watch this camera? scope: "live", "playback" (searching
	recordings) or "alert" (the clip of an alert - allowed with either
	kind of access). Decided by the user's CCTV Viewer record alone."""
	acc = access(user)
	if not acc:
		return False
	if not (acc["live"] if scope == "live" else acc["playback"] if scope == "playback" else acc["live"] or acc["playback"]):
		return False
	cam = frappe.db.get_value("CCTV Camera", camera, ["name", "enabled", "farm"], as_dict=True)
	if not cam or not cam.enabled:
		return False
	if acc["cameras"]:
		return cam.name in acc["cameras"]
	return acc["all_sites"] or cam.farm in acc["farms"]


def _gateway(camera):
	farm = frappe.db.get_value("CCTV Camera", camera, "farm")
	url = frappe.db.get_value("CCTV Site Agent", {"farm": farm}, "gateway_url")
	if not url:
		frappe.throw(_("No media gateway is configured for site {0}.").format(farm))
	return url.rstrip("/")


def _secret():
	secret = frappe.get_single("CCTV Settings").get_password("gateway_jwt_secret", raise_exception=False)
	if not secret:
		frappe.throw(_("Set the Gateway Token Secret in CCTV Settings."))
	return secret


def _ip():
	return getattr(frappe.local, "request_ip", None)


@frappe.whitelist()
def get_live_token(camera, profile="sub"):
	require("live_view_enabled")
	profile = "main" if profile == "main" else "sub"
	if not can_view(camera, "live"):
		frappe.throw(_("You may not view this camera."), frappe.PermissionError)
	s = get_settings()
	jti = frappe.generate_hash(length=16)
	path = f"live/{camera_key(camera)}/{profile}"
	token = sign({"sub": frappe.session.user, "cam": camera, "path": path, "scope": "live",
		"exp": int(time.time()) + s.live_token_ttl_seconds, "jti": jti}, _secret())
	frappe.get_doc({"doctype": "CCTV Live View Log", "user": frappe.session.user, "camera": camera, "profile": profile,
		"started_at": now_datetime(), "ip_address": _ip(), "token_id": jti}).insert(ignore_permissions=True)
	base = _gateway(camera)
	return {"token": token, "expires_in": s.live_token_ttl_seconds, "path": path,
		"whep_url": f"{base}/{path}/whep?jwt={token}", "hls_url": f"{base}/{path}/index.m3u8?jwt={token}"}


def _utc_stamp(local_dt):
	import pytz

	tz = pytz.timezone(frappe.utils.get_system_timezone())
	return tz.localize(get_datetime(local_dt)).astimezone(pytz.utc).strftime("%Y%m%dT%H%M%SZ")


@frappe.whitelist()
def get_playback_session(alert=None, camera=None, start=None, end=None, source=None):
	"""Playback cued to an alert (or a vehicle visit / manual range for those allowed).
	Returns the gateway URL for the recorder's footage over that range."""
	require("enabled")
	s = get_settings()
	if alert:
		a = frappe.get_doc("CCTV Alert", alert)
		if not frappe.has_permission("CCTV Alert", "read", a):
			frappe.throw(_("Not permitted."), frappe.PermissionError)
		camera = camera or a.camera
		start, end, scope, source = a.clip_start, a.clip_end, "alert", "Alert"
		if not a.first_viewed_by:
			frappe.db.set_value("CCTV Alert", alert, {"first_viewed_by": frappe.session.user, "first_viewed_at": now_datetime()})
	else:
		scope, source = "playback", (source if source in ("Manual", "Vehicle Visit") else "Manual")
	if not (camera and start and end):
		frappe.throw(_("A camera and a time range are needed."))
	start, end = get_datetime(start), get_datetime(end)
	if end <= start or (end - start).total_seconds() > 4 * 3600:
		frappe.throw(_("Choose a range of up to 4 hours."))
	if not can_view(camera, scope):
		frappe.throw(_("You may not view this camera's footage."), frappe.PermissionError)
	offset = frappe.db.get_value("CCTV Server", frappe.db.get_value("CCTV Camera", camera, "server"), "time_offset_seconds") or 0
	dev_start, dev_end = add_to_date(start, seconds=offset), add_to_date(end, seconds=offset)
	jti = frappe.generate_hash(length=16)
	path = f"pb/{camera_key(camera)}/{_utc_stamp(dev_start)}_{_utc_stamp(dev_end)}"
	token = sign({"sub": frappe.session.user, "cam": camera, "path": path, "scope": "playback",
		"rng": [_utc_stamp(dev_start), _utc_stamp(dev_end)], "exp": int(time.time()) + s.playback_token_ttl_seconds,
		"jti": jti, "once": 1}, _secret())
	frappe.get_doc({"doctype": "CCTV Playback Log", "user": frappe.session.user, "camera": camera, "alert": alert,
		"source": source, "range_start": start, "range_end": end, "opened_at": now_datetime(), "ip_address": _ip(),
		"token_id": jti}).insert(ignore_permissions=True)
	base = _gateway(camera)
	event_offset = None
	if alert:
		event_offset = int((get_datetime(a.event_time) - start).total_seconds())
	return {"token": token, "path": path, "whep_url": f"{base}/{path}/whep?jwt={token}",
		"hls_url": f"{base}/{path}/index.m3u8?jwt={token}", "start": str(start), "end": str(end),
		"event_offset_seconds": event_offset, "expires_in": s.playback_token_ttl_seconds}


@frappe.whitelist()
def end_live_view(token_id):
	frappe.db.set_value("CCTV Live View Log", {"token_id": token_id, "user": frappe.session.user}, "ended_at", now_datetime())
	return True


@frappe.whitelist()
def my_access():
	"""For the apps: whether to offer CCTV at all, and what this user may do.
	{"enabled": False} when CCTV is off here or they have no access."""
	s = get_settings()
	acc = access() if is_on("enabled") else None
	if not acc or not (acc["live"] or acc["playback"]):
		return {"enabled": False}
	return {
		"enabled": True,
		"live": acc["live"] and bool(s.live_view_enabled),
		"playback": acc["playback"],
		"playback_max_hours": 4,
	}


@frappe.whitelist()
def list_cameras(farm=None, zone=None):
	"""Cameras this user may watch, for the Live View grid. Not frappe.get_list:
	a viewer needs no desk role on CCTV Camera - their CCTV Viewer record is
	what lets them in (can_view)."""
	require("live_view_enabled")
	filters = {"enabled": 1}
	if farm:
		filters["farm"] = farm
	if zone:
		filters["zone"] = zone
	rows = frappe.get_all("CCTV Camera", filters=filters,
		fields=["name", "camera_name", "farm", "zone", "gate", "role", "status", "last_frame_time", "cap_ptz", "cap_anpr"],
		order_by="farm asc, camera_name asc", limit_page_length=500)
	return [r for r in rows if can_view(r.name, "live")]
