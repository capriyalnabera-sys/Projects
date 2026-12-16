"""All desktop screens (one class per navigation section)."""
from __future__ import annotations

import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget, QFileDialog,
                               QCheckBox)

from ..db.repository import ValidationError
from ..engine.dates import add_months, month_start, ym
from ..engine.decimal_utils import D, ZERO, fmt_inr
from ..engine.journals import DEFAULT_ACCOUNTS, JOURNAL_TYPES
from ..excel import workbook as xl
from ..registers import REGISTERS, parse_date
from .widgets import (RecordDialog, SearchableTable, TrendChart, button, confirm, error, fmt_value, hbox, html_table, info,
                      kpi_card, open_file_dialog, save_file_dialog)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def open_path(p):
    try:
        if os.name == "nt":
            os.startfile(str(p))  # noqa
    except Exception:
        pass


class Page(QWidget):
    title = ""
    subtitle = ""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.svc = app.svc
        self.repo = app.svc.repo
        self.root = QVBoxLayout(self)
        head = QLabel(self.title)
        head.setObjectName("pageTitle")
        self.root.addWidget(head)
        if self.subtitle:
            s = QLabel(self.subtitle)
            s.setObjectName("pageSub")
            s.setWordWrap(True)
            self.root.addWidget(s)

    def refresh(self):
        pass


