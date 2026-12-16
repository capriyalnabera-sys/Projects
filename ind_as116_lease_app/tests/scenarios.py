"""Accounting test scenarios.

Every expected value is calculated *independently* of the engine: closed-form annuity
formulas or explicit month-by-month roll-forwards written here, using only the contract
terms.  The engine result is then compared (tolerance: Rs 0.05, or Rs 1 for figures that
are sums of many rounded monthly amounts).
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from decimal import ROUND_HALF_UP, Decimal as Dec, getcontext

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lease_app.engine.dates import TimeBasis  # noqa: E402
from lease_app.engine.lease_engine import calculate_lease  # noqa: E402
from lease_app.engine.models import (DepositMovementInput, EscalationRule, LeaseInput, ModificationInput,  # noqa: E402
                                     RentFreePeriod, TerminationInput)
from lease_app.engine.journals import build_month_journals  # noqa: E402

getcontext().prec = 40
TOL = Dec("0.05")


# ----------------------------------------------------------------------------- reference maths
def mrate(annual_pct):
    """Monthly rate = IBR / 12 (Finance-approved convention)."""
    return Dec(annual_pct) / 100 / 12


def pv(flows, annual_pct):
    """flows = [(t_months, amount)] ; discount monthly at IBR/12: amount / (1 + IBR/12)^t."""
    r = Dec(1) + Dec(annual_pct) / 1200
    return sum((Dec(a) / r ** Dec(t) for t, a in flows), Dec(0))


def rollforward(L0, flows, annual_pct, months, timing):
    """Liability after `months` full months; flows = {month_index: amount}.
    Advance: payment at start of month k; arrears: at end of month k."""
    i = mrate(annual_pct)
    L = Dec(L0)
    for k in range(months):
        if timing == "Advance":
            L = (L - flows.get(k, 0)) * (1 + i)
        else:
            L = L * (1 + i) - flows.get(k, 0)
    return L


def q2(x):
    return Dec(x).quantize(Dec("0.01"), rounding=ROUND_HALF_UP)


def rent_series(base, n, rules):
    """Monthly rents for n months, rules = list of (start_month_index, kind, value, every_n_months or 0)
    applied independently of the engine's escalation logic."""
    events = []
    rules = sorted(rules)
    for idx, (s, kind, val, every) in enumerate(rules):
        stop = rules[idx + 1][0] if idx + 1 < len(rules) else n
        m = s
        while m < stop and m < n:
            events.append((m, kind, Dec(val)))
            if not every:
                break
            m += every
    events.sort()
    rents, rent, j = [], Dec(base), 0
    for k in range(n):
        while j < len(events) and events[j][0] == k:
            _, kind, val = events[j]
            rent = q2(rent * (1 + val / 100)) if kind == "P" else rent + val
            j += 1
        rents.append(rent)
    return rents


# ----------------------------------------------------------------------------- helpers
RESULTS = []


def record(no, scenario, check, inputs, expected, actual, tol=TOL):
    expected, actual = Dec(expected), Dec(actual)
    diff = actual - expected
    RESULTS.append({"no": no, "scenario": scenario, "check": check, "input": inputs, "expected": q2(expected),
                    "actual": q2(actual), "difference": q2(diff), "status": "Pass" if abs(diff) <= tol else "Fail"})


def lease(**kw):
    base = dict(lease_id="T", commencement=date(2025, 4, 1), end_date=date(2030, 3, 31), monthly_rent=Dec(100000),
                frequency_months=1, timing="Advance", annual_rate=Dec(10))
    base.update(kw)
    return LeaseInput(**base)


def month_sum(res, key):
    return sum((r.values[key] for r in res.months), Dec(0))


# ----------------------------------------------------------------------------- scenarios
def s01_no_escalation():
    res = calculate_lease(lease())
    i = mrate(10)
    v = 1 / (1 + i)
    exp_L0 = Dec(100000) * (1 - v ** 60) / (1 - v)          # annuity-due closed form
    inp = "Rent 1,00,000 p.m. advance, 60 months, IBR 10%, no escalation"
    record(1, "No rent escalation", "Initial lease liability (annuity-due formula)", inp, exp_L0,
           res.summary["initial_liability"])
    record(1, "No rent escalation", "Month 1 interest = (L0 - first payment) x monthly rate", inp,
           (q2(exp_L0) - 100000) * i, res.months[0].values["liab_interest"])
    record(1, "No rent escalation", "Monthly depreciation = ROU / 60", inp, q2(exp_L0) / 60,
           res.months[1].values["rou_depreciation"])
    record(1, "No rent escalation", "Total interest = total payments - L0", inp, 6000000 - q2(exp_L0),
           month_sum(res, "liab_interest"))
    record(1, "No rent escalation", "Closing liability at lease end", inp, 0, res.months[-1].values["liab_close"])
    record(1, "No rent escalation", "Closing ROU at lease end", inp, 0, res.months[-1].values["rou_close"])


def s02_percentage():
    res = calculate_lease(lease(escalations=[EscalationRule(date(2026, 4, 1), "Percentage", Dec(5),
                                                            frequency_months=12)]))
    rents = rent_series(100000, 60, [(12, "P", 5, 12)])
    exp = pv([(k, rents[k]) for k in range(60)], 10)
    inp = "Rent 1,00,000 p.m., +5% every April, 60 months advance, IBR 10%"
    record(2, "Percentage escalation", "Initial lease liability", inp, exp, res.summary["initial_liability"])
    record(2, "Percentage escalation", "Rent in year 3 = 1,00,000 x 1.05^2", inp, Dec(110250),
           res.payments[24].eligible_payment)
    record(2, "Percentage escalation", "Rent in year 5", inp, q2(q2(Dec(110250) * Dec("1.05")) * Dec("1.05")),
           res.payments[48].eligible_payment)


def s03_absolute():
    res = calculate_lease(lease(escalations=[EscalationRule(date(2026, 4, 1), "Absolute Amount", amount=Dec(5000),
                                                            frequency_months=12)]))
    rents = rent_series(100000, 60, [(12, "A", 5000, 12)])
    inp = "Rent 1,00,000 p.m., +Rs 5,000 every April, 60 months advance, IBR 10%"
    record(3, "Absolute escalation", "Initial lease liability", inp, pv([(k, rents[k]) for k in range(60)], 10),
           res.summary["initial_liability"])
    record(3, "Absolute escalation", "Rent in year 2 = 1,05,000", inp, 105000, res.payments[12].eligible_payment)
    record(3, "Absolute escalation", "Rent in year 5 = 1,20,000", inp, 120000, res.payments[59].eligible_payment)


def s04_multiple():
    rules = [EscalationRule(date(2026, 4, 1), "Absolute Amount", amount=Dec(10000), frequency_months=12),
             EscalationRule(date(2028, 4, 1), "Percentage", Dec(15), frequency_months=0),
             EscalationRule(date(2029, 4, 1), "Percentage", Dec(4), frequency_months=0)]
    res = calculate_lease(lease(escalations=rules))
    rents = rent_series(100000, 60, [(12, "A", 10000, 12), (36, "P", 15, 0), (48, "P", 4, 0)])
    inp = "+10,000 yearly Apr-26/Apr-27, then +15% Apr-28, then +4% Apr-29"
    record(4, "Multiple escalations (mixed)", "Year 4 rent = (1,20,000) x 1.15 = 1,38,000", inp, 138000,
           res.payments[36].eligible_payment)
    record(4, "Multiple escalations (mixed)", "Year 5 rent = 1,38,000 x 1.04", inp, Dec(143520),
           res.payments[48].eligible_payment)
    record(4, "Multiple escalations (mixed)", "Initial lease liability", inp, pv([(k, rents[k]) for k in range(60)], 10),
           res.summary["initial_liability"])


def s05_rent_free():
    res = calculate_lease(lease(rent_free_months=3))
    inp = "First 3 months rent-free, then 1,00,000 p.m. advance, IBR 10%"
    record(5, "Rent-free period", "Initial lease liability = PV of months 4-60", inp,
           pv([(k, 100000) for k in range(3, 60)], 10), res.summary["initial_liability"])
    record(5, "Rent-free period", "Payment in month 1", inp, 0, res.payments[0].eligible_payment)


def s06_advance():
    res = calculate_lease(lease(timing="Advance"))
    inp = "Advance: first payment on commencement date"
    record(6, "Advance payment", "First payment due on commencement (t=0) - discount factor 1", inp, 1,
           res.initial_workings[0]["discount_factor"])
    L12 = rollforward(res.summary["initial_liability"], {k: 100000 for k in range(60)}, 10, 12, "Advance")
    record(6, "Advance payment", "Liability after 12 months (independent roll-forward)", inp, L12,
           res.months[11].values["liab_close"])


