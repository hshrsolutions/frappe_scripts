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
  * submitted Attendance is removed only with --include-submitted-attendance (cancel, then delete), together
    with --include-linked; every other submitted type still stops it
  * linked rows are deleted in a safe order (Punch, Checkin, Enrolment, Device User, Attendance), then the Employees
  * it does NOT touch the Biometric Device cursor (last_punch_time): the agent keeps reading NEW punches only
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
	ap.add_argument("--include-submitted-attendance", action="store_true",
	                help="also CANCEL + delete submitted Attendance (and nothing else that is submitted)")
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
	by_dt = {}
	for dt, fn in links:
		by_dt.setdefault(dt, []).append(fn)
	blockers, soft = [], []
	for dt, fns in by_dt.items():
		meta = frappe.get_meta(dt)
		cond = " or ".join(f"`{fn}` in %(emps)s" for fn in fns)
		sub = "sum(docstatus=1)" if meta.is_submittable else "0"
		total, submitted = frappe.db.sql(f"select count(*), {sub} from `tab{dt}` where {cond}", {"emps": employees or ("",)})[0]
		total, submitted = total or 0, int(submitted or 0)
		if not total:
			continue
		allowed = args.include_submitted_attendance and dt == "Attendance"
		(blockers if (submitted and not allowed) else soft).append((dt, fns, total, submitted))
	print("\nLinked records:")
	for dt, fns, total, submitted in blockers + soft:
		print(f"  {dt}.{'/'.join(fns)}: {total}" + (f"  ({submitted} SUBMITTED)" if submitted else ""))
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
		    "Cancel/handle them first - this script will not do it.\n"
		    "(Only submitted Attendance can be included, with --include-submitted-attendance.)")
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

	# ---- delete linked records first (order matters: Checkin links to Attendance, Punch to Checkin) ----
	order = ["Biometric Punch", "Employee Checkin", "Biometric Enrolment", "Biometric Device User", "Attendance"]
	soft.sort(key=lambda r: order.index(r[0]) if r[0] in order else len(order))
	for dt, fns, total, _ in soft:
		names = set()
		for fn in fns:
			names.update(frappe.get_all(dt, filters={fn: ["in", employees]}, pluck="name"))
		meta = frappe.get_meta(dt)
		for i, n in enumerate(sorted(names), 1):
			if meta.is_submittable and frappe.db.get_value(dt, n, "docstatus") == 1:
				doc = frappe.get_doc(dt, n)
				doc.flags.ignore_permissions = True
				doc.cancel()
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
