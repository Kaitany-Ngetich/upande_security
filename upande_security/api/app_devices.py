# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""Which app version each login runs, and pushing updates to outdated phones.

The gate app reports its version on every open (report_app_version) onto the
login's Guard Device Token - the same record the push token lives on. Update
Status compares each phone with the newest over-the-air update any phone on
the same channel has reported, so nothing has to be kept in sync by hand:

- Up to date: running the newest update seen on its channel.
- Outdated: an older update, or the original install with an update out.
- Needs New Install: an older native build (runtime) that over-the-air
  updates can no longer reach - needs the new APK.
- Unknown (old app): never reported a version, i.e. still on an app from
  before version reporting existed - itself a sign it is out of date.

push_app_update sends an "app_update" push; the app downloads the update and
restarts itself on receipt (or when the guard taps the notification).

A new native build cannot travel over the air. Security Ops Settings' Mobile
App Release section names the newest APK; report_app_version hands it back
(latest_apk) and the app downloads it and opens Android's install screen.
"""

import frappe

from upande_security.api.notifications import _send_expo_push
from upande_security.api.sos_alert import _resolve_calling_guard

_MANAGER_ROLES = ("Security Head", "System Manager")


def _token_filters(guard_type, guard_id):
	filters = {"guard_type": guard_type}
	if guard_type == "Internal Guard":
		filters["internal_guard"] = guard_id
	elif guard_type == "External Guard":
		filters["external_guard"] = guard_id
	else:
		filters["app_user"] = guard_id
	return filters


def device_token_for_session():
	"""The calling login's Guard Device Token (a new unsaved one if none)."""
	guard_type, guard_id, guard_name = _resolve_calling_guard()
	existing = frappe.db.get_value("Guard Device Token", _token_filters(guard_type, guard_id), "name")
	if existing:
		doc = frappe.get_doc("Guard Device Token", existing)
	else:
		doc = frappe.new_doc("Guard Device Token")
		doc.guard_type = guard_type
		for field, value in _token_filters(guard_type, guard_id).items():
			doc.set(field, value)
	doc.login_user = frappe.session.user
	doc.guard_name = guard_name
	return doc


@frappe.whitelist(methods=["POST"])
def report_app_version(
	app_version=None,
	runtime_version=None,
	update_id=None,
	update_created_at=None,
	update_channel=None,
	is_embedded_launch=None,
	device_model=None,
	os_version=None,
	platform=None,
):
	"""Called by the app on every open. Never fails the app: errors are
	logged and reported back softly."""
	try:
		doc = device_token_for_session()
		doc.app_version = (app_version or "")[:140]
		doc.runtime_version = (runtime_version or "")[:140]
		doc.update_id = (update_id or "")[:140]
		doc.update_channel = (update_channel or "")[:140]
		doc.update_created_at = _parse_datetime(update_created_at)
		doc.is_embedded_launch = 1 if str(is_embedded_launch).lower() in ("1", "true") else 0
		doc.device_model = (device_model or "")[:140]
		doc.os_version = (os_version or "")[:140]
		if platform in ("ios", "android"):
			doc.platform = platform
		doc.last_app_open = frappe.utils.now_datetime()
		doc.save(ignore_permissions=True)
		refresh_update_status()
		frappe.db.commit()
		return {
			"name": doc.name,
			"update_status": frappe.db.get_value("Guard Device Token", doc.name, "update_status"),
			"latest_apk": latest_apk() if doc.platform == "android" else None,
		}
	except Exception as e:
		frappe.log_error("report_app_version", frappe.get_traceback())
		return {"error": str(e)}


def latest_apk():
	"""The newest Android build, as published in Security Ops Settings, or
	None. The app compares the version with its own and, when older,
	downloads the APK and installs it - silently in the night window on
	Android 12+, with one tap on older phones (apkUpdate.ts) - the native
	changes an over-the-air update cannot carry."""
	s = frappe.db.get_value(
		"Security Ops Settings",
		"Security Ops Settings",
		[
			"latest_apk_version", "latest_apk_url", "latest_apk_required", "latest_apk_notes",
			"apk_install_window_start", "apk_install_window_end",
		],
		as_dict=True,
	)
	if not s or not (s.latest_apk_version or "").strip() or not (s.latest_apk_url or "").strip():
		return None
	return {
		"version": s.latest_apk_version.strip(),
		"url": s.latest_apk_url.strip(),
		"required": 1 if s.latest_apk_required else 0,
		"notes": s.latest_apk_notes or "",
		# Night window for the silent install, local "HH:MM".
		"window_start": _hhmm(s.apk_install_window_start, "02:00"),
		"window_end": _hhmm(s.apk_install_window_end, "04:00"),
	}


