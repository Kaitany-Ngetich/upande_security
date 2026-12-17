"""A guard or head linked to no Employee / Security Guard record still has a
farm when their login is restricted to one Farm by User Permission."""

import unittest
from unittest.mock import patch

from upande_security.api import gate_vehicle as gv


def _resolve(perms, chosen=None, linked_only=False):
	def get_all(doctype, filters=None, pluck=None, **kw):
		assert doctype == "User Permission" and filters["allow"] == "Farm"
		return list(perms)

	with patch("upande_security.api.gate_movement.guard_post", return_value=(None, None)), \
		patch.object(gv.frappe.db, "get_value", return_value=None), \
		patch.object(gv.frappe, "get_all", side_effect=get_all), \
		patch("upande_security.api.gate_movement.requested_farm", return_value=chosen):
		return gv._resolve_checking_farm("head@example.com", linked_only=linked_only)


class TestPermittedFarm(unittest.TestCase):
	def test_single_farm_permission_is_their_farm(self):
		self.assertEqual(_resolve(["Endebess"]), "Endebess")
		self.assertEqual(_resolve(["Endebess"], linked_only=True), "Endebess")

	def test_duplicate_rows_still_one_farm(self):
		self.assertEqual(_resolve(["Endebess", "Endebess"], linked_only=True), "Endebess")

	def test_several_farms_fall_back_to_the_chosen_one(self):
		self.assertEqual(_resolve(["Endebess", "Vale"], chosen="Vale"), "Vale")
		self.assertIsNone(_resolve(["Endebess", "Vale"], linked_only=True))

	def test_no_permission_uses_the_chosen_farm(self):
		self.assertEqual(_resolve([], chosen="Lokitela"), "Lokitela")
		self.assertIsNone(_resolve([], linked_only=True))

	def test_linked_record_wins_over_permission(self):
		with patch("upande_security.api.gate_movement.guard_post", return_value=("Saboti", "Main Gate")):
			self.assertEqual(gv._resolve_checking_farm("g@example.com"), "Saboti")
