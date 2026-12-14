"""Plain data structures passed into and out of the calculation engine.

The engine never touches the database or the user interface - it receives these objects
and returns results.  This keeps the accounting logic testable in isolation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from .decimal_utils import ZERO

FREQUENCY_MONTHS = {"Monthly": 1, "Quarterly": 3, "Half-yearly": 6, "Annual": 12}


@dataclass
class EscalationRule:
    effective_date: date
    esc_type: str                    # "Percentage" | "Absolute Amount"
    pct: Decimal = ZERO              # 5 means 5 %
    amount: Decimal = ZERO
    frequency_months: int = 0        # 0 = one-time; 12 = repeats every 12 months
    remarks: str = ""
    agreement_ref: str = ""
    source_id: Optional[int] = None


@dataclass
class RentFreePeriod:
    """Contractual rent-free (or rent-waiver) period - anywhere in the lease term.
    It is part of the agreed payment profile, so it is NOT a lease modification."""
    start_date: date
    end_date: date                   # inclusive
    waiver_pct: Decimal = Decimal(100)
    ref: str = ""


@dataclass
class ModificationInput:
    ref: str
    effective_date: date
    mod_type: str = "Other"
    revised_monthly_rent: Optional[Decimal] = None
    revised_end_date: Optional[date] = None
    revised_rate: Optional[Decimal] = None
    revised_frequency_months: Optional[int] = None
    revised_timing: Optional[str] = None
    area_reduction_pct: Decimal = ZERO
    keep_existing_escalations: bool = True
    revised_escalations: list = field(default_factory=list)
    separate_lease: bool = False
    # used when a partial termination is processed through the modification logic
    termination_payment: Decimal = ZERO
    is_partial_termination: bool = False


@dataclass
class TerminationInput:
    ref: str
    effective_date: date
    full: bool = True
    partial_pct: Decimal = ZERO
    termination_payment: Decimal = ZERO
    revised_monthly_rent: Optional[Decimal] = None
    revised_rate: Optional[Decimal] = None
    # settlement of related balances in the same termination entry (full termination)
    deposit_refund: Decimal = ZERO          # cash refunded by the landlord on termination
    deposit_forfeit: Decimal = ZERO         # deposit retained / adjusted by the landlord
    settle_restoration: bool = False
    restoration_settlement: Decimal = ZERO  # actual restoration cost paid / payable


@dataclass
class DepositMovementInput:
    ref: str
    movement_date: date
    kind: str                        # "Original" | "Addition" | "Refund" | "Forfeiture"
    amount: Decimal
    refundable: bool = True
    interest_free: bool = True
    annual_rate: Optional[Decimal] = None
    expected_refund_date: Optional[date] = None
    contract_rate: Decimal = ZERO    # interest the landlord pays on the deposit, % p.a.


@dataclass
class LeaseInput:
    lease_id: str
    commencement: date
    end_date: date
    monthly_rent: Decimal
    frequency_months: int = 1
    timing: str = "Advance"          # Advance | Arrears
    annual_rate: Decimal = ZERO      # IBR % p.a.
    rent_free_months: int = 0
    escalations: list = field(default_factory=list)
    prepaid: Decimal = ZERO
    idc: Decimal = ZERO
    incentives: Decimal = ZERO
    restoration: Decimal = ZERO
    other_adj: Decimal = ZERO
    gst_rate: Decimal = ZERO
    non_lease_monthly: Decimal = ZERO
    modifications: list = field(default_factory=list)
    terminations: list = field(default_factory=list)
    deposits: list = field(default_factory=list)
    agreement_no: str = ""
    entity: str = ""
    location: str = ""
    landlord: str = ""
    rent_free_periods: list = field(default_factory=list)
    restoration_rate: Optional[Decimal] = None   # blank = lease IBR
