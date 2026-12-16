"""Phase 3 - GL reconciliation and month-end closure.

GL reconciliation
-----------------
GL balances are uploaded per month (Excel: month, entity, account code, balance).  Sign convention:
debit balances positive, credit balances negative.  Balance-sheet accounts are compared with the
schedule closing balance; P&L accounts with the financial-year-to-date (April to the month) total.

Month-end closure
-----------------
14 steps.  Steps 2-8 are automatic checks ("Run checks"); 9-13 follow from actions taken in the
application (generate, upload GL, review differences, approve, export).  A step with a warning must
be acknowledged with a remark.  Closing locks the month: journals cannot be regenerated and no record
dated in a closed period can be added, changed or deleted.  Reopening needs an approver, an approval
reference and a reason; the journals of the closed month are archived (never overwritten) first.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from .db.repository import ValidationError
from .engine.dates import add_months, month_end, month_start, ym
from decimal import Decimal

from .engine.decimal_utils import D, ZERO, r2
from .registers import REGISTERS

# (account key, label, type, schedule function) - Dr + / Cr -
RECON_ACCOUNTS = [
    ("ROU_GROSS", "ROU asset - gross block", "BS", lambda v: v["rou_gross_close"]),
    ("ROU_ACCDEP", "Accumulated depreciation - ROU", "BS", lambda v: -v["rou_accdep_close"]),
    ("LEASE_LIAB", "Lease liability", "BS", lambda v: -v["liab_close"]),
    ("SD_ASSET", "Security deposit asset (amortised cost)", "BS", lambda v: v["sd_close"]),
    ("RESTORATION_PROV", "Restoration provision", "BS", lambda v: -v["prov_close"]),
    ("INT_EXP", "Interest expense on lease liability (YTD)", "PL", lambda v: v["liab_interest"]),
    ("DEP_EXP", "Depreciation on ROU (YTD)", "PL", lambda v: v["rou_depreciation"]),
    ("SD_INT_INC", "Security deposit interest / unwinding (YTD)", "PL",
     lambda v: -(v["sd_unwinding"] + v["sd_contract_interest"])),
    ("RESTORATION_FIN_COST", "Restoration provision unwinding (YTD)", "PL", lambda v: v["prov_unwinding"]),
]

STEPS = [
    (1, "Select month"),
    (2, "Validate lease master"),
    (3, "Validate rent escalations"),
    (4, "Validate payment schedules"),
    (5, "Identify additional deposits"),
    (6, "Identify modifications"),
    (7, "Identify terminations"),
    (8, "Generate monthly schedules"),
    (9, "Generate journals"),
    (10, "Reconcile with GL"),
    (11, "Review differences"),
    (12, "Approve entries"),
    (13, "Export journals"),
    (14, "Close the month"),
]
RECON_STATUSES = ["Open", "Explained", "Resolved"]
DATA_TABLES = ("leases", "escalations", "rent_free_periods", "modifications", "terminations", "deposit_movements",
               "settings")


def fy_start(month: date) -> date:
    return date(month.year if month.month >= 4 else month.year - 1, 4, 1)


class MonthEnd:
    def __init__(self, svc):
        self.svc = svc
        self.db = svc.db

    # ================================================================== status helpers
    def status(self, month: date) -> str:
        rows = self.db.query("SELECT status FROM month_status WHERE month=?", (ym(month),))
        return rows[0]["status"] if rows else "Open"

    def latest_closed(self):
        end = self.svc.repo.latest_closed_end()
        return month_start(end) if end else None

    def _ensure_open(self, month: date, what: str):
        if self.status(month) == "Closed":
            raise ValidationError([f"{month:%B %Y} is closed - {what} is not allowed. Reopen the month first."])

    def _last_data_change(self) -> str:
        rows = self.db.query(f"SELECT MAX(ts) t FROM audit_log WHERE table_name IN "
                             f"({','.join('?' * len(DATA_TABLES))})", DATA_TABLES)
        return rows[0]["t"] or ""

    # ================================================================== GL balances
    def entities(self) -> list[str]:
        return sorted({r["entity"] for r in self.db.query("SELECT DISTINCT entity FROM leases") if r["entity"]})

    def import_gl(self, path, error_report_path=None):
        """Upload GL balances.  Rows for the same month + entity in the file replace earlier uploads.
        All-or-nothing; an error report is written when a row fails."""
        import pandas as pd
        from pathlib import Path
        from openpyxl import Workbook
        xl = pd.ExcelFile(path)
        sheet = "Data" if "Data" in xl.sheet_names else xl.sheet_names[0]
        df = pd.read_excel(xl, sheet_name=sheet, dtype=object)
        cols = {}
        for c in df.columns:
            k = str(c).replace("*", "").strip().lower()
            if k.startswith("month"):
                cols[c] = "month"
            elif k.startswith("entity"):
                cols[c] = "entity"
            elif k.startswith("account code"):
                cols[c] = "account_code"
            elif k.startswith("account name"):
                cols[c] = "account_name"
            elif k.startswith("gl closing balance") or k.startswith("gl_balance") or k.startswith("balance"):
                cols[c] = "gl_balance"
        errors, rows = [], []
        missing = {"month", "account_code", "gl_balance"} - set(cols.values())
        if missing:
            errors.append((1, f"Missing columns: {', '.join(sorted(missing))}"))
        known = {code for code, _ in self.db.accounts().values()}
        seen = set()
        closed = self.latest_closed()
        for idx, rec in df.iterrows():
            raw = {cols[c]: (None if pd.isna(v) else v) for c, v in rec.items() if c in cols}
            if all(v in (None, "") for v in raw.values()):
                continue
            r = idx + 2
            m = raw.get("month")
            if isinstance(m, (datetime, pd.Timestamp)):
                m = f"{m.year:04d}-{m.month:02d}"
            m = str(m or "").strip()[:7]
            try:
                y, mm = map(int, m.split("-"))
                mdate = date(y, mm, 1)
            except ValueError:
                errors.append((r, f"Month '{raw.get('month')}' must be YYYY-MM"))
                mdate = None
            if mdate and closed and mdate <= closed:
                errors.append((r, f"{mdate:%B %Y} is closed - GL balances cannot be changed"))
            code = str(raw.get("account_code") or "").strip()
            if code.endswith(".0"):
                code = code[:-2]
            if not code:
                errors.append((r, "Account code is mandatory"))
            elif code not in known:
                errors.append((r, f"Account code {code} is not in the journal account mapping (Settings)"))
            try:
                bal = D(raw.get("gl_balance"))
                if raw.get("gl_balance") in (None, ""):
                    raise ValueError("missing")
            except ValueError:
                errors.append((r, "GL closing balance must be a number"))
                continue
            if mdate is None:
                continue
            entity = str(raw.get("entity") or "").strip()
            key = (m, entity, code)
            if key in seen:
                errors.append((r, f"Duplicate row for {m} / {entity or 'all entities'} / {code}"))
            seen.add(key)
            rows.append((m, entity, code, str(raw.get("account_name") or ""), str(bal)))
        if errors:
            report = Path(error_report_path or Path(path).with_name(Path(path).stem + "_ERRORS.xlsx"))
            wb = Workbook()
            ws = wb.active
            ws.append(["Excel row", "Error"])
            for e in errors:
                ws.append(list(e))
            ws.column_dimensions["B"].width = 100
            wb.save(report)
            return 0, errors, report
        now = datetime.now().isoformat(timespec="seconds")
        conn = self.db.conn
        try:                                   # one transaction: the upload is applied completely or not at all
            for m, entity in {(m, e) for m, e, *_ in rows}:
                conn.execute("DELETE FROM gl_balances WHERE month=? AND COALESCE(entity,'')=?", (m, entity))
            for m, entity, code, name, bal in rows:
                conn.execute('INSERT INTO gl_balances(gl_ref, month, entity, account_code, account_name, gl_balance, '
                             'created_at, created_by) VALUES (?,?,?,?,?,?,?,?)',
                             (f"GL-{m}-{entity or 'ALL'}-{code}", m, entity, code, name, bal, now, self.db.user))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self.db.data_version += 1
        self.db.audit("gl_balances", ",".join(sorted({r[0] for r in rows})), "UPLOAD", None,
                      {"rows": len(rows), "file": str(Path(path).name)}, "GL balance upload")
        return len(rows), [], None

    def gl_balance(self, month: date, entity: str, code: str):
        """GL balance for one entity, or for the company ('' ): the company-level upload (blank entity) if one
        exists, otherwise the sum of the entity uploads - never both (no double counting)."""
        rows = self.db.query("SELECT COALESCE(entity,'') entity, gl_balance FROM gl_balances WHERE month=? AND "
                             "account_code=?", (ym(month), code))
        if entity:
            rows = [r for r in rows if r["entity"] == entity]
        elif any(r["entity"] == "" for r in rows):
            rows = [r for r in rows if r["entity"] == ""]
        if not rows:
            return None
        return sum((D(r["gl_balance"]) for r in rows), ZERO)

    def tolerance(self) -> Decimal:
        try:
            t = D(self.db.settings().get("recon_tolerance") or "1")
            return t if t >= 0 else D("1")
        except ValueError:
            return D("1")

    # ================================================================== reconciliation
    def schedule_balances(self, month: date, entity: str = "") -> dict:
        """Schedule figure per recon account (Dr + / Cr -) for the month and entity ('' = all)."""
        month = month_start(month)
        start = fy_start(month)
        out = {k: ZERO for k, *_ in RECON_ACCOUNTS}
        for res in self.svc.calculate_all().values():
            if entity and res.lease.entity != entity:
                continue
            rows = [r for r in res.months if r.month <= month]
            if not rows:
                continue
            last = rows[-1].values
            for key, _, kind, fn in RECON_ACCOUNTS:
                if kind == "BS":
                    out[key] += fn(last)        # closing balance (carried forward after the last row)
                else:
                    out[key] += sum((fn(r.values) for r in rows if r.month >= start), ZERO)
        return out

    def reconcile(self, month: date, entity: str = "") -> list[dict]:
        """Build (and store) the reconciliation for a month; keeps reasons / statuses already entered."""
        month = month_start(month)
        accounts = self.db.accounts()
        tol = self.tolerance()
        sched = self.schedule_balances(month, entity)
        stored = {r["account_key"]: r for r in self.db.query(
            "SELECT * FROM gl_recon WHERE month=? AND entity=?", (ym(month), entity))}
        out = []
        closed = self.status(month) == "Closed"
        for key, label, kind, _ in RECON_ACCOUNTS:
            code, name = accounts.get(key, ("", label))
            gl = self.gl_balance(month, entity, code)
            sb = r2(sched[key])
            diff = None if gl is None else r2(gl - sb)
            prev = stored.get(key, {})
            if gl is None:
                status = "No GL balance"
            elif abs(diff) <= tol:
                status = "Matched"
            else:
                status = prev.get("status") if prev.get("status") in RECON_STATUSES else "Open"
            row = {"account_key": key, "account_code": code, "account_name": name, "description": label,
                   "type": "Balance sheet" if kind == "BS" else "P&L (YTD)", "schedule_balance": sb,
                   "gl_balance": gl, "difference": diff, "reason": prev.get("reason") or "", "status": status,
                   "updated_by": prev.get("updated_by"), "updated_at": prev.get("updated_at")}
            out.append(row)
            if not closed:
                self.db.conn.execute(
                    "INSERT INTO gl_recon(month, entity, account_key, schedule_balance, gl_balance, difference, reason,"
                    " status, updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(month, entity, "
                    "account_key) DO UPDATE SET schedule_balance=excluded.schedule_balance, "
                    "gl_balance=excluded.gl_balance, difference=excluded.difference, status=excluded.status",
                    (ym(month), entity, key, str(sb), None if gl is None else str(gl),
                     None if diff is None else str(diff), row["reason"], status, row["updated_by"], row["updated_at"]))
        self.db.conn.commit()
        return out

    def explain(self, month: date, entity: str, key: str, reason: str, status: str):
        self._ensure_open(month, "changing the reconciliation")
        if status not in RECON_STATUSES:
            raise ValidationError([f"Status must be one of {', '.join(RECON_STATUSES)}"])
        if status in ("Explained", "Resolved") and not reason.strip():
            raise ValidationError(["Enter the reason for the difference"])
        rows = {r["account_key"]: r for r in self.reconcile(month, entity)}   # make sure the line exists
        if key not in rows:
            raise ValidationError([f"Unknown reconciliation account {key}"])
        if rows[key]["status"] in ("Matched", "No GL balance"):
            raise ValidationError([f"{rows[key]['account_code']}: {rows[key]['status']} - nothing to explain"])
        old = self.db.query("SELECT * FROM gl_recon WHERE month=? AND entity=? AND account_key=?",
                            (ym(month), entity, key))
        now = datetime.now().isoformat(timespec="seconds")
        self.db.execute("UPDATE gl_recon SET reason=?, status=?, updated_by=?, updated_at=? WHERE month=? AND "
                        "entity=? AND account_key=?", (reason, status, self.db.user, now, ym(month), entity, key))
        self.db.audit("gl_recon", f"{ym(month)}/{entity or 'ALL'}/{key}", "UPDATE",
                      {k: old[0][k] for k in ("reason", "status")} if old else None,
                      {"reason": reason, "status": status}, "Reconciliation review")

    # ================================================================== closure checklist
    def acknowledge(self, month: date, step: int, remark: str):
        """Acknowledge the warning currently shown for a step. If the warning later changes (new data),
        the acknowledgement no longer applies and the step must be reviewed again."""
        self._ensure_open(month, "acknowledging a step")
        if not remark.strip():
            raise ValidationError(["A remark is required to acknowledge a warning"])
        current = next((x for x in self.checklist(month) if x["step"] == step), None)
        if not current or current["status"] != "Warning":
            raise ValidationError([f"Step {step} has no warning to acknowledge"])
        now = datetime.now().isoformat(timespec="seconds")
        self.db.execute("INSERT OR REPLACE INTO close_steps(month, step, ack_by, ack_at, ack_remark, ack_detail) "
                        "VALUES (?,?,?,?,?,?)", (ym(month), step, self.db.user, now, remark, current["detail"]))
        self.db.audit("close_steps", f"{ym(month)}/{step}", "ACKNOWLEDGE", None, {"remark": remark},
                      "Month-end warning acknowledged")

    def run_schedules(self, month: date):
        """Step 8: calculate every lease and record a calculation run (version history)."""
        self._ensure_open(month, "regenerating schedules")
        self.svc.invalidate()
        res = self.svc.calculate_all()
        snap = self.svc.portfolio_snapshot(month)
        settings = self.db.settings()
        self.db.execute("INSERT INTO calc_runs(ts, user, purpose, month, lease_count, settings, summary) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (datetime.now().isoformat(timespec="seconds"), self.db.user, "Month-end schedules",
                         ym(month), len(res), json.dumps({k: settings.get(k) for k in ("time_basis", "rate_basis")}),
                         json.dumps({k: str(v) for k, v in snap.items() if k != "counts"})))

    def checklist(self, month: date) -> list[dict]:
        """Evaluate all 14 steps. Status: Done / Warning / Failed / Pending; ok = counts towards closing."""
        month = month_start(month)
        me = month_end(month)
        key = ym(month)
        repo = self.svc.repo
        acks = {r["step"]: r for r in self.db.query("SELECT * FROM close_steps WHERE month=?", (key,))}
        res_all = self.svc.calculate_all()
        last_change = self._last_data_change()
        steps = {}

        def put(n, status, detail):
            steps[n] = (status, detail)

        put(1, "Done", f"{month:%B %Y} selected")
        # 2. lease master
        errs, warns = [], []
        for lease in repo.list_rows("lease_master"):
            try:
                repo.validate(REGISTERS["lease_master"], dict(lease), is_new=False, original_key=lease["lease_id"])
            except ValidationError as e:
                errs += [f"{lease['lease_id']}: {m}" for m in e.errors]
            res = res_all.get(lease["lease_id"])
            if res:
                warns += [f"{lease['lease_id']}: {w}" for w in res.warnings]
        put(2, "Failed" if errs else ("Warning" if warns else "Done"),
            "; ".join(errs or warns) or f"{len(res_all)} leases validated")
        # 3. escalations
        errs = []
        for r in repo.list_rows("escalations"):
            try:
                repo.validate(REGISTERS["escalations"], dict(r), is_new=False, original_key=r["escalation_ref"])
            except ValidationError as e:
                errs += [f"{r['escalation_ref']}: {m}" for m in e.errors]
        steps_in_month = sum(1 for res in res_all.values() for v in res.versions for s in v.steps
                             if month <= s.step_date <= me)
        put(3, "Failed" if errs else "Done",
            "; ".join(errs) or f"Escalation register valid; {steps_in_month} escalation(s) take effect this month")
        # 4. payment schedules
        warns = []
        due = 0
        actuals = {}
        for a in repo.list_rows("payment_actuals"):
            actuals.setdefault((a["lease_id"], a["due_date"]), []).append(a)
        for lid, res in res_all.items():
            for p in res.payments_in(month):
                due += 1
                acts = actuals.get((lid, p.due_date.isoformat()), [])
                if acts:
                    paid = sum((D(a["actual_amount"]) for a in acts), ZERO)
                    if paid != p.total_payable:
                        warns.append(f"{lid} {p.due_date:%d-%m-%Y}: paid {paid} vs due {p.total_payable}")
        put(4, "Warning" if warns else "Done", "; ".join(warns) or f"{due} payment(s) due this month checked")
        # 5-7. deposits, modifications, terminations
        dep_in = [r for r in repo.list_rows("deposits") if r["movement_date"] and month <= _d(r["movement_date"]) <= me]
        dep_pending = [r["deposit_ref"] for r in repo.list_rows("deposits")
                       if r["approval_status"] != "Approved" and r["movement_date"] and _d(r["movement_date"]) <= me]
        put(5, "Warning" if dep_pending else "Done",
            (f"Not approved (not accounted): {', '.join(dep_pending)}. " if dep_pending else "") +
            f"{len(dep_in)} deposit movement(s) this month: "
            + (", ".join(f"{r['deposit_ref']} {r['movement_type']} {r['amount']}" for r in dep_in) or "none"))
        for n, reg, kref in ((6, "modifications", "mod_ref"), (7, "terminations", "term_ref")):
            rows = repo.list_rows(reg)
            in_m = [r[kref] for r in rows if r["approval_status"] == "Approved" and month <= _d(r["effective_date"]) <= me]
            pend = [r[kref] for r in rows if r["approval_status"] in ("Draft", "Pending approval")
                    and _d(r["effective_date"]) <= me]
            put(n, "Warning" if pend else "Done",
                (f"Awaiting approval (not accounted): {', '.join(pend)}. " if pend else "") +
                f"Approved this month: {', '.join(in_m) or 'none'}")
        # 8. schedules
        run = self.db.query("SELECT * FROM calc_runs WHERE month=? AND purpose='Month-end schedules' "
                            "ORDER BY id DESC LIMIT 1", (key,))
        if not run:
            put(8, "Pending", "Click 'Run checks' to generate the monthly schedules")
        elif last_change and run[0]["ts"] < last_change:
            put(8, "Warning", f"Data changed after the schedules were generated ({run[0]['ts']}) - run checks again")
        else:
            put(8, "Done", f"Calculation run #{run[0]['id']} at {run[0]['ts']} by {run[0]['user']}")
        # 9. journals
        b = self.svc.batch(month)
        if not b:
            put(9, "Pending", "Generate the monthly journals (Monthly Accounting)")
        elif b["status"] == "Reopened":
            put(9, "Pending", "Month reopened - regenerate the journals")
        elif self._journals_stale(month):
            if b["status"] == "Draft":
                put(9, "Warning", "The lease data changed after the journals were generated - regenerate the draft")
            elif b["status"] == "Approved":
                put(9, "Failed", "The lease data changed after the journals were approved - revert the batch to "
                                 "Draft (Monthly Accounting) and regenerate")
            else:
                put(9, "Failed", "The lease data changed after the journals were posted - the posted journals no "
                                 "longer agree with the schedules; correct the data or record an adjustment")
        else:
            put(9, "Done", f"{b['line_count']} lines, Dr {b['total_debit']} = Cr {b['total_credit']} ({b['status']})")
        # 10-11. GL reconciliation
        has_gl = self.db.query("SELECT COUNT(*) n FROM gl_balances WHERE month=?", (key,))[0]["n"]
        if not has_gl:
            put(10, "Pending", "Upload GL balances for the month (GL Reconciliation)")
            put(11, "Pending", "Reconcile first")
        else:
            closed_now = self.status(month) == "Closed"
            rec = self.reconcile(month, "") if not closed_now else self.reconcile_stored(month)
            missing = [r["account_code"] for r in rec if r["status"] == "No GL balance"]
            put(10, "Warning" if missing else "Done",
                f"GL balance missing for: {', '.join(missing)}" if missing else "All accounts reconciled")
            open_items = [f"{r['account_code']} ({r['difference']})" for r in rec if r["status"] == "Open"]
            for ent in [r["e"] for r in self.db.query("SELECT DISTINCT entity e FROM gl_balances WHERE month=? AND "
                                                      "COALESCE(entity,'')<>''", (key,))]:
                rows_e = self.reconcile(month, ent) if not closed_now else []
                open_items += [f"{ent} {r['account_code']} ({r['difference']})" for r in rows_e if r["status"] == "Open"]
            put(11, "Failed" if open_items else "Done",
                f"Unexplained differences: {', '.join(open_items)}" if open_items else
                "All differences within tolerance or explained")
        # 12-13. approval and export
        if b and b["status"] in ("Approved", "Posted"):
            put(12, "Done", f"{b['status']} by {b.get('approved_by') or '-'} on {b.get('approved_at') or '-'}")
        else:
            put(12, "Pending", "Approve the journal batch (Monthly Accounting)")
        if b and b.get("exported_at"):
            put(13, "Done", f"Exported {b['exported_at']} by {b['exported_by']}")
        else:
            put(13, "Pending", "Export the journals (Monthly Accounting > Export Excel / ERP)")
        st = self.status(month)
        if st == "Closed":
            row = self.db.query("SELECT * FROM month_status WHERE month=?", (key,))[0]
            put(14, "Done", f"Closed {row['closed_at']} by {row['closed_by']}")
        else:
            put(14, "Pending", "Reopened - close again when complete" if st == "Reopened" else "Ready to close when "
                "steps 2-13 are complete")
        out = []
        for n, name in STEPS:
            status, detail = steps[n]
            ack = acks.get(n)
            ack = ack if (ack and ack.get("ack_detail") == detail) else None     # stale acknowledgement
            ok = status == "Done" or (status == "Warning" and ack is not None)
            out.append({"step": n, "name": name, "status": status, "detail": detail, "ok": ok,
                        "acknowledged": f"{ack['ack_by']}: {ack['ack_remark']}" if ack and status == "Warning" else ""})
        return out

    def reconcile_stored(self, month: date) -> list[dict]:
        acc = self.db.accounts()
        return [dict(r, account_code=acc.get(r["account_key"], (r["account_key"],))[0]) for r in
                self.db.query("SELECT * FROM gl_recon WHERE month=? AND entity=''", (ym(month),))]

    def _journals_stale(self, month: date) -> bool:
        """True when the stored journals differ from what the current data would generate."""
        def key(l):
            return (l["lease_id"], l["account_code"], l["journal_type"], str(D(l["debit"])), str(D(l["credit"])))
        stored = sorted(key(l) for l in self.svc.stored_lines(month))
        fresh = sorted(key({"lease_id": l.lease_id, "account_code": l.account_code, "journal_type": l.journal_type,
                            "debit": l.debit, "credit": l.credit}) for l in self.svc.preview_month(month))
        return stored != fresh

    # ================================================================== close / reopen
    def close(self, month: date, remark: str = ""):
        month = month_start(month)
        self._ensure_open(month, "closing again")
        latest = self.latest_closed()
        if latest and month != add_months(latest, 1):
            nxt = add_months(latest, 1)
            raise ValidationError([f"Months are closed in order: the next month to close is {nxt:%B %Y}"
                                   + (" (this month is already inside the closed period)." if month <= latest else ".")])
        later = self.db.query("SELECT month FROM month_status WHERE status='Closed' AND month>?", (ym(month),))
        if later:
            raise ValidationError([f"A later month ({later[0]['month']}) is already closed."])
        pending = [f"{s['step']}. {s['name']}: {s['detail']}" for s in self.checklist(month)
                   if s["step"] < 14 and not s["ok"]]
        if pending:
            raise ValidationError(["The month cannot be closed until these steps are complete:"] + pending)
        now = datetime.now().isoformat(timespec="seconds")
        self.db.execute("INSERT INTO month_status(month, status, closed_at, closed_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(month) DO UPDATE SET status=excluded.status, closed_at=excluded.closed_at, "
                        "closed_by=excluded.closed_by", (ym(month), "Closed", now, self.db.user))
        self.db.execute("INSERT INTO month_events(month, ts, user, action, reason) VALUES (?,?,?,?,?)",
                        (ym(month), now, self.db.user, "CLOSE", remark))
        self.db.audit("month_status", ym(month), "CLOSE", None, {"status": "Closed"}, remark or "Month closed")

    def reopen(self, month: date, approver: str, reference: str, reason: str):
        month = month_start(month)
        if self.status(month) != "Closed":
            raise ValidationError([f"{month:%B %Y} is not closed"])
        if self.latest_closed() != month:
            raise ValidationError([f"Reopen the latest closed month ({self.latest_closed():%B %Y}) first."])
        missing = [n for n, v in (("approver", approver), ("approval reference", reference), ("reason", reason))
                   if not (v or "").strip()]
        if missing:
            raise ValidationError([f"Reopening needs: {', '.join(missing)}"])
        later = self.db.query("SELECT month, status FROM journal_batches WHERE month>? AND status IN "
                              "('Approved','Posted') ORDER BY month LIMIT 1", (ym(month),))
        if later:
            raise ValidationError([f"Journals for {later[0]['month']} are already {later[0]['status']}. Reopening "
                                   f"{month:%B %Y} would change their opening balances - revert or reverse the later "
                                   "month first."])
        now = datetime.now().isoformat(timespec="seconds")
        b = self.svc.batch(month)
        version = int((b or {}).get("version") or 1)
        # never overwrite approved history: archive the closed journals first
        self.db.execute(
            "INSERT INTO journal_history(month, batch_version, archived_at, archived_by, archive_reason, batch_status,"
            " accounting_date, lease_id, entity, location, voucher_no, account_key, account_code, account_name,"
            " narration, debit, credit, journal_type, calc_ref) SELECT month, ?, ?, ?, ?, status, accounting_date,"
            " lease_id, entity, location, voucher_no, account_key, account_code, account_name, narration, debit,"
            " credit, journal_type, calc_ref FROM journal_lines WHERE month=?",
            (version, now, self.db.user, f"Reopened: {reason}", ym(month)))
        self.db.execute("DELETE FROM journal_lines WHERE month=?", (ym(month),))
        if b:
            self.db.execute("UPDATE journal_batches SET status='Reopened', version=?, exported_at=NULL, "
                            "exported_by=NULL WHERE month=?", (str(version + 1), ym(month)))
        self.db.execute("UPDATE month_status SET status='Reopened', reopened_at=?, reopened_by=?, reopen_reason=? "
                        "WHERE month=?", (now, self.db.user, reason, ym(month)))
        self.db.execute("DELETE FROM close_steps WHERE month=?", (ym(month),))
        self.db.execute("INSERT INTO month_events(month, ts, user, action, approver, reference, reason) "
                        "VALUES (?,?,?,?,?,?,?)", (ym(month), now, self.db.user, "REOPEN", approver, reference, reason))
        self.db.audit("month_status", ym(month), "REOPEN", {"status": "Closed", "journal_version": version},
                      {"status": "Reopened", "approver": approver, "reference": reference}, reason)
        self.svc.invalidate()

    def history(self, month: date | None = None):
        if month:
            return self.db.query("SELECT * FROM month_events WHERE month=? ORDER BY id DESC", (ym(month),))
        return self.db.query("SELECT * FROM month_events ORDER BY id DESC")

    def archived_versions(self, month: date):
        return self.db.query("SELECT batch_version, archived_at, archived_by, archive_reason, COUNT(*) lines, "
                             "SUM(CAST(debit AS REAL)) debit FROM journal_history WHERE month=? "
                             "GROUP BY batch_version ORDER BY batch_version", (ym(month),))


def _d(v):
    from .registers import parse_date
    return parse_date(v)