def s07_arrears():
    res = calculate_lease(lease(timing="Arrears"))
    i = mrate(10)
    exp = Dec(100000) * (1 - (1 + i) ** -60) / i            # ordinary annuity
    inp = "Rent 1,00,000 p.m. in arrears, 60 months, IBR 10%"
    record(7, "Arrears payment", "Initial lease liability (ordinary annuity formula)", inp, exp,
           res.summary["initial_liability"])
    record(7, "Arrears payment", "Month 1 interest = L0 x monthly rate", inp, q2(exp) * i,
           res.months[0].values["liab_interest"])


def s08_quarterly():
    res = calculate_lease(lease(frequency_months=3))
    exp = pv([(3 * k, 300000) for k in range(20)], 10)
    inp = "Rent 1,00,000 p.m. paid quarterly in advance (3,00,000), IBR 10%"
    record(8, "Quarterly payment", "Initial lease liability", inp, exp, res.summary["initial_liability"])
    record(8, "Quarterly payment", "Payments in Apr / May / Jun 2025", inp, 300000,
           sum((r.values["liab_payment"] for r in res.months[:3]), Dec(0)))
    record(8, "Quarterly payment", "No payment in May 2025", inp, 0, res.months[1].values["liab_payment"])


def s09_mid_month():
    res = calculate_lease(lease(commencement=date(2025, 10, 15), end_date=date(2030, 10, 14)))
    exp = pv([(k, 100000) for k in range(60)], 10)
    inp = "Commencement 15-Oct-2025 (mid-month), 60 lease months"
    record(9, "Different commencement dates", "Initial lease liability", inp, exp, res.summary["initial_liability"])
    record(9, "Different commencement dates", "Sum of calendar-month depreciation = ROU", inp,
           res.summary["initial_rou"], month_sum(res, "rou_depreciation"))
    record(9, "Different commencement dates", "Total interest = payments - L0", inp, 6000000 - q2(exp),
           month_sum(res, "liab_interest"))
    # Oct-2025 covers 17 of 31 days of the first lease month (15-Oct to 14-Nov)
    record(9, "Different commencement dates", "Oct-2025 depreciation = ROU/60 x 17/31", inp,
           res.summary["initial_rou"] / 60 * 17 / 31, res.months[0].values["rou_depreciation"], Dec("0.05"))


def _l_before(L0, rents, rate, months, timing="Advance"):
    return rollforward(L0, dict(enumerate(rents)), rate, months, timing)


def s10_modification_rent():
    mod = ModificationInput("M", date(2027, 4, 1), "Rent change", revised_monthly_rent=Dec(90000), revised_rate=Dec(11))
    res = calculate_lease(lease(modifications=[mod]))
    L0 = res.summary["initial_liability"]
    Lb = _l_before(L0, [Dec(100000)] * 60, 10, 24)
    Ln = pv([(k, 90000) for k in range(36)], 11)
    ev = next(e for e in res.events if e.kind == "MODIFICATION")
    rou_b = L0 - L0 / 60 * 24
    inp = "Rent reduced to 90,000 from Apr-2027 (month 25); IBR revised 10% -> 11%"
    record(10, "Mid-term modification", "Liability before modification", inp, Lb, ev.amounts["liability_before"])
    record(10, "Mid-term modification", "Remeasured liability at revised rate", inp, Ln, ev.amounts["liability_after"])
    record(10, "Mid-term modification", "ROU adjusted by remeasurement (46(b))", inp, q2(rou_b) + (Ln - Lb),
           ev.amounts["rou_after"], Dec("0.10"))
    record(10, "Mid-term modification", "Depreciation after = ROU after / 36", inp, (q2(rou_b) + Ln - Lb) / 36,
           res.months[25].values["rou_depreciation"], Dec("0.10"))


def s11_extension():
    mod = ModificationInput("M", date(2027, 4, 1), "Lease extension", revised_end_date=date(2033, 3, 31),
                            revised_monthly_rent=Dec(110000), revised_rate=Dec(10.5))
    res = calculate_lease(lease(modifications=[mod]))
    L0 = res.summary["initial_liability"]
    Lb = _l_before(L0, [Dec(100000)] * 60, 10, 24)
    Ln = pv([(k, 110000) for k in range(72)], Dec("10.5"))
    ev = next(e for e in res.events if e.kind == "MODIFICATION")
    inp = "Term extended from Mar-2030 to Mar-2033 w.e.f. Apr-2027, rent 1,10,000, IBR 10.5%"
    record(11, "Lease extension", "Liability before", inp, Lb, ev.amounts["liability_before"])
    record(11, "Lease extension", "Remeasured liability (72 payments)", inp, Ln, ev.amounts["liability_after"])
    record(11, "Lease extension", "Gain / loss (none for extension)", inp, 0, ev.amounts["gain_loss"])
    record(11, "Lease extension", "Liability fully settled at new end", inp, 0, res.months[-1].values["liab_close"])


def s12_reduction():
    mod = ModificationInput("M", date(2027, 4, 1), "Lease reduction", revised_end_date=date(2029, 3, 31))
    res = calculate_lease(lease(modifications=[mod]))
    L0 = res.summary["initial_liability"]
    Lb = _l_before(L0, [Dec(100000)] * 60, 10, 24)
    rou_b = q2(L0) - q2(L0) / 60 * 24
    old_days = (date(2030, 4, 1) - date(2027, 4, 1)).days
    new_days = (date(2029, 4, 1) - date(2027, 4, 1)).days
    f = 1 - Dec(new_days) / Dec(old_days)
    Ln = pv([(k, 100000) for k in range(24)], 10)
    gain = f * Lb - f * rou_b
    ev = next(e for e in res.events if e.kind == "MODIFICATION")
    inp = "Term shortened from Mar-2030 to Mar-2029 w.e.f. Apr-2027 (decrease in scope)"
    record(12, "Lease reduction", "Remeasured liability (24 payments)", inp, Ln, ev.amounts["liability_after"])
    record(12, "Lease reduction", "Gain/(loss) = f x (Liability - ROU), f = reduction in remaining term", inp, gain,
           ev.amounts["gain_loss"], Dec("0.10"))
    record(12, "Lease reduction", "ROU after = ROU x (1-f) + (Lnew - L x (1-f))", inp,
           rou_b * (1 - f) + (Ln - Lb * (1 - f)), ev.amounts["rou_after"], Dec("0.10"))


def s13_full_termination():
    t = TerminationInput("T1", date(2027, 4, 1), True, termination_payment=Dec(200000))
    res = calculate_lease(lease(terminations=[t]))
    L0 = res.summary["initial_liability"]
    Lb = _l_before(L0, [Dec(100000)] * 60, 10, 24)
    rou_b = q2(L0) - q2(L0) / 60 * 24
    ev = next(e for e in res.events if e.kind == "TERMINATION")
    inp = "Full termination w.e.f. 1-Apr-2027; termination payment 2,00,000"
    record(13, "Full termination", "Liability derecognised", inp, Lb, ev.amounts["liability"])
    record(13, "Full termination", "ROU (net) derecognised", inp, rou_b, ev.amounts["rou_net"], Dec("0.10"))
    record(13, "Full termination", "Gain/(loss) = L - ROU - payment", inp, Lb - rou_b - 200000,
           ev.amounts["gain_loss"], Dec("0.10"))
    record(13, "Full termination", "No interest / depreciation after termination", inp, 0,
           sum((r.values["liab_interest"] + r.values["rou_depreciation"] for r in res.months[24:]), Dec(0)))


def s14_partial_termination():
    t = TerminationInput("T1", date(2027, 4, 1), False, partial_pct=Dec(40), termination_payment=Dec(50000))
    res = calculate_lease(lease(terminations=[t]))
    L0 = res.summary["initial_liability"]
    Lb = _l_before(L0, [Dec(100000)] * 60, 10, 24)
    rou_b = q2(L0) - q2(L0) / 60 * 24
    ev = next(e for e in res.events if e.kind == "PARTIAL_TERMINATION")
    inp = "40% of area surrendered w.e.f. 1-Apr-2027; rent becomes 60,000; payment 50,000"
    record(14, "Partial termination", "Liability after = PV of 36 x 60,000", inp, pv([(k, 60000) for k in range(36)], 10),
           ev.amounts["liability_after"])
    record(14, "Partial termination", "Gain/(loss) = 40% x (L - ROU) - 50,000", inp,
           Dec("0.4") * (Lb - rou_b) - 50000, ev.amounts["gain_loss"], Dec("0.10"))
    record(14, "Partial termination", "Rent after partial termination", inp, 60000,
           res.months[24].values["liab_payment"])


