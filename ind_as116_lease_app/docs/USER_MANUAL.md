# User manual (Phase 1)

The application is a Windows desktop program. It works fully offline; no browser or server is needed.
All data is stored in one local SQLite file:

`%LOCALAPPDATA%\IndAS116LeaseApp\lease_accounting.sqlite` (backups are in the `backups` sub-folder)

## First start

1. Start **IndAS116LeaseApp.exe**, or run `python main.py` from source.
2. If the database is empty, either:
   * go to **Settings → Load sample (demo) data** to load the 8 demonstration leases, or
   * add leases in **Lease Master**, or import them from the Excel template.

## Screens

| Section | What you do there |
|---|---|
| Dashboard | Portfolio KPIs for any month and entity: active, new, modified, expired and terminated leases; pending approvals; ROU and restoration provision; liability (current / non-current); deposits; depreciation, interest and rentals for the month and year to date; GL reconciliation differences; 12-month trend chart; upcoming expiries, escalations and pending deposit refunds |
| Lease Master | Add, edit, delete, search and import leases. The bottom panel shows the initial liability and ROU of the selected lease |
| Rent Escalation | Percentage and absolute escalation rules. The bottom panel shows the expanded rent steps (existing rent, revised rent, next escalation date). Mid-month escalation dates are pro-rated by days |
| Rent-Free Periods | Rent-free (or part-waiver %) periods anywhere in the lease. Not a modification. The bottom panel shows the payments affected |
| Payment Schedule | The generated schedule per lease. Export it, download the actual-payments template, and upload actual payment date and amount to see the status (Paid, Partially paid, Overdue) |
| Lease Calculations | Lease-wise workings: summary, initial PV table, liability, ROU, deposit and restoration-provision schedules, **version comparison** (original vs every modified version), events. Export to Excel (includes live PV formulas) or export consolidated schedules |
| Modifications | The modification register with **Approve / Reject / Withdraw approval**. The bottom panel previews the impact before approval and shows the approved result after |
| Terminations | Full and partial terminations with the same approval buttons. A full termination can settle the deposit refund, forfeiture and restoration provision in one entry |
| Security Deposits | Tab 1: original and additional deposits, refunds and forfeitures (bottom panel: tranche-wise fair-value working). Tab 2: **Security Deposit Master** - summary per lease as at any month, and the deposit calculation report (Excel) |
| Monthly Accounting | Select a month and year, click **Generate monthly entries**, filter by lease, entity, location, journal type and status, then view the lines, the account-wise summary and the opening/closing balances. **Approve**, **Mark as posted**, **Export Excel / ERP** |
| Month-End Closure | The 14-step checklist for a month: run checks, acknowledge warnings, close, reopen (with approval). Shows the closing / reopening history and archived journal versions |
| GL Reconciliation | Upload GL balances, compare with the schedules (schedule balance, GL balance, difference), record the reason and resolution status, export |
| Reports | **Ind AS 116 disclosures** for any period and entity - preview on screen, export to Excel or PDF; consolidated schedules; master-data export |
| Settings | Accounting conventions, deposit rate, backup options, journal account mapping, sample data, all templates |
| Backup and Restore | Back up now, restore, export all data, and the audit trail (user, time, previous and revised values, reason) |

## Generating April 2027 journals (demonstration)

1. **Monthly Accounting** → Month = April, Year = 2027 → **Generate monthly entries**.
2. 88 lines and 36 vouchers are created as **Draft**. The total debit equals the total credit (the
   footer shows *BALANCED ✔*).
3. Use the filters or tabs to review the lines, the consolidated account-wise summary and the
   opening/closing balances of the liability, ROU and deposits.
4. **Approve**, then **Mark as posted**. Once a batch is approved, generating that month again is
   blocked, so duplicate journals cannot be created.
5. **Export Excel / ERP** creates a workbook with these sheets: *Journal lines*, *ERP upload*,
   *Account summary*, *By journal type* and *Lease balances*.

To correct inputs after a Draft has been generated, change the records and click **Regenerate draft**.

## Excel import

