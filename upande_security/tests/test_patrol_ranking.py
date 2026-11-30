# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

"""The Guard ranking's calendar periods and its score."""

import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe

from shapely.geometry import box

from upande_security.api import patrol_ranking as pr


def _stats(swept_m=0, metres=0.0, valid_scans=0):
	"""A guard whose swept ground is a strip `swept_m` metres wide by 100 m
	tall from x = 0, so two guards' strips overlap from the left edge."""
	s = pr._empty_stats("External Guard")
	if swept_m:
		s["sweeps"] = [box(0, 0, swept_m, 100)]
	s["metres"] = metres
	s["valid_scans"] = valid_scans
	return s


class TestResolvePeriod(unittest.TestCase):
	def resolve(self, period, today, **kw):
		with patch("frappe.utils.getdate", side_effect=lambda d=None: today if d is None else datetime.date.fromisoformat(str(d))):
			return pr.resolve_period(period, today=today, **kw)

	def test_today_and_yesterday(self):
		wed = datetime.date(2026, 11, 4)
		self.assertEqual(self.resolve("today", wed), (wed, wed))
		self.assertEqual(self.resolve("yesterday", wed), (datetime.date(2026, 11, 3),) * 2)

	def test_security_day_turns_at_the_day_start(self):
		with patch.object(pr, "day_start", return_value=datetime.time(6, 0)):
			self.assertEqual(pr.security_today(datetime.datetime(2026, 11, 5, 5, 59)), datetime.date(2026, 11, 4))
			self.assertEqual(pr.security_today(datetime.datetime(2026, 11, 5, 6, 0)), datetime.date(2026, 11, 5))

	def test_weeks_start_on_monday(self):
		wed = datetime.date(2026, 11, 4)
		self.assertEqual(self.resolve("this_week", wed), (datetime.date(2026, 11, 2), wed))
		self.assertEqual(
			self.resolve("last_week", wed), (datetime.date(2026, 10, 26), datetime.date(2026, 11, 1))
		)

	def test_months(self):
		day = datetime.date(2026, 3, 15)
		self.assertEqual(self.resolve("this_month", day), (datetime.date(2026, 3, 1), day))
		self.assertEqual(
			self.resolve("last_month", day), (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
		)

	def test_custom_is_put_in_order(self):
		day = datetime.date(2026, 3, 15)
		self.assertEqual(
			self.resolve("custom", day, from_date="2026-03-10", to_date="2026-03-01"),
			(datetime.date(2026, 3, 1), datetime.date(2026, 3, 10)),
		)


class TestRank(unittest.TestCase):
	def test_scores_against_the_best_on_the_farm(self):
		# Farm 10 000 m²; a swept 5 000 m², b 2 500 m² inside a's strip.
		guards = {"a": _stats(swept_m=50, metres=10000), "b": _stats(swept_m=25, metres=20000)}
		rows, weights, farm_cov, covered_m2 = pr._rank("F", guards, 10000)
		self.assertEqual(weights, pr.NO_SCAN_WEIGHTS)
		by = {r["guard"]: r for r in rows}
		# No incidents: everyone has full safety (0.2).
		# a: 0.5 * 1 + 0.3 * 0.5 + 0.2 = 0.85; b: 0.5 * 0.5 + 0.3 * 1 + 0.2 = 0.75
		self.assertEqual(by["a"]["score"], 85.0)
		self.assertEqual(by["b"]["score"], 75.0)
		self.assertEqual([r["guard"] for r in rows], ["a", "b"])
		self.assertEqual(by["a"]["coverage_pct"], 50.0)
		self.assertEqual(by["a"]["area_ha"], 0.5)
		self.assertEqual(by["b"]["area_ha"], 0.25)
		# b's strip lies inside a's: the farm as a whole swept 5 000 m² once.
		self.assertEqual(farm_cov, 50.0)
		self.assertEqual(covered_m2, 5000)

	def test_scans_count_when_the_farm_has_any(self):
		guards = {"a": _stats(swept_m=10, metres=1000, valid_scans=4), "b": _stats(swept_m=10, metres=1000)}
		rows, weights, _, _ = pr._rank("F", guards, 20000)
		self.assertEqual(weights, pr.WEIGHTS)
		by = {r["guard"]: r for r in rows}
		self.assertEqual(by["a"]["score"], 100.0)
		# 0.4 + 0.25 + 0 scans + 0.2 safety
		self.assertEqual(by["b"]["score"], 85.0)

	def test_no_boundary_ranks_on_distance(self):
		guards = {"a": _stats(metres=3000), "b": _stats(metres=1500)}
		rows, weights, farm_cov, _ = pr._rank("F", guards, None)
		self.assertEqual(weights, pr.DISTANCE_ONLY)
		self.assertIsNone(farm_cov)
		self.assertEqual([(r["guard"], r["score"], r["coverage_pct"]) for r in rows], [("a", 100.0, None), ("b", 60.0, None)])


def _inc(nature, severity="Medium"):
	return {"name": "INC-" + nature, "nature": nature, "severity": severity, "at": "2026-11-01 10:00:00",
		"scored": nature not in pr.UNSCORED_INCIDENT_TYPES}


class TestSafety(unittest.TestCase):
	def rank(self, inc_a, inc_b):
		guards = {"a": _stats(swept_m=10, metres=1000), "b": _stats(swept_m=10, metres=1000)}
		rows, weights, _, _ = pr._rank("F", guards, 20000, {("F", "a"): inc_a, ("F", "b"): inc_b})
		self.assertEqual(weights, pr.NO_SCAN_WEIGHTS)
		return {r["guard"]: r["score"] for r in rows}

	def test_incidents_on_shift_lower_the_score(self):
		by = self.rank({"shifts": 3, "incidents": []}, {"shifts": 4, "incidents": [_inc("Theft"), _inc("Intrusion")]})
		self.assertEqual(by, {"a": 100.0, "b": 80.0})

	def test_unscored_types_are_ignored(self):
		unscored = [_inc(t) for t in pr.UNSCORED_INCIDENT_TYPES]
		by = self.rank({"shifts": 3, "incidents": []}, {"shifts": 3, "incidents": unscored})
		self.assertEqual(by, {"a": 100.0, "b": 100.0})

	def test_rate_is_per_shift(self):
		# a: 1 in 10 shifts (0.1), b: 1 in 2 (0.5, the farm's worst).
		by = self.rank({"shifts": 10, "incidents": [_inc("Theft")]}, {"shifts": 2, "incidents": [_inc("Theft")]})
		# a: 0.5 + 0.3 + 0.2 * (1 - 0.1 / 0.5) = 0.96; b: 0.8
		self.assertEqual(by, {"a": 96.0, "b": 80.0})


class TestDayStart(unittest.TestCase):
	def day_start(self, stored):
		db = MagicMock()
		db.get_single_value.return_value = stored
		with patch.object(frappe.local, "db", db, create=True):
			return pr.day_start()

	def test_midnight_is_honoured(self):
		# A Time field holding 00:00 comes back as timedelta(0), which is falsy.
		self.assertEqual(self.day_start(datetime.timedelta(0)), datetime.time(0, 0))

	def test_unset_falls_back_to_six(self):
		self.assertEqual(self.day_start(None), pr.DEFAULT_DAY_START)
		self.assertEqual(self.day_start(datetime.timedelta(hours=7)), datetime.time(7, 0))


class _Cache(dict):
	def get_value(self, key):
		return self.get(key)

	def set_value(self, key, value, expires_in_sec=None):
		self[key] = value


class TestWindowCache(unittest.TestCase):
	"""Whole days and the part days at a period's ends are both worked out
	once, then read from the cache."""

	def test_part_days_are_cached(self):
		ctx = {"config": "c", "geos": [], "boundary_on": True, "offset": 100}
		calls = []

		def guard_stats(geos, start, end, boundary_on, offset=None):
			calls.append((start, end))
			s = pr._empty_stats("External Guard")
			s["points"] = 1
			return {("Farm A", "G1"): s}

		start = datetime.datetime(2026, 11, 20, 6, 0)
		end = datetime.datetime(2026, 11, 23, 6, 0)
		with patch("frappe.cache", _Cache(), create=True), \
				patch("frappe.utils.getdate", side_effect=lambda d=None: datetime.date(2026, 11, 30) if d is None else datetime.date.fromisoformat(str(d)[:10])), \
				patch.object(pr, "_guard_stats", side_effect=guard_stats):
			first = pr._window_stats(ctx, start, end, {"Farm A"})
			second = pr._window_stats(ctx, start, end, {"Farm A"})
		# 20th 06:00-24:00, 21st and 22nd whole, 23rd 00:00-06:00
		self.assertEqual(calls, [
			("2026-11-20 06:00:00", "2026-11-20 23:59:59"),
			("2026-11-21 00:00:00", "2026-11-21 23:59:59"),
			("2026-11-22 00:00:00", "2026-11-22 23:59:59"),
			("2026-11-23 00:00:00", "2026-11-23 05:59:59"),
		])
		self.assertEqual(first[("Farm A", "G1")]["points"], 4)
		self.assertEqual(second[("Farm A", "G1")]["points"], 4)


class TestPointSource(unittest.TestCase):
	def test_each_boundary_is_parsed_once(self):
		geos = [
			{"farm": f, "area": n + 1, "on": {"wkt": "POLYGON((0 0,1 0,1 1,0 0))", "bbox": [0, 0, 1, 1]}}
			for n, f in enumerate(["Farm A", "Farm B"])
		]
		with patch.object(pr, "_force_index", return_value=""):
			sql = pr._point_source(geos, True, {})
		self.assertEqual(sql.count("st_geomfromtext"), 2)
		self.assertIn("cross join (select st_geomfromtext(%(wkt_0)s) as b0, st_geomfromtext(%(wkt_1)s) as b1) fb", sql)
		self.assertIn("st_contains(fb.b0,", sql)