def s15_19_deposits():
    sd = [DepositMovementInput("SD1", date(2025, 4, 1), "Original", Dec(600000), annual_rate=Dec(9),
                               expected_refund_date=date(2030, 4, 1)),
          DepositMovementInput("SD2", date(2027, 4, 1), "Addition", Dec(120000), annual_rate=Dec(9),
                               expected_refund_date=date(2030, 4, 1)),
          DepositMovementInput("R1", date(2028, 4, 1), "Refund", Dec(100000)),
          DepositMovementInput("R2", date(2030, 4, 1), "Refund", Dec(620000))]
    res = calculate_lease(lease(end_date=date(2030, 3, 31), deposits=sd))
    fv1 = Dec(600000) / Dec("1.0075") ** 60
    inp = "SD 6,00,000 interest-free at commencement, 9% market rate, refund 1-Apr-2030"
    record(15, "Security deposit at commencement", "Fair value = 6,00,000 / (1+0.09/12)^60", inp, fv1,
           next(e for e in res.events if e.ref == "SD1").amounts["fair_value"])
    record(15, "Security deposit at commencement", "Discount added to ROU = 6,00,000 - FV", inp, 600000 - q2(fv1),
           next(e for e in res.events if e.ref == "SD1").amounts["rou"])
    record(19, "Interest-free deposit", "Month 1 unwinding = FV x monthly rate", inp, q2(fv1) * mrate(9),
           res.months[0].values["sd_unwinding"], Dec("0.05"))
    fv2 = Dec(120000) / Dec("1.0075") ** 36
    ev2 = next(e for e in res.events if e.ref == "SD2")
    inp2 = "Additional deposit 1,20,000 on 1-Apr-2027 (36 months to refund), 9%"
    record(16, "Additional deposit during lease", "Fair value = 1,20,000 / (1+0.09/12)^36", inp2, fv2, ev2.amounts["fair_value"])
    record(16, "Additional deposit during lease", "Discount added to ROU (not a modification)", inp2, 120000 - q2(fv2),
           ev2.amounts["rou"])
    rou_open = res.months[24].values["rou_open"]
    record(16, "Additional deposit during lease", "Depreciation after = (ROU + discount) / 36", inp2,
           (rou_open + 120000 - q2(fv2)) / 36, res.months[24].values["rou_depreciation"], Dec("0.10"))
    # carrying of tranche 1 at 1-Apr-2028 = 600000 / (1+0.09/12)^24 ; refund 100000 FIFO from tranche 1
    carry1 = Dec(600000) / Dec("1.0075") ** 24
    share = carry1 * 100000 / 600000
    ev3 = next(e for e in res.events if e.ref == "R1")
    inp3 = "Partial refund 1,00,000 on 1-Apr-2028 (2 years early), FIFO from original deposit"
    record(17, "Partial deposit refund", "Carrying amount derecognised", inp3, share, ev3.amounts["carrying"])
    record(17, "Partial deposit refund", "Difference to P&L = 1,00,000 - carrying", inp3, 100000 - q2(share),
           ev3.amounts["difference"])
    ev4 = next(e for e in res.events if e.ref == "R2")
    inp4 = "Final refund 6,20,000 on expected refund date 1-Apr-2030"
    record(18, "Full deposit refund", "Carrying = nominal on refund date", inp4, 620000, ev4.amounts["carrying"])
    record(18, "Full deposit refund", "No P&L difference", inp4, 0, ev4.amounts["difference"])
    record(18, "Full deposit refund", "Closing deposit balance", inp4, 0, res.months[-1].values["sd_close"])
    record(19, "Interest-free deposit", "Total unwinding = nominal - FV - early refund difference", inp,
           720000 - q2(fv1) - q2(fv2) - (100000 - q2(share)), month_sum(res, "sd_unwinding"), Dec("0.05"))


def s25_deposit_discount_in_rou():
    """Difference between deposit paid and its fair value is added to the ROU of the same lease
    and depreciated over the lease term (Ind AS 116.24 / Ind AS 109)."""
    i = Dec(10) / 1200
    # (a) deposit paid on the commencement date, refund at the end of the 60-month term
    sd = [DepositMovementInput("SD1", date(2025, 4, 1), "Original", Dec(500000), annual_rate=Dec(10),
                               expected_refund_date=date(2030, 4, 1))]
    res = calculate_lease(lease(deposits=sd))
    v = 1 / (1 + i)
    L0 = q2(Dec(100000) * (1 - v ** 60) / (1 - v))
    disc = 500000 - q2(Dec(500000) / (1 + i) ** 60)
    inp = "Lease 60 months, rent 1,00,000 advance, IBR 10%; deposit 5,00,000 interest-free on commencement"
    record(25, "Deposit discount added to ROU", "Deposit discount = 5,00,000 - 5,00,000/(1+10%/12)^60", inp,
           disc, res.summary["sd_discount_initial"])
    record(25, "Deposit discount added to ROU", "ROU at commencement = lease liability + deposit discount", inp,
           L0 + disc, res.summary["initial_rou"])
    record(25, "Deposit discount added to ROU", "Monthly depreciation = (liability + discount) / 60", inp,
           (L0 + disc) / 60, res.months[1].values["rou_depreciation"], Dec("0.02"))
    record(25, "Deposit discount added to ROU", "Total depreciation over the term = liability + discount", inp,
           L0 + disc, month_sum(res, "rou_depreciation"))
    record(25, "Deposit discount added to ROU", "ROU fully depreciated at lease end", inp, 0,
           res.months[-1].values["rou_close"])
    # (b) deposit paid one month BEFORE commencement -> moved into the same ROU at commencement
    sd2 = [DepositMovementInput("SD2", date(2025, 3, 1), "Original", Dec(500000), annual_rate=Dec(10),
                                expected_refund_date=date(2030, 4, 1))]
    res2 = calculate_lease(lease(deposits=sd2))
    disc2 = 500000 - q2(Dec(500000) / (1 + i) ** 61)
    inp2 = "Same lease; deposit 5,00,000 paid 1-Mar-2025 (before commencement), refund 1-Apr-2030"
    record(25, "Deposit discount added to ROU", "Pre-commencement discount included in ROU at commencement", inp2,
           L0 + disc2, res2.summary["initial_rou"])
    record(25, "Deposit discount added to ROU", "Total depreciation = liability + discount", inp2,
           L0 + disc2, month_sum(res2, "rou_depreciation"))


# ============================================================================ Phase 2
I10 = Dec(10) / 1200          # monthly rate at IBR 10 % (IBR / 12)


def ev_of(res, ref):
    return next(e for e in res.events if e.ref == ref and e.kind != "INIT")


def s26_mid_lease_rent_free():
    rf = [RentFreePeriod(date(2027, 4, 1), date(2027, 6, 30), Dec(100))]
    res = calculate_lease(lease(rent_free_periods=rf))
    rents = [Dec(0) if k in (24, 25, 26) else Dec(100000) for k in range(60)]
    inp = "Rent-free Apr-Jun 2027 (months 25-27) agreed in the contract; rent 1,00,000 advance, IBR 10%"
    record(26, "Rent-free period mid-lease", "Initial liability = PV excluding the 3 rent-free months", inp,
           pv(list(enumerate(rents)), 10), res.summary["initial_liability"])
    record(26, "Rent-free period mid-lease", "Payments Apr-Jun 2027", inp, 0,
           sum((r.values["liab_payment"] for r in res.months[24:27]), Dec(0)))
    record(26, "Rent-free period mid-lease", "No modification accounted (versions after original)", inp, 0,
           len(res.versions) - 1 + sum(1 for e in res.events if e.kind == "MODIFICATION"))


def s27_mid_month_rent_free():
    rf = [RentFreePeriod(date(2027, 4, 16), date(2027, 5, 15), Dec(100))]
    res = calculate_lease(lease(rent_free_periods=rf))
    apr, may = q2(Dec(100000) * 15 / 30), q2(Dec(100000) * 16 / 31)
    rents = [Dec(100000)] * 60
    rents[24], rents[25] = apr, may
    inp = "Rent-free 16-Apr-2027 to 15-May-2027 (mid-month)"
    record(27, "Mid-month rent-free (pro-rata)", "April 2027 rent = 1,00,000 x 15/30", inp, apr,
           res.payments[24].eligible_payment)
    record(27, "Mid-month rent-free (pro-rata)", "May 2027 rent = 1,00,000 x 16/31", inp, may,
           res.payments[25].eligible_payment)
    record(27, "Mid-month rent-free (pro-rata)", "Initial lease liability", inp, pv(list(enumerate(rents)), 10),
           res.summary["initial_liability"])


