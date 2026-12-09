# frappe_scripts

Maintenance scripts for Frappe/ERPNext/HRMS benches (GroHRMS). One folder per topic.
Every script must: default to a **dry run**, require an explicit `--apply`, and refuse to
change data without a fresh backup. No personal data, passwords or employee records in this repo (shift/break configuration JSON is fine).

| Script | What it does |
|---|---|
| `salary/import_salary_structure.py` | Create the 13 Salary Components and the `Monthly Salary` structure (`salary/thenianantham_salary_structure.json`); never changes existing components; does not create per-employee Salary Structure Assignments |
| `shifts/import_shift_types.py` | Create/update Shift Types with GroPunch break slots from a JSON export (`shifts/thenianantham_shift_types.json`); never imports last sync, requires `--process-after` |
| `employees/reset_employees.py` | Delete all Employees on one site and reset the Employee ID series to 0, before a clean bulk upload. Flags: `--include-linked`, `--include-submitted-attendance` (HR must confirm the data is not needed) |

## Use on a server

    git clone https://github.com/hshrsolutions/frappe_scripts.git ~/frappe_scripts   # first time
    git -C ~/frappe_scripts pull                                                     # later

Run scripts from the bench `sites/` directory with the bench's python:

    cd /home/frappe/<bench>/sites
    ../env/bin/python ~/frappe_scripts/employees/reset_employees.py --site <site>             # dry run
    ../env/bin/python ~/frappe_scripts/employees/reset_employees.py --site <site> --apply --type-site-name <site>

## Rules
- Production sites: read the dry-run output first, take a backup, run `--apply` only when told to.
- Add a row to the table above for every new script.