def _hhmm(value, default):
	if not value:
		return default
	parts = str(value).split(":")
	try:
		return "%02d:%02d" % (int(parts[0]), int(parts[1]))
	except (ValueError, IndexError):
		return default


def _parse_datetime(value):
	"""App sends ISO-8601 UTC (e.g. 2026-10-14T11:02:03.000Z); stored as the
	site's local time like every other Datetime."""
	if not value:
		return None
	try:
		from dateutil import parser

		dt = parser.isoparse(str(value))
		if dt.tzinfo:
			from zoneinfo import ZoneInfo

			dt = dt.astimezone(ZoneInfo(frappe.utils.get_system_timezone())).replace(tzinfo=None)
		return dt
	except Exception:
		return None


def _version_key(version):
	parts = []
	for piece in str(version or "").split("."):
		parts.append(int(piece) if piece.isdigit() else 0)
	return tuple(parts)


def refresh_update_status():
	"""Recompute Update Status on every Guard Device Token (a few hundred
	rows at most), writing only the ones that changed."""
	rows = frappe.get_all(
		"Guard Device Token",
		fields=["name", "app_version", "runtime_version", "update_channel", "update_created_at", "update_status"],
	)
	# The newest native build is the runtime of the phone on the highest APP
	# version, not the highest runtime string: app lines use different
	# runtime schemes (the old preview builds report "1.2.3" / "1.2.5", the
	# current app "1.2"), so comparing runtimes by number marked the newest
	# app as needing a new install.
	built = [r for r in rows if r.runtime_version and r.app_version]
	newest_runtime = (
		max(built, key=lambda r: (_version_key(r.app_version), _version_key(r.runtime_version))).runtime_version
		if built
		else None
	)
	newest_by_channel = {}
	for r in rows:
		if r.runtime_version == newest_runtime and r.update_created_at:
			channel = r.update_channel or ""
			if channel not in newest_by_channel or r.update_created_at > newest_by_channel[channel]:
				newest_by_channel[channel] = r.update_created_at
	for r in rows:
		if not r.app_version and not r.runtime_version:
			status = "Unknown (old app)"
		elif r.runtime_version and newest_runtime and r.runtime_version != newest_runtime:
			status = "Needs New Install"
		else:
			newest = newest_by_channel.get(r.update_channel or "")
			if newest and (not r.update_created_at or r.update_created_at < newest):
				status = "Outdated"
			else:
				status = "Up to date"
		if status != r.update_status:
			frappe.db.set_value("Guard Device Token", r.name, "update_status", status, update_modified=False)


