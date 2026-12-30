app_name = "upande_security"
app_title = "Upande Security"
app_publisher = "dev@upande.com"
app_description = "Upande Security app"
app_email = "dev@upande.com"
app_license = "mit"

# Apps
# ------------------

# erpnext supplies Employee, Supplier, Timesheet, Asset, Location and Driver;
# hrms supplies Attendance and Shift Type. Both are read or written by this
# module's server scripts, so an install without them is broken on arrival.
# upande_kaitet is deliberately NOT listed: it provides Farm and Tractor Daily
# Task here, but krv16 sources Farm from upande_core and has no Tractor Daily
# Task at all, so requiring it would block a valid deployment.
required_apps = ["erpnext", "hrms", "upande_core"]

# Each item in the list will be shown as an app in the apps page.
# Without this the Security workspace is still delivered in the desk boot, but
# the app never gets a tile on /apps or an entry in the app switcher, so the
# only way in is the direct /app/security URL.
add_to_apps_screen = [
	{
		"name": "upande_security",
		"logo": "/assets/upande_security/images/security_logo.svg",
		"title": "Security",
		"route": "/app/security",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/upande_security/css/upande_security.css"
# app_include_js = "/assets/upande_security/js/upande_security.js"
app_include_js = ["/assets/upande_security/js/security_logo_motion.js"]

# include js, css files in header of web template
# web_include_css = "/assets/upande_security/css/upande_security.css"
# web_include_js = "/assets/upande_security/js/upande_security.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "upande_security/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "upande_security/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
	"methods": [
		"upande_security.utils.dispatch_qr.get_dispatch_qr_svg",
		"upande_security.api.badge_branding.get_badge_branding",
		# The "Visitor at Reception" Notification's whole body.
		"upande_security.api.email_branding.visitor_email",
		"upande_security.api.email_branding.visitor_alert_subject",
	],
}

# Installation
# ------------

# before_install = "upande_security.install.before_install"
# Fixtures for doctypes of apps this one does not require (WhatsApp) -
# imported only where those apps are installed. See optional_fixtures.py.
after_install = "upande_security.optional_fixtures.sync"

# Uninstallation
# ------------

# before_uninstall = "upande_security.uninstall.before_uninstall"
# after_uninstall = "upande_security.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "upande_security.utils.before_app_install"
# after_app_install = "upande_security.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "upande_security.utils.before_app_uninstall"
# after_app_uninstall = "upande_security.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "upande_security.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "upande_security.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Runs at the very end of every `bench migrate`, after fixture sync -
# keeps the Security Workspace's native shortcuts matched to whichever
# doctypes this app actually owns at that moment, dynamically (not a
# hardcoded list), on every site this app deploys to. See
# sync_workspace.py's own docstring for why this has to be after_migrate
# and not a one-time patch.
after_migrate = [
	"upande_security.sync_workspace.sync_shortcuts",
	"upande_security.optional_fixtures.sync",
	# Secretary / Visit Approver rights, added next to the standard ones.
	"upande_security.role_permissions.apply",
	# CCTV Settings defaults (every switch OFF) and the default plate formats.
	"upande_security.cctv.setup.after_migrate",
]

doc_events = {
	"Email Queue": {
		# Visitor / appointment emails go out from the visit company's own
		# mailbox, not the site default (api/email_sender.py).
		"before_insert": "upande_security.api.email_sender.use_company_account",
	},
	"Security Guard Shift Assignment": {
		# The guard's farm (record + login) follows the shift (api/guard_farm.py).
		"on_update": "upande_security.api.guard_farm.on_shift_update",
	},
	"Security Checkin": {
		# A biometric punch ticks the shift it falls in - see api/shift_checkin.py.
		"after_insert": "upande_security.api.shift_checkin.mark_shift_from_punch",
	},
	"Staff Vehicle Sticker": {
		"after_insert": "upande_security.api.staff_vehicle_sticker_qr.generate_qr_for_sticker",
		"validate": "upande_security.api.staff_vehicle_sticker_qr.auto_sync_status",
	},
	"Appointment": {
		# Ported from DocType Event Server Scripts (api/appointment_events.py).
		# Before Insert runs first; Frappe also runs before_save during an
		# insert, so the party clear fires twice on a new doc — same as the
		# Server Scripts did, and harmless since it only clears fields.
		"before_insert": "upande_security.api.appointment_events.clear_appointment_party_before_insert",
		# "Also Visiting" farms stay within the visit's company (api/visitor_route.py).
		"validate": "upande_security.api.visitor_route.validate_farm_stops",
		"before_save": [
			"upande_security.api.appointment_events.clear_appointment_party",
			# Host email from the Employee's other emails when they have no user.
			"upande_security.api.appointment_events.set_host_email",
			# appointment_host_wa_number is DELIBERATELY NOT WIRED. Its Server
			# Script was disabled because it was stopping WhatsApp host alerts
			# from going out. Uncommenting restores that breakage.
			# "upande_security.api.appointment_events.appointment_host_wa_number",
		],
		# Copies the farm's configured extra recipients (Security Ops
		# Settings) on every newly registered appointment, alongside the
		# host's own "Visitor at Reception" Notification.
		"after_insert": [
			"upande_security.api.appointment_recipients.notify_extra_recipients",
			# A visit booked ahead of time is approved by the booking itself;
			# only gate walk-ins wait for the host (appointment_events).
			"upande_security.api.appointment_events.approve_booked_visit",
			# Visit code SMS to the visitor for a scheduled (not gate-created)
			# visit - see api/visitor_sms.py.
			"upande_security.api.visitor_sms.on_appointment_insert",
			# Covert watchlist - see api/watchlist.py. Never raises.
			"upande_security.api.watchlist.on_doc_event",
				# Gate SMS for a visit created already checked in (api/gate_sms.py).
			"upande_security.api.gate_sms.on_doc_event",
		],
		# Releases the visitor's badge back to Available the moment
		# workflow_state reaches Visitor Checked Out, no matter which path
		# got it there - the mobile check_out_visitor Server Script already
		# does this directly, but a host confirming checkout via Desk's own
		# workflow action button goes through frappe.model.workflow.apply_workflow
		# instead, which never touched the badge at all before this hook.
		# Also pushes a "ready to check in" alert to gate app devices at the
		# same farm the moment workflow_state reaches Approved by Host, and
		# a personal "your visitor's status changed" alert to whoever owns
		# this Appointment (doc.owner) whenever it lands on any decision
		# state (see notifications.STATUS_FRAGMENTS).
		"on_update": [
			# Strips the Customer ERPNext links on the appointment's calendar
			# Event, and the party itself. Must be on_update: the Server Script
			# it came from was "After Save", which IS on_update - Frappe never
			# runs a hook named "after_save". Also runs when ignore_validate
			# is set (contractor check-ins), which skips before_save.
			"upande_security.api.appointment_events.clear_stale_event_participant",
			"upande_security.api.visitor_badge_qr.release_badge_on_checkout",
			"upande_security.api.visitor_approved_alert.notify_gate_guards_on_host_approval",
			"upande_security.api.notifications.notify_owner_on_status_change",
			# Desk-path parity only for the visitor OTP/thank-you SMS - the
			# mobile check-in/check-out Server Scripts call
			# send_checkin_otp/send_checkout_thankyou directly instead, since
			# they write straight to the DB without a workflow_state-driven
			# doc.save() this hook could ever see. See visitor_sms.py's own
			# docstring.
			"upande_security.api.visitor_sms.on_appointment_update",
			# Desk-path check-in/out for the covert watchlist; the mobile
			# endpoints call watchlist.track() themselves (they never save).
			"upande_security.api.watchlist.on_doc_event",
			# Gate SMS for a check-in / check-out done from Desk (api/gate_sms.py).
			"upande_security.api.gate_sms.on_doc_event",
			# CCTV: a Desk check-in confirms the camera's vehicle visit.
			"upande_security.cctv.vehicles.on_appointment_update",
		],
	},
	# Stamp Farm onto doctypes that otherwise carry no link back to a
	# company/farm, so a Security Head's DocPerm row on them can actually
	# be scoped by the standard Frappe Link + User Permission engine.
	"Patrol GPS Log": {
		"before_insert": "upande_security.api.scoping.stamp_patrol_gps_log_farm",
		# CCTV: a guard's late GPS point clears a held "person seen" alert it explains.
		"after_insert": "upande_security.cctv.guard_match.on_guard_position",
	},
	"Checkpoint Scan Log": {
		# CCTV: same, for a scan of a checkpoint linked to a camera.
		"after_insert": "upande_security.cctv.guard_match.on_guard_position",
	},
	"Incident Report": {
		"before_insert": [
			"upande_security.api.scoping.stamp_incident_report_farm",
			# Adds Security Ops Settings > Who Gets Incident Alerts to Notify
			# (api/incident_notify.py); notify_people below tells them.
			"upande_security.api.incident_notify.add_alert_recipients",
		],
		# Writes the Occurrence Book entry for it (api/occurrence_book.py).
		"after_insert": "upande_security.api.occurrence_book.on_incident_insert",
		# Logs watched people named on it, and closes watchlist entries whose
		# incident is Resolved/Closed.
		"on_update": [
			"upande_security.api.watchlist.on_doc_event",
			# Tells the people picked under Notify, once each (api/incident_notify.py).
			"upande_security.api.incident_notify.notify_people",
			# Resolved / Closed goes in the Occurrence Book too.
			"upande_security.api.occurrence_book.on_incident_update",
		],
	},
	# Covert watchlist (api/watchlist.py): log a watched person's gate
	# transactions for Security Heads. Every handler is a no-op while the
	# watchlist is empty and never raises into the guard's request.
	#
	# Gate SMS (api/gate_sms.py): text the people chosen in Security Ops
	# Settings > Alerts about each gate transaction. Never raises.
	"Attendance": {"after_insert": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"]},
	"Gate Movement": {"after_insert": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"]},
	"Gate Vehicle Verification": {"after_insert": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"], "on_update": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"]},
	"Gate Dispatch Verification": {"after_insert": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"], "on_update": "upande_security.api.gate_sms.on_doc_event"},
	"Gate Receiving Verification": {"after_insert": ["upande_security.api.watchlist.on_doc_event", "upande_security.api.gate_sms.on_doc_event"], "on_update": "upande_security.api.gate_sms.on_doc_event"},
}

# Scheduled Tasks
# ---------------

scheduler_events = {
    "cron": {
        "*/15 * * * *": [
            # Gate SMS: the morning staff summary by department, once a day
            # after Staff Summary Time (api/gate_sms.py).
            "upande_security.api.gate_sms.send_staff_summaries",
            # Move each rostered guard's farm (record + login) to the farm of
            # the shift they are on or about to start (api/guard_farm.py).
            "upande_security.api.guard_farm.sync_all_guards",
            # Live check on every Active shift: flag a guard who's gone
            # quiet (no GPS ping in 30 min) and, separately, one whose last
            # ping falls outside their assigned farm's boundary.
            "upande_security.tasks.check_patrol_geofence_and_gaps",
            # Sibling check, same cadence: flag any Active shift that hasn't
            # come within range of one of its farm's configured Security
            # Checkpoints in time - gated by its own feature flag
            # (feature_security_alerts), independent of the geofence/missed
            # check-in alerting above.
            "upande_security.tasks.check_unscanned_checkpoints",
            # Sibling check, same cadence: flag any company vehicle whose
            # most recent Gate Vehicle Verification is an Exit with no
            # matching Entry anywhere since, past vehicle_overdue_minutes -
            # gated by feature_vehicle_gate_tracking.
            "upande_security.tasks.check_vehicle_overdue",
            # Sibling check, same cadence and same GPS feed as the farm
            # geofence above, but a finer grain: which SECTION of the farm
            # is this guard in, and are they cleared for it - gated by
            # feature_zone_breach_alerts.
            "upande_security.tasks.check_zone_breaches",
            # Security report subscriptions (Security Ops Settings): each row
            # goes out at its own Send At time.
            "upande_security.api.security_report.send_scheduled_reports",
            # Farm transfers out longer than transfer_overdue_hours with no
            # arrival scan: tell the receiving farm's Security Heads, once.
            "upande_security.api.gate_goods_movement.check_overdue_transfers",
        ],
        # CCTV (upande_security/cctv). Every job returns at once while the
        # module is switched off in CCTV Settings.
        "* * * * *": [
            # Escalate unacknowledged alerts, doors left open, cameras and
            # site agents gone quiet, late review items.
            "upande_security.cctv.tasks.every_minute",
        ],
        "*/5 * * * *": [
            # Vehicles past their expected exit.
            "upande_security.cctv.tasks.every_five_minutes",
        ],
        "55 23 * * *": [
            # Visits with no exit read leave "on premises" for the guards' list.
            "upande_security.cctv.tasks.end_of_day",
        ],
    },
    "hourly": [
        # A shift that merely elapses is never saved again, so its status has to
        # be advanced on a timer: Scheduled -> Active -> Ended.
        "upande_security.tasks.refresh_shift_statuses",
        # Supplier trucks that left on a delivery note number: link the goods
        # receipt once stores post it, or alert security when it never comes.
        "upande_security.api.gate_receiving.match_pending_receipts",
    ],
    "daily": [
        # CCTV retention (CCTV Settings > Retention).
        "upande_security.cctv.tasks.purge_old_records",
        # Gate app debug logs older than 30 days (api/app_devices.py).
        "upande_security.api.app_devices.purge_app_debug_logs",
        # Pulls today's on-duty guards from HR's own roster (Shift Type +
        # Shift Assignment) into Security Guard Shift Assignment, so
        # Security never re-plans what HR already scheduled and never
        # rosters a guard HR has them down as off.
        "upande_security.tasks.sync_shifts_from_hr_roster",
    ],
    "daily_long": [
        # Works out each settled day's per-guard patrol figures for the
        # Security Dashboard's Guard ranking, so the page only reads today
        # and yesterday live.
        "upande_security.api.patrol_ranking.warm_ranking_days",
        # Same for the app's Reports > Patrols tab (all farms), so its 7 and
        # 30 day ranges only work out today and yesterday live.
        "upande_security.api.patrol_report.warm_report_days",
    ],
}

# Testing
# -------

# before_tests = "upande_security.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "upande_security.custom.task.CustomTaskMixin"
# }

# Form scripts for doctypes this app does NOT own, migrated out of Client
# Script records. `doctype_js` MERGES with the doctype's own controller JS
# rather than replacing it, so ERPNext's Delivery Note behaviour and CRM's
# Appointment behaviour stay intact.
#
# Scripts for doctypes this app DOES own (Incident Report, Patrol Report)
# need no entry here - Frappe loads a doctype's own .js automatically.
#
# There is no alias/shadow layer for client scripts, unlike the Server
# Script migration: a leftover Client Script record would load ALONGSIDE
# these files and register its handlers a second time, so buttons would
# appear twice. The records must be deleted, not merely unshipped.
doctype_js = {
	"Appointment": "public/js/appointment.js",
	"Delivery Note": "public/js/delivery_note.js",
}

# Overriding Methods
# ------------------------------

# Bare-path aliases for the gate app.
#
# The gate app posts to short paths like `/api/method/get_employee`, which
# Frappe resolves only via an API-type Server Script. These endpoints have
# moved into app code (api/security_api.py); this map is what keeps the old
# URLs working for every APK already installed at a gate, with no rebuild
# and no OTA — `frappe.handler.execute_cmd` consults it before the Server
# Script map and before `get_attr`:
#
#     def execute_cmd(cmd, from_async=False):
#         cmd = frappe.override_whitelisted_method(cmd)   # <- first
#         server_script = get_server_script_map().get("_api", {}).get(cmd)
#
# EVERY LINE IN THIS MAP IS LOAD-BEARING. The Server Script records for
# these endpoints have been deleted, so an alias is now the ONLY thing
# making its bare path resolve. Removing a line here does not roll an
# endpoint back to its old implementation — there is no old implementation
# left — it 404s that path for every handset in the field.
#
# (During the migration itself the records are kept until an endpoint's
# port has been diffed against them; while both exist the alias wins, and
# removing the line does fall back. That only holds BEFORE the record is
# dropped, which for everything listed below has already happened.)
#
# A build in the field can outlive several releases, and these paths are
# its only way in — upande_scp dropped a batch of scripts after an audit
# found "no in-repo caller" (true of the repo, false of the handset app)
# and every handset lost its spray list. test_bare_paths.py pins this map
# so a future deletion fails a test instead of a gate.
# Keep this grouped by the section banners in api/security_api.py, in the
# same order, so the two files read as one list.
# A host (Host / Visit Approver) sees only the visits they host, unless
# another of their roles can read Appointment in Desk (Role Permissions) -
# then that access applies. No role names are special-cased beyond the two
# host roles; see appointment_events.host_sees_own_appointments.
permission_query_conditions = {
	"Appointment": "upande_security.api.appointment_events.host_sees_own_appointments",
}

override_whitelisted_methods = {
	# -- SECTION 1  session & lookups
	"get_session_info": "upande_security.api.security_api.get_session_info",
	"get_employee": "upande_security.api.security_api.get_employee",
	"search_employees": "upande_security.api.security_api.search_employees",
	"search_staff": "upande_security.api.security_api.search_staff",
	"search_customers": "upande_security.api.security_api.search_customers",
	"get_security_head_contact": "upande_security.api.security_api.get_security_head_contact",
	"get_security_ops_settings": "upande_security.api.security_api.get_security_ops_settings",
	"update_security_ops_settings": "upande_security.api.security_api.update_security_ops_settings",
	# -- SECTION 2  visitors
	"getVisitorHistory": "upande_security.api.security_api.getVisitorHistory",
	"getVisitorAppointment": "upande_security.api.security_api.getVisitorAppointment",
	"confirm_host_received": "upande_security.api.security_api.confirm_host_received",
	"confirm_host_received_by_appointment": "upande_security.api.security_api.confirm_host_received_by_appointment",
	"confirm_host_received_by_number": "upande_security.api.security_api.confirm_host_received_by_number",
	"check_out_taxi_driver": "upande_security.api.security_api.check_out_taxi_driver",
	"approved_appointments": "upande_security.api.security_api.approved_appointments",
	"search_visitor_appointment": "upande_security.api.security_api.search_visitor_appointment",
	"get_appointment": "upande_security.api.security_api.get_appointment",
	"get_visitor_history": "upande_security.api.security_api.get_visitor_history",
	"pending_approvals": "upande_security.api.security_api.pending_approvals",
	"check_in_visitor": "upande_security.api.security_api.check_in_visitor",
	"check_out_visitor": "upande_security.api.security_api.check_out_visitor",
	"create_walk_in": "upande_security.api.security_api.create_walk_in",
	"create_walk_in_notify": "upande_security.api.security_api.create_walk_in_notify",
	"book_customer_appointment": "upande_security.api.security_api.book_customer_appointment",
	"gate_temp_exit": "upande_security.api.security_api.gate_temp_exit",
	"notify_host": "upande_security.api.security_api.notify_host",
	# -- SECTION 3  contractors
	"getContractorContract": "upande_security.api.security_api.getContractorContract",
	"contractor_gate_checkout": "upande_security.api.security_api.contractor_gate_checkout",
	"contractor_gate_checkin": "upande_security.api.security_api.contractor_gate_checkin",
	"create_contractor_notify": "upande_security.api.security_api.create_contractor_notify",
	# -- SECTION 4  badges
	"get_visitor_badge_info": "upande_security.api.security_api.get_visitor_badge_info",
	"get_visitor_badge_info_by_number": "upande_security.api.security_api.get_visitor_badge_info_by_number",
	"get_supplier_badge_info": "upande_security.api.security_api.get_supplier_badge_info",
	"issue_supplier_badge": "upande_security.api.security_api.issue_supplier_badge",
	"list_supplier_badges": "upande_security.api.security_api.list_supplier_badges",
	"issue_visitor_badge": "upande_security.api.security_api.issue_visitor_badge",
	"update_supplier_badge": "upande_security.api.security_api.update_supplier_badge",
	# -- SECTION 5  staff gate
	"list_staff_movements": "upande_security.api.security_api.list_staff_movements",
	"list_active_gates_for_farm": "upande_security.api.security_api.list_active_gates_for_farm",
	"get_today_attendance": "upande_security.api.security_api.get_today_attendance",
	"list_checked_in_staff": "upande_security.api.security_api.list_checked_in_staff",
	"list_today_staff_attendance": "upande_security.api.security_api.list_today_staff_attendance",
	"create_staff_attendance": "upande_security.api.security_api.create_staff_attendance",
	"submit_staff_attendance": "upande_security.api.security_api.submit_staff_attendance",
	"staff_gate_checkout": "upande_security.api.security_api.staff_gate_checkout",
	# -- SECTION 6  patrols
	"get_patrol_report": "upande_security.api.security_api.get_patrol_report",
	"list_patrol_reports": "upande_security.api.security_api.list_patrol_reports",
	"my_patrol_reports": "upande_security.api.security_api.my_patrol_reports",
	"createPatrolEntry": "upande_security.api.security_api.createPatrolEntry",
	"fetchPatrolData": "upande_security.api.security_dashboard.fetchPatrolData",
	# Command Center: guard performance (the Security Dashboard's ranking).
	"guard_ranking": "upande_security.api.patrol_ranking.get_guard_ranking",
	# Command Center patrol map: farm boundaries and patrol playback.
	"farm_boundary_shapes": "upande_security.api.patrol_playback.get_farm_boundary_shapes",
	"patrol_playback": "upande_security.api.patrol_playback.get_patrol_playback",
	# Security messages (guards and supervisors, in the app).
	"list_conversations": "upande_security.api.messaging.list_conversations",
	"get_messages": "upande_security.api.messaging.get_messages",
	"send_message": "upande_security.api.messaging.send_message",
	"mark_conversation_read": "upande_security.api.messaging.mark_conversation_read",
	"message_contacts": "upande_security.api.messaging.message_contacts",
	"message_farm_guards": "upande_security.api.messaging.message_farm_guards",
	"unread_messages": "upande_security.api.messaging.unread_messages",
	"submit_patrol_points": "upande_security.api.security_api.submit_patrol_points",
	"file_patrol_report": "upande_security.api.security_api.file_patrol_report",
	# -- SECTION 7  incidents
	"get_incident_report": "upande_security.api.security_api.get_incident_report",
	"update_workplace_injury": "upande_security.api.security_api.update_workplace_injury",
	"list_incident_categories": "upande_security.api.security_api.list_incident_categories",
	"list_incidents": "upande_security.api.security_api.list_incidents",
	"my_incidents": "upande_security.api.security_api.my_incidents",
	"create_incident": "upande_security.api.security_api.create_incident",
	"update_incident": "upande_security.api.security_api.update_incident",
	# -- SECTION 8  shifts
	"check_in_shift": "upande_security.api.security_api.check_in_shift",
	"my_current_shift": "upande_security.api.security_api.my_current_shift",
	"update_shift_assignment": "upande_security.api.security_api.update_shift_assignment",
	# -- SECTION 9  assets
	"my_assets_at_farm": "upande_security.api.security_api.my_assets_at_farm",
	"scan_asset": "upande_security.api.security_api.scan_asset",
	"report_asset_missing": "upande_security.api.security_api.report_asset_missing",
	# -- SECTION 10  vehicle stickers
	"search_staff_vehicle_sticker": "upande_security.api.security_api.search_staff_vehicle_sticker",
	# -- SECTION 11  dashboards & reports
	"security_analytics_summary": "upande_security.api.security_api.security_analytics_summary",
	"fetchSecurityDasboardData": "upande_security.api.security_dashboard.fetchSecurityDasboardData",
	"daily_summary": "upande_security.api.security_api.daily_summary",
	"gate_activity": "upande_security.api.security_api.gate_activity",
	"security_report": "upande_security.api.security_api.security_report",
	"security_shift_assignment_tab_fetch": "upande_security.api.security_api.security_shift_assignment_tab_fetch",
	# -- SECTION 12  legacy vehicle tickets (old handset builds only)
	"search_vehicle_tickets": "upande_security.api.security_api.search_vehicle_tickets",
	"get_vehicle_ticket": "upande_security.api.security_api.get_vehicle_ticket",
	"mark_vehicle_task_completed": "upande_security.api.security_api.mark_vehicle_task_completed",
	"create_gate_timesheet": "upande_security.api.security_api.create_gate_timesheet",
	"submit_gate_timesheet": "upande_security.api.security_api.submit_gate_timesheet",
}

#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "upande_security.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]
# The covert watchlist links to gate records (Watchlist Activity.reference_name)
# and to Employee / Incident Report. Without this, deleting any of those
# fails with "linked with Watchlist Activity ..." - which both blocks the
# delete and tells the user a watch exists.
ignore_links_on_delete = ["Watchlist Activity", "Security Watchlist"]

# Request Events
# ----------------
# Refuses gate actions from a guard login used outside its shift.
before_request = ["upande_security.api.gate_movement.check_on_shift"]
# after_request = ["upande_security.utils.after_request"]

# Job Events
# ----------
# before_job = ["upande_security.utils.before_job"]
# after_job = ["upande_security.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"upande_security.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Website redirects
# -----------------
# The Security Dashboard (the React app, www/security-dashboard.html) lives at
# /security-dashboard, where the v1 Web Page used to be. /security-dashboard-v2
# was its address while the two ran side by side; links and bookmarks to it
# land here (the browser keeps the #/page part). Temporary (302) on purpose:
# browsers do not cache it, so it is free to change later.
website_redirects = [
	{
		"source": "/security-dashboard-v2",
		"target": "/security-dashboard",
		"redirect_http_status": 302,
	},
]

fixtures = [
    {
        "dt": "Web Page",
        "filters": [
            ["route", "in", ["patrol-map", "patrol-playback", "visitor-received", "supplier-badge", "shift-schedule"]],
        ],
    },
    {
        # Custom Fields are enumerated by name, not swept up by `dt`.
        #
        # Two reasons. Filtering Employee/Supplier/Timesheet by `dt` scoops up
        # every other team's customizations — Employee alone carries 200+
        # payroll and HR fields that this app must never ship. And a second
        # fixture entry cannot be used to separate the two sets, because every
        # entry for a doctype writes the same custom_field.json and the last
        # one silently wins.
        #
        # Cost: adding a custom field means adding it here too.
        "dt": "Custom Field",
        "filters": [
            [
                "name",
                "in",
                [
                    "Appointment-custom_meet_with",
                    "Appointment-workflow_state",
                    "Appointment-custom_host_whatsapp_no",
                    "Appointment-custom_company",
                    "Appointment-custom_farmunit",
                    "Appointment-custom_also_visiting",
                    "Appointment-custom_visit_purpose",
                    "Appointment-custom_number_of_passengers",
                    "Appointment-custom_mode_of_transport",
                    "Appointment-custom_vehicles_number_plate",
                    "Appointment-custom_vehicles_colour",
                    "Appointment-custom_motorcycles_plate",
                    "Appointment-custom_visitor_type",
                    "Appointment-custom_other_visit_type",
                    "Appointment-custom_check_in_and_check_out",
                    "Appointment-custom_check_in_time",
                    "Appointment-custom_check_out_time",
                    "Appointment-custom_temp_exit_time",
                    "Appointment-custom_reporting_status",
                    "Appointment-custom_temp_exit_log",
                    "Appointment-custom_visitorcontractor_tab",
                    "Appointment-custom_contractor_ref",
                    "Appointment-custom_customer",
                    "Appointment-custom_customer_name",
                    "Appointment-custom_scope_of_work",
                    "Appointment-custom_expected_exit",
                    "Appointment-custom_contractor_personnel",
                    "Appointment-custom_taxi_driver_check_out_time",
                    "Appointment-custom_id_number",
                    "Appointment-custom_visitor_badge",
                    "Appointment-custom_supplier_badge",
                    "Appointment-custom_idempotency_key",
                    "Appointment-custom_visitor_otp",
                    "Appointment-custom_host_received_time",
                    "Appointment-custom_meet_with_email",
                    "Appointment-custom_meet_with_company",
                    "Appointment-custom_entry_gate",
                    "Appointment-custom_exit_gate",
                    "Appointment-custom_gate_mismatch",
                    "Appointment-custom_meet_with_farm",
                    "Appointment-custom_meet_with_name",
                    "Appointment-customer_organization",
                    "Appointment-custom_passengers_items_section",
                    "Appointment-custom_passengers",
                    "Timesheet-custom_entry_gate",
                    "Timesheet-custom_exit_gate",
                    "Timesheet-custom_gate_mismatch",
                    "Timesheet-custom_security_tab",
                    "Attendance-custom_gate_app_entry",
                    "Attendance-custom_entry_gate",
                    "Attendance-custom_exit_gate",
                    "Attendance-custom_vehicle_sticker",
                    "Attendance-custom_sticker_owner",
                    "Attendance-custom_temp_exit_time",
                    "Attendance-custom_temp_exit_log",
                    "Attendance-custom_farm",
                    "Attendance-custom_mode_of_transport",
                    "Attendance-custom_employee_category",
                    "Attendance-custom_vehicle_number_plate",
                    "Attendance-custom_staff_category",
                    "Attendance-custom_gate_department",
                    "Employee-custom_farm",
                    "Employee-default_shift",
                    "Supplier-custom_is_contractor",
                    "Supplier-security_overview_tab",
                    "Supplier-custom_access_start_date",
                    "Supplier-custom_access_end_date",
                    "Supplier-custom_approval_date",
                    "Supplier-custom_approved_by",
                    "Timesheet-custom_asset",
                    "Delivery Note-security_check_tab",
                    "Delivery Note-security_check_html",
                ],
            ],
        ],
    },
    {
        "dt": "Custom HTML Block",
        "filters": [
            ["name", "=", "Security Navigation"],
        ],
    },
    {
        # The workspace shell itself (the left-sidebar entry in Desk) — without
        # this, "Security Navigation" (the Custom HTML Block above) has nothing
        # to render inside on a fresh site. Missing this fixture is exactly why
        # the workspace didn't show up in Desk after a fresh deploy.
        "dt": "Workspace",
        "filters": [
            ["name", "=", "Security"],
        ],
    },
    {
        # Master data, not per-site business records: mirrors the static
        # options list on Incident Report.nature_of_incident (a plain
        # Select, not a Link to this doctype) so the mobile app's category
        # picker - which sources its options from here via
        # list_incident_categories, not from the Select's own option list -
        # has something to show. Without this fixture, Incident Category
        # ships empty on every fresh deploy and the picker is blank, same
        # bug class as the Workspace-shortcuts gap.
        "dt": "Incident Category",
    },
    {
        # Security Asset and the Staff Vehicle Sticker doctypes were built via
        # the Desk UI (DocType.custom = 1) rather than as an app-owned
        # doctype .json (the old Visitor/Supplier Badge ones have since become
        # the app-owned Gate Badge), so unlike Patrol Report/Incident Report/etc. their
        # schema (fields, permissions) lives only in the DB. Without this
        # they — and any DocPerm fix made to them — would silently vanish
        # on a fresh deploy, the same class of bug the Security workspace
        # hit before.
        "dt": "DocType",
        "filters": [
            ["name", "in", ["Security Asset", "Staff Vehicle Sticker"]],
        ],
    },
    {
        # The badge itself (built via Desk's Print Format builder, DB-only,
        # same class of gap as the Workspace/DocType entries above) - the
        # Visitor Badge doctype ships fine without this, there's just
        # nothing to actually render one on a fresh deploy. Combined with
        # Delivery Note's gate-copy format (a custom print format on a
        # foreign doctype owned by Stock, deliberately its own separate
        # format rather than a modification of ERPNext's own "Delivery Note
        # Standard", so a Stock/ERPNext upgrade can never silently clobber
        # it, and vice versa) into ONE fixture entry - `bench
        # export-fixtures` does NOT merge multiple filter blocks for the
        # same `dt`, it overwrites the file with whichever block runs last,
        # so two separate Print Format entries here silently drop one
        # format from disk (still live in the DB, just no longer
        # source-tracked) every time a full export runs. Add any future
        # Security-owned Print Format name to this same `in` list, never as
        # a new sibling entry.
        "dt": "Print Format",
        "filters": [
            ["name", "in", ["Gate Badge Card", "Delivery Note - Gate Copy", "Purchase Receipt - Gate Copy", "Stock Entry - Gate Copy", "Staff Vehicle Sticker Card", "Checkpoint QR Label"]],
        ],
    },
    {
        # Appointment is a core CRM doctype, not owned by this app - these
        # are label-only overrides (Property Setters) on two of its native
        # fields, not new fields, so this uses `name`, not `dt`-wide, same
        # reasoning as the Custom Field allowlist above: a `dt`-wide filter
        # on Appointment would sweep up every other team's Property
        # Setters on this same widely-shared doctype.
        "dt": "Property Setter",
        "filters": [
            [
                "name",
                "in",
                [
                    "Appointment-details_section-label",
                    "Appointment-customer_details-label",
                    "Appointment-customer_details_section-label",
                    "Appointment-customer_email-reqd",
                    "Appointment-custom_meet_with_farm-in_list_view",
                    "Patrol GPS Log-personel-options",
                    "Patrol GPS Log-main-sort_field",
                ],
            ],
        ],
    },
    {
        # The Visit Approver role, needed for the Appointment visitor-review
        # workflow below (Approve/Reject/Redirect/Reschedule) - the real
        # role name used on actual Kaitet production, not an invented one.
        # Filtered by name, not swept up by `dt`, for the same reason every
        # other role already assigned in this system (Gate Guard, Security
        # Head) is never fixture-tracked wholesale — a `dt`-wide Role export
        # would ship every role on the site, including ones owned by HR/ERPNext.
        "dt": "Role",
        "filters": [
            ["name", "in", ["Visit Approver", "Secretary", "CCTV Operator", "CCTV Agent", "Pipeline Tracer"]],
        ],
    },
    {
        # The Appointment visitor-review Workflow, mirroring the real,
        # already-working "Visitor Gate Management" workflow on the actual
        # Kaitet production site (kaitet-group.upande.com) - verified by
        # direct authenticated fetch against that site's own Workflow/
        # Workflow Transition/Notification/Server Script/Role/DocPerm
        # records, not guessed. Before this existed here, Desk showed zero
        # workflow action buttons to anyone (Administrator included) despite
        # "Appointment Gate Workflow Actions" (the Client Script above)
        # having full before_workflow_action handlers for Approve/Reject/
        # Redirect/Reschedule/Confirm Check In/Confirm Check Out - a real
        # Workflow document defining those as actual transitions never
        # existed, so the handlers could never fire for anyone. Workflow
        # Transition and Workflow Document State are child tables of
        # Workflow and export automatically with it.
        #
        # One real, single role - "Visit Approver" - handles both the
        # Secretary-review and Host-review stages on real production, not
        # two separate roles. A guard can route a visit either through
        # Secretary review first, or straight to the host ("Notify Host"
        # from Open), so this isn't a rigid mandatory hierarchy - either
        # path is available every time.
        "dt": "Workflow",
        "filters": [
            ["name", "in", ["Appointment Visitor Review"]],
        ],
    },
    {
        # Workflow State is a separate, global master doctype (shared by
        # every Workflow on the site, not owned by any one app) that the
        # Workflow above references its 12 states by name against. Missing
        # this fixture was the real root cause of a live bug: Customize
        # Form on Appointment threw "Workflow state not found" on a freshly
        # redeployed site, and the Appointment list view itself 404'd in
        # Desk - both came from these state names never actually existing
        # as real Workflow State records there, only the Workflow document
        # itself (which was fixture-tracked). Filtered by name, not
        # dt-wide, for the same reason as every other shared/global
        # doctype in this list - a dt-wide export would ship every other
        # app's workflow states too.
        "dt": "Workflow State",
        "filters": [
            [
                "name",
                "in",
                [
                    "Open",
                    "Pending Secretary Review",
                    "Pending Host Review",
                    "Approved by Secretary",
                    "Rescheduled by Secretary",
                    "Redirected to Another Host",
                    "Rejected by Secretary",
                    "Approved by Host",
                    "Rescheduled by Host",
                    "Rejected by Host",
                    "Visitor Checked Out",
                    "Visitor Checked In",
                ],
            ],
        ],
    },
    {
        # Workflow Action Master - same story as Workflow State above, a
        # separate global master doctype the Workflow's transitions
        # reference by name. Also confirmed missing on krv16 (empty
        # result), same root cause.
        "dt": "Workflow Action Master",
        "filters": [
            [
                "name",
                "in",
                [
                    "Approve Visit",
                    "Reject Visit",
                    "Redirect to Another Host",
                    "Reschedule",
                    "Confirm Check In",
                    "Confirm Check Out",
                    "Approve on Behalf of Host",
                    "Forward to Host",
                    "Notify Host",
                ],
            ],
        ],
    },
    # Secretary / Visit Approver permission rules are NOT fixtures: a
    # Custom DocPerm fixture hides a doctype's standard permissions on import.
    # They are added on migrate by role_permissions.apply.
    {
        # Mirrors real production's 6 "Value Change"-triggered notifications
        # ... no: real production actually uses 3 "New"-event Notification
        # records (verified by direct fetch, not the earlier wrong guess) -
        # host/gate alerts fire once, when a new Appointment is created with
        # a host already set, not on every later workflow_state change.
        "dt": "Notification",
        "filters": [
            [
                "name",
                "in",
                [
                    # "Visitor at Reception - Host & Secretary SMS" is no longer
                    # shipped: each site keeps its own (switched on, recipients
                    # and condition), which a migrate used to reset.
                    # One alert for every company, branded per company from
                    # Security Ops Settings (api/email_branding.py). The old
                    # per-company copies are switched off by
                    # patches/brand_security_emails.py.
                    "Visitor at Reception - Host Alert",
                    "Staff Vehicle Sticker Approved - Employee Email",
                ],
            ],
        ],
    },
    # The "Visitor at Reception - Host Alert (WhatsApp)" WhatsApp Notification
    # is NOT listed here: listing it made frappe_whatsapp a hard requirement
    # (the import fails on sites without its table). It lives in
    # optional_fixtures/ and is imported only where that app is installed -
    # see optional_fixtures.py, run from after_install / after_migrate below.
]