def s28_mid_month_escalation():
    res = calculate_lease(lease(escalations=[EscalationRule(date(2026, 4, 16), "Percentage", Dec(5))]))
    apr = q2(Dec(100000) * 15 / 30 + Dec(105000) * 15 / 30)
    inp = "5% escalation effective 16-Apr-2026 (mid-month), monthly advance"
    record(28, "Mid-month escalation (pro-rata)", "April 2026 rent = 15 days old + 15 days new rent", inp, apr,
           res.payments[12].eligible_payment)
    record(28, "Mid-month escalation (pro-rata)", "May 2026 rent = 1,05,000", inp, 105000,
           res.payments[13].eligible_payment)
    rents = [Dec(100000)] * 12 + [apr] + [Dec(105000)] * 47
    record(28, "Mid-month escalation (pro-rata)", "Initial lease liability", inp, pv(list(enumerate(rents)), 10),
           res.summary["initial_liability"])
    resq = calculate_lease(lease(frequency_months=3,
                                 escalations=[EscalationRule(date(2025, 5, 16), "Percentage", Dec(5))]))
    q1 = Dec(100000) + q2(Dec(100000) * 15 / 31 + Dec(105000) * 16 / 31) + Dec(105000)
    record(28, "Mid-month escalation (pro-rata)", "Quarterly: first quarter with escalation on 16-May", inp, q1,
           resq.payments[0].eligible_payment)


def s29_30_interest_bearing_deposits():
    n, ref_date = Dec(600000), date(2030, 4, 1)
    sd = [DepositMovementInput("B1", date(2025, 4, 1), "Original", n, True, False, Dec(10), ref_date,
                               contract_rate=Dec(4))]
    res = calculate_lease(lease(deposits=sd))
    i, c = I10, Dec(4) / 1200
    vT = 1 / (1 + i) ** 60
    fv = n * (vT + c * (1 - vT) / i)
    inp = "Deposit 6,00,000 earning 4% p.a. (market 10%), refund after 60 months"
    record(29, "Below-market interest deposit", "Fair value = PV of refund + PV of 4% interest at 10%", inp, fv,
           ev_of(res, "B1").amounts["fair_value"])
    record(29, "Below-market interest deposit", "Discount added to ROU = 6,00,000 - fair value", inp, n - q2(fv),
           ev_of(res, "B1").amounts["rou"])
    record(29, "Below-market interest deposit", "Monthly contractual interest = 6,00,000 x 4%/12", inp, 2000,
           res.months[1].values["sd_contract_interest"])
    record(29, "Below-market interest deposit", "Month 1 unwinding = FV x 10%/12 - contractual interest", inp,
           q2(fv) * i - 2000, res.months[0].values["sd_unwinding"], Dec("0.02"))
    sd2 = [DepositMovementInput("B2", date(2025, 4, 1), "Original", n, True, False, Dec(10), ref_date,
                                contract_rate=Dec(10))]
    res2 = calculate_lease(lease(deposits=sd2))
    inp2 = "Deposit 6,00,000 earning 10% p.a. = market rate"
    record(30, "Interest-bearing deposit at market rate", "No discount - carried at 6,00,000", inp2, n,
           ev_of(res2, "B2").amounts["fair_value"])
    record(30, "Interest-bearing deposit at market rate", "Monthly contractual interest = 5,000", inp2, 5000,
           res2.months[5].values["sd_contract_interest"])


def s31_forfeiture():
    sd = [DepositMovementInput("F0", date(2025, 4, 1), "Original", Dec(600000), annual_rate=Dec(10),
                               expected_refund_date=date(2030, 4, 1)),
          DepositMovementInput("F1", date(2028, 4, 1), "Forfeiture", Dec(200000))]
    res = calculate_lease(lease(deposits=sd))
    carry = Dec(200000) / (1 + I10) ** 24
    inp = "Deposit 6,00,000 (refund Apr-2030); 2,00,000 forfeited by landlord on 1-Apr-2028"
    record(31, "Deposit forfeiture", "Carrying amount forfeited = 2,00,000 / (1+10%/12)^24", inp, carry,
           ev_of(res, "F1").amounts["carrying"])
    lines = build_month_journals(res, date(2028, 4, 1))
    record(31, "Deposit forfeiture", "Forfeiture expensed in the April 2028 journal", inp, q2(carry),
           sum((l.debit for l in lines if l.journal_type == "SD_FORFEITURE"), Dec(0)))


def _t(start, end):
    """Months between two dates: whole months + days / days in the next month (independent)."""
    k = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        k -= 1
    from lease_app.engine.dates import add_months as _am
    a = _am(start, k)
    b = _am(start, k + 1)
    return Dec(k) + Dec((end - a).days) / Dec((b - a).days)


def s32_33_remeasure_deposit_and_restoration():
    n = Dec(500000)
    sd = [DepositMovementInput("R1", date(2025, 4, 1), "Original", n, annual_rate=Dec(10))]   # follows lease end
    mod = ModificationInput("EXT", date(2027, 4, 1), "Lease extension", revised_end_date=date(2033, 3, 31))
    res = calculate_lease(lease(deposits=sd, modifications=[mod], restoration=Dec(200000), restoration_rate=Dec(8)))
    a = ev_of(res, "EXT").amounts
    before = n / (1 + I10) ** _t(date(2027, 4, 1), date(2030, 3, 31))
    after = n / (1 + I10) ** _t(date(2027, 4, 1), date(2033, 3, 31))
    inp = "Deposit 5,00,000 refundable at lease end; lease extended from Mar-2030 to Mar-2033 w.e.f. Apr-2027"
    record(32, "Deposit refund date follows extension", "Deposit remeasured (original rate, new refund date)", inp,
           after - before, a["sd_remeasurement"])
    record(32, "Deposit refund date follows extension", "Deposit remeasurement adjusted to ROU", inp,
           before - after, a["rou_adj_deposit"])
    record(32, "Deposit refund date follows extension", "No gain / loss on the extension", inp, 0, a["gain_loss"])
    j = Dec(8) / 1200
    inp2 = "Restoration provision 2,00,000 (PV) unwound at 8%; same extension"
    record(33, "Restoration provision", "Provision after 12 months = 2,00,000 x (1+8%/12)^12", inp2,
           Dec(200000) * (1 + j) ** 12, res.months[11].values["prov_close"])
    p_b = Dec(200000) * (1 + j) ** 24
    p_new = p_b * (1 + j) ** 36 / (1 + j) ** 72
    record(33, "Restoration provision", "Remeasured for new lease end (adjusted to ROU)", inp2, p_new - p_b,
           a["prov_remeasurement"])
    record(33, "Restoration provision", "Provision at new lease end = expected cost", inp2,
           p_b * (1 + j) ** 36, res.months[-1].values["prov_close"], Dec("0.05"))
    base = calculate_lease(lease(restoration=Dec(200000), restoration_rate=Dec(8)))
    record(33, "Restoration provision", "Total unwinding over 60 months = 2,00,000 x ((1+8%/12)^60 - 1)", inp2,
           Dec(200000) * ((1 + j) ** 60 - 1), base.summary["restoration_unwinding_total"])
    lines = build_month_journals(base, date(2025, 4, 1))
    record(33, "Restoration provision", "Month 1 unwinding journal = 2,00,000 x 8%/12", inp2, Dec(200000) * j,
           sum((l.debit for l in lines if l.journal_type == "RESTORATION_UNWINDING"), Dec(0)))


def s34_multiple_modifications():
    m1 = ModificationInput("M1", date(2026, 4, 1), "Lease extension", revised_monthly_rent=Dec(110000),
                           revised_end_date=date(2031, 3, 31), revised_rate=Dec(11))
    m2 = ModificationInput("M2", date(2027, 4, 1), "Payment frequency change", revised_monthly_rent=Dec(120000),
                           revised_rate=Dec(12), revised_frequency_months=3, revised_timing="Arrears")
    res = calculate_lease(lease(modifications=[m1, m2]))
    l1 = pv([(k, 110000) for k in range(60)], 11)
    l_b2 = rollforward(l1, {k: Dec(110000) for k in range(60)}, 11, 12, "Advance")
    r12 = Dec(1) + Dec(12) / 1200
    l2 = sum((Dec(360000) / r12 ** (3 * q) for q in range(1, 17)), Dec(0))
    inp = "M1 (Apr-2026): extend to Mar-2031, rent 1,10,000, IBR 11%; M2 (Apr-2027): quarterly in arrears, 1,20,000 p.m., IBR 12%"
    record(34, "Multiple modifications", "M1 remeasured liability", inp, l1, ev_of(res, "M1").amounts["liability_after"])
    record(34, "Multiple modifications", "Liability before M2 (roll-forward at 11%)", inp, l_b2,
           ev_of(res, "M2").amounts["liability_before"])
    record(34, "Multiple modifications", "M2 liability = 16 quarterly arrears payments at 12%", inp, l2,
           ev_of(res, "M2").amounts["liability_after"])
    eff = {id(p) for p in res.effective_payments}
    record(34, "Multiple modifications", "Every accounted payment traceable in the payment schedule", inp,
           len(res.effective_payments), sum(1 for p in res.payments if id(p) in eff))
    record(34, "Multiple modifications", "Liability and ROU nil at new lease end", inp, 0,
           res.months[-1].values["liab_close"] + res.months[-1].values["rou_close"])


