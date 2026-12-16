"""Rent escalation expansion and payment-schedule generation.

Escalation rules
----------------
Each rule in the Rent Escalation Register has an effective date, a type (Percentage /
Absolute Amount) and a frequency in months (0 = one-time).  A recurring rule repeats
from its effective date every *frequency* months until the next rule's effective date
(or lease end).  Rules are applied in date order on the rent then in force, so
percentage and absolute escalations can be freely mixed.

Mid-month changes are pro-rated by days within the lease month: if an escalation (or a
rent-free period) starts on the 16th of a 30-day month, 15 days are charged at the old rent
and 15 days at the new rent.  Rent-free periods can fall anywhere in the lease term; they are
part of the contractual payment profile and are therefore not lease modifications.

Payment periods
---------------
Lease months are anchored on the commencement (or modification) date.  Payments are
grouped into periods of 1 / 3 / 6 / 12 months.  The periodic payment is the sum of the
monthly rents in that period (so an escalation inside a quarter is handled correctly).
Rent-free months carry zero rent.  A final broken month is pro-rated on days.

Due dates: Advance = first day of the period; Arrears = last day of the period.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from .dates import add_months
from .decimal_utils import D, ZERO, r2


@dataclass
class RentStep:
    step_date: date
    esc_type: str
    pct: Decimal
    amount: Decimal
    existing_rent: Decimal
    revised_rent: Decimal
    next_date: Optional[date]
    frequency_months: int
    remarks: str = ""
    agreement_ref: str = ""


def expand_steps(rules, base_rent: Decimal, after: date, end: date) -> list[RentStep]:
    """Turn escalation rules into dated rent steps strictly after `after` and on/before `end`."""
    rules = sorted(rules, key=lambda r: r.effective_date)
    dated = []
    for i, rule in enumerate(rules):
        stop = rules[i + 1].effective_date if i + 1 < len(rules) else None
        k = 0
        while True:
            d = add_months(rule.effective_date, k * rule.frequency_months) if k else rule.effective_date
            if d > end or (stop is not None and d >= stop):
                break
            dated.append((d, rule))
            if rule.frequency_months <= 0:
                break
            k += 1
    steps: list[RentStep] = []
    rent = D(base_rent)
    for d, rule in dated:
        if d <= after:
            continue
        if rule.esc_type.lower().startswith("p"):
            revised = r2(rent * (1 + D(rule.pct) / 100))
        else:
            revised = r2(rent + D(rule.amount))
        steps.append(RentStep(d, rule.esc_type, D(rule.pct), D(rule.amount), rent, revised, None,
                              rule.frequency_months, rule.remarks, rule.agreement_ref))
        rent = revised
    for i in range(len(steps) - 1):
        steps[i].next_date = steps[i + 1].step_date
    return steps


@dataclass
class TermsVersion:
    """One set of contractual terms: the original lease or a modified version."""
    version_no: int
    anchor: date                     # commencement or modification effective date
    end_date: date                   # lease end (inclusive)
    base_rent: Decimal               # monthly rent in force at anchor
    rules: list                      # escalation rules
    frequency_months: int
    timing: str
    annual_rate: Decimal
    rent_free: list = field(default_factory=list)   # RentFreePeriod list (absolute dates)
    gst_rate: Decimal = ZERO
    non_lease_monthly: Decimal = ZERO
    label: str = "Original"
    steps: list = field(default_factory=list)

    def __post_init__(self):
        self.steps = expand_steps(self.rules, self.base_rent, self.anchor, self.end_date)

    def rent_at(self, d: date) -> Decimal:
        """Contractual monthly rent (ignoring rent-free) in force on day d."""
        rent = D(self.base_rent)
        for s in self.steps:
            if s.step_date <= d:
                rent = s.revised_rent
            else:
                break
        return rent

    def waiver_at(self, d: date) -> Decimal:
        """Rent-free / waiver % applying on day d (0 = full rent payable)."""
        pct = ZERO
        for rf in self.rent_free:
            if rf.start_date <= d <= rf.end_date:
                pct = max(pct, D(rf.waiver_pct))
        return min(pct, D(100))

    def month_amounts(self, ms: date, nxt: date):
        """Rent and non-lease charge for the lease month [ms, nxt), pro-rated by days for
        mid-month escalations, rent-free periods and a broken final month."""
        stop = min(nxt, self.end_date + timedelta(days=1))
        month_days = D((nxt - ms).days)
        points = {ms, stop}
        for s in self.steps:
            if ms < s.step_date < stop:
                points.add(s.step_date)
        for rf in self.rent_free:
            for x in (rf.start_date, rf.end_date + timedelta(days=1)):
                if ms < x < stop:
                    points.add(x)
        pts = sorted(points)
        rent = ZERO
        free_days = 0
        for a, b in zip(pts, pts[1:]):
            days = D((b - a).days)
            waiver = self.waiver_at(a)
            rent += self.rent_at(a) * days / month_days * (1 - waiver / 100)
            if waiver > 0:
                free_days += (b - a).days
        nl = D(self.non_lease_monthly) * D((stop - ms).days) / month_days
        return r2(rent), r2(nl), free_days


@dataclass
class Payment:
    version_no: int
    period_no: int
    period_start: date
    period_end: date
    due_date: date
    timing: str
    opening_rent: Decimal            # monthly rent before this period
    revised_rent: Decimal            # monthly rent in the first month of this period
    escalation_amount: Decimal
    months: int
    rent_free_months: int
    eligible_payment: Decimal        # lease payment included in the liability
    non_lease: Decimal
    gst: Decimal
    version_label: str = ""
    rent_free_days: int = 0

    @property
    def total_payable(self) -> Decimal:
        return self.eligible_payment + self.non_lease + self.gst

    @property
    def instant(self) -> date:
        """Point in time at which the payment reduces the liability (start of day)."""
        return self.due_date if self.timing == "Advance" else self.due_date + timedelta(days=1)


def generate_payments(v: TermsVersion) -> list[Payment]:
    months = []  # (month_start, contractual rent at start, rent charged, rent-free days, non-lease)
    j = 0
    while True:
        ms = add_months(v.anchor, j)
        if ms > v.end_date:
            break
        nxt = add_months(v.anchor, j + 1)
        rent, nl, free_days = v.month_amounts(ms, nxt)
        months.append((ms, v.rent_at(ms), rent, free_days, nl))
        j += 1

    payments = []
    f = max(1, int(v.frequency_months))
    prev_rent = D(v.base_rent)
    for p, k in enumerate(range(0, len(months), f)):
        chunk = months[k:k + f]
        start = chunk[0][0]
        end = min(add_months(v.anchor, k + f) - timedelta(days=1), v.end_date)
        eligible = sum((c[2] for c in chunk), ZERO)
        nl = sum((c[4] for c in chunk), ZERO)
        gst = r2((eligible + nl) * D(v.gst_rate) / 100)
        revised = chunk[0][1]
        due = start if v.timing == "Advance" else end
        payments.append(Payment(v.version_no, p + 1, start, end, due, v.timing, prev_rent, revised,
                                revised - prev_rent, len(chunk), sum(1 for c in chunk if c[3]),
                                eligible, nl, gst, v.label, sum(c[3] for c in chunk)))
        prev_rent = v.rent_at(end)
    return payments
