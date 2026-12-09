#!/usr/bin/env python3
"""
Clear ALL Employees on one site and reset the Employee ID series to 0,
so a fresh bulk upload starts again at ...00001.

SAFE BY DEFAULT: without --apply it only reports what it WOULD do.

Run on the bench server as the bench user:

    cd /home/frappe/thenianantham-bench/sites
    ../env/bin/python /path/reset_employees.py --site thenianantham.grohrms.cloud            # dry run
    ../env/bin/python /path/reset_employees.py --site thenianantham.grohrms.cloud --apply \
        --type-site-name thenianantham.grohrms.cloud                                         # real run

Rules it enforces:
  * a database backup newer than 60 minutes must exist (sites/<site>/private/backups/*.sql.gz)
  * it refuses if any SUBMITTED document (Salary Slip, Payroll, Expense Claim ...) links to an employee
  * draft/plain links (Attendance, Employee Checkin, Shift Assignment ...) block it unless --include-linked
  * it never deletes Users, Shift Types, Branches, Departments or Designations
"""
import argparse
import glob
import os
import sys
import time

import frappe


def die(msg):
	print("\nSTOP: " + msg)
	sys.exit(1)


def recent_backup(site):
	files = glob.glob(os.path.join(os.getcwd(), site, "private", "backups", "*.sql.gz"))
	if not files:
		return None
	newest = max(files, key=os.path.getmtime)
	age_min = (time.time() - os.path.getmtime(newest)) / 60
	return newest, age_min


def linked_doctypes():
	"""Every (doctype, fieldname) that is a Link to Employee, standard + custom, single tables skipped."""
	out = set()
	for t in ("DocField", "Custom Field"):
		for r in frappe.get_all(t, filters={"fieldtype": "Link", "options": "Employee"}, fields=["parent" if t == "DocField" else "dt", "fieldname"]):
			dt = r.get("parent") or r.get("dt")
			if dt and dt != "Employee" and frappe.db.exists("DocType", dt):
				meta = frappe.get_meta(dt)
				if not meta.issingle and not meta.istable:
					out.add((dt, r["fieldname"]))
	return sorted(out)


def series_prefixes():
	"""Series keys used by Employee naming, so we reset the right counters."""
	meta = frappe.get_meta("Employee")
	autoname = (meta.autoname or "").strip()
	prefixes = set()
	if autoname.lower().startswith("naming_series:"):
		field = meta.get_field("naming_series")
		for opt in (field.options or "").split("\n") if field else []:
			opt = opt.strip()
			if opt:
				prefixes.add(opt.split("#")[0])  # "HR-EMP-.#####" -> "HR-EMP-."
	elif autoname.lower().startswith("format:"):
		fmt = autoname.split(":", 1)[-1]
		if "#" in fmt:
			prefixes.add(fmt.split("#")[0])
	# Frappe stores the counter under the prefix without the trailing dot, e.g. "HR-EMP-.#####" -> "HR-EMP-"
	return {p[:-1] if p.endswith(".") else p for p in prefixes}


def main():
	ap = argparse.ArgumentParser()
	ap.add_argument("--site", required=True)
	ap.add_argument("--apply", action="store_true", help="really delete (default is a dry run)")
	ap.add_argument("--include-linked", action="store_true", help="also delete non-submitted linked records")
	ap.add_argument("--type-site-name", default="", help="re-type the site name to confirm --apply")
	args = ap.parse_args()

	frappe.init(site=args.site)
	frappe.connect()
	frappe.set_user("Administrator")

	employees = frappe.get_all("Employee", pluck="name")
	print(f"Site: {args.site}\nEmployees found: {len(employees)}")
	if not employees:
		print("Nothing to delete.")
	links = linked_doctypes()

	# ---- what points at these employees ----
	blockers, soft = [], []
	for dt, fn in links:
		meta = frappe.get_meta(dt)
		rows = frappe.db.sql(f"select count(*), {'sum(docstatus=1)' if meta.is_submittable else '0'} from `tab{dt}` where `{fn}` in %s", (employees or ("",),))
		total, submitted = rows[0][0] or 0, int(rows[0][1] or 0)
		if total:
			(blockers if submitted else soft).append((dt, fn, total, submitted))
	print("\nLinked records:")
	for dt, fn, total, submitted in blockers + soft:
		print(f"  {dt}.{fn}: {total}" + (f"  ({submitted} SUBMITTED)" if submitted else ""))
	if not (blockers or soft):
		print("  none")

	prefixes = series_prefixes()
	print("\nEmployee series counters that will be set to 0:")
	counters = []
	for p in sorted(prefixes):
		cur = frappe.db.sql("select current from `tabSeries` where name=%s", (p,))
		counters.append((p, cur[0][0] if cur else None))
		print(f"  {p!r}: current={cur[0][0] if cur else 'not present'}")
	if not prefixes:
		print("  (none found - the Employee naming is not a series; nothing to reset)")

	if blockers:
		die("Submitted documents link to these employees (listed above). Deleting would break payroll/accounts.\n"
		    "Cancel/handle them first - this script will not do it.")
	if soft and not args.include_linked:
		die("Linked records exist (listed above). Re-run with --include-linked to delete them too, "
		    "or clear them yourself first.")

	if not args.apply:
		print("\nDRY RUN - nothing changed. Add --apply --type-site-name <site> to run for real.")
		return

	if args.type_site_name != args.site:
		die("--type-site-name must equal --site to confirm.")
	bk = recent_backup(args.site)
	if not bk or bk[1] > 60:
		die("No database backup from the last 60 minutes in sites/%s/private/backups/. Take one first." % args.site)
	print(f"\nBackup OK: {bk[0]} ({bk[1]:.0f} min old)")

	# ---- delete linked (non-submitted) first, then employees ----
	for dt, fn, total, _ in soft:
		names = frappe.get_all(dt, filters={fn: ["in", employees]}, pluck="name")
		for i, n in enumerate(names, 1):
			frappe.delete_doc(dt, n, force=1, ignore_permissions=True, delete_permanently=True)
			if i % 200 == 0:
				frappe.db.commit()
		frappe.db.commit()
		print(f"  deleted {len(names)} {dt}")

	failed = []
	for i, name in enumerate(employees, 1):
		try:
			frappe.delete_doc("Employee", name, force=1, ignore_permissions=True, delete_permanently=True)
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			failed.append((name, str(e)[:150]))
	print(f"  deleted {len(employees) - len(failed)} Employee(s)")
	for n, e in failed:
		print(f"  FAILED {n}: {e}")

	# ---- reset series ----
	for p, cur in counters:
		if cur is None:
			frappe.db.sql("insert into `tabSeries` (name, current) values (%s, 0)", (p,))
		else:
			frappe.db.sql("update `tabSeries` set current=0 where name=%s", (p,))
	frappe.db.commit()
	frappe.clear_cache()
	print("\nSeries reset to 0. Remaining employees:", frappe.db.count("Employee"))
	print("Next: bulk upload the new employees (include Attendance Device ID), then re-map any parked biometric punches.")


if __name__ == "__main__":
	main()