def s35_multiple_partial_terminations():
    t1 = TerminationInput("P1", date(2026, 4, 1), False, partial_pct=Dec(40))
    t2 = TerminationInput("P2", date(2027, 4, 1), False, partial_pct=Dec(25))
    res = calculate_lease(lease(terminations=[t1, t2]))
    L0 = res.summary["initial_liability"]
    l_b1 = rollforward(L0, {k: Dec(100000) for k in range(60)}, 10, 12, "Advance")
    l_a1 = pv([(k, 60000) for k in range(48)], 10)
    rou_b1 = q2(L0) - q2(L0) / 60 * 12
    rou_a1 = Dec("0.6") * rou_b1 + (l_a1 - Dec("0.6") * l_b1)
    l_b2 = rollforward(l_a1, {k: Dec(60000) for k in range(48)}, 10, 12, "Advance")
    rou_b2 = rou_a1 - rou_a1 / 48 * 12
    inp = "40% surrendered Apr-2026, then 25% of the remainder Apr-2027"
    record(35, "Multiple partial terminations", "Gain on 1st = 40% x (L - ROU)", inp,
           Dec("0.4") * (l_b1 - rou_b1), ev_of(res, "P1").amounts["gain_loss"], Dec("0.10"))
    record(35, "Multiple partial terminations", "Gain on 2nd = 25% x (L - ROU)", inp,
           Dec("0.25") * (l_b2 - rou_b2), ev_of(res, "P2").amounts["gain_loss"], Dec("0.10"))
    record(35, "Multiple partial terminations", "Rent after both = 1,00,000 x 60% x 75%", inp, 45000,
           res.months[30].values["liab_payment"])
    record(35, "Multiple partial terminations", "Liability after 2nd = PV of 36 x 45,000", inp,
           pv([(k, 45000) for k in range(36)], 10), ev_of(res, "P2").amounts["liability_after"])


def s36_partial_termination_scales_escalation():
    esc = [EscalationRule(date(2026, 4, 1), "Absolute Amount", amount=Dec(10000), frequency_months=12)]
    t = TerminationInput("P", date(2027, 4, 1), False, partial_pct=Dec(40))
    res = calculate_lease(lease(escalations=esc, terminations=[t]))
    inp = "+10,000 p.m. every April; 40% surrendered Apr-2027"
    record(36, "Partial termination - fixed escalation scaled", "Apr-2027 rent = 60% x 1,20,000", inp, 72000,
           res.months[24].values["liab_payment"])
    record(36, "Partial termination - fixed escalation scaled", "Apr-2028 rent = 72,000 + 60% x 10,000", inp, 78000,
           res.months[36].values["liab_payment"])


def s37_full_termination_settlement():
    n = Dec(300000)
    sd = [DepositMovementInput("D", date(2025, 4, 1), "Original", n, annual_rate=Dec(10),
                               expected_refund_date=date(2030, 4, 1))]
    t = TerminationInput("T", date(2027, 4, 1), True, termination_payment=Dec(50000), deposit_refund=Dec(200000),
                         deposit_forfeit=Dec(100000), settle_restoration=True, restoration_settlement=Dec(130000))
    res = calculate_lease(lease(deposits=sd, terminations=[t], restoration=Dec(100000)))
    a = ev_of(res, "T").amounts
    L0 = res.summary["initial_liability"]
    l_b = rollforward(L0, {k: Dec(100000) for k in range(60)}, 10, 24, "Advance")
    fv0 = q2(n / (1 + I10) ** 60)
    rou0 = q2(L0) + 100000 + (n - fv0)
    rou_b = rou0 - rou0 / 60 * 24
    p_b = Dec(100000) * (1 + I10) ** 24
    carry = n / (1 + I10) ** 36
    inp = ("Full termination Apr-2027: payment 50,000; deposit 3,00,000 -> 2,00,000 refunded + 1,00,000 forfeited; "
           "restoration provision settled at 1,30,000")
    record(37, "Full termination - one-entry settlement", "Restoration provision settled = 1,00,000 x (1+10%/12)^24",
           inp, p_b, a["restoration_provision"])
    record(37, "Full termination - one-entry settlement", "Deposit refunded - carrying (2/3)", inp, carry * 2 / 3,
           a["deposit_refund_carrying"])
    record(37, "Full termination - one-entry settlement", "Deposit forfeited - carrying (1/3)", inp, carry / 3,
           a["deposit_forfeit_carrying"])
    record(37, "Full termination - one-entry settlement", "Gain = L - ROU - payment + (provision - actual cost)", inp,
           l_b - rou_b - 50000 + (p_b - 130000), a["gain_loss"], Dec("0.10"))
    lines = build_month_journals(res, date(2027, 4, 1))
    tl = [l for l in lines if l.journal_type == "LEASE_TERMINATION"]
    record(37, "Full termination - one-entry settlement", "Termination voucher balances", inp,
           sum((l.debit for l in tl), Dec(0)), sum((l.credit for l in tl), Dec(0)))
    record(37, "Full termination - one-entry settlement", "No deposit or provision left after termination", inp, 0,
           res.months[24].values["sd_close"] + res.months[24].values["prov_close"])


def s38_approval_workflow():
    from lease_app.db.database import Database
    from lease_app.db.repository import ValidationError
    from lease_app.sample_data import load_sample_data
    from lease_app.services import LeaseService
    db = Database(os.path.join(tempfile.mkdtemp(), "a.sqlite"))
    svc = LeaseService(db)
    load_sample_data(svc.repo)
    inp = "MOD-L0001-01 (rent change, Pending approval); threshold set to 1,000"
    pending = any(e.ref == "MOD-L0001-01" for e in svc.calculate("L0001").events)
    record(38, "Approval workflow", "Pending modification not accounted (0 = not in accounts)", inp, 0, int(pending))
    db.set_setting("approval_threshold", "1000", "test")
    blocked = 0
    try:
        svc.approve("modifications", "MOD-L0001-01", "CFO", "")
    except ValidationError:
        blocked = 1
    record(38, "Approval workflow", "Approval above threshold without reference blocked (1 = blocked)", inp, 1, blocked)
    svc.approve("modifications", "MOD-L0001-01", "CFO", "CFO/2027/09/01", "ok")
    svc.invalidate()
    record(38, "Approval workflow", "Accounted after approval (1 = in accounts)", inp, 1,
           int(any(e.ref == "MOD-L0001-01" for e in svc.calculate("L0001").events)))
    rec = svc.repo.get("modifications", "MOD-L0001-01")
    locked = 0
    try:
        svc.repo.save("modifications", dict(rec, revised_monthly_rent="1"), "edit", original_key="MOD-L0001-01")
    except ValidationError:
        locked = 1
    record(38, "Approval workflow", "Approved record locked against edits (1 = locked)", inp, 1, locked)
    svc.withdraw("modifications", "MOD-L0001-01", "renegotiation reopened")
    svc.invalidate()
    record(38, "Approval workflow", "Withdrawn approval removed from accounts (0 = not in accounts)", inp, 0,
           int(any(e.ref == "MOD-L0001-01" for e in svc.calculate("L0001").events)))
    imp = svc.repo.get("modifications", "MOD-L0001-01")
    record(38, "Approval workflow", "Approver recorded then cleared on withdrawal (0 = cleared)", inp, 0,
           int(bool(imp["approved_by"])))
    db.close()