class MonthPicker(QWidget):
    def __init__(self, initial: date | None = None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.month = QComboBox()
        self.month.addItems(MONTHS)
        self.year = QSpinBox()
        self.year.setRange(2000, 2100)
        d = initial or date.today()
        self.month.setCurrentIndex(d.month - 1)
        self.year.setValue(d.year)
        lay.addWidget(QLabel("Month"))
        lay.addWidget(self.month)
        lay.addWidget(QLabel("Year"))
        lay.addWidget(self.year)

    def value(self) -> date:
        return date(self.year.value(), self.month.currentIndex() + 1, 1)


# =========================================================================== dashboard
class DashboardPage(Page):
    title = "Dashboard"
    subtitle = "Portfolio position as at the selected month end, for all entities or one entity."

    def __init__(self, app):
        super().__init__(app)
        self.picker = MonthPicker(date(2027, 4, 1))
        self.entity = QComboBox()
        self.root.addWidget(hbox(self.picker, "Entity", self.entity, button("Refresh", self.refresh, True)))
        self.grid = QGridLayout()
        gw = QWidget()
        gw.setLayout(self.grid)
        self.root.addWidget(gw)
        self.chart = TrendChart("Lease liability and ROU asset - last 12 months")
        tabs = QTabWidget()
        self.expiries = SearchableTable([("lease_id", "Lease ID", ""), ("location", "Location", ""),
                                         ("end", "Lease end", "date"), ("days", "Days to expiry", "int")], search=False)
        self.escal = SearchableTable([("lease_id", "Lease ID", ""), ("date", "Escalation date", "date"),
                                      ("type", "Type", ""), ("existing", "Existing rent", "money"),
                                      ("revised", "Revised rent", "money")], search=False)
        self.refunds = SearchableTable([("lease_id", "Lease ID", ""), ("ref", "Deposit ref", ""),
                                        ("date", "Expected refund", "date"), ("amount", "Amount refundable", "money")],
                                       search=False)
        tabs.addTab(self.chart, "Trend")
        tabs.addTab(self.expiries, "Upcoming lease expiries (12 months)")
        tabs.addTab(self.escal, "Upcoming rent escalations (6 months)")
        tabs.addTab(self.refunds, "Pending deposit refunds (12 months)")
        self.root.addWidget(tabs, 1)
        self.picker.month.currentIndexChanged.connect(self.refresh)
        self.picker.year.valueChanged.connect(self.refresh)
        self.entity.currentIndexChanged.connect(self.refresh)

    def ent(self):
        t = self.entity.currentText()
        return "" if t in ("", "All entities") else t

    def refresh(self):
        cur = self.entity.currentText()
        self.entity.blockSignals(True)
        self.entity.clear()
        self.entity.addItems(["All entities"] + self.svc.close.entities())
        if cur:
            self.entity.setCurrentText(cur)
        self.entity.blockSignals(False)
        m = self.picker.value()
        ent = self.ent()
        snap = self.svc.portfolio_snapshot(m, ent)
        fy = date(m.year if m.month >= 4 else m.year - 1, 4, 1)
        results = {lid: r for lid, r in self.svc.calculate_all().items() if not ent or r.lease.entity == ent}
        ytd = lambda k: sum((row.values[k] for r in results.values() for row in r.months if fy <= row.month <= m), ZERO)
        prov = sum((self._close(r, m, "prov_close") for r in results.values()), ZERO)
        pend = sum(1 for reg in ("modifications", "terminations") for x in self.repo.list_rows(reg)
                   if x["approval_status"] in ("Draft", "Pending approval") and x["lease_id"] in results)
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        c = snap["counts"]
        cards = [
            ("Active leases", str(c["Active"]), f"New this month: {c['New']} | Not yet commenced: {c['Not commenced']}"),
            ("Expired / terminated", f"{c['Expired']} / {c['Terminated']}", f"Modified this month: {c['Modified']}"),
            ("Pending approvals", str(pend), "Modifications / terminations awaiting approval"),
            ("ROU asset (net)", fmt_inr(snap["rou"], 0), f"Restoration provision {fmt_inr(prov, 0)}"),
            ("Lease liability", fmt_inr(snap["liability"], 0),
             f"Current {fmt_inr(snap['current'], 0)} | Non-current {fmt_inr(snap['non_current'], 0)}"),
            ("Security deposits (carrying)", fmt_inr(snap["sd_carrying"], 0),
             f"Refundable {fmt_inr(snap['sd_nominal'], 0)}"),
            ("Depreciation", fmt_inr(snap["depreciation"], 0), f"Year to date {fmt_inr(ytd('rou_depreciation'), 0)}"),
            ("Interest on lease liability", fmt_inr(snap["interest"], 0),
             f"Year to date {fmt_inr(ytd('liab_interest'), 0)} | SD income {fmt_inr(snap['sd_unwinding'], 0)}"),
            ("Lease rentals due", fmt_inr(snap["rent"], 0), f"Year to date {fmt_inr(ytd('rent_eligible'), 0)}"),
            self._recon_card(m),
        ]
        for i, (t, v, sub) in enumerate(cards):
            self.grid.addWidget(kpi_card(t, v, sub), i // 4, i % 4)
        months = [add_months(m, -k) for k in range(11, -1, -1)]
        liab = [sum((self._close(r, x, "liab_close") for r in results.values()), ZERO) for x in months]
        rou = [sum((self._close(r, x, "rou_close") for r in results.values()), ZERO) for x in months]
        self.chart.set_data([x.strftime("%b-%y") for x in months],
                            [("Liability", "#2E75B6", liab), ("ROU", "#F59E0B", rou)])
        exp, esc, refs = [], [], []
        for lid, res in results.items():
            v = res.versions[-1]
            terminated = any(e.kind == "TERMINATION" for e in res.events)
            if not terminated and m <= v.end_date <= add_months(m, 12):
                exp.append({"lease_id": lid, "location": res.lease.location, "end": v.end_date,
                            "days": (v.end_date - m).days})
            for s_ in v.steps:
                if m <= s_.step_date < add_months(m, 6) and not terminated:
                    esc.append({"lease_id": lid, "date": s_.step_date, "type": s_.esc_type,
                                "existing": s_.existing_rent, "revised": s_.revised_rent})
            for t in res.deposit_tranches:
                nominal = res.deposit_monthly.get(t["ref"], {}).get(m, (ZERO, ZERO))[1]
                if nominal > 0 and m <= t["current_refund_date"] <= add_months(m, 12):
                    refs.append({"lease_id": lid, "ref": t["ref"], "date": t["current_refund_date"],
                                 "amount": nominal})
        self.expiries.set_rows(sorted(exp, key=lambda r: r["end"]))
        self.escal.set_rows(sorted(esc, key=lambda r: r["date"]))
        self.refunds.set_rows(sorted(refs, key=lambda r: r["date"]))

    @staticmethod
    def _close(res, m, key):
        best = None
        for r in res.months:
            if r.month <= m:
                best = r
            else:
                break
        return best.values[key] if best else ZERO

    def _recon_card(self, m):
        rows = self.svc.db.query("SELECT status, difference FROM gl_recon WHERE month=? AND entity=''", (ym(m),))
        if not rows:
            return ("GL reconciliation differences", "Not reconciled", f"{self.svc.close.status(m)} month")
        open_ = [r for r in rows if r["status"] == "Open"]
        total = sum((abs(D(r["difference"])) for r in rows if r["difference"] and r["status"] != "Matched"), ZERO)
        return ("GL reconciliation differences", fmt_inr(total, 0),
                f"{len(open_)} unexplained | month {self.svc.close.status(m)}")


# =========================================================================== generic register page
class RegisterPage(Page):
    def __init__(self, app, reg_name, subtitle=""):
        self.reg = REGISTERS[reg_name]
        self.title = self.reg.title
        self.subtitle = subtitle
        super().__init__(app)
        cols = [(k, self.reg.field(k).label, self.reg.field(k).ftype) for k in (self.reg.list_columns or self.reg.keys)]
        self.table = SearchableTable(cols)
        self.lease_filter = QComboBox()
        self.lease_filter.currentIndexChanged.connect(self.refresh)
        bar = [button("Add", self.add, True), button("Edit", self.edit), button("Delete", self.delete),
               button("Import Excel", self.import_excel), button("Download template", self.template),
               button("Export to Excel", self.export)] + self.extra_buttons()
        if self.reg.child_of_lease:
            bar = ["Lease", self.lease_filter] + bar
        self.root.addWidget(hbox(*bar))
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        self.detail = QTextBrowser()
        split.addWidget(self.detail)
        split.setSizes([480, 260])
        self.root.addWidget(split, 1)
        self.split = split
        self.table.view.doubleClicked.connect(lambda _: self.edit())
        self.table.view.selectionModel().selectionChanged.connect(lambda *_: self.show_detail())

    def extra_buttons(self):
        return []

    def refresh(self):
        if self.reg.child_of_lease:
            cur = self.lease_filter.currentText()
            self.lease_filter.blockSignals(True)
            self.lease_filter.clear()
            self.lease_filter.addItems(["All leases"] + self.repo.lease_ids())
            if cur:
                self.lease_filter.setCurrentText(cur)
            self.lease_filter.blockSignals(False)
        lid = self.lease_filter.currentText() if self.reg.child_of_lease else None
        rows = self.repo.list_rows(self.reg, None if lid in (None, "", "All leases") else lid)
        self.table.set_rows(rows)
        self.show_detail()

    def current_lease(self):
        t = self.lease_filter.currentText()
        return None if t in ("", "All leases") else t

    def add(self):
        preset = {"lease_id": self.current_lease()} if self.reg.child_of_lease and self.current_lease() else None
        dlg = RecordDialog(self.repo, self.reg, None, self, preset)
        if dlg.exec():
            self.refresh()

    def edit(self):
        row = self.table.selected_row()
        if not row:
            return info(self, "Edit", "Select a record first.")
        dlg = RecordDialog(self.repo, self.reg, row, self)
        if dlg.exec():
            self.refresh()

    def delete(self):
        row = self.table.selected_row()
        if not row:
            return info(self, "Delete", "Select a record first.")
        key = row[self.reg.key]
        extra = "\n\nAll escalations, modifications, terminations and deposits of this lease will also be deleted." \
            if self.reg.name == "lease_master" else ""
        if not confirm(self, "Confirm delete", f"Delete {self.reg.title} record '{key}'?{extra}"):
            return
        reason, ok = QInputDialog.getText(self, "Reason", "Reason for deletion (audit trail):")
        if not ok or not reason.strip():
            return info(self, "Delete", "Deletion cancelled - a reason is required.")
        try:
            self.repo.delete(self.reg, key, reason)
        except ValidationError as e:
            return error(self, "Cannot delete", "\n".join(e.errors))
        self.refresh()

    def import_excel(self):
        path = open_file_dialog(self, f"Import {self.reg.title}")
        if not path:
            return
        upd = confirm(self, "Existing records", "Update records that already exist (matched on "
                      f"{self.reg.field(self.reg.key).label})?\n\nNo = existing keys are reported as duplicates.")
        res = xl.import_register(self.repo, self.reg, path, update_existing=upd)
        if res.ok:
            info(self, "Import complete", f"{res.imported} record(s) imported successfully.")
        else:
            error(self, "Import failed - nothing was imported",
                  f"{len(res.errors)} error(s) found. First errors:\n\n" +
                  "\n".join(f"Row {r} {k}: {m}" for r, k, m in res.errors[:12]) +
                  f"\n\nFull error report saved to:\n{res.error_report}")
            open_path(res.error_report)
        self.refresh()

    def template(self):
        path = save_file_dialog(self, "Save template", f"{self.reg.title.replace(' ', '_')}_Template.xlsx")
        if path:
            from .. import sample_data as sd
            ex = {"lease_master": [{**sd.COMMON, **r} for r in sd.LEASES[:3]], "escalations": [e for e in sd.ESCALATIONS if e["lease_id"] in ("L0001", "L0002", "L0003")],
                  "modifications": sd.MODIFICATIONS, "terminations": sd.TERMINATIONS,
                  "deposits": [dict(r, refundable="Refundable", interest_type="Interest-free",
                                    approval_status="Approved") for r in sd.DEPOSITS if r["lease_id"] in ("L0001", "L0002", "L0003", "L0004")]}.get(self.reg.name)
            xl.write_template(self.reg, path, ex)
            info(self, "Template saved", path)

    def export(self):
        path = save_file_dialog(self, "Export", f"{self.reg.title.replace(' ', '_')}.xlsx")
        if path:
            rows = self.table.visible_rows()
            xl.export_rows([f.label for f in self.reg.fields], [[r.get(f.key) for f in self.reg.fields] for r in rows],
                           path, self.reg.title, [f.ftype for f in self.reg.fields])
            info(self, "Exported", path)

    # ---------- detail panel (computed information for the selected record)
    def show_detail(self):
        row = self.table.selected_row()
        try:
            self.detail.setHtml(self.detail_html(row) if row else "<i>Select a record to see its calculated details.</i>")
        except Exception as exc:  # calculation problems should not crash the screen
            self.detail.setHtml(f"<b>Could not calculate:</b> {exc}")

    def detail_html(self, row):
        return ""


class LeaseMasterPage(RegisterPage):
    def __init__(self, app):
        super().__init__(app, "lease_master", "Add, edit, view and search leases. Lease ID is auto-generated. "
                                              "Double-click a row to edit.")

    def detail_html(self, row):
        res = self.svc.calculate(row["lease_id"])
        s = res.summary
        L = res.lease
        items = [("Initial lease liability", s["initial_liability"]), ("Prepaid lease rentals", L.prepaid),
                 ("Initial direct costs", L.idc), ("Restoration provision", L.restoration),
                 ("Lease incentives (less)", -L.incentives), ("Other adjustments", L.other_adj),
                 ("Security deposit discount (paid - fair value)", s["sd_discount_initial"]),
                 ("Initial ROU asset (incl. deposit discount)", s["initial_rou"]),
                 ("Deposit discount on later additional deposits", s["sd_discount_later"]), ("Lease term (months)", s["lease_term_months"]),
                 ("Total lease payments", s["total_lease_payments"]), ("Total interest", s["total_interest"]),
                 ("Total depreciation", s["total_depreciation"])]
        warn = "".join(f"<p style='color:#C00000'>⚠ {w}</p>" for w in res.warnings)
        return f"<h3>{row['lease_id']} - {row['location']}</h3>{warn}" + html_table(["Item", "Amount"], items)


class EscalationPage(RegisterPage):
    def __init__(self, app):
        super().__init__(app, "escalations",
                         "Contractual escalations (percentage or absolute amount). A rule repeats every 'frequency' "
                         "months until the next rule. Escalations in the original agreement are included in the "
                         "initial lease liability. Subsequent contractual changes must go through Modifications.")

    def detail_html(self, row):
        res = self.svc.calculate(row["lease_id"])
        rows = []
        for v in res.versions:
            for s in v.steps:
                rows.append([v.label, s.step_date, s.esc_type, s.pct if s.esc_type == "Percentage" else "",
                             s.amount if s.esc_type != "Percentage" else "", s.existing_rent, s.revised_rent,
                             s.next_date or "", s.agreement_ref])
        return (f"<h3>Expanded rent steps - {row['lease_id']} (base rent {fmt_inr(res.lease.monthly_rent)})</h3>" +
                html_table(["Version", "Effective date", "Type", "%", "Amount", "Existing rent", "Revised rent",
                            "Next escalation", "Agreement ref"], rows))


LABELS = {"rou": "ROU", "accdep": "accumulated depreciation", "sd": "security deposit", "pct": "%",
          "prov": "restoration provision", "pnl": "P&L", "adj": "adjustment -", "idc": "IDC"}
SPECIAL = {"gain_loss": "Gain / (loss)"}


def _label(k):
    if k in SPECIAL:
        return SPECIAL[k]
    words = [LABELS.get(w, w) for w in k.split("_")]
    t = " ".join(words)
    return t[:1].upper() + t[1:]


def _amounts_html(ev, title_prefix=""):
    rows = [[_label(k), v] for k, v in ev.amounts.items() if k not in ("pv_exact",)]
    return (f"<h3>{title_prefix}{ev.description} ({ev.ref}) on {ev.event_date:%d-%m-%Y}</h3>" +
            html_table(["Item", "Value"], rows))


def _event_html(res, ref):
    ev = next((e for e in res.events if e.ref == ref), None)
    if ev is None:
        return "<i>Not yet accounted - only <b>Approved</b> records within the lease term are calculated.</i>"
    return _amounts_html(ev)


class WorkflowPage(RegisterPage):
    """Modifications and terminations: Draft / Pending approval -> Approve or Reject; approvals lock the record."""

    def extra_buttons(self):
        return [button("Approve", self.approve, tip="Check the accounting impact and approve"),
                button("Reject", self.reject), button("Withdraw approval", self.withdraw)]

    def _selected_key(self):
        row = self.table.selected_row()
        if not row:
            info(self, self.reg.title, "Select a record first.")
            return None
        return row[self.reg.key]

    def approve(self):
        key = self._selected_key()
        if not key:
            return
        try:
            ev, _ = self.svc.preview(self.reg.name, key)
        except Exception as exc:
            return error(self, "Approve", str(exc))
        if ev is None:
            return error(self, "Approve", "This record produces no accounting entry - check the effective date.")
        impact = self.svc.impact_of(ev)
        threshold = D(self.svc.db.settings().get("approval_threshold") or 0)
        gl = ev.amounts.get("gain_loss", ZERO)
        msg = (f"Approve {key}?\n\nImpact on lease liability: {fmt_inr(impact)}\nGain / (loss): {fmt_inr(gl)}\n"
               f"Approval threshold: {fmt_inr(threshold)}")
        if threshold and impact > threshold:
            msg += "\n\nAbove the threshold - an approval reference (CFO / Board) is mandatory."
        if not confirm(self, "Approve", msg):
            return
        approver, ok = QInputDialog.getText(self, "Approve", "Approver name:", text=self.svc.db.user)
        if not ok:
            return
        ref, ok = QInputDialog.getText(self, "Approve", "Approval reference (CFO / Board approval no.):")
        if not ok:
            return
        remarks, _ = QInputDialog.getText(self, "Approve", "Remarks (optional):")
        try:
            self.svc.approve(self.reg.name, key, approver, ref, remarks)
        except ValidationError as e:
            return error(self, "Approve", "\n".join(e.errors))
        info(self, "Approved", f"{key} approved and included in the accounting.")
        self.refresh()

    def reject(self):
        key = self._selected_key()
        if not key:
            return
        reason, ok = QInputDialog.getText(self, "Reject", "Reason for rejection:")
        if not ok:
            return
        try:
            self.svc.reject(self.reg.name, key, self.svc.db.user, reason)
        except ValidationError as e:
            return error(self, "Reject", "\n".join(e.errors))
        self.refresh()

    def withdraw(self):
        key = self._selected_key()
        if not key:
            return
        reason, ok = QInputDialog.getText(self, "Withdraw approval",
                                          "Reason for withdrawing the approval (audit trail):")
        if not ok:
            return
        try:
            self.svc.withdraw(self.reg.name, key, reason)
        except ValidationError as e:
            return error(self, "Withdraw approval", "\n".join(e.errors))
        self.refresh()

    def detail_html(self, row):
        key = row[self.reg.key]
        if row.get("approval_status") == "Approved":
            res = self.svc.calculate(row["lease_id"])
            ev = next((e for e in res.events if e.ref == key), None)
            head = (f"<p><b>Approved</b> by {row.get('approved_by') or '-'} on {fmt_value(row.get('approved_on'), 'date')}"
                    f" - ref {row.get('approval_reference') or '-'}</p>")
            return head + (_amounts_html(ev) if ev else "<i>No accounting entry.</i>")
        ev, res = self.svc.preview(self.reg.name, key)
        warn = "".join(f"<p style='color:#C00000'>⚠ {w}</p>" for w in res.warnings)
        if ev is None:
            return f"<p><b>{row.get('approval_status')}</b> - no accounting entry would arise.</p>{warn}"
        return (f"<p><b>{row.get('approval_status')}</b> - not yet in the accounts. Impact if approved:</p>" +
                _amounts_html(ev, "Preview: ") + warn)


class ModificationPage(WorkflowPage):
    def __init__(self, app):
        super().__init__(app, "modifications",
                         "Modifications not accounted for as a separate lease are remeasured at the revised discount "
                         "rate (Ind AS 116.45). Decreases in scope are partially derecognised with a gain or loss "
                         "(46(a)); other changes adjust the ROU (46(b)). A change in lease end also re-estimates the "
                         "refund date of deposits and the restoration provision (adjusted to ROU). New records start as "
                         "Draft; select one and click Approve to include it in the accounts.")


class TerminationPage(WorkflowPage):
    def __init__(self, app):
        super().__init__(app, "terminations",
                         "Full termination derecognises the ROU and lease liability; the deposit refund / forfeiture and "
                         "the restoration provision can be settled in the same entry. Partial termination is a decrease "
                         "in scope: rent and fixed-amount escalations reduce by the surrendered %. Several partial "
                         "terminations are allowed. Approve a record to include it in the accounts.")


class RentFreePage(RegisterPage):
    def __init__(self, app):
        super().__init__(app, "rent_free",
                         "Rent-free (or part rent-waiver) periods anywhere in the lease term, as agreed in the contract. "
                         "They form part of the lease payments and are NOT lease modifications. Dates in the middle "
                         "of a month are pro-rated by days.")

    def detail_html(self, row):
        res = self.svc.calculate(row["lease_id"])
        a, b = parse_date(row["start_date"]), parse_date(row["end_date"])
        rows = [[p.period_start, p.due_date, p.revised_rent, p.rent_free_days, p.eligible_payment]
                for p in res.effective_payments if p.period_start <= b and p.period_end >= a]
        return (f"<h3>Payments affected by {row['rent_free_ref']} ({a:%d-%m-%Y} to {b:%d-%m-%Y})</h3>" +
                html_table(["Period start", "Due date", "Contract rent (p.m.)", "Rent-free days", "Payment"], rows))


class DepositPage(RegisterPage):
    def __init__(self, app):
        super().__init__(app, "deposits",
                         "Original deposits, additional deposits, refunds and forfeitures. Interest-free (or below-market "
                         "interest) refundable deposits are measured at fair value; the difference from the amount paid is "
                         "added to the ROU of the same lease and depreciated over the lease term. Additional deposits are "
                         "NOT lease modifications.")
        # second tab: deposit master (summary per lease)
        self.root.removeWidget(self.split)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.split, "Movement register")
        master = QWidget()
        lay = QVBoxLayout(master)
        self.as_at = MonthPicker(date(2027, 4, 1))
        lay.addWidget(hbox(self.as_at, button("Refresh", self.refresh_master, True),
                           button("Export deposit calculation report (Excel)", self.export_report)))
        self.master = SearchableTable([
            ("lease_id", "Lease ID", ""), ("location", "Location", ""), ("original", "Original deposit", "money"),
            ("additions", "Additional deposits", "money"), ("refunds", "Refunded", "money"),
            ("forfeited", "Forfeited", "money"), ("nominal", "Nominal balance", "money"),
            ("carrying", "Carrying amount (amortised cost)", "money"),
            ("discount_rou", "Discount added to ROU", "money"), ("unwinding", "Unwinding to date", "money"),
            ("refund_date", "Expected refund", "date")])
        lay.addWidget(self.master)
        self.tabs.addTab(master, "Security Deposit Master (summary)")
        self.root.addWidget(self.tabs, 1)
        self.as_at.month.currentIndexChanged.connect(self.refresh_master)
        self.as_at.year.valueChanged.connect(self.refresh_master)

    def refresh(self):
        super().refresh()
        self.refresh_master()

    def refresh_master(self):
        m = self.as_at.value()
        rows = []
        for lid, res in self.svc.calculate_all().items():
            if not res.lease.deposits:
                continue
            upto = [dm for dm in res.lease.deposits if month_start(dm.movement_date) <= m]
            tot = lambda kinds: sum((dm.amount for dm in upto if dm.kind in kinds), ZERO)
            term = [e.amounts for e in res.events if e.kind == "TERMINATION" and month_start(e.event_date) <= m]
            term_refund = sum((a.get("deposit_refund", ZERO) for a in term), ZERO)
            term_forfeit = sum((a.get("deposit_forfeit", ZERO) for a in term), ZERO)
            row = res.month(m) or (res.months[-1] if res.months and res.months[-1].month < m else None)
            unw = sum((r.values["sd_unwinding"] for r in res.months if r.month <= m), ZERO)
            disc = sum((t["discount_to_rou"] for t in res.deposit_tranches if month_start(t["date"]) <= m), ZERO)
            open_tr = [t for t in res.deposit_tranches if t["outstanding"] > 0]
            rows.append({"lease_id": lid, "location": res.lease.location, "original": tot(("Original",)),
                         "additions": tot(("Addition",)), "refunds": tot(("Refund",)) + term_refund,
                         "forfeited": tot(("Forfeiture",)) + term_forfeit,
                         "nominal": row.values["sd_nominal_close"] if row else ZERO,
                         "carrying": row.values["sd_close"] if row else ZERO, "discount_rou": disc, "unwinding": unw,
                         "refund_date": min((t["current_refund_date"] for t in open_tr), default=None)})
        if rows:
            total = {k: sum((r[k] for r in rows), ZERO) for k in ("original", "additions", "refunds", "forfeited",
                                                                   "nominal", "carrying", "discount_rou", "unwinding")}
            rows.append(dict(total, lease_id="Total", location="", refund_date=None, _bold=True))
        self.master.set_rows(rows)

    def export_report(self):
        path = save_file_dialog(self, "Deposit calculation report", "Security_Deposit_Calculation_Report.xlsx")
        if path:
            xl.export_deposit_report(self.svc.calculate_all(), path)
            info(self, "Exported", path)

    def detail_html(self, row):
        res = self.svc.calculate(row["lease_id"])
        ev = _event_html(res, row["deposit_ref"])
        bal, rows = ZERO, []
        for dm in sorted(res.lease.deposits, key=lambda x: x.movement_date):
            opening = bal
            out = dm.kind in ("Refund", "Forfeiture")
            bal += -dm.amount if out else dm.amount
            rows.append([dm.ref, dm.movement_date, dm.kind, opening, "" if out else dm.amount,
                         dm.amount if out else "", bal,
                         "Interest-free" if dm.interest_free else f"Interest-bearing {dm.contract_rate}%",
                         dm.expected_refund_date or res.versions[-1].end_date])
        tr_rows = [[t["ref"], t["date"], t["nominal"], t["market_rate"], t["contract_rate"], t["fair_value"],
                    t["discount_to_rou"], t["initial_refund_date"], t["current_refund_date"], t["outstanding"]]
                   for t in res.deposit_tranches]
        return (f"<h3>Security deposit movements - {row['lease_id']}</h3>" +
                html_table(["Reference", "Date", "Type", "Existing balance", "Addition", "Refund / forfeit",
                            "Closing balance", "Interest", "Expected refund"], rows) +
                "<h3>Transaction-wise fair value working</h3>" +
                html_table(["Tranche", "Date", "Amount", "Market rate %", "Interest paid %", "Fair value",
                            "Discount added to ROU", "Refund date (original)", "Refund date (current)",
                            "Outstanding"], tr_rows) + "<br>" + ev)


# =========================================================================== payment schedule
class PaymentSchedulePage(Page):
    title = "Lease Payment Schedule"
    subtitle = ("Generated automatically from the lease terms and escalation register. Upload actual payments "
                "(date / amount) through Excel to track payment status. Superseded rows belong to terms replaced by a "
                "modification or termination.")

    def __init__(self, app):
        super().__init__(app)
        self.lease = QComboBox()
        self.lease.currentIndexChanged.connect(self.load)
        self.root.addWidget(hbox("Lease", self.lease, button("Export to Excel", self.export, True),
                                 button("Upload actual payments", self.upload),
                                 button("Download actuals template", self.template)))
        self.table = SearchableTable([
            ("lease_id", "Lease ID", ""), ("version", "Version", ""), ("period_no", "Period", "int"),
            ("month", "Month", ""), ("due_date", "Payment due date", "date"), ("timing", "Advance / Arrears", ""),
            ("opening_rent", "Opening rent", "money"), ("escalation", "Escalation amount", "money"),
            ("revised_rent", "Revised rent", "money"), ("rent_free", "Rent-free days", "int"),
            ("eligible", "Eligible lease payment", "money"), ("non_lease", "Non-lease component", "money"),
            ("gst", "GST", "money"), ("total", "Total payable", "money"), ("status", "Payment status", ""),
            ("actual_date", "Actual payment date", "date"), ("actual_amount", "Actual amount", "money"),
            ("accounted", "Accounted", "")])
        self.table.model.highlight = lambda r: QColor("#F2F2F2") if r.get("accounted") != "Yes" else None
        self.root.addWidget(self.table, 1)

    def refresh(self):
        cur = self.lease.currentText()
        self.lease.blockSignals(True)
        self.lease.clear()
        self.lease.addItems(self.repo.lease_ids())
        if cur:
            self.lease.setCurrentText(cur)
        self.lease.blockSignals(False)
        self.load()

    def rows(self):
        lid = self.lease.currentText()
        if not lid:
            return []
        res = self.svc.calculate(lid)
        actuals = {}
        for a in self.repo.list_rows("payment_actuals", lid):
            actuals.setdefault(a["due_date"], []).append(a)
        eff = {id(p) for p in res.effective_payments}
        out = []
        today = date.today()
        for p in res.payments:
            acts = actuals.get(p.due_date.isoformat(), [])
            paid = sum((D(a["actual_amount"]) for a in acts), ZERO)
            if id(p) not in eff:
                status = "Superseded"
            elif paid >= p.total_payable and p.total_payable > 0:
                status = "Paid"
            elif paid > 0:
                status = "Partially paid"
            elif p.total_payable == 0:
                status = "Rent-free"
            else:
                status = "Unpaid - overdue" if p.due_date < today else "Not yet due"
            out.append({"lease_id": lid, "version": p.version_label, "period_no": p.period_no,
                        "month": p.period_start.strftime("%b-%Y"), "due_date": p.due_date, "timing": p.timing,
                        "opening_rent": p.opening_rent, "escalation": p.escalation_amount,
                        "revised_rent": p.revised_rent, "rent_free": p.rent_free_days, "eligible": p.eligible_payment,
                        "non_lease": p.non_lease, "gst": p.gst, "total": p.total_payable, "status": status,
                        "actual_date": acts[-1]["actual_payment_date"] if acts else None,
                        "actual_amount": paid if acts else None,
                        "accounted": "Yes" if id(p) in eff else "Superseded"})
        return out

    def load(self):
        self.table.set_rows(self.rows())

    def export(self):
        path = save_file_dialog(self, "Export payment schedule", f"Payment_Schedule_{self.lease.currentText()}.xlsx")
        if path:
            cols = self.table.model.columns
            xl.export_rows([c[1] for c in cols], [[r.get(c[0]) for c in cols] for r in self.rows()], path,
                           "Payment schedule", ["money" == c[2] and "decimal" or c[2] for c in cols])
            info(self, "Exported", path)

    def template(self):
        path = save_file_dialog(self, "Actuals template", f"Payment_Actuals_{self.lease.currentText()}.xlsx")
        if not path:
            return
        reg = REGISTERS["payment_actuals"]
        rows = [{"payment_ref": f"{r['lease_id']}-{r['due_date']:%Y%m%d}", "lease_id": r["lease_id"],
                 "due_date": r["due_date"]} for r in self.rows() if r["accounted"] == "Yes"]
        xl.write_template(reg, path)
        from openpyxl import load_workbook
        wb = load_workbook(path)
        ws = wb["Data"]
        for i, r in enumerate(rows, 2):
            ws.cell(row=i, column=1, value=r["payment_ref"])
            ws.cell(row=i, column=2, value=r["lease_id"])
            c = ws.cell(row=i, column=3, value=r["due_date"])
            c.number_format = "DD-MMM-YYYY"
        wb.save(path)
        info(self, "Template saved", f"{path}\n\nFill actual payment date and amount, then use 'Upload actual payments'.")

    def upload(self):
        path = open_file_dialog(self, "Upload actual payments")
        if not path:
            return
        res = xl.import_register(self.repo, "payment_actuals", path, update_existing=True)
        if res.ok:
            info(self, "Upload complete", f"{res.imported} payment record(s) updated.")
        else:
            error(self, "Upload failed", "\n".join(f"Row {r}: {m}" for r, _, m in res.errors[:12]) +
                  f"\n\nError report: {res.error_report}")
        self.load()


# =========================================================================== calculations
class CalculationsPage(Page):
    title = "Lease Calculations"
    subtitle = "Lease-wise Ind AS 116 workings: initial measurement, liability (effective interest), ROU and deposits."

    def __init__(self, app):
        super().__init__(app)
        self.lease = QComboBox()
        self.lease.currentIndexChanged.connect(self.load)
        self.root.addWidget(hbox("Lease", self.lease, button("Export lease workings to Excel", self.export, True),
                                 button("Export consolidated schedules (all leases)", self.export_all)))
        self.tabs = QTabWidget()
        self.summary = QTextBrowser()
        self.pv = SearchableTable([("period_no", "Period", "int"), ("due_date", "Due date", "date"),
                                   ("monthly_rent", "Monthly rent", "money"), ("payment", "Lease payment", "money"),
                                   ("t_months", "t (months)", ""), ("discount_factor", "Discount factor", ""),
                                   ("present_value", "Present value", "money")], search=False)
        from ..excel.workbook import LIAB_COLS, PROV_COLS, ROU_COLS, SD_COLS
        mk = lambda cols: SearchableTable([("month", "Month", "")] + [(k, h, "money") for k, h in cols], search=False)
        self.liab, self.rou, self.sd, self.prov = mk(LIAB_COLS), mk(ROU_COLS), mk(SD_COLS), mk(PROV_COLS)
        self.compare = SearchableTable([("month", "Month", "")], search=False)
        self.events = QTextBrowser()
        for w, t in ((self.summary, "Summary"), (self.pv, "Initial PV workings"), (self.liab, "Lease liability"),
                     (self.rou, "ROU asset"), (self.sd, "Security deposit"), (self.prov, "Restoration provision"),
                     (self.compare, "Version comparison"), (self.events, "Events")):
            self.tabs.addTab(w, t)
        self.root.addWidget(self.tabs, 1)

    def refresh(self):
        cur = self.lease.currentText()
        self.lease.blockSignals(True)
        self.lease.clear()
        self.lease.addItems(self.repo.lease_ids())
        if cur:
            self.lease.setCurrentText(cur)
        self.lease.blockSignals(False)
        self.load()

    def load(self):
        lid = self.lease.currentText()
        if not lid:
            return
        res = self.svc.calculate(lid)
        L, s = res.lease, res.summary
        basis = self.svc.basis()
        items = [("Commencement", L.commencement), ("Lease end (current terms)", res.versions[-1].end_date),
                 ("IBR % p.a.", L.annual_rate),
                 ("Monthly rate", f"{s['monthly_rate']:.9f} ({basis.rate_basis}, {basis.time_basis} time basis)"),
                 ("Payment terms", f"Every {L.frequency_months} month(s) in {L.timing.lower()}"),
                 ("Present value of lease payments = initial lease liability", s["initial_liability"]),
                 ("Add: prepaid lease rentals", L.prepaid), ("Add: initial direct costs", L.idc),
                 ("Add: restoration / dismantling provision", L.restoration),
                 ("Less: lease incentives received", -L.incentives), ("Add: other adjustments", L.other_adj),
                 ("Add: security deposit discount (amount paid - fair value)", s["sd_discount_initial"]),
                 ("Initial ROU asset (incl. deposit discount)", s["initial_rou"]),
                 ("Deposit discount on later additional deposits (added to ROU)", s["sd_discount_later"]),
                 ("Total lease payments accounted", s["total_lease_payments"]),
                 ("Total interest", s["total_interest"]), ("Total depreciation", s["total_depreciation"])]
        warn = "".join(f"<p style='color:#C00000'>⚠ {w}</p>" for w in res.warnings)
        ver = "".join(f"<li>{v.label}: from {v.anchor:%d-%m-%Y} to {v.end_date:%d-%m-%Y}, base rent "
                      f"{fmt_inr(v.base_rent)}, IBR {v.annual_rate}%</li>" for v in res.versions)
        self.summary.setHtml(f"<h3>{lid} - {L.location}</h3>{warn}" + html_table(["Item", "Value"], items) +
                             f"<h4>Calculation versions</h4><ul>{ver}</ul>")
        self.pv.set_rows([dict(w, t_months=f"{w['t_months']:.4f}", discount_factor=f"{w['discount_factor']:.8f}")
                          for w in res.initial_workings])
        rows = [dict(r.values, month=r.month.strftime("%b-%Y"), _sort_month=r.month.isoformat()) for r in res.months]
        cols, crows = xl.version_comparison(res)
        self.compare.model.columns = [("month", "Month", "")] + [(c, c, "money") for c in cols]
        self.compare.set_rows(crows)
        for t in (self.liab, self.rou, self.sd, self.prov):
            t.set_rows(rows)
        self.events.setHtml("".join(_event_html(res, e.ref) + "<br>" for e in res.events if e.kind != "INIT"))

    def export(self):
        lid = self.lease.currentText()
        path = save_file_dialog(self, "Export workings", f"Lease_Workings_{lid}.xlsx")
        if path:
            b = self.svc.basis()
            xl.export_lease_workbook(self.svc.calculate(lid), path, f"{b.time_basis} / {b.rate_basis}")
            info(self, "Exported", path)

    def export_all(self):
        path = save_file_dialog(self, "Export consolidated schedules", "Consolidated_Lease_Schedules.xlsx")
        if path:
            xl.export_consolidated_schedules(self.svc.calculate_all(), path)
            info(self, "Exported", path)


# =========================================================================== monthly accounting
class MonthlyAccountingPage(Page):
    title = "Monthly Accounting / Month-End Closure"
    subtitle = ("Select a month and click 'Generate monthly entries'. All journals are balanced and stored as a "
                "Draft batch; duplicate generation is blocked once a batch is Approved or Posted. "
                "(Full 14-step closure workflow and GL reconciliation: Phase 3.)")

    def __init__(self, app):
        super().__init__(app)
        self.picker = MonthPicker(date(2027, 4, 1))
        self.status = QLabel()
        self.status.setObjectName("batchStatus")
        self.root.addWidget(hbox(self.picker, button("Generate monthly entries", self.generate, True),
                                 button("Regenerate draft", self.regenerate), button("Approve", self.approve),
                                 button("Revert to draft", self.revert),
                                 button("Mark as posted", self.post), button("Export Excel / ERP", self.export),
                                 None, self.status))
        self.f_lease, self.f_entity, self.f_loc, self.f_type, self.f_status = (QComboBox() for _ in range(5))
        for f in (self.f_lease, self.f_entity, self.f_loc, self.f_type, self.f_status):
            f.currentIndexChanged.connect(self.apply_filters)
        self.root.addWidget(hbox("Lease", self.f_lease, "Entity", self.f_entity, "Location", self.f_loc,
                                 "Journal type", self.f_type, "Status", self.f_status))
        self.tabs = QTabWidget()
        self.lines = SearchableTable([("lease_id", "Lease ID", ""), ("accounting_date", "Date", "date"),
                                      ("voucher_no", "Voucher", ""), ("journal_type", "Journal type", ""),
                                      ("account_code", "Account code", ""), ("account_name", "Account name", ""),
                                      ("debit", "Debit", "money"), ("credit", "Credit", "money"),
                                      ("narration", "Narration", ""), ("location", "Location", ""),
                                      ("entity", "Entity", ""), ("calc_ref", "Calculation ref", ""),
                                      ("status", "Status", "")])
        self.accounts = SearchableTable([("account_code", "Account code", ""), ("account_name", "Account name", ""),
                                         ("debit", "Debit", "money"), ("credit", "Credit", "money"),
                                         ("net", "Net (Dr + / Cr -)", "money")], search=False)
        self.bal = SearchableTable([("lease_id", "Lease ID", ""), ("location", "Location", ""),
                                    ("liab_open", "Opening liability", "money"), ("liab_close", "Closing liability", "money"),
                                    ("liab_current", "Current", "money"), ("liab_non_current", "Non-current", "money"),
                                    ("rou_open", "Opening ROU", "money"), ("rou_close", "Closing ROU", "money"),
                                    ("sd_open", "Opening SD", "money"), ("sd_close", "Closing SD (carrying)", "money"),
                                    ("sd_nominal_close", "SD nominal", "money")], search=False)
        self.tabs.addTab(self.lines, "Journal lines (lease-wise)")
        self.tabs.addTab(self.accounts, "Consolidated - account-wise summary")
        self.tabs.addTab(self.bal, "Opening / closing balances")
        self.root.addWidget(self.tabs, 1)
        self.totals = QLabel()
        self.totals.setObjectName("totals")
        self.root.addWidget(self.totals)
        self.all_lines = []
        self.picker.month.currentIndexChanged.connect(self.refresh)
        self.picker.year.valueChanged.connect(self.refresh)

    def refresh(self):
        m = self.picker.value()
        b = self.svc.batch(m)
        closed = self.svc.month_closed(m)
        if b:
            self.status.setText(f"{m:%B %Y}: batch <b>{b['status']}</b> - generated {b['generated_at']} by "
                                f"{b['generated_by']}" + (" - month CLOSED" if closed else ""))
            rows = self.svc.stored_lines(m)
            for r in rows:
                r["debit"], r["credit"] = D(r["debit"]), D(r["credit"])
        else:
            self.status.setText(f"{m:%B %Y}: no journals generated yet")
            rows = []
        self.all_lines = rows
        self._fill_filters()
        self.apply_filters()
        res = self.svc.calculate_all()
        bal = []
        tot = {}
        for lid, r in res.items():
            row = r.month(m)
            if row is None:
                continue
            d = dict(row.values, lease_id=lid, location=r.lease.location)
            bal.append(d)
            for k, v in row.values.items():
                tot[k] = tot.get(k, ZERO) + v
        if bal:
            bal.append(dict(tot, lease_id="Total", location="", _bold=True))
        self.bal.set_rows(bal)

    def _fill_filters(self):
        def fill(combo, values):
            cur = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(["All"] + sorted({v for v in values if v}))
            if cur:
                combo.setCurrentText(cur)
            combo.blockSignals(False)
        fill(self.f_lease, [l["lease_id"] for l in self.all_lines])
        fill(self.f_entity, [l["entity"] for l in self.all_lines])
        fill(self.f_loc, [l["location"] for l in self.all_lines])
        fill(self.f_type, [l["journal_type"] for l in self.all_lines])
        fill(self.f_status, ["Draft", "Approved", "Posted"])

    def filtered(self):
        out = []
        for l in self.all_lines:
            ok = True
            for combo, key in ((self.f_lease, "lease_id"), (self.f_entity, "entity"), (self.f_loc, "location"),
                               (self.f_type, "journal_type"), (self.f_status, "status")):
                v = combo.currentText()
                if v and v != "All" and l[key] != v:
                    ok = False
            if ok:
                out.append(l)
        return out

    def apply_filters(self):
        rows = self.filtered()
        self.lines.set_rows(rows)
        agg = {}
        for l in rows:
            k = (l["account_code"], l["account_name"])
            d, c = agg.get(k, (ZERO, ZERO))
            agg[k] = (d + l["debit"], c + l["credit"])
        acc = [{"account_code": k[0], "account_name": k[1], "debit": d, "credit": c, "net": d - c}
               for k, (d, c) in sorted(agg.items())]
        td = sum((l["debit"] for l in rows), ZERO)
        tc = sum((l["credit"] for l in rows), ZERO)
        if acc:
            acc.append({"account_code": "", "account_name": "Total", "debit": td, "credit": tc, "net": td - tc,
                        "_bold": True})
        self.accounts.set_rows(acc)
        vouchers = len({l["voucher_no"] for l in rows})
        ok = "BALANCED ✔" if td == tc else "NOT BALANCED ✘"
        self.totals.setText(f"Lines: {len(rows)}   Vouchers: {vouchers}   Total debit: {fmt_inr(td)}   "
                            f"Total credit: {fmt_inr(tc)}   {ok if rows else ''}")

    def generate(self, regenerate=False):
        m = self.picker.value()
        try:
            lines = self.svc.generate_month(m, regenerate=regenerate)
        except ValidationError as e:
            return error(self, "Cannot generate", "\n".join(e.errors))
        self.refresh()
        info(self, "Journals generated", f"{len(lines)} journal lines generated for {m:%B %Y} "
                                         f"({len({l.voucher_no for l in lines})} vouchers) and saved as Draft.")

    def regenerate(self):
        if confirm(self, "Regenerate", "Replace the existing DRAFT journals for this month with a fresh calculation?"):
            self.generate(regenerate=True)

    def _status(self, status):
        m = self.picker.value()
        if not confirm(self, status, f"Mark all journals of {m:%B %Y} as {status}?"):
            return
        reason, ok = QInputDialog.getText(self, status, "Approval reference / remarks:")
        if not ok:
            return
        try:
            self.svc.set_batch_status(m, status, reason)
        except ValidationError as e:
            return error(self, status, "\n".join(e.errors))
        self.refresh()

    def approve(self):
        self._status("Approved")

    def revert(self):
        m = self.picker.value()
        reason, ok = QInputDialog.getText(self, "Revert to draft", f"Reason for returning the approved journals of "
                                                                     f"{m:%B %Y} to Draft:")
        if not ok:
            return
        try:
            self.svc.set_batch_status(m, "Draft", reason)
        except ValidationError as e:
            return error(self, "Revert to draft", "\n".join(e.errors))
        self.refresh()

    def post(self):
        self._status("Posted")

    def export(self):
        m = self.picker.value()
        if not self.all_lines:
            return info(self, "Export", "Generate the journals first.")
        path = save_file_dialog(self, "Export journals", f"Lease_Journals_{ym(m)}.xlsx")
        if path:
            s = self.svc.db.settings()
            xl.export_journals(self.filtered(), path, m, self.svc.calculate_all(), s.get("erp_journal_source", "LEASE"),
                               s.get("company_name", ""))
            if len(self.filtered()) == len(self.all_lines):
                self.svc.mark_exported(m)         # month-end step 13 (full export only)
            info(self, "Exported", f"{path}\n\nSheets: Journal lines, ERP upload, Account summary, By journal type, "
                                   "Lease balances.")


# =========================================================================== placeholders for later phases
class GLReconPage(Page):
    title = "GL Reconciliation"
    subtitle = ("Upload the month's GL balances (debit +, credit -; P&L accounts as financial-year-to-date) and compare "
                "them with the lease schedules. Differences above the tolerance in Settings must be explained before the "
                "month can be closed.")

    def __init__(self, app):
        super().__init__(app)
        self.picker = MonthPicker(date(2027, 4, 1))
        self.entity = QComboBox()
        self.root.addWidget(hbox(self.picker, "Entity", self.entity, button("Reconcile", self.refresh, True),
                                 button("Download GL upload template", self.template),
                                 button("Upload GL balances", self.upload),
                                 button("Explain / resolve difference", self.explain),
                                 button("Export reconciliation", self.export)))
        self.status = QLabel()
        self.root.addWidget(self.status)
        self.table = SearchableTable([
            ("account_code", "Account code", ""), ("account_name", "Account name", ""), ("type", "Type", ""),
            ("schedule_balance", "Schedule balance", "money"), ("gl_balance", "GL balance", "money"),
            ("difference", "Difference (GL - schedule)", "money"), ("status", "Resolution status", ""),
            ("reason", "Reason", ""), ("updated_by", "Reviewed by", ""), ("updated_at", "Reviewed on", "")],
            search=False)
        colors = {"Matched": "#E2EFDA", "Open": "#FCE4D6", "Explained": "#FFF2CC", "Resolved": "#E2EFDA"}
        self.table.model.highlight = lambda r: QColor(colors[r["status"]]) if r.get("status") in colors else None
        self.root.addWidget(self.table, 1)
        self.table.view.doubleClicked.connect(lambda _: self.explain())
        self.picker.month.currentIndexChanged.connect(self.refresh)
        self.picker.year.valueChanged.connect(self.refresh)
        self.entity.currentIndexChanged.connect(self.refresh)
        self.rows = []

    def ent(self):
        t = self.entity.currentText()
        return "" if t in ("", "All entities") else t

    def refresh(self):
        cur = self.entity.currentText()
        self.entity.blockSignals(True)
        self.entity.clear()
        self.entity.addItems(["All entities"] + self.svc.close.entities())
        if cur:
            self.entity.setCurrentText(cur)
        self.entity.blockSignals(False)
        m = self.picker.value()
        self.rows = self.svc.close.reconcile(m, self.ent())
        self.table.set_rows(self.rows)
        n_gl = sum(1 for r in self.rows if r["gl_balance"] is not None)
        open_ = [r for r in self.rows if r["status"] == "Open"]
        tol = self.svc.db.settings().get("recon_tolerance", "1")
        self.status.setText(f"{m:%B %Y} ({self.svc.close.status(m)}): GL balances for {n_gl} of {len(self.rows)} "
                            f"accounts; {len(open_)} unexplained difference(s); tolerance Rs {tol}")

    def template(self):
        path = save_file_dialog(self, "GL template", f"GL_Balance_Upload_{ym(self.picker.value())}.xlsx")
        if path:
            xl.write_gl_template(path, self.svc.db.accounts(), self.picker.value())
            info(self, "Saved", path)

    def upload(self):
        path = open_file_dialog(self, "Upload GL balances")
        if not path:
            return
        n, errors, report = self.svc.close.import_gl(path)
        if errors:
            error(self, "Upload failed - nothing was imported",
                  "\n".join(f"Row {r}: {m}" for r, m in errors[:12]) + f"\n\nError report: {report}")
            open_path(report)
        else:
            info(self, "GL balances uploaded", f"{n} balance(s) uploaded.")
        self.refresh()

    def explain(self):
        row = self.table.selected_row()
        if not row:
            return info(self, "Explain", "Select an account first.")
        if row["status"] in ("Matched", "No GL balance"):
            return info(self, "Explain", f"{row['account_code']}: {row['status']} - nothing to explain.")
        status, ok = QInputDialog.getItem(self, "Resolution status", f"{row['account_name']} - difference "
                                          f"{fmt_inr(row['difference'])}\n\nStatus:", ["Explained", "Resolved", "Open"],
                                          0, False)
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "Reason", "Reason for the difference / how it was resolved:",
                                          text=row.get("reason") or "")
        if not ok:
            return
        try:
            self.svc.close.explain(self.picker.value(), self.ent(), row["account_key"], reason, status)
        except ValidationError as e:
            return error(self, "Explain", "\n".join(e.errors))
        self.refresh()

    def export(self):
        m = self.picker.value()
        path = save_file_dialog(self, "Export reconciliation", f"GL_Reconciliation_{ym(m)}.xlsx")
        if path:
            cols = self.table.model.columns
            xl.export_rows([c[1] for c in cols], [[r.get(c[0]) for c in cols] for r in self.rows], path,
                           f"GL recon {ym(m)}", ["money" == c[2] and "decimal" or "text" for c in cols])
            info(self, "Exported", path)