def _require_manager():
	if not any(role in _MANAGER_ROLES for role in frappe.get_roles()):
		frappe.throw("Only a Security Head or System Manager can push app updates.", frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def push_app_update(names=None):
	"""Send the update push to the given Guard Device Tokens."""
	_require_manager()
	names = frappe.parse_json(names) if isinstance(names, str) else (names or [])
	return _push(names)


@frappe.whitelist(methods=["POST"])
def push_update_to_outdated():
	"""Send the update push to every phone that is not up to date."""
	_require_manager()
	refresh_update_status()
	names = frappe.get_all(
		"Guard Device Token",
		# Needs New Install too: a phone with the APK updater checks for the
		# new APK when this push arrives (it re-reports its version).
		filters={"update_status": ["in", ["Outdated", "Unknown (old app)", "Needs New Install"]]},
		pluck="name",
	)
	return _push(names)


def _push(names):
	rows = frappe.get_all(
		"Guard Device Token",
		filters={"name": ["in", names or [""]]},
		fields=["name", "expo_push_token", "update_status"],
	)
	targets = [r for r in rows if r.expo_push_token]
	messages = []
	for r in targets:
		# Shown to the guard - and the only thing older app builds react to
		# (by a tap).
		messages.append(
			{
				"to": r.expo_push_token,
				"title": "App update",
				"body": "The latest Security Gate update is installing.",
				"data": {"type": "app_update"},
				"priority": "high",
				"sound": "default",
				"channelId": "visitor-approved",
			}
		)
		# Data-only: Android hands this to the app's background task even
		# when it is not on screen or not running, so the update downloads
		# and installs itself without a tap (appVersion.ts).
		messages.append(
			{
				"to": r.expo_push_token,
				"data": {"type": "app_update"},
				"priority": "high",
				"_contentAvailable": True,
			}
		)
	# Expo takes at most 100 messages a request, and each phone gets two.
	result = {}
	for i in range(0, len(messages), 100):
		part = _send_expo_push(messages[i : i + 100])
		if part.get("error"):
			result["error"] = part["error"]
	now = frappe.utils.now_datetime()
	for r in targets:
		frappe.db.set_value(
			"Guard Device Token",
			r.name,
			{"update_requested_at": now, "update_requested_by": frappe.session.user},
			update_modified=False,
		)
	frappe.db.commit()
	return {
		"pushed": len(targets),
		"no_push_token": len(rows) - len(targets),
		"needs_new_install": len([r for r in targets if r.update_status == "Needs New Install"]),
		"error": result.get("error"),
	}


_DEBUG_KINDS = ("timeout", "no_response", "server_error", "http_error", "slow")
_DEBUG_MAX_PER_CALL = 200
_DEBUG_KEEP_DAYS = 30


@frappe.whitelist(methods=["POST"])
def report_app_debug_log(entries=None, app_version=None, update_id=None, device_model=None, os_version=None, platform=None, manual=None):
	"""The gate app's failed and slow requests (lib/services/debugLog.ts), sent
	when it is back online. Saved as App Debug Log rows for the calling login.
	Returns {"saved": n}; never raises into the app."""
	try:
		try:
			rows = frappe.parse_json(entries) if isinstance(entries, str) else (entries or [])
		except Exception:
			rows = None
		if not isinstance(rows, list):
			return {"saved": 0}
		user = frappe.session.user
		guard_name = None
		try:
			guard_name = _resolve_calling_guard()[2]
		except Exception:
			pass
		common = {
			"user": user,
			"guard_name": (guard_name or "")[:140],
			"device_model": (device_model or "")[:140],
			"os_version": (os_version or "")[:140],
			"app_version": (app_version or "")[:140],
			"update_id": (update_id or "")[:140],
			"received_at": frappe.utils.now_datetime(),
		}
		saved = 0
		for e in rows[:_DEBUG_MAX_PER_CALL]:
			if not isinstance(e, dict):
				continue
			kind = e.get("kind") if e.get("kind") in _DEBUG_KINDS else "no_response"
			internet = {1: "Yes", 0: "No"}.get(_int(e.get("internet"), -1), "Unknown")
			doc = frappe.new_doc("App Debug Log")
			doc.update(common)
			doc.update(
				{
					"occurred_at": _from_epoch_ms(e.get("at")),
					"last_at": _from_epoch_ms(e.get("last_at") or e.get("at")),
					"count": max(1, _int(e.get("count"), 1)),
					"kind": kind,
					"method": str(e.get("method") or "")[:10],
					"path": str(e.get("path") or "")[:200],
					"status_code": _int(e.get("status"), 0),
					"error_code": str(e.get("code") or "")[:140],
					"duration_ms": max(0, _int(e.get("duration_ms"), 0)),
					"network": str(e.get("network") or "")[:140],
					"internet_reachable": internet,
					"message": str(e.get("message") or "")[:500],
				}
			)
			doc.insert(ignore_permissions=True)
			saved += 1
		frappe.db.commit()
		return {"saved": saved}
	except Exception as e:
		frappe.log_error("report_app_debug_log", frappe.get_traceback())
		return {"error": str(e)}


def _int(value, default):
	try:
		return int(value)
	except (TypeError, ValueError):
		return default


def _from_epoch_ms(value):
	"""A phone's epoch milliseconds as a site-time datetime; now if unreadable."""
	from datetime import datetime, timezone

	try:
		utc = datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
		return frappe.utils.convert_utc_to_system_timezone(utc.replace(tzinfo=None)).replace(tzinfo=None)
	except Exception:
		return frappe.utils.now_datetime()


def purge_app_debug_logs():
	"""Daily: keep App Debug Log to the last 30 days."""
	cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -_DEBUG_KEEP_DAYS)
	frappe.db.delete("App Debug Log", {"occurred_at": ("<", cutoff)})