def s22_24_gl_recon_and_closure():
    from openpyxl import Workbook
    from lease_app.db.database import Database
    from lease_app.db.repository import ValidationError
    from lease_app.engine.dates import add_months, month_start
    from lease_app.sample_data import load_sample_data
    from lease_app.services import LeaseService
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "c.sqlite"))
    svc = LeaseService(db)
    load_sample_data(svc.repo)
    me = svc.close
    apr = date(2027, 4, 1)
    acc = db.accounts()

    # ---- independent ledger: every month's journals since inception, summed by account (Dr + / Cr -)
    first = min(r.months[0].month for r in svc.calculate_all().values())
    ledger, ytd = {}, {}
    m = first
    while m <= apr:
        for l in svc.preview_month(m):
            ledger[l.account_code] = ledger.get(l.account_code, Dec(0)) + l.debit - l.credit
            if m >= date(2027, 4, 1):
                ytd[l.account_code] = ytd.get(l.account_code, Dec(0)) + l.debit - l.credit
        m = add_months(m, 1)
    sched = me.schedule_balances(apr)
    inp = "11 sample leases; GL ledger rebuilt from all monthly journals Apr-2024 to Apr-2027"
    for key in ("ROU_GROSS", "ROU_ACCDEP", "LEASE_LIAB", "SD_ASSET", "RESTORATION_PROV"):
        record(22, "GL reconciliation", f"Schedule balance = journal ledger: {key}", inp,
               ledger.get(acc[key][0], Dec(0)), sched[key])
    for key in ("INT_EXP", "DEP_EXP", "SD_INT_INC", "RESTORATION_FIN_COST"):
        record(22, "GL reconciliation", f"YTD schedule = April journals: {key}", inp,
               ytd.get(acc[key][0], Dec(0)), sched[key])

    # ---- upload GL: equal to the ledger except lease liability short by 5,000
    gl_file = os.path.join(tmp, "gl.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Month (YYYY-MM) *", "Entity", "Account code *", "Account name", "GL closing balance (Dr + / Cr -) *"])
    from lease_app.closing import RECON_ACCOUNTS
    for key, label, kind, _ in RECON_ACCOUNTS:
        code = acc[key][0]
        bal = (ledger if kind == "BS" else ytd).get(code, Dec(0))
        if key == "LEASE_LIAB":
            bal += 5000
        ws.append(["2027-04", "", code, label, float(bal)])
    wb.save(gl_file)
    n, errs, _ = me.import_gl(gl_file)
    record(22, "GL reconciliation", "GL rows uploaded", "9 accounts", 9, n)
    rec = {r["account_key"]: r for r in me.reconcile(apr)}
    record(22, "GL reconciliation", "Lease liability difference = 5,000", "GL liability 5,000 lower (Cr)", 5000,
           rec["LEASE_LIAB"]["difference"])
    record(22, "GL reconciliation", "Other accounts matched (count)", "", 8,
           sum(1 for r in rec.values() if r["status"] == "Matched"))
    bad = os.path.join(tmp, "bad.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.append(["Month", "Entity", "Account code", "Account name", "GL closing balance"])
    ws.append(["April", "", "999999", "x", "abc"])
    wb.save(bad)
    n2, errs2, report = me.import_gl(bad)
    record(22, "GL reconciliation", "Invalid GL file rejected with error report (errors found)", "bad month, code, amount",
           3, len(errs2))

    # ---- month closure
    inp = "April 2027 month-end closure"
    blocked = 0
    try:
        me.close(apr)
    except ValidationError:
        blocked = 1
    record(23, "Month closure", "Close refused while steps are incomplete (1 = refused)", inp, 1, blocked)
    me.run_schedules(apr)
    svc.generate_month(apr)
    me.explain(apr, "", "LEASE_LIAB", "Rent credit note booked in GL, not yet in lease register", "Explained")
    svc.set_batch_status(apr, "Approved", "CFO")
    svc.mark_exported(apr)
    for st in me.checklist(apr):
        if st["status"] == "Warning":
            me.acknowledge(apr, st["step"], "Reviewed")
    open_steps = [x["step"] for x in me.checklist(apr) if x["step"] < 14 and not x["ok"]]
    record(23, "Month closure", "Steps 1-13 complete (open steps)", inp, 0, len(open_steps))
    me.close(apr, "April closed")
    record(23, "Month closure", "Month status closed (1 = closed)", inp, 1, int(me.status(apr) == "Closed"))

    def refused(fn):
        try:
            fn()
            return 0
        except ValidationError:
            return 1

    record(23, "Month closure", "Journal regeneration refused", inp, 1,
           refused(lambda: svc.generate_month(apr, regenerate=True)))
    record(23, "Month closure", "Escalation dated in closed period refused", inp, 1, refused(lambda: svc.repo.save(
        "escalations", {"lease_id": "L0001", "effective_date": "2027-04-15", "escalation_type": "Percentage",
                        "escalation_pct": "2", "frequency_months": "0"}, "test")))
    record(23, "Month closure", "Deposit dated in closed period refused", inp, 1, refused(lambda: svc.repo.save(
        "deposits", {"deposit_ref": "X1", "lease_id": "L0001", "movement_type": "Addition",
                     "movement_date": "2027-03-01", "amount": "1000", "refundable": "Refundable",
                     "interest_type": "Interest-free", "approval_status": "Approved"}, "test")))
    lease = svc.repo.get("lease_master", "L0001")
    record(23, "Month closure", "Lease rent change refused", inp, 1, refused(lambda: svc.repo.save(
        "lease_master", dict(lease, monthly_rent="1"), "test", original_key="L0001")))
    svc.repo.save("lease_master", dict(lease, address="New address"), "test", original_key="L0001")
    record(23, "Month closure", "Non-accounting field (address) still editable", inp, "New address".__len__(),
           len(svc.repo.get("lease_master", "L0001")["address"]))
    record(23, "Month closure", "Future-dated escalation on a lease that commenced before the close refused "
                                "(restates closed months)", inp, 1, refused(lambda: svc.repo.save(
        "escalations", {"lease_id": "L0001", "effective_date": "2028-04-15", "escalation_type": "Percentage",
                        "escalation_pct": "2", "frequency_months": "0"}, "future change")))
    svc.repo.save("modifications", {"mod_ref": "MOD-T23", "lease_id": "L0002", "effective_date": "2027-07-01",
                                    "modification_type": "Rent change", "revised_monthly_rent": "300000",
                                    "keep_existing_escalations": "Yes", "separate_lease": "No",
                                    "area_reduction_pct": "0"}, "future modification")
    record(23, "Month closure", "Modification dated after the closed period allowed (1 = saved)", inp, 1,
           int(svc.repo.get("modifications", "MOD-T23") is not None))

    # ---- reopen
    inp = "Reopen April 2027 with approval"
    record(24, "Month reopening", "Reopen without approver / reference refused", inp, 1,
           refused(lambda: me.reopen(apr, "", "", "")))
    lines_before = len(svc.stored_lines(apr))
    me.reopen(apr, "CFO", "CFO/2027/05/03", "Rent credit note to be recorded")
    record(24, "Month reopening", "Status after reopening (1 = reopened)", inp, 1, int(me.status(apr) == "Reopened"))
    arch = me.archived_versions(apr)
    record(24, "Month reopening", "Closed journals archived, not overwritten (lines)", inp, lines_before,
           arch[0]["lines"] if arch else 0)
    record(24, "Month reopening", "Reopen logged with approver and reference (1 = logged)", inp, 1,
           int(any(e["action"] == "REOPEN" and e["approver"] == "CFO" for e in me.history(apr))))
    svc.repo.save("escalations", {"lease_id": "L0001", "effective_date": "2027-04-15", "escalation_type": "Percentage",
                                  "escalation_pct": "2", "frequency_months": "0"}, "after reopening")
    svc.invalidate()
    new_lines = svc.generate_month(apr)
    record(24, "Month reopening", "Journals regenerated as version 2 (version)", inp, 2,
           int(svc.batch(apr)["version"]))
    record(24, "Month reopening", "Regenerated journals balance", inp, sum((l.debit for l in new_lines), Dec(0)),
           sum((l.credit for l in new_lines), Dec(0)))
    db.close()


# ============================================================================ Phase 4 - disclosures
class _FakeRepo:
    def __init__(self, cats):
        self.cats = cats

    def list_rows(self, reg, *a, **k):
        return [{"lease_id": l, "lease_category": c} for l, c in self.cats.items()]


class _FakeDb:
    def settings(self):
        return {"company_name": "Test Co"}


class _FakeSvc:
    """Minimal service for the disclosure builder: results of chosen leases only."""
    def __init__(self, results, cats):
        self._r, self.repo, self.db = results, _FakeRepo(cats), _FakeDb()

    def calculate_all(self):
        return self._r


def s39_43_disclosures():
    from lease_app.reports import build_pack
    res = calculate_lease(lease())                      # 60 x 1,00,000 advance from Apr-2025, IBR 10%
    svc = _FakeSvc({"T": res}, {"T": "Office"})
    L0 = res.summary["initial_liability"]
    # ---- 39 maturity analysis at 30-Apr-2027 (25 payments made, 35 remaining)
    pack = build_pack(svc, date(2027, 4, 1), date(2027, 4, 1))
    mat = {r[0]: r[1] for r in next(t for t in pack.tables if t.key == "maturity").rows}
    l_25 = rollforward(L0, {k: Dec(100000) for k in range(60)}, 10, 25, "Advance")
    inp = "60 x 1,00,000 monthly in advance from Apr-2025; maturity as at 30-Apr-2027"
    record(39, "Maturity analysis", "Not later than 1 year = 12 payments", inp, 1200000, mat["Not later than 1 year"])
    record(39, "Maturity analysis", "1 - 2 years = 12 payments", inp, 1200000, mat["1 - 2 years"])
    record(39, "Maturity analysis", "2 - 3 years = 11 payments (to Mar-2030)", inp, 1100000, mat["2 - 3 years"])
    record(39, "Maturity analysis", "Future finance charges = 35,00,000 - liability", inp, -(3500000 - l_25),
           mat["Less: future finance charges"])
    # ---- 40 financial-year amounts FY 2026-27 (months 13-24)
    pack = build_pack(svc, date(2026, 4, 1), date(2027, 3, 1))
    l12 = rollforward(L0, {k: Dec(100000) for k in range(60)}, 10, 12, "Advance")
    l24 = rollforward(L0, {k: Dec(100000) for k in range(60)}, 10, 24, "Advance")
    interest = l24 - l12 + 1200000
    T = {t.key: {r[0]: r[-1] for r in t.rows} for t in pack.tables}
    inp = "Same lease, FY 2026-27"
    record(40, "Disclosure amounts (FY)", "Interest expense = L(24) - L(12) + payments", inp, interest,
           T["pnl"]["Interest expense on lease liabilities"])
    record(40, "Disclosure amounts (FY)", "Depreciation = ROU / 60 x 12", inp, q2(L0) / 5,
           T["pnl"]["Depreciation on ROU - total"], Dec("0.05"))
    record(40, "Disclosure amounts (FY)", "Total cash outflow = 12 x 1,00,000", inp, 1200000,
           T["cash"]["Total cash outflow for leases (Ind AS 116.53(g))"])
    record(40, "Disclosure amounts (FY)", "Principal portion = payments - interest", inp, 1200000 - interest,
           T["cash"]["  Payment of principal portion of lease liabilities (financing)"], Dec("0.05"))
    record(40, "Disclosure amounts (FY)", "Closing liability = L(24)", inp, l24, T["liability"]["Closing balance"])
    record(40, "Disclosure amounts (FY)", "Liability movement and ROU movement roll forward (failed checks)", inp, 0,
           sum(1 for _, ok, _ in pack.checks if not ok))
    # ---- 41 weighted average IBR of new leases
    a = calculate_lease(lease(lease_id="A", commencement=date(2026, 4, 1), end_date=date(2031, 3, 31),
                              annual_rate=Dec(9)))
    b = calculate_lease(lease(lease_id="B", commencement=date(2026, 7, 1), end_date=date(2029, 6, 30),
                              monthly_rent=Dec(50000), timing="Arrears", annual_rate=Dec(11)))
    pack = build_pack(_FakeSvc({"A": a, "B": b}, {"A": "Office", "B": "Warehouse"}), date(2026, 4, 1),
                      date(2027, 3, 1))
    i9, i11 = Dec(9) / 1200, Dec(11) / 1200
    la = Dec(100000) * (1 - (1 / (1 + i9)) ** 60) / (1 - 1 / (1 + i9))     # annuity due
    lb = Dec(50000) * (1 - (1 + i11) ** -36) / i11                            # ordinary annuity
    wavg = (q2(la) * 9 + q2(lb) * 11) / (q2(la) + q2(lb))
    tot = next(t for t in pack.tables if t.key == "additions").rows[-1]
    inp = "New leases: A 1,00,000 x 60 advance at 9%; B 50,000 x 36 arrears at 11%"
    record(41, "Weighted average IBR of additions", "Total additions = la + lb", inp, la + lb, tot[6], Dec("0.02"))
    record(41, "Weighted average IBR of additions", "Weighted IBR = sum(L x IBR) / sum(L)", inp, wavg,
           Dec(tot[5].split("%")[0]), Dec("0.005"))
    record(41, "Weighted average IBR of additions", "ROU by class: Office and Warehouse columns present", inp, 3,
           len(next(t for t in pack.tables if t.key == "rou").headers) - 1)
    # ---- 42-43 portfolio pack ties to Phase 3 schedule balances; exports
    from lease_app.db.database import Database
    from lease_app.sample_data import load_sample_data
    from lease_app.services import LeaseService
    from lease_app.report_export import export_excel, export_pdf
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "d.sqlite"))
    real = LeaseService(db)
    load_sample_data(real.repo)
    pack = build_pack(real, date(2027, 4, 1), date(2028, 3, 1))
    sched = real.close.schedule_balances(date(2028, 3, 1))
    T = {t.key: t for t in pack.tables}
    rou_net = T["rou"].rows[-1][-1]
    inp = "11 sample leases, FY 2027-28"
    record(42, "Disclosures tie to GL reconciliation", "Net ROU = recon gross + accumulated depreciation", inp,
           sched["ROU_GROSS"] + sched["ROU_ACCDEP"], rou_net)
    record(42, "Disclosures tie to GL reconciliation", "Lease liability = recon lease liability", inp,
           -sched["LEASE_LIAB"], {r[0]: r[1] for r in T["liability"].rows}["Closing balance"])
    record(42, "Disclosures tie to GL reconciliation", "Interest (FY) = recon YTD interest", inp, sched["INT_EXP"],
           {r[0]: r[1] for r in T["pnl"].rows}["Interest expense on lease liabilities"])
    record(42, "Disclosures tie to GL reconciliation", "All internal roll-forward checks pass (failed)", inp, 0,
           sum(1 for _, ok, _ in pack.checks if not ok))
    pdf, xls = os.path.join(tmp, "d.pdf"), os.path.join(tmp, "d.xlsx")
    export_pdf(pack, pdf)
    export_excel(pack, xls)
    from openpyxl import load_workbook
    record(43, "Disclosure exports", "PDF created (1 = valid PDF header)", inp, 1,
           int(open(pdf, "rb").read(5) == b"%PDF-"))
    record(43, "Disclosure exports", "Excel sheets = cover + 11 tables", inp, 12, len(load_workbook(xls).sheetnames))
    db.close()