class ClosurePage(Page):
    title = "Month-End Closure"
    subtitle = ("Work through the 14 steps. 'Run checks' validates the data and generates the monthly schedules; the "
                "other steps follow from Monthly Accounting and GL Reconciliation. Warnings must be acknowledged. "
                "A closed month is locked; reopening needs an approver, an approval reference and a reason.")

    def __init__(self, app):
        super().__init__(app)
        self.picker = MonthPicker(date(2027, 4, 1))
        self.root.addWidget(hbox(self.picker, button("Run checks", self.run_checks, True),
                                 button("Acknowledge warning", self.acknowledge),
                                 button("Close the month", self.close_month), button("Reopen month", self.reopen),
                                 None, ))
        self.state = QLabel()
        self.state.setObjectName("totals")
        self.root.addWidget(self.state)
        self.table = SearchableTable([("step", "Step", "int"), ("name", "Activity", ""), ("status", "Status", ""),
                                      ("detail", "Result", ""), ("acknowledged", "Warning acknowledged", "")],
                                     search=False)
        colors = {"Done": "#E2EFDA", "Warning": "#FFF2CC", "Failed": "#FCE4D6", "Pending": "#F2F2F2"}
        self.table.model.highlight = lambda r: QColor("#E2EFDA") if r.get("ok") else QColor(colors.get(r["status"],
                                                                                                         "#ffffff"))
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        self.hist = QTextBrowser()
        split.addWidget(self.hist)
        split.setSizes([460, 200])
        self.root.addWidget(split, 1)
        self.picker.month.currentIndexChanged.connect(self.refresh)
        self.picker.year.valueChanged.connect(self.refresh)

    def refresh(self):
        m = self.picker.value()
        me = self.svc.close
        steps = me.checklist(m)
        self.table.set_rows(steps)
        self.table.view.setColumnWidth(3, 620)
        done = sum(1 for s in steps if s["ok"])
        self.state.setText(f"{m:%B %Y}: {me.status(m)} - {done} of 14 steps complete"
                           + (f"   (latest closed month: {me.latest_closed():%B %Y})" if me.latest_closed() else ""))
        ev = [[e["ts"], e["action"], e["user"], e["approver"] or "", e["reference"] or "", e["reason"] or ""]
              for e in me.history(m)]
        arch = [[a["batch_version"], a["archived_at"], a["archived_by"], a["lines"], a["archive_reason"]]
                for a in me.archived_versions(m)]
        self.hist.setHtml("<h3>Closing / reopening history</h3>" +
                          (html_table(["When", "Action", "User", "Approver", "Reference", "Reason"], ev) if ev else
                           "<i>None</i>") + "<h3>Archived journal versions (kept, never overwritten)</h3>" +
                          (html_table(["Version", "Archived", "By", "Lines", "Reason"], arch) if arch else "<i>None</i>"))

    def run_checks(self):
        try:
            self.svc.close.run_schedules(self.picker.value())
        except ValidationError as e:
            return error(self, "Run checks", "\n".join(e.errors))
        self.refresh()

    def acknowledge(self):
        row = self.table.selected_row()
        if not row or row["status"] != "Warning":
            return info(self, "Acknowledge", "Select a step with status 'Warning'.")
        remark, ok = QInputDialog.getText(self, "Acknowledge warning",
                                          f"Step {row['step']} - {row['name']}\n\n{row['detail'][:400]}\n\nRemark:")
        if not ok:
            return
        try:
            self.svc.close.acknowledge(self.picker.value(), row["step"], remark)
        except ValidationError as e:
            return error(self, "Acknowledge", "\n".join(e.errors))
        self.refresh()

    def close_month(self):
        m = self.picker.value()
        if not confirm(self, "Close the month", f"Close {m:%B %Y}? The month will be locked against changes."):
            return
        remark, ok = QInputDialog.getText(self, "Close the month", "Closing remark (optional):")
        if not ok:
            return
        try:
            self.svc.close.close(m, remark)
        except ValidationError as e:
            return error(self, "Cannot close", "\n".join(e.errors))
        info(self, "Closed", f"{m:%B %Y} is closed and locked.")
        self.refresh()

    def reopen(self):
        m = self.picker.value()
        if not confirm(self, "Reopen month", f"Reopen {m:%B %Y}? Its journals will be archived and must be "
                                             "regenerated, approved and exported again."):
            return
        approver, ok = QInputDialog.getText(self, "Reopen", "Approved by (name):")
        if not ok:
            return
        ref, ok = QInputDialog.getText(self, "Reopen", "Approval reference:")
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "Reopen", "Reason for reopening:")
        if not ok:
            return
        try:
            self.svc.close.reopen(m, approver, ref, reason)
        except ValidationError as e:
            return error(self, "Cannot reopen", "\n".join(e.errors))
        info(self, "Reopened", f"{m:%B %Y} reopened. Regenerate the journals in Monthly Accounting.")
        self.refresh()


