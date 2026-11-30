// Copyright (c) 2026, dev@upande.com and contributors
// For license information, please see license.txt

frappe.ui.form.on("Farm Map Feature", {
	farm(frm) {
		// Centre the drawing map on the farm so the feature is easy to place.
		if (!frm.doc.farm || !frm.fields_dict.location) return;
		frappe.call({
			method: "upande_security.api.map_features.farm_centre",
			args: { farm: frm.doc.farm },
		}).then((r) => {
			const c = r.message;
			const map = frm.fields_dict.location.map;
			if (c && map) map.setView([c.lat, c.lng], c.zoom || 16);
		});
	},
	onload_post_render(frm) {
		if (frm.is_new() && frm.doc.farm) frm.trigger("farm");
	},
});