def s44_phase3_review_findings():
    """Regression tests for the issues found in the independent Phase 3 review."""
    from openpyxl import Workbook
    from lease_app.db.database import Database
    from lease_app.db.repository import ValidationError
    from lease_app.closing import RECON_ACCOUNTS
    from lease_app.excel import workbook as xlw
    from lease_app.registers import REGISTERS
    from lease_app.sample_data import load_sample_data
    from lease_app.services import LeaseService
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "v.sqlite"))
    svc = LeaseService(db)
    load_sample_data(svc.repo)
    me = svc.close
    apr, may, jun = date(2027, 4, 1), date(2027, 5, 1), date(2027, 6, 1)
    acc = db.accounts()

    def refused(fn):
        try:
            fn()
            return 0
        except ValidationError:
            return 1

    def gl_file(name, month, entity, delta=None):
        sched = me.schedule_balances(month, entity)
        wb = Workbook()
        ws = wb.active
        ws.append(["Month", "Entity", "Account code", "Account name", "GL closing balance"])
        for key, label, kind, _ in RECON_ACCOUNTS:
            ws.append([f"{month:%Y-%m}", entity, acc[key][0], label, float(sched[key] + (delta or {}).get(key, 0))])
        path = os.path.join(tmp, name)
        wb.save(path)
        return path

    def complete(month):
        me.run_schedules(month)
        b = svc.batch(month)
        if b and b["status"] == "Approved":
            svc.set_batch_status(month, "Draft", "redo")
        svc.generate_month(month, regenerate=True)
        me.import_gl(gl_file(f"gl{month:%m}.xlsx", month, ""))
        if month == date(2027, 4, 1):
            me.import_gl(gl_file(f"gle{month:%m}.xlsx", month, "ABC Retail Pvt Ltd"))
        svc.set_batch_status(month, "Approved", "ok")
        svc.mark_exported(month)
        for st in me.checklist(month):
            if st["status"] == "Warning":
                me.acknowledge(month, st["step"], "reviewed")

    inp = "Independent review of Phase 3 - regression checks"
    # GL double counting: company-level and entity-level uploads
    me.import_gl(gl_file("all.xlsx", apr, ""))
    me.import_gl(gl_file("ent.xlsx", apr, "ABC Retail Pvt Ltd"))
    rec = {r["account_key"]: r for r in me.reconcile(apr)}
    record(44, "Phase 3 validation", "Company + entity uploads not double counted (liability difference)", inp, 0,
           rec["LEASE_LIAB"]["difference"])
    # export before approval does not complete step 13
    svc.generate_month(apr)
    svc.mark_exported(apr)
    record(44, "Phase 3 validation", "Export of a Draft batch does not complete step 13 (0 = not done)", inp, 0,
           int(next(x for x in me.checklist(apr) if x["step"] == 13)["ok"]))
    # stale approved journals are caught (step 9 fails) and can be reverted to draft
    complete(apr)
    svc.repo.save("deposits", {"deposit_ref": "SD-V1", "lease_id": "L0001", "movement_type": "Addition",
                               "movement_date": "2027-04-20", "amount": "50000", "refundable": "Refundable",
                               "interest_type": "Interest-free", "approval_status": "Approved"}, "late deposit")
    svc.invalidate()
    st9 = next(x for x in me.checklist(apr) if x["step"] == 9)
    record(44, "Phase 3 validation", "Data changed after approval: step 9 fails (1 = failed)", inp, 1,
           int(st9["status"] == "Failed"))
    svc.set_batch_status(apr, "Draft", "late deposit")
    complete(apr)
    # acknowledgement expires when the warning changes
    me.run_schedules(apr)
    svc.repo.save("lease_master", dict(svc.repo.get("lease_master", "L0002"), remarks="changed"), "x",
                  original_key="L0002")
    st8 = next(x for x in me.checklist(apr) if x["step"] == 8)
    if st8["status"] == "Warning":
        me.acknowledge(apr, 8, "reviewed")
    me.run_schedules(apr)
    svc.repo.save("lease_master", dict(svc.repo.get("lease_master", "L0002"), remarks="changed again"), "x",
                  original_key="L0002")
    st8 = next(x for x in me.checklist(apr) if x["step"] == 8)
    record(44, "Phase 3 validation", "New warning after an acknowledgement needs a new review (0 = not ok)", inp, 0,
           int(st8["ok"]) if st8["status"] == "Warning" else 0)
    me.run_schedules(apr)
    complete(apr)
    me.close(apr)
    # months close strictly in order; the locked range covers skipped months
    record(44, "Phase 3 validation", "June cannot be closed before May (1 = refused)", inp, 1,
           refused(lambda: me.close(jun)))
    record(44, "Phase 3 validation", "Closed April: approving its batch again refused", inp, 1,
           refused(lambda: svc.set_batch_status(apr, "Posted", "x")))
    # implicit lease-master deposit survives a later movement
    sd_before = me.schedule_balances(apr)["SD_ASSET"]
    lease = dict(svc.repo.get("lease_master", "L0007"))
    db.conn.execute("DELETE FROM deposit_movements WHERE lease_id='L0007'")     # rely on the lease-master deposit
    db.conn.commit()
    db.data_version += 1
    svc.invalidate()
    sd_implicit = me.schedule_balances(apr)["SD_ASSET"]
    svc.repo.save("deposits", {"deposit_ref": "SD-V2", "lease_id": "L0007", "movement_type": "Addition",
                               "movement_date": "2027-09-01", "amount": "10000", "refundable": "Refundable",
                               "interest_type": "Interest-free", "approval_status": "Approved"}, "addition")
    svc.invalidate()
    record(44, "Phase 3 validation", "Later deposit addition leaves the lease-master deposit in place "
                                     "(closed-month SD unchanged)", inp, sd_implicit, me.schedule_balances(apr)["SD_ASSET"])
    # Excel import is all-or-nothing when one row hits the closed period
    bad = os.path.join(tmp, "dep.xlsx")
    xlw.write_template(REGISTERS["deposits"], bad)
    from openpyxl import load_workbook
    wb = load_workbook(bad)
    ws = wb["Data"]
    cols = [c.value.replace(" *", "") for c in ws[1]]
    def row(ref, d):
        vals = {"Deposit reference": ref, "Lease ID": "L0004", "Movement type": "Addition", "Deposit / refund date": d,
                "Amount": 1000, "Refundable / Non-refundable": "Refundable",
                "Interest-free / Interest-bearing": "Interest-free", "Approval status": "Approved"}
        return [vals.get(c) for c in cols]
    ws.append(row("SD-OK", "01-10-2027"))
    ws.append(row("SD-LOCKED", "01-03-2027"))
    wb.save(bad)
    res = xlw.import_register(svc.repo, "deposits", bad)
    record(44, "Phase 3 validation", "Import with one closed-period row imports nothing", inp, 0,
           int(svc.repo.get("deposits", "SD-OK") is not None))
    # reopen refused when a later month is approved
    svc.invalidate()
    complete(may)
    record(44, "Phase 3 validation", "Reopen April refused while May journals are approved (1 = refused)", inp, 1,
           refused(lambda: me.reopen(apr, "CFO", "ref", "reason")))
    # invalid tolerance does not crash reconciliation
    db.set_setting("recon_tolerance", "abc", "test")
    ok = 1
    try:
        me.reconcile(may)
        me.checklist(may)
    except Exception:
        ok = 0
    record(44, "Phase 3 validation", "Invalid tolerance setting handled (1 = no crash)", inp, 1, ok)
    db.close()