class ReportsPage(Page):
    title = "Reports - Ind AS 116 Disclosures"
    subtitle = ("Choose the reporting period and entity, preview the disclosures, then export to Excel or PDF. All "
                "figures come from the lease schedules (the same numbers as the journals); internal checks confirm "
                "every movement table rolls forward.")

    def __init__(self, app):
        super().__init__(app)
        self.p_from = MonthPicker(date(2027, 4, 1))
        self.p_to = MonthPicker(date(2028, 3, 1))
        self.entity = QComboBox()
        self.root.addWidget(hbox("From", self.p_from, "To", self.p_to, "Entity", self.entity,
                                 button("Current financial year", self.set_fy),
                                 button("Preview", self.preview, True), button("Export Excel", self.to_excel),
                                 button("Export PDF", self.to_pdf)))
        self.root.addWidget(hbox(button("Consolidated liability / ROU / deposit schedules (Excel)", self.sched),
                                 button("Export all master data (Excel)", self.master)))
        self.tabs = QTabWidget()
        self.root.addWidget(self.tabs, 1)
        self.pack = None

    def refresh(self):
        cur = self.entity.currentText()
        self.entity.blockSignals(True)
        self.entity.clear()
        self.entity.addItems(["All entities"] + self.svc.close.entities())
        if cur:
            self.entity.setCurrentText(cur)
        self.entity.blockSignals(False)
        if self.pack is None:
            self.preview()

    def set_fy(self):
        m = self.p_to.value()
        fy = date(m.year if m.month >= 4 else m.year - 1, 4, 1)
        self.p_from.month.setCurrentIndex(3)
        self.p_from.year.setValue(fy.year)
        self.p_to.month.setCurrentIndex(2)
        self.p_to.year.setValue(fy.year + 1)
        self.preview()

    def build(self):
        from ..reports import build_pack
        ent = self.entity.currentText()
        return build_pack(self.svc, self.p_from.value(), self.p_to.value(), "" if ent in ("", "All entities") else ent)

    def preview(self):
        from ..report_export import money
        try:
            self.pack = self.build()
        except ValueError as exc:
            return error(self, "Reports", str(exc))
        self.tabs.clear()
        chk = "".join(f"<tr><td>{d}</td><td style='color:{'#2E7D32' if ok else '#C00000'}'>"
                      f"{'OK' if ok else 'CHECK - ' + det}</td></tr>" for d, ok, det in self.pack.checks)
        w = QTextBrowser()
        w.setHtml(f"<h3>{self.pack.company} - Ind AS 116 lease disclosures</h3><p>Period {self.pack.start:%B %Y} to "
                  f"{self.pack.end:%B %Y} - {self.pack.entity or 'all entities'}</p><h4>Internal checks</h4>"
                  f"<table cellpadding='4' border='1' style='border-collapse:collapse'>{chk}</table>")
        self.tabs.addTab(w, "Checks")
        for t in self.pack.tables:
            head = "".join(f"<th>{h}</th>" for h in t.headers)
            body = ""
            for i, row in enumerate(t.rows):
                cells = "".join(
                    f"<td align='right'>{money(v)}</td>" if isinstance(v, Decimal) and j >= t.money_from
                    else f"<td>{'&nbsp;' * 4 if str(v).startswith('  ') else ''}{str(v).strip()}</td>"
                    for j, v in enumerate(row))
                style = " style='font-weight:bold;background:#DDEBF7'" if i in t.total_rows else ""
                body += f"<tr{style}>{cells}</tr>"
            w = QTextBrowser()
            w.setHtml(f"<h3>{t.title}</h3><table cellspacing='0' cellpadding='4' border='1' "
                      f"style='border-collapse:collapse'><tr style='background:#1F4E78;color:white'>{head}</tr>{body}"
                      f"</table><p style='color:#555'>{t.note}</p>")
            short = {"summary": "Summary", "rou": "ROU assets", "liability": "Lease liability", "maturity": "Maturity",
                     "pnl": "Profit or loss", "cash": "Cash flows", "additions": "Additions",
                     "changes": "Modifications / terminations", "deposits": "Deposits", "restoration": "Restoration",
                     "register": "Register"}
            self.tabs.addTab(w, t.title.split(".")[0] + ". " + short.get(t.key, t.key))

    def _name(self, ext):
        return f"IndAS116_Disclosures_{self.p_from.value():%Y-%m}_to_{self.p_to.value():%Y-%m}.{ext}"

    def to_excel(self):
        from ..report_export import export_excel
        path = save_file_dialog(self, "Export disclosures", self._name("xlsx"))
        if path:
            export_excel(self.build(), path)
            info(self, "Exported", path)

    def to_pdf(self):
        from ..report_export import export_pdf
        path = save_file_dialog(self, "Export disclosures (PDF)", self._name("pdf"), "PDF files (*.pdf)")
        if path:
            export_pdf(self.build(), path)
            info(self, "Exported", path)
            open_path(path)

    def sched(self):
        path = save_file_dialog(self, "Export", "Consolidated_Lease_Schedules.xlsx")
        if path:
            xl.export_consolidated_schedules(self.svc.calculate_all(), path)
            info(self, "Exported", path)

    def master(self):
        path = save_file_dialog(self, "Export", "Lease_Master_Data_Export.xlsx")
        if path:
            xl.export_all_master_data(self.repo, path)
            info(self, "Exported", path)


