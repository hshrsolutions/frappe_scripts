#!/usr/bin/env python3
"""
Create the Salary Components and one Salary Structure from a JSON export. Dry run by default.
Does NOT create Salary Structure Assignments (those hold each employee's own base pay).

    cd /home/frappe/<bench>/sites
    ../env/bin/python /opt/frappe_scripts/salary/import_salary_structure.py --site <site> \
        --file /opt/frappe_scripts/salary/thenianantham_salary_structure.json            # dry run
    ... add --apply to write

Rules built in:
  * existing Salary Components are NEVER changed (a difference is only reported); missing ones are created
  * an existing Salary Structure of the same name is left alone; a new one is inserted and SUBMITTED
  * the structure's company must exist on the site (use --company to map to a different name)
  * a letter head / payment account that does not exist on the site is dropped and reported
  * totals are recomputed by Frappe, not copied
"""
import argparse
import json
import sys

import frappe

ROW_DROP = {"total_earning", "total_deduction", "net_pay"}


def main():
	ap = argparse.ArgumentParser()
	ap.add_argument("--site", required=True)
	ap.add_argument("--file", required=True)
	ap.add_argument("--company", help="use this company instead of the one in the file")
	ap.add_argument("--apply", action="store_true")
	a = ap.parse_args()

	data = json.load(open(a.file))
	frappe.init(site=a.site)
	frappe.connect()
	frappe.set_user("Administrator")
	print(f"Site: {a.site}")

	# ---- components ----
	created = 0
	for c in data["components"]:
		name = c["name"]
		if frappe.db.exists("Salary Component", name):
			cur = frappe.db.get_value("Salary Component", name, ["type", "salary_component_abbr", "formula"], as_dict=True)
			diff = [k for k, v in (("type", c.get("type")), ("salary_component_abbr", c.get("salary_component_abbr")), ("formula", c.get("formula"))) if (cur.get(k) or None) != (v or None)]
			print(f"  component {name}: exists" + (f"  DIFFERS in {diff} (left unchanged)" if diff else ""))
			continue
		print(f"  component {name}: CREATE ({c.get('type')}, {c.get('salary_component_abbr')})")
		if a.apply:
			doc = frappe.new_doc("Salary Component")
			doc.update({k: v for k, v in c.items() if k not in ("accounts", "name")})
			doc.flags.ignore_permissions = True
			doc.insert()
			created += 1
	if a.apply:
		frappe.db.commit()

	# ---- structure ----
	s = dict(data["structure"])
	name = s.pop("name")
	for k in ROW_DROP:
		s.pop(k, None)
	company = a.company or s.get("company")
	if not frappe.db.exists("Company", company):
		print(f"\nSTOP: Company {company!r} does not exist on this site. Companies: {frappe.get_all('Company', pluck='name')}. Use --company.")
		sys.exit(1)
	s["company"] = company
	s["is_default"] = "No"
	for fld, dt in (("letter_head", "Letter Head"), ("payment_account", "Account")):
		if s.get(fld) and not frappe.db.exists(dt, s[fld]):
			print(f"  structure: {dt} {s[fld]!r} not on this site -> dropped")
			s.pop(fld)

	if frappe.db.exists("Salary Structure", name):
		print(f"\n  structure {name}: already exists -> left unchanged")
	else:
		rows = len(s.get("earnings", [])) + len(s.get("deductions", []))
		print(f"\n  structure {name}: CREATE + SUBMIT for {company} ({rows} rows)")
		if a.apply:
			doc = frappe.new_doc("Salary Structure")
			doc.name = name
			doc.update({k: v for k, v in s.items() if k not in ("earnings", "deductions")})
			for t in ("earnings", "deductions"):
				for r in s.get(t, []):
					doc.append(t, {k: v for k, v in r.items()})
			doc.flags.ignore_permissions = True
			doc.insert()
			doc.submit()
			frappe.db.commit()
			print(f"  submitted: earnings {doc.total_earning if hasattr(doc,'total_earning') else ''}")

	print("\nDONE." if a.apply else "\nDRY RUN - nothing changed. Add --apply to write.")


if __name__ == "__main__":
	main()