def s20_24_portfolio():
    from lease_app.db.database import Database
    from lease_app.db.repository import ValidationError
    from lease_app.engine.journals import check_balanced
    from lease_app.sample_data import load_sample_data
    from lease_app.services import LeaseService
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "t.sqlite"))
    svc = LeaseService(db)
    load_sample_data(svc.repo)
    res = svc.calculate_all()
    apr = date(2027, 4, 1)
    lines = svc.generate_month(apr)
    dr = sum((l.debit for l in lines), Dec(0))
    cr = sum((l.credit for l in lines), Dec(0))
    inp = "11 sample leases (L0001-L0011), April 2027"
    record(20, "Multiple leases", "Number of leases calculated", inp, 11, len(res))
    exp_int = sum((r.month(apr).values["liab_interest"] for r in res.values()), Dec(0))
    act_int = sum((l.debit for l in lines if l.journal_type == "LIABILITY_INTEREST"), Dec(0))
    record(20, "Multiple leases", "Interest journals = sum of lease schedules", inp, exp_int, act_int)
    exp_dep = sum((r.month(apr).values["rou_depreciation"] for r in res.values()), Dec(0))
    act_dep = sum((l.debit for l in lines if l.journal_type == "ROU_DEPRECIATION"), Dec(0))
    record(20, "Multiple leases", "Depreciation journals = sum of lease schedules", inp, exp_dep, act_dep)
    record(21, "Monthly journal generation", "Total debit = total credit", inp, dr, cr)
    record(21, "Monthly journal generation", "Unbalanced vouchers", inp, 0, len(check_balanced(lines)))
    types = {l.journal_type for l in lines}
    needed = {"INITIAL_RECOGNITION", "ROU_DEPRECIATION", "LIABILITY_INTEREST", "LEASE_RENTAL_PAYMENT", "SD_ADDITION",
              "SD_REFUND", "SD_UNWINDING", "LEASE_MODIFICATION", "LEASE_TERMINATION"}
    record(21, "Monthly journal generation", "Journal types missing for April 2027", inp, 0, len(needed - types))
    # liability movement in journals ties to schedule
    liab_code = db.accounts()["LEASE_LIAB"][0]
    net_liab = sum((l.credit - l.debit for l in lines if l.account_code == liab_code), Dec(0))
    exp_move = sum((r.month(apr).values["liab_close"] - r.month(apr).values["liab_open"] for r in res.values()), Dec(0))
    record(21, "Monthly journal generation", "Net lease-liability journals = closing - opening liability", inp,
           exp_move, net_liab)
    svc.set_batch_status(apr, "Approved", "test")
    blocked = 0
    try:
        svc.generate_month(apr, regenerate=True)
    except ValidationError:
        blocked = 1
    record(21, "Monthly journal generation", "Duplicate generation blocked after approval (1 = blocked)", inp, 1, blocked)
    db.close()



ALL = [s01_no_escalation, s02_percentage, s03_absolute, s04_multiple, s05_rent_free, s06_advance, s07_arrears,
       s08_quarterly, s09_mid_month, s10_modification_rent, s11_extension, s12_reduction, s13_full_termination,
       s14_partial_termination, s15_19_deposits, s25_deposit_discount_in_rou, s26_mid_lease_rent_free,
       s27_mid_month_rent_free, s28_mid_month_escalation, s29_30_interest_bearing_deposits, s31_forfeiture,
       s32_33_remeasure_deposit_and_restoration, s34_multiple_modifications, s35_multiple_partial_terminations,
       s36_partial_termination_scales_escalation, s37_full_termination_settlement, s38_approval_workflow,
       s20_24_portfolio, s22_24_gl_recon_and_closure, s39_43_disclosures,
       s44_phase3_review_findings]


def run_all():
    RESULTS.clear()
    for fn in ALL:
        fn()
    return sorted(RESULTS, key=lambda r: r["no"])
