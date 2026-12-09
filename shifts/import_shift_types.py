#!/usr/bin/env python3
"""
Create or update Shift Types (with GroPunch break slots) from a JSON export. Dry run by default.

    cd /home/frappe/<bench>/sites
    ../env/bin/python ~/frappe_scripts/shifts/import_shift_types.py --site <site> \
        --file ~/frappe_scripts/shifts/thenianantham_shift_types.json --process-after 2026-12-10           # dry run
    ... add --apply to write

Safety rules built in:
  * last_sync_of_checkin is never imported, and is cleared; HRMS then starts from --process-after
    (required): so attendance is NOT created for old dates.
  * a Holiday List that does not exist on this site is dropped (reported), never created.
  * existing shifts are updated in place by name; nothing is deleted.
  * needs the GroPunch app on the site (the break fields); without it, only the plain shift is written
    and the break rows are reported as skipped.
"""
import argparse
import json
import sys

import frappe


def main():
	ap = argparse.ArgumentParser()
	ap.add_argument("--site", required=True)
	ap.add_argument("--file", required=True)
	ap.add_argument("--process-after", required=True, help="YYYY-MM-DD: attendance is created from this date on")
	ap.add_argument("--apply", action="store_true")
	a = ap.parse_args()

	shifts = json.load(open(a.file))
	frappe.init(site=a.site)
	frappe.connect()
	frappe.set_user("Administrator")

	meta = frappe.get_meta("Shift Type")
	has_breaks = bool(meta.get_field("gp_break_slots"))
	print(f"Site: {a.site} | shifts in file: {len(shifts)} | break fields (GroPunch): {'yes' if has_breaks else 'NO'}")

	for s in shifts:
		name = s["name"]
		data = {k: v for k, v in s.items() if k != "name"}
		breaks = data.pop("gp_break_slots", [])
		data.pop("last_sync_of_checkin", None)
		data["process_attendance_after"] = a.process_after
		hl = data.get("holiday_list")
		if hl and not frappe.db.exists("Holiday List", hl):
			print(f"  {name}: Holiday List {hl!r} not on this site -> dropped (set it later)")
			data.pop("holiday_list")
		if breaks and not has_breaks:
			print(f"  {name}: {len(breaks)} break rows SKIPPED (GroPunch not installed)")
			breaks = []

		exists = frappe.db.exists("Shift Type", name)
		print(f"  {name}: {'UPDATE' if exists else 'CREATE'}  auto_attendance={data.get('enable_auto_attendance')}  breaks={len(breaks)}")
		if not a.apply:
			continue
		doc = frappe.get_doc("Shift Type", name) if exists else frappe.new_doc("Shift Type")
		doc.name = name
		doc.update(data)
		doc.last_sync_of_checkin = None
		if has_breaks:
			doc.set("gp_break_slots", [])
			for b in breaks:
				doc.append("gp_break_slots", b)
		doc.flags.ignore_permissions = True
		(doc.save if exists else doc.insert)()
		frappe.db.commit()

	print("\nDONE." if a.apply else "\nDRY RUN - nothing changed. Add --apply to write.")


if __name__ == "__main__":
	main()
