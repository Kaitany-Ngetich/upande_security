"""Re-credit Patrol GPS Logs to the guard who started each patrol.

Until submit_patrol_points read the owner from the patrol tag, every point was
credited to whoever was logged in when it uploaded. A guard who patrolled
offline and handed the shared phone over had the whole backlog credited to the
next guard's login. The tag the guard app writes names the login that started
the patrol (PAT-<email>-YYYYMMDD-HHMMSSmmm / DUTY-<email>-YYYYMMDD), so the
right guard can be worked out for every point already stored.

The patch only queues the work: the table holds millions of rows, and walking
it day by day (captured_at is indexed, patrol is not) must not hold up a
deploy's migrate. To check first, from a bench console:

	from upande_security.patches.recredit_patrol_points import recredit
	recredit(dry_run=True)
"""

import frappe

JOB_ID = "upande_security:recredit_patrol_points"


def execute():
	frappe.enqueue(
		"upande_security.patches.recredit_patrol_points.recredit",
		queue="long",
		timeout=6 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=True,
		dry_run=False,
	)


def recredit(dry_run=True, since=None, until=None):
	"""Walk Patrol GPS Log one captured_at day at a time and move every point
	whose patrol tag names another login to that login's guard. A tag naming
	no known user is left as it is. The farm is kept: it was the post the
	phone was at. Returns {"days", "patrols", "points", "to_no_guard"}."""
	from upande_security.api.security_api import _patrol_guard_identity, _patrol_owner_user

	first, last = frappe.db.sql(
		"select min(date(captured_at)), max(date(captured_at)) from `tabPatrol GPS Log`"
	)[0]
	if not first:
		return {"days": 0, "patrols": 0, "points": 0, "to_no_guard": 0}
	day = frappe.utils.getdate(since) if since else frappe.utils.getdate(first)
	last = min(frappe.utils.getdate(until), frappe.utils.getdate(last)) if until else frappe.utils.getdate(last)

	owners, identities = {}, {}
	summary = {"days": 0, "patrols": 0, "points": 0, "to_no_guard": 0}
	changed_days = []
	while day <= last:
		start, end = f"{day} 00:00:00", f"{frappe.utils.add_days(day, 1)} 00:00:00"
		groups = frappe.db.sql(
			"""select patrol, coalesce(internal_guard, ''), coalesce(external_guard, ''), count(*)
			from `tabPatrol GPS Log`
			where captured_at >= %s and captured_at < %s and (patrol like 'PAT-%%' or patrol like 'DUTY-%%')
			group by patrol, internal_guard, external_guard""",
			(start, end),
		)
		day_points = 0
		for patrol, internal, external, n in groups:
			if patrol not in owners:
				owners[patrol] = _patrol_owner_user(patrol)
			owner = owners[patrol]
			if not owner:
				continue
			if owner not in identities:
				identities[owner] = _patrol_guard_identity(owner)
			kind, guard, _farm = identities[owner]
			want = (guard, "") if kind == "Employee" else ("", guard) if kind == "Security Guard" else ("", "")
			if (internal, external) == want:
				continue
			summary["patrols"] += 1
			summary["points"] += n
			day_points += n
			if not kind:
				summary["to_no_guard"] += n
			if dry_run:
				continue
			frappe.db.sql(
				"""update `tabPatrol GPS Log`
				set personel = %s, internal_guard = %s, external_guard = %s
				where captured_at >= %s and captured_at < %s and patrol = %s
					and coalesce(internal_guard, '') = %s and coalesce(external_guard, '') = %s""",
				(
					{"Employee": "Internal Guard", "Security Guard": "External Guard"}.get(kind),
					want[0] or None,
					want[1] or None,
					start,
					end,
					patrol,
					internal,
					external,
				),
			)
		if day_points:
			summary["days"] += 1
			changed_days.append(day)
		if not dry_run:
			frappe.db.commit()
		day = frappe.utils.add_days(day, 1)

	if not dry_run:
		# Patrol rankings and reports are cached per day (up to 31 days for a
		# settled one); a day whose points moved must be worked out again.
		for d in changed_days:
			frappe.cache.delete_keys(f"upande_security:ranking_day:*:{d}")
			frappe.cache.delete_keys(f"upande_security:patrol_report_day:*:{d}")
	frappe.logger("upande_security").info(f"recredit_patrol_points dry_run={dry_run}: {summary}")
	return summary
