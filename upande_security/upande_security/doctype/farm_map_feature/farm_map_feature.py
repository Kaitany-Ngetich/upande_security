# Copyright (c) 2026, dev@upande.com and contributors
# For license information, please see license.txt

import json

import frappe
from frappe.model.document import Document


class FarmMapFeature(Document):
	def validate(self):
		self.feature_name = (self.feature_name or "").strip()
		if not _shapes(self.location):
			frappe.throw("Mark where it is on the map: drop a marker or draw its outline.")


def _shapes(location):
	"""The drawn features in a Geolocation value (GeoJSON FeatureCollection text)."""
	if not location:
		return []
	try:
		data = json.loads(location) if isinstance(location, str) else location
	except ValueError:
		return []
	feats = data.get("features") if isinstance(data, dict) else None
	return [f for f in feats or [] if isinstance(f, dict) and f.get("geometry")]
