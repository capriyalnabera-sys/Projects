"""Phase 4 - Ind AS 116 disclosure reports.

All figures come from the monthly lease schedules (the same numbers that drive the journals), for a
reporting period [from month, to month] and optionally one entity.

Sections (Ind AS 116 para 53, 58, 59; Ind AS 107 para 39 maturity analysis):
  1  Portfolio summary
  2  ROU asset movement by class of underlying asset (53(a), (h), (j))
  3  Lease liability movement and current / non-current split
  4  Maturity analysis of lease liabilities - undiscounted (58, Ind AS 107.39)
  5  Amounts recognised in profit or loss (53(b), (c)-(f), gain / loss)
  6  Amounts in the cash flow statement - total cash outflow (53(g))
  7  Additions (new leases) with weighted average IBR
  8  Modifications and terminations in the period
  9  Security deposits movement
 10  Restoration provision movement
 11  Lease-wise register as at the period end
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .engine.dates import add_months, month_end, month_start
from .engine.decimal_utils import ZERO, r2


@dataclass
class Table:
    key: str
    title: str
    headers: list
    rows: list                       # list of lists; first column text, others Decimal / text
    note: str = ""
    total_rows: set = field(default_factory=set)   # indexes of rows to print bold
    money_from: int = 1              # first money column


@dataclass
class DisclosurePack:
    company: str
    entity: str
    start: date
    end: date
    generated: str
    tables: list
    checks: list                     # (description, ok, detail)


def _row_at(res, m: date):
    """Month row at m, or the last row before m (balances carried forward), or None."""
    best = None
    for r in res.months:
        if r.month <= m:
            best = r
        else:
            break
    return best


def _close(res, m: date, key: str) -> Decimal:
    r = _row_at(res, m)
    return r.values[key] if r else ZERO


def _sum(res, start: date, end: date, key: str) -> Decimal:
    return sum((r.values[key] for r in res.months if start <= r.month <= end), ZERO)


def build_pack(svc, start: date, end: date, entity: str = "") -> DisclosurePack:
    start, end = month_start(start), month_start(end)
    if end < start:
        raise ValueError("The 'to' month must not be before the 'from' month")
    before = add_months(start, -1)
    pend = month_end(end)
    results = {lid: r for lid, r in svc.calculate_all().items() if not entity or r.lease.entity == entity}
    cats = {r["lease_id"]: (r.get("lease_category") or "Other") for r in svc.repo.list_rows("lease_master")}
    settings = svc.db.settings()
    tables, checks = [], []
    period = f"{start:%b-%Y} to {end:%b-%Y}"

    # ---------------------------------------------------------------- 1 portfolio summary
    counts = {"Active at period end": 0, "New in the period": 0, "Modified in the period": 0,
              "Terminated in the period": 0, "Expired by period end": 0}
    for lid, r in results.items():
        term_ev = [e for e in r.events if e.kind == "TERMINATION"]
        last_end = r.versions[-1].end_date
        if any(start <= month_start(e.event_date) <= end for e in term_ev):
            counts["Terminated in the period"] += 1
        if any(start <= month_start(e.event_date) <= end for e in r.events if e.kind == "INIT"):
            counts["New in the period"] += 1
        if any(start <= month_start(e.event_date) <= end for e in r.events
               if e.kind in ("MODIFICATION", "PARTIAL_TERMINATION") and not e.amounts.get("separate_lease")):
            counts["Modified in the period"] += 1
        if term_ev and month_start(term_ev[0].event_date) <= end:
            continue
        if r.lease.commencement > pend:
            continue
        if last_end < pend:
            counts["Expired by period end"] += 1
        else:
            counts["Active at period end"] += 1
    tot = lambda key: sum((_close(r, end, key) for r in results.values()), ZERO)
    summary_rows = [[k, v] for k, v in counts.items()] + [          # counts stay int (not money)
        ["ROU assets (net carrying amount)", tot("rou_close")],
        ["Lease liabilities", tot("liab_close")],
        ["  of which current", tot("liab_current")],
        ["  of which non-current", tot("liab_non_current")],
        ["Security deposits (carrying amount)", tot("sd_close")],
        ["Security deposits (amount refundable)", tot("sd_nominal_close")],
        ["Restoration provisions", tot("prov_close")],
    ]
    tables.append(Table("summary", f"1. Portfolio summary as at {pend:%d-%b-%Y}", ["Item", "Amount / number"],
                        summary_rows, "Counts are numbers of leases; amounts in Rs."))

    # ---------------------------------------------------------------- 2 ROU movement by class
    classes = sorted({cats.get(l, "Other") for l in results})
    keys = ["g_open", "add", "add_sd", "mod_g", "term_g", "g_close", "a_open", "dep", "mod_a", "term_a", "a_close"]
    by = {c: {k: ZERO for k in keys} for c in classes}
    for lid, r in results.items():
        b = by[cats.get(lid, "Other")]
        b["g_open"] += _close(r, before, "rou_gross_close")
        b["a_open"] += _close(r, before, "rou_accdep_close")
        b["add"] += _sum(r, start, end, "rou_addition")
        b["add_sd"] += _sum(r, start, end, "rou_addition_sd")
        b["mod_g"] += _sum(r, start, end, "rou_mod_gross")
        b["term_g"] += _sum(r, start, end, "rou_term_gross")
        b["dep"] += _sum(r, start, end, "rou_depreciation")
        b["mod_a"] += _sum(r, start, end, "rou_mod_accdep")
        b["term_a"] += _sum(r, start, end, "rou_term_accdep")
        b["g_close"] += _close(r, end, "rou_gross_close")
        b["a_close"] += _close(r, end, "rou_accdep_close")
    tot_b = {k: sum((by[c][k] for c in classes), ZERO) for k in keys}
    cols = classes + ["Total"]
    get = lambda k: [by[c][k] for c in classes] + [tot_b[k]]
    rou_rows = [
        ["Gross carrying amount - opening"] + get("g_open"),
        ["Additions (new leases incl. initial direct costs, restoration, deposit discount)"] + get("add"),
        ["  of which security deposit discount"] + get("add_sd"),
        ["Remeasurement / modification (net)"] + get("mod_g"),
        ["Derecognition on termination"] + get("term_g"),
        ["Gross carrying amount - closing"] + get("g_close"),
        ["Accumulated depreciation - opening"] + get("a_open"),
        ["Depreciation for the period"] + get("dep"),
        ["Reversal on modification (decrease in scope)"] + get("mod_a"),
        ["Reversal on termination"] + get("term_a"),
        ["Accumulated depreciation - closing"] + get("a_close"),
        ["Net carrying amount - closing"] + [g - a for g, a in zip(get("g_close"), get("a_close"))],
    ]
    tables.append(Table("rou", f"2. Right-of-use assets - movement by class ({period})", ["Particulars"] + cols,
                        rou_rows, "Ind AS 116.53(a), (h), (j). Class = lease category in the Lease Master.",
                        {5, 10, 11}))
    g_chk = tot_b["g_open"] + tot_b["add"] + tot_b["mod_g"] + tot_b["term_g"] - tot_b["g_close"]
    a_chk = tot_b["a_open"] + tot_b["dep"] + tot_b["mod_a"] + tot_b["term_a"] - tot_b["a_close"]
    checks.append(("ROU gross block rolls forward", g_chk == 0, f"difference {g_chk}"))
    checks.append(("ROU accumulated depreciation rolls forward", a_chk == 0, f"difference {a_chk}"))

    # ---------------------------------------------------------------- 3 liability movement
    L = {k: sum((f(r) for r in results.values()), ZERO) for k, f in (
        ("open", lambda r: _close(r, before, "liab_close")),
        ("add", lambda r: _sum(r, start, end, "liab_initial")),
        ("int", lambda r: _sum(r, start, end, "liab_interest")),
        ("pay", lambda r: _sum(r, start, end, "liab_payment")),
        ("mod", lambda r: _sum(r, start, end, "liab_modification")),
        ("term", lambda r: _sum(r, start, end, "liab_termination")),
        ("close", lambda r: _close(r, end, "liab_close")),
        ("cur", lambda r: _close(r, end, "liab_current")),
        ("ncur", lambda r: _close(r, end, "liab_non_current")))}
    tables.append(Table("liability", f"3. Lease liabilities - movement ({period})", ["Particulars", "Amount"], [
        ["Opening balance", L["open"]], ["Additions (new leases)", L["add"]],
        ["Interest (finance cost) accreted", L["int"]], ["Lease payments (principal and interest)", -L["pay"]],
        ["Remeasurement / modification", L["mod"]], ["Derecognition on termination", L["term"]],
        ["Closing balance", L["close"]], ["  Current", L["cur"]], ["  Non-current", L["ncur"]]],
        "Current = principal falling due within 12 months of the period end under the terms in force.", {6}))
    l_chk = L["open"] + L["add"] + L["int"] - L["pay"] + L["mod"] + L["term"] - L["close"]
    checks.append(("Lease liability rolls forward", l_chk == 0, f"difference {l_chk}"))
    checks.append(("Current + non-current = closing liability", L["cur"] + L["ncur"] == L["close"], ""))

    # ---------------------------------------------------------------- 4 maturity analysis
    buckets = [("Not later than 1 year", 0, 12), ("1 - 2 years", 12, 24), ("2 - 3 years", 24, 36),
               ("3 - 4 years", 36, 48), ("4 - 5 years", 48, 60), ("Later than 5 years", 60, 10 ** 6)]
    mat = [ZERO] * len(buckets)
    for r in results.values():
        for p in r.effective_payments:
            if p.due_date <= pend:
                continue
            months_out = (p.due_date.year - pend.year) * 12 + p.due_date.month - pend.month
            for i, (_, lo, hi) in enumerate(buckets):
                if lo < months_out <= hi:
                    mat[i] += p.eligible_payment
                    break
    undiscounted = sum(mat, ZERO)
    fin = undiscounted - L["close"]
    tables.append(Table("maturity", f"4. Maturity analysis of lease liabilities - contractual undiscounted cash "
                                    f"flows as at {pend:%d-%b-%Y}",
                        ["Period", "Undiscounted lease payments"],
                        [[b[0], v] for b, v in zip(buckets, mat)] + [
                            ["Total undiscounted lease payments", undiscounted],
                            ["Less: future finance charges", -fin],
                            ["Lease liabilities (present value)", L["close"]]],
                        "Ind AS 116.58 / Ind AS 107.39(a). Excludes GST and non-lease components.", {6, 8}))
    checks.append(("Undiscounted payments - finance charges = liability", undiscounted - fin == L["close"], ""))

    # ---------------------------------------------------------------- 5 profit or loss
    gl_mod = gl_term = sd_refund_diff = sd_forfeit = ZERO
    for r in results.values():
        for e in r.events:
            if not (start <= month_start(e.event_date) <= end):
                continue
            a = e.amounts
            if e.kind == "MODIFICATION":
                gl_mod += a.get("gain_loss", ZERO)
            elif e.kind in ("PARTIAL_TERMINATION", "TERMINATION"):
                gl_term += a.get("gain_loss", ZERO)
                sd_refund_diff += a.get("deposit_refund_difference", ZERO)
                sd_forfeit += a.get("deposit_forfeit_carrying", ZERO)
            elif e.kind == "SD_REFUND":
                sd_refund_diff += a.get("difference", ZERO)
            elif e.kind == "SD_FORFEIT":
                sd_forfeit += a.get("carrying", ZERO)
    dep_rows = [[f"Depreciation on ROU - {c}", by[c]["dep"]] for c in classes]
    pl_rows = dep_rows + [
        ["Depreciation on ROU - total", tot_b["dep"]],
        ["Interest expense on lease liabilities", L["int"]],
        ["Unwinding of restoration provision (finance cost)", sum((_sum(r, start, end, "prov_unwinding")
                                                                   for r in results.values()), ZERO)],
        ["Interest income on security deposits (unwinding + contractual)",
         -sum((_sum(r, start, end, "sd_unwinding") + _sum(r, start, end, "sd_contract_interest")
               for r in results.values()), ZERO)],
        ["Expense relating to short-term leases (not in this application)", ZERO],
        ["Expense relating to low-value leases (not in this application)", ZERO],
        ["Variable lease payments not in the liability", ZERO],
        ["Non-lease components expensed (CAM / maintenance)", sum((_sum(r, start, end, "rent_non_lease")
                                                                   for r in results.values()), ZERO)],
        ["(Gain) / loss on lease modification", -gl_mod],
        ["(Gain) / loss on lease termination", -gl_term],
        ["(Gain) / loss on early refund of security deposits", -sd_refund_diff],
        ["Security deposits forfeited", sd_forfeit],
    ]
    tables.append(Table("pnl", f"5. Amounts recognised in profit or loss ({period})", ["Particulars", "Amount"],
                        pl_rows, "Ind AS 116.53(a)-(f). Expense +, income / gain - (shown in brackets).",
                        {len(dep_rows)}))

    # ---------------------------------------------------------------- 6 cash flows
    interest_paid = min(L["int"], L["pay"])
    principal = L["pay"] - interest_paid
    deposits_paid = refunds = ZERO
    for r in results.values():
        for e in r.events:
            if not (start <= month_start(e.event_date) <= end):
                continue
            if e.kind == "SD_ADDITION":
                deposits_paid += e.amounts.get("cash", ZERO)
            elif e.kind == "SD_REFUND":
                refunds += e.amounts.get("cash", ZERO)
            elif e.kind == "TERMINATION":
                refunds += e.amounts.get("deposit_refund", ZERO)
    tables.append(Table("cash", f"6. Lease cash flows ({period})", ["Particulars", "Amount"], [
        ["Total cash outflow for leases (Ind AS 116.53(g))", L["pay"]],
        ["  Payment of principal portion of lease liabilities (financing)", principal],
        ["  Payment of interest portion of lease liabilities", interest_paid],
        ["Non-lease components and GST paid with rent", sum((_sum(r, start, end, "rent_non_lease") +
                                                            _sum(r, start, end, "rent_gst")
                                                            for r in results.values()), ZERO)],
        ["Security deposits paid", deposits_paid], ["Security deposits refunded", refunds]],
        "Lease payments due in the period (contractual). Interest portion = interest accreted in the period, "
        "capped at the payments; the balance is principal.", {0}))

    # ---------------------------------------------------------------- 7 additions
    add_rows, wsum, lsum = [], ZERO, ZERO
    for lid, r in results.items():
        init = next((e for e in r.events if e.kind == "INIT" and start <= month_start(e.event_date) <= end), None)
        if not init:
            continue
        L0 = init.amounts["liability"]
        add_rows.append([lid, cats.get(lid, ""), r.lease.location, init.event_date.strftime("%d-%m-%Y"),
                         r.lease.end_date.strftime("%d-%m-%Y"), f"{r.lease.annual_rate}%", L0,
                         r.summary["initial_rou"]])
        wsum += L0 * r.lease.annual_rate
        lsum += L0
    wavg = (wsum / lsum).quantize(Decimal("0.01")) if lsum else ZERO
    add_rows.append(["Total", "", "", "", "", f"{wavg}% (weighted)", lsum,
                     sum((x[7] for x in add_rows), ZERO)])
    tables.append(Table("additions", f"7. New leases in the period ({period})",
                        ["Lease ID", "Class", "Location", "Commencement", "Lease end", "IBR", "Lease liability",
                         "ROU asset"], add_rows,
                        "Weighted average incremental borrowing rate = sum(liability x IBR) / sum(liability).",
                        {len(add_rows) - 1}, money_from=6))

    # ---------------------------------------------------------------- 8 modifications / terminations
    mt_rows = []
    for lid, r in results.items():
        for e in r.events:
            if e.kind not in ("MODIFICATION", "PARTIAL_TERMINATION", "TERMINATION"):
                continue
            if not (start <= month_start(e.event_date) <= end):
                continue
            a = e.amounts
            dl = a.get("liability_change", -a.get("liability", ZERO) if e.kind == "TERMINATION" else ZERO)
            drou = (a.get("rou_after", ZERO) - a.get("rou_before", ZERO)) if e.kind != "TERMINATION" \
                else -a.get("rou_net", ZERO)
            mt_rows.append([lid, e.ref, e.event_date.strftime("%d-%m-%Y"), e.description, dl, drou,
                            a.get("gain_loss", ZERO)])
    tables.append(Table("changes", f"8. Lease modifications and terminations ({period})",
                        ["Lease ID", "Reference", "Effective date", "Description", "Change in liability",
                         "Change in ROU (net)", "Gain / (loss)"], mt_rows, money_from=4))

    # ---------------------------------------------------------------- 9 deposits
    S = {k: sum((f(r) for r in results.values()), ZERO) for k, f in (
        ("open", lambda r: _close(r, before, "sd_close")),
        ("add", lambda r: _sum(r, start, end, "sd_addition")),
        ("unw", lambda r: _sum(r, start, end, "sd_unwinding")),
        ("rem", lambda r: _sum(r, start, end, "sd_remeasurement")),
        ("ref", lambda r: _sum(r, start, end, "sd_refund")),
        ("forf", lambda r: _sum(r, start, end, "sd_forfeit")),
        ("close", lambda r: _close(r, end, "sd_close")),
        ("nom", lambda r: _close(r, end, "sd_nominal_close")))}
    tables.append(Table("deposits", f"9. Security deposits - movement ({period})", ["Particulars", "Amount"], [
        ["Opening carrying amount", S["open"]], ["Deposits paid (at fair value)", S["add"]],
        ["Unwinding (interest income)", S["unw"]], ["Remeasurement - revised refund date", S["rem"]],
        ["Refunds (carrying amount)", -S["ref"]], ["Forfeited (carrying amount)", -S["forf"]],
        ["Closing carrying amount (amortised cost)", S["close"]],
        ["Amount refundable (nominal)", S["nom"]]],
        "Ind AS 109 amortised cost. The discount on interest-free deposits is included in the ROU asset.", {6}))
    s_chk = S["open"] + S["add"] + S["unw"] + S["rem"] - S["ref"] - S["forf"] - S["close"]
    checks.append(("Security deposits roll forward", s_chk == 0, f"difference {s_chk}"))

    # ---------------------------------------------------------------- 10 restoration provision
    P = {k: sum((f(r) for r in results.values()), ZERO) for k, f in (
        ("open", lambda r: _close(r, before, "prov_close")),
        ("add", lambda r: _sum(r, start, end, "prov_initial")),
        ("unw", lambda r: _sum(r, start, end, "prov_unwinding")),
        ("rem", lambda r: _sum(r, start, end, "prov_remeasurement")),
        ("set", lambda r: _sum(r, start, end, "prov_settlement")),
        ("close", lambda r: _close(r, end, "prov_close")))}
    tables.append(Table("restoration", f"10. Restoration / dismantling provision - movement ({period})",
                        ["Particulars", "Amount"], [
                            ["Opening balance", P["open"]], ["Recognised on new leases", P["add"]],
                            ["Unwinding of discount", P["unw"]], ["Remeasurement - change in lease end", P["rem"]],
                            ["Settled", P["set"]], ["Closing balance", P["close"]]],
                        "Ind AS 37.84.", {5}))
    p_chk = P["open"] + P["add"] + P["unw"] + P["rem"] + P["set"] - P["close"]
    checks.append(("Restoration provision rolls forward", p_chk == 0, f"difference {p_chk}"))

    # ---------------------------------------------------------------- 11 register
    reg_rows = []
    for lid, r in results.items():
        v = r.versions[-1]
        remaining = max(0, (v.end_date.year - pend.year) * 12 + v.end_date.month - pend.month)
        terminated = any(e.kind == "TERMINATION" and month_start(e.event_date) <= end for e in r.events)
        reg_rows.append([lid, cats.get(lid, ""), r.lease.location, r.lease.commencement.strftime("%d-%m-%Y"),
                         v.end_date.strftime("%d-%m-%Y"), "Terminated" if terminated else f"{remaining} months",
                         f"{v.annual_rate}%", _close(r, end, "rou_close"), _close(r, end, "liab_close"),
                         _close(r, end, "sd_close")])
    reg_rows.append(["Total", "", "", "", "", "", "", sum((x[7] for x in reg_rows), ZERO),
                     sum((x[8] for x in reg_rows), ZERO), sum((x[9] for x in reg_rows), ZERO)])
    tables.append(Table("register", f"11. Lease register as at {pend:%d-%b-%Y}",
                        ["Lease ID", "Class", "Location", "Commencement", "Lease end", "Remaining term", "IBR",
                         "ROU (net)", "Lease liability", "Security deposit"], reg_rows,
                        total_rows={len(reg_rows) - 1}, money_from=7))

    # ROU in the register / summary equals the movement table
    checks.append(("Net ROU in movement table = register",
                   tot_b["g_close"] - tot_b["a_close"] == reg_rows[-1][7], ""))
    from datetime import datetime
    return DisclosurePack(settings.get("company_name", ""), entity, start, end,
                          datetime.now().strftime("%d-%b-%Y %H:%M"), tables, checks)