# =========================================================================== settings
class SettingsPage(Page):
    title = "Settings - Accounting Configuration"
    subtitle = ("Accounting judgements below must be approved by Finance. Changing the time / rate convention changes "
                "every calculation; approved / posted journals already stored are never altered.")

    def __init__(self, app):
        super().__init__(app)
        g = QGroupBox("General and accounting policy")
        form = QFormLayout(g)
        self.company = QLineEdit()
        self.time_basis = QComboBox()
        self.time_basis.addItems(["monthly", "actual_365"])
        self.time_basis.setToolTip("monthly: equal monthly periods (recommended). actual_365: day count like Excel XNPV.")
        self.rate_basis = QComboBox()
        self.rate_basis.addItems(["nominal", "effective"])
        self.rate_basis.setToolTip("nominal (default): monthly rate = IBR/12.  effective: monthly rate = (1+IBR)^(1/12)-1.")
        self.dep_rate = QLineEdit()
        self.dep_rate.setPlaceholderText("blank = use each lease's IBR")
        self.auto_backup = QComboBox()
        self.auto_backup.addItems(["Yes", "No"])
        self.keep = QSpinBox()
        self.keep.setRange(1, 365)
        self.threshold = QLineEdit()
        self.tolerance = QLineEdit()
        self.source = QLineEdit()
        form.addRow("Company name", self.company)
        form.addRow("Currency", QLabel("INR (₹)"))
        form.addRow("Financial year", QLabel("April to March"))
        form.addRow("Time basis for discounting", self.time_basis)
        form.addRow("IBR conversion to monthly rate", self.rate_basis)
        form.addRow("Depreciation method", QLabel("Straight-line over the lease term (prospective on remeasurement)"))
        form.addRow("Default deposit discount rate % p.a.", self.dep_rate)
        form.addRow("Approval threshold (INR)", self.threshold)
        form.addRow("GL reconciliation tolerance (INR)", self.tolerance)
        form.addRow("ERP journal source code", self.source)
        form.addRow("Automatic daily backup", self.auto_backup)
        form.addRow("Automatic backups to keep", self.keep)
        self.root.addWidget(g)
        self.root.addWidget(hbox(button("Save settings", self.save, True),
                                 button("Load sample (demo) data", self.sample),
                                 button("Download all Excel templates", self.templates)))
        g2 = QGroupBox("Journal account mapping (double-click a code or name to edit)")
        lay = QVBoxLayout(g2)
        self.acc = QTableWidget(0, 3)
        self.acc.setHorizontalHeaderLabels(["Mapping key", "Account code", "Account name"])
        self.acc.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        lay.addWidget(self.acc)
        lay.addWidget(hbox(button("Save account mapping", self.save_accounts, True)))
        self.root.addWidget(g2, 1)

    def refresh(self):
        s = self.svc.db.settings()
        self.company.setText(s.get("company_name", ""))
        self.time_basis.setCurrentText(s.get("time_basis", "monthly"))
        self.rate_basis.setCurrentText(s.get("rate_basis", "nominal"))
        self.dep_rate.setText(s.get("default_deposit_rate", ""))
        self.auto_backup.setCurrentText(s.get("auto_backup", "Yes"))
        self.keep.setValue(int(s.get("backup_keep") or 30))
        self.threshold.setText(s.get("approval_threshold", ""))
        self.tolerance.setText(s.get("recon_tolerance", "1.00"))
        self.source.setText(s.get("erp_journal_source", "LEASE"))
        acc = self.svc.db.accounts()
        self.acc.setRowCount(len(acc))
        for i, (k, (code, name)) in enumerate(sorted(acc.items(), key=lambda x: x[1][0])):
            it = QTableWidgetItem(k)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.acc.setItem(i, 0, it)
            self.acc.setItem(i, 1, QTableWidgetItem(code))
            self.acc.setItem(i, 2, QTableWidgetItem(name))
        self.acc.resizeColumnsToContents()

    def save(self):
        s = self.svc.db.settings()
        new = {"company_name": self.company.text(), "time_basis": self.time_basis.currentText(),
               "rate_basis": self.rate_basis.currentText(), "default_deposit_rate": self.dep_rate.text().strip(),
               "auto_backup": self.auto_backup.currentText(), "backup_keep": str(self.keep.value()),
               "approval_threshold": self.threshold.text(), "erp_journal_source": self.source.text(),
               "recon_tolerance": self.tolerance.text().strip() or "1.00"}
        changed = {k: v for k, v in new.items() if s.get(k) != v}
        try:
            if D(new["recon_tolerance"]) < 0:
                raise ValueError
        except ValueError:
            return error(self, "Settings", "GL reconciliation tolerance must be a number (e.g. 1.00)")
        locked = {"time_basis", "rate_basis", "default_deposit_rate"} & set(changed)
        closed = self.svc.close.latest_closed()
        if locked and closed:
            return error(self, "Settings", f"Months up to {closed:%B %Y} are closed. Changing the time / rate "
                                           "convention or the deposit rate would alter closed periods - reopen them first.")
        if not changed:
            return info(self, "Settings", "No changes.")
        reason, ok = QInputDialog.getText(self, "Reason", "Reason / Finance approval reference for this change:")
        if not ok or not reason.strip():
            return info(self, "Settings", "Not saved - a reason is required.")
        for k, v in changed.items():
            self.svc.db.set_setting(k, v, reason)
        self.svc.invalidate()
        info(self, "Settings", "Settings saved.")

    def save_accounts(self):
        reason, ok = QInputDialog.getText(self, "Reason", "Reason for account mapping change:")
        if not ok or not reason.strip():
            return
        acc = self.svc.db.accounts()
        for i in range(self.acc.rowCount()):
            k = self.acc.item(i, 0).text()
            code, name = self.acc.item(i, 1).text(), self.acc.item(i, 2).text()
            if acc.get(k) != (code, name):
                self.svc.db.set_account(k, code, name, reason)
        info(self, "Accounts", "Account mapping saved. It applies to journals generated from now on.")

    def sample(self):
        if not confirm(self, "Sample data", "Load the 8 demonstration leases (L0001-L0008)? Existing records with the "
                                            "same IDs are skipped."):
            return
        from ..sample_data import load_sample_data
        try:
            n = load_sample_data(self.repo)
        except ValidationError as e:
            return error(self, "Sample data", "\n".join(e.errors))
        info(self, "Sample data", f"{n} sample lease(s) loaded with escalations, deposits, modification and "
                                  "terminations.")

    def templates(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose folder for templates")
        if folder:
            files = xl.write_all_templates(Path(folder) / "Lease_Excel_Templates", self.repo)
            info(self, "Templates", "Saved:\n" + "\n".join(str(f) for f in files))


# =========================================================================== backup / audit
class BackupPage(Page):
    title = "Backup and Restore"
    subtitle = ("The database is saved on this computer. A backup is taken automatically once a day when the "
                "application starts, and before every restore.")

    def __init__(self, app):
        super().__init__(app)
        self.path_label = QLabel()
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.root.addWidget(self.path_label)
        self.list = QListWidget()
        self.root.addWidget(hbox(button("Backup now", self.backup, True), button("Restore selected backup", self.restore),
                                 button("Restore from file...", self.restore_file),
                                 button("Export all master data + audit log (Excel)", self.export)))
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.list)
        self.audit = SearchableTable([("ts", "Timestamp", ""), ("user", "User", ""), ("table_name", "Table", ""),
                                      ("record_key", "Record", ""), ("action", "Action", ""),
                                      ("reason", "Reason", ""), ("old_values", "Previous values", ""),
                                      ("new_values", "Revised values", "")])
        box = QGroupBox("User-wise activity log / audit trail")
        QVBoxLayout(box).addWidget(self.audit)
        split.addWidget(box)
        split.setSizes([180, 460])
        self.root.addWidget(split, 1)

    def refresh(self):
        db = self.svc.db
        self.path_label.setText(f"Database: {db.path}\nBackup folder: {db.backup_dir}")
        self.list.clear()
        for p in db.list_backups():
            self.list.addItem(p.name)
        self.audit.set_rows(self.repo.audit_rows())

    def backup(self):
        p = self.svc.db.backup("manual")
        info(self, "Backup", f"Backup saved:\n{p}")
        self.refresh()

    def _restore(self, path):
        if not confirm(self, "Restore", f"Restore the database from\n{path}?\n\nThe current database will be backed up "
                                        "first. All screens will reload."):
            return
        try:
            self.svc.db.restore(path)
        except Exception as exc:
            return error(self, "Restore failed", str(exc))
        self.svc.invalidate()
        info(self, "Restore", "Database restored.")
        self.refresh()

    def restore(self):
        it = self.list.currentItem()
        if not it:
            return info(self, "Restore", "Select a backup first.")
        self._restore(self.svc.db.backup_dir / it.text())

    def restore_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Backup file", str(self.svc.db.backup_dir), "SQLite (*.sqlite *.db)")
        if path:
            self._restore(path)

    def export(self):
        path = save_file_dialog(self, "Export", "Lease_Master_Data_Export.xlsx")
        if path:
            xl.export_all_master_data(self.repo, path)
            info(self, "Exported", path)
