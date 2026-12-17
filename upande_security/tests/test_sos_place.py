import unittest
import json
from unittest.mock import patch

import frappe

from upande_security.api import sos_place as sp


def square(lng, lat, d=0.001):
	ring = [[lng, lat], [lng + d, lat], [lng + d, lat + d], [lng, lat + d], [lng, lat]]
	return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}}]})


SHAPES = {
	"Farm Map Feature": [
		frappe._dict(name="MF-1", feature_name="Block 1", feature_type="Other", farm="Saboti", colour="", location=square(34.0, 1.0)),
		frappe._dict(name="MF-2", feature_name="Store", feature_type="Store", farm="Saboti", colour="", location=square(34.0015, 1.0, 0.0002)),
		frappe._dict(name="MF-3", feature_name="Section A", feature_type="Other", farm="Saboti", colour="", location=square(33.999, 0.999, 0.003)),
	],
	"Farm": [frappe._dict(name="Saboti", location=square(33.99, 0.99, 0.03))],
	"Security Checkpoint": [
		frappe._dict(name="CP-1", checkpoint_name="Pump House", farm="Saboti", latitude=1.0005, longitude=34.0007, location_hint=""),
	],
}


class TestDescribePlace(unittest.TestCase):
	def setUp(self):
		self.p = [
			patch.object(sp.frappe, "get_all", side_effect=lambda dt, **k: SHAPES[dt]),
			patch.object(sp.frappe, "cache"),
		]
		for x in self.p:
			x.start()
		sp.frappe.cache.return_value.get_value.return_value = None

	def tearDown(self):
		for x in self.p:
			x.stop()

	def test_inside_block_smallest_first(self):
		r = sp.describe_place(1.0004, 34.0004)
		self.assertEqual(r["farm"], "Saboti")
		self.assertEqual([i["name"] for i in r["inside"]], ["Block 1", "Section A"])
		self.assertTrue(r["text"].startswith("Inside Block 1 (Saboti)."))
		self.assertIn("Pump House checkpoint", r["text"])

	def test_near_feature_with_direction(self):
		r = sp.describe_place(1.0001, 34.0013)  # just W of the store, E of Block 1
		names = [n["name"] for n in r["nearby"]]
		self.assertIn("Store", names)
		store = next(n for n in r["nearby"] if n["name"] == "Store")
		self.assertEqual(store["direction"], "W")
		self.assertTrue(any(s["name"] == "Block 1" for s in r["shapes"]))

	def test_outside_farm(self):
		r = sp.describe_place(0.5, 35.0)
		self.assertIsNone(r["farm"])
		self.assertEqual(r["text"], "Outside any mapped farm.")
		self.assertEqual(r["shapes"], [])


class TestRespond(unittest.TestCase):
	@patch.object(sp, "now_datetime", return_value="2026-12-17 12:00:00")
	@patch.object(sp, "_tell_heads")
	@patch.object(sp, "_victim", return_value=None)
	@patch.object(sp.frappe, "get_doc")
	@patch.object(sp.frappe, "cache")
	@patch.object(sp.frappe.db, "get_value", return_value="Brian K")
	@patch.object(sp.frappe.db, "exists", return_value=True)
	def test_responding_then_arrived(self, _ex, _gv, cache, get_doc, _v, tell, _now):
		store = {}
		cache.return_value.get_value.side_effect = lambda k: store.get(k)
		cache.return_value.set_value.side_effect = lambda k, v, **kw: store.__setitem__(k, v)
		r = sp.respond_to_sos("INC-1", "Responding", 1.0, 34.0, sos_latitude=1.0009, sos_longitude=34.0)
		self.assertEqual(r["distance_m"], 99)
		self.assertEqual(tell.call_count, 1)
		self.assertIn("is responding (99 m away)", tell.call_args[0][1])
		sp.respond_to_sos("INC-1", "Responding", 1.0, 34.0)  # same status: no second alert
		self.assertEqual(tell.call_count, 1)
		sp.respond_to_sos("INC-1", "Arrived")
		self.assertEqual(tell.call_count, 2)
		self.assertEqual(len(store["sos_responders:INC-1"]), 1)

	@patch.object(sp.frappe.db, "exists", return_value=True)
	def test_bad_status(self, _ex):
		with self.assertRaises(frappe.ValidationError):
			sp.respond_to_sos("INC-1", "Running")