1. Download a template (each register has a **Download template** button, or use **Settings →
   Download all Excel templates**).
2. Fill the **Data** sheet. Red headers are mandatory, and the *Instructions* sheet explains every
   column. The *Example* sheet shows filled rows.
3. Click **Import Excel**. Every row is validated first: mandatory fields, duplicate IDs, dates,
   numbers, allowed values, whether the lease exists, and escalation consistency.
   **If any row fails, nothing is imported**, and an error report (`<file>_ERRORS.xlsx`, listing the
   row, key and error) is saved next to the file.

## Approving a modification or termination

1. Add the record (status *Draft*). Select it: the bottom panel shows the accounting impact if approved.
2. Click **Approve**, check the impact, enter the approver and - if the liability impact exceeds the
   approval threshold in Settings - the approval reference (CFO / Board). The record is now in the
   accounts and locked.
3. To change an approved record, click **Withdraw approval** (reason required). This is blocked once
   journals from its effective month have been approved or posted.

## Month-end closure (Phase 3)

1. **Month-End Closure** → choose the month → **Run checks** (steps 2–8: validates the lease master,
   escalations and payment schedules, lists deposits, modifications and terminations, and records a
   calculation run of the monthly schedules).
2. **Monthly Accounting** → **Generate monthly entries** (step 9).
3. **GL Reconciliation** → **Download GL upload template**, fill in the GL closing balances, then
   **Upload GL balances** (step 10). Balance-sheet accounts: month-end balance. P&L accounts:
   financial-year-to-date. Debit +, credit −. A sample file is in
   `sample_data/GL_Balances_April_2027_sample.xlsx` (it has two deliberate differences).
4. For every difference above the tolerance (Settings), select it → **Explain / resolve difference**
   → status *Explained* or *Resolved* with the reason (step 11).
5. **Monthly Accounting** → **Approve** (step 12) → **Export Excel / ERP** of all lines (step 13).
6. Back on **Month-End Closure**: any step showing *Warning* must be selected and
   **Acknowledged** with a remark. When steps 1–13 are green, click **Close the month** (step 14).
   Months are closed in order.

**After closing**, the month is locked: its journals cannot be regenerated or re-approved, and any
record dated in a closed month (escalation, rent-free period, deposit, modification, termination,
GL balance) cannot be added, changed, deleted or approved. On the lease master only non-accounting
fields (address, landlord, remarks, status…) can still be edited. Settings that change the
calculations (time / rate basis, deposit rate) are locked too. Records dated after the closed
months can be entered normally.

**Reopening** (latest closed month only): **Reopen month** → approver name, approval reference and
reason are mandatory. The closed journals are archived as a numbered version (never overwritten),
and the month must be regenerated, approved, exported and closed again. Every close / reopen is
logged with user, time, approver, reference and reason.

## Ind AS 116 disclosures (Phase 4)

**Reports** → choose *From* / *To* month (or **Current financial year**) and the entity → **Preview**.
The tabs show: internal checks, portfolio summary, ROU movement by class, lease liability movement
(current / non-current), maturity analysis (undiscounted), amounts in profit or loss, cash flows,
additions with weighted average IBR, modifications and terminations, security deposits,
restoration provision, and the lease register. **Export Excel** or **Export PDF** produces the same
pack. Every movement table is checked to roll forward; a failed check is shown in red.

## Controls

* Editing a record requires a **reason**. Previous and revised values are kept in the audit log.
* Deleting asks for confirmation and a reason. A lease with approved or posted journals cannot be
  deleted.
* Approved and posted journal batches are never overwritten.
* Every journal generation is logged as a calculation run, with the settings used.

## Backup and restore

* **Automatic:** one backup a day when the application starts (the last 30 are kept; this is
  configurable).
* **Manual:** go to *Backup and Restore* → **Backup now**.
* **Restore:** select a backup → **Restore selected backup** (or *Restore from file...*). The current
  database is backed up automatically before every restore.
* To move to another PC, copy `lease_accounting.sqlite` (or any backup file), then use *Restore from
  file...*.
