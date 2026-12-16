# Accounting method and judgements (Phase 1)

This note explains exactly how the application calculates each number so Finance can validate
the results and approve the accounting judgements. The engine is in `lease_app/engine/` and is
independent of the desktop screens.

## 1. Time and discount-rate conventions (configurable: Settings)

| Setting | Default | Alternative | Effect |
|---|---|---|---|
| Time basis | `monthly`: whole lease months from commencement plus the fraction of the current lease month (days ÷ days in that lease month) | `actual_365`: days ÷ 365 (same as Excel XNPV) | Full months always count as exactly 1.0, so monthly interest and depreciation are even |
| IBR conversion | `nominal`: monthly rate = IBR ÷ 12 (**approved by Finance**) | `effective`: (1 + IBR)^(1/12) − 1 | Interest compounds monthly at IBR ÷ 12 (e.g. 9% → 0.75% per month) |

The defaults are monthly / nominal (IBR ÷ 12). Changing them in Settings changes every calculation
(approved / posted journals already stored are not altered).

## 2. Lease payments, rent escalation and rent-free periods

* Lease months are anchored on the commencement date (for example, 15 Oct to 14 Nov).
* Monthly rent is taken from the lease master; escalation rules in the Rent Escalation Register are
  applied in date order:
  * Percentage: revised rent = existing rent × (1 + %), rounded to paise (half-up).
  * Absolute amount: revised rent = existing rent + amount.
  * Frequency 12 means the rule repeats every 12 months until the next rule's effective date.
    Frequency 0 means one-time.
* **Mid-month changes are pro-rated by days** within the lease month. Example: escalation on 16 April
  in a 30-day month → 15 days at the old rent + 15 days at the new rent.
* **Rent-free periods** (Rent-Free Periods register, or "rent-free months" from commencement in the
  lease master) can fall anywhere in the lease term and can waive all or part of the rent (waiver %).
  They are part of the contractual payment profile, are included in the initial lease liability and
  are **not lease modifications**. Mid-month start / end dates are pro-rated by days. Escalation
  continues to compound underneath a rent-free period.
* Periodic payment = sum of the monthly rents in the period (quarterly = 3 months). A broken final
  month is pro-rated on days.
* Due date: Advance = first day of the period; Arrears = last day of the period (settled at the end of that day).
* GST and non-lease components (CAM) are tracked separately and are **excluded** from the lease
  liability; they are expensed or taken as input credit in the rent journal.

## 3. Initial measurement (Ind AS 116.24–26)

* **Lease liability** = Σ payment ÷ (1 + IBR/12)^t, where t = months from commencement to the
  payment date. A payment due on the commencement date (advance) has t = 0 and discount factor 1; it
  is included in the present value and settled the same day by the rent journal. The net result is
  the same as excluding it from the liability and adding it to the ROU.
* **ROU asset** = lease liability + prepaid lease rentals + initial direct costs + restoration
  provision (input as present value) − lease incentives received + other adjustments.
* Each lease workbook (`Lease_Workings_Lxxxx.xlsx`, sheet *Initial PV workings*) shows each payment,
  t, the discount factor and a **live Excel formula** `=payment/(1+rate)^t`, so the PV can be
  verified in Excel independently.

## 4. Subsequent measurement

* **Interest (effective-interest method):** interest accrues on the outstanding liability for the
  exact time elapsed and is split at calendar-month ends and payment dates. Calendar-month journals
  therefore work for leases starting mid-month.
* **Depreciation:** straight line over the lease term (Ind AS 116.31–32). Whenever the carrying amount
  changes (modification or additional deposit discount), the new carrying amount is depreciated
  prospectively over the remaining term.
* **Rounding:** calculations use 40-digit decimal arithmetic (never floating point). Month-end
  balances are rounded to paise; monthly interest, depreciation and deposit unwinding are the
  balancing figures, so every roll-forward ties exactly and balances close at exactly zero.
* **Current / non-current liability:** current = liability today − liability 12 months later under
  the terms in force today (that is, the principal falling due within 12 months).

## 5. Modifications (Ind AS 116.44–46)

* **Separate lease** (`Separate lease = Yes`): there is no change to the existing lease. Enter the
  additional scope as a new lease.
* **Not a separate lease:** at the effective date the liability is remeasured as the PV of the
  revised payments at the **revised discount rate** (blank = unchanged rate).
  * **Decrease in scope** (area reduction %, or a shorter term where f = reduction in the
    remaining term): the ROU and liability are first reduced by the proportion f, with the
    difference taken to P&L as gain or loss (46(a)). The gross block and accumulated depreciation
    are reduced proportionately.
  * **Remaining remeasurement** (and all other modifications, such as an extension, rent change or
    change of payment frequency / advance-arrears timing) adjusts the ROU (46(b)). If the ROU would
    go negative, the excess goes to P&L.
* **Change in lease end** (extension or reduction) also re-estimates, with the change adjusted to the
  ROU of the same lease:
  * the **expected refund date of security deposits** that follow the lease end (refund date blank
    or equal to the old lease end) – remeasured at the deposit's original effective rate
    (Ind AS 109 B5.4.6);
  * the **restoration provision**: the expected cost at the old end date is discounted to the new
    end date at the provision rate (Ind AS 16 Appendix A / Ind AS 37).
* Several modifications can be made to one lease; each creates a new version. The *Version
  comparison* tab and Excel sheet show payments under every version side by side.
* Revised rent: blank = continue the current rent. Escalations: "Continue existing escalation
  clauses = Yes" keeps the original clauses. Otherwise, only the revised escalation rule applies.
* **Approval workflow:** new modifications and terminations start as *Draft* (Excel imports as
  *Pending approval*). Only **Approved** records are accounted for. The *Approve* button shows the
  impact first; above the approval threshold (Settings) an approval reference is mandatory. Approver,
  date, reference and impact are recorded; approved records are locked. *Withdraw approval* (with a
  reason) is blocked once journals from the effective month are approved / posted.

## 6. Terminations

* **Full:** the effective date is the first day the lease no longer applies. Payments due on or after
  that date are cancelled. The liability, gross block and accumulated depreciation are
  derecognised. In the **same termination entry** the following can be settled:
  * security deposit refunded by the landlord (carrying amount derecognised; difference from cash to
    "Gain / loss on early refund of security deposit");
  * security deposit forfeited / adjusted by the landlord (carrying amount expensed);
  * restoration provision settled at the actual cost (difference to gain / loss on termination).
  Gain/(loss) = liability − ROU (net) − termination payment + (restoration provision − actual cost).
* **Partial:** processed as a decrease in scope of the surrendered % (46(a)). The revised rent
  defaults to current rent × (1 − %) and **fixed-amount escalations are scaled by (1 − %)**.
  Gain/(loss) includes the termination payment. Several partial terminations are allowed.

## 7. Security deposits (Ind AS 109 / Ind AS 116)

* **Refundable, interest-free:** fair value = refund ÷ (1 + rate/12)^t (t in months) at the deposit
  discount rate. The rate is taken from the movement record, then the Settings default, then the lease
  IBR. The expected refund date defaults to the lease end date.
* **Deposit discount → ROU of the same lease:** the difference between the amount paid and the fair
  value is an additional lease payment (Ind AS 116.24(b)). It is **added to the ROU asset of the same
  lease** and **depreciated over the lease term** together with the rest of the ROU.
  * Deposit paid on the commencement date: included in the ROU at commencement.
  * Deposit paid before commencement: held as *Prepaid lease rentals* and moved into the ROU on the
    commencement date.
  * Additional deposit during the lease: added to the ROU on the deposit date and depreciated over
    the remaining lease term.
  * The ROU build-up (Lease Master, Lease Calculations, Excel workings) shows this as a separate
    line, and the ROU schedule has a column "of which: security deposit discount".
* **Unwinding:** the deposit is unwound to the refund amount by the effective-interest method
  (Dr Security deposit, Cr Interest income).
* **Each additional deposit** is a separate tranche with its own fair value and unwinding. It is
  **not** a lease modification.
* **Refunds** are applied first-in-first-out. The carrying amount of the refunded portion is
  derecognised. Any difference from cash (an early refund) goes to P&L ("Gain / loss on early refund
  of security deposit").
* **Interest-bearing below the market rate:** fair value = PV at the market rate of the refund plus
  the contractual interest: N × [vᵀ + c × (1 − vᵀ) / i]. Only the shortfall is a discount added to the
  ROU. Contractual interest is accrued monthly (Dr Interest receivable, Cr Interest income) and the
  discount unwinds on top, so total income = carrying amount × market rate.
* **Interest-bearing at (or above) the market rate:** carried at nominal; contractual interest accrued.
* **Forfeiture** (movement type, or on a full termination): the carrying amount of the forfeited
  part (first-in-first-out) is expensed.
* **Non-refundable:** treated as a lease payment and added to the ROU.
* **Security Deposit Master** (Security Deposits → second tab) summarises each lease as at any month,
  and *Export deposit calculation report* gives tranche-wise fair-value workings, all transactions and
  month-end carrying amounts per tranche.

## 8. Journals generated per month

| Journal type | Entry |
|---|---|
| INITIAL_RECOGNITION | Dr ROU gross, Dr Lease incentive receivable / Cr Lease liability, Prepaid rent, IDC clearing, Restoration provision |
| ROU_DEPRECIATION | Dr Depreciation / Cr Accumulated depreciation – ROU |
| LIABILITY_INTEREST | Dr Interest expense / Cr Lease liability |
| LEASE_RENTAL_PAYMENT | Dr Lease liability, Dr Non-lease expense, Dr GST input / Cr Lease rent payable |
| SD_ADDITION | Dr Security deposit (FV), Dr ROU (discount) / Cr Bank |
| SD_REFUND | Dr Bank / Cr Security deposit (carrying), Cr/Dr Early-refund gain/loss |
| SD_UNWINDING | Dr Security deposit / Cr Interest income |
| LEASE_MODIFICATION | Dr/Cr ROU gross and accumulated depreciation, Dr/Cr Lease liability, Dr/Cr Security deposit and Restoration provision (when the lease end changes), Gain/loss |
| LEASE_TERMINATION | Dr Lease liability, Dr Accumulated depreciation / Cr ROU gross, Cr Termination payable, Gain/loss; on a full termination also deposit refund / forfeiture and restoration settlement |
| SD_FORFEITURE | Dr Security deposit forfeited (expense) / Cr Security deposit |
| SD_CONTRACT_INTEREST | Dr Interest receivable on deposits / Cr Interest income |
| RESTORATION_UNWINDING | Dr Finance cost – unwinding of restoration provision / Cr Restoration provision |

The rental entry credits *Lease rent payable*. The actual bank payment is recorded in the AP module,
which keeps the lease accounting independent of payment timing. Every voucher is checked to
balance before it is saved.

## 9. GL reconciliation (Phase 3)

| Account | Schedule figure compared with the GL |
|---|---|
| ROU asset – gross block | Closing gross block |
| Accumulated depreciation – ROU | Closing accumulated depreciation (credit) |
| Lease liability | Closing lease liability (credit) |
| Security deposit asset | Closing carrying amount (amortised cost) |
| Restoration provision | Closing provision (credit) |
| Interest expense on lease liability | Financial year to date (April to the month) |
| Depreciation on ROU | Financial year to date |
| Security deposit interest / unwinding | Financial year to date (credit) |
| Restoration provision unwinding | Financial year to date |

Signs: debit +, credit −. Difference = GL − schedule. A difference within the tolerance (Settings,
default Rs 1) is *Matched*; any other difference stays *Open* until it is marked *Explained* or
*Resolved* with a reason. The schedule figures equal the cumulative total of the monthly journals
since inception (verified by test 22), so a difference means a GL entry outside the lease
application or a lease entry not yet posted.

### Closed-period lock (refined after the Phase 3 validation)

* Months close strictly in sequence; every month up to the latest closed month is locked.
* Escalation and rent-free terms of a lease that commenced in the closed period cannot be changed (any
  date), because they are measured from commencement - record a lease modification instead.
* Deposits, modifications, terminations and GL balances dated after the closed period can be entered.
* An approved (not posted) journal batch can be reverted to Draft with a reason; step 9 fails if stored
  journals no longer agree with a fresh calculation.

## 10. Disclosures (Phase 4)

The disclosure pack (Reports) is built from the same monthly schedules as the journals: portfolio
summary; ROU movement by class (Ind AS 116.53(a), (h), (j)); lease liability movement with current /
non-current split; maturity analysis of undiscounted lease payments (para 58, Ind AS 107.39) reconciled
to the liability through future finance charges; amounts in profit or loss (53(a)-(f), gains / losses);
total cash outflow (53(g)) split into principal and interest (interest = interest accreted in the period,
capped at the payments); additions with weighted average IBR; modifications and terminations; deposits;
restoration provision; lease register. Built-in checks confirm each movement table rolls forward and
the maturity analysis ties to the liability.

## 10a. Points for Finance to confirm (judgements)

1. Time basis (monthly). IBR conversion is settled: IBR ÷ 12.
2. Treatment of the deposit discount as an addition to the ROU of the same lease, depreciated over
   the lease term (confirmed by Finance).
3. The deposit discount rate. Use Settings for a single market rate, or enter one per deposit.
4. Early refund difference taken to P&L. This is economically equivalent to a revision of expected
   cash flows under Ind AS 109 B5.4.6.
5. Term-reduction proportion f measured on remaining days.
6. Mid-month escalations and rent-free dates pro-rated by days (confirmed by Finance); rent-free
   periods agreed in the contract are not modifications (confirmed by Finance).
7. Restoration provision discount rate: lease field, else the lease IBR, kept constant; remeasured
   only when the lease end changes. It is not reduced on a partial termination (confirmed by Finance).
8. Deposit and restoration remeasurements on a change of lease end are adjusted to the ROU
   (confirmed by Finance).
9. GL reconciliation tolerance (Settings) and P&L accounts reconciled on a financial-year-to-date basis.

## 11. Not yet in scope

* Impairment of the ROU, the short-term / low-value exemptions and variable payments.
* A rent-free period agreed *after* commencement is entered in the same register and recalculates the
  lease from commencement (as instructed: no modification). Journals already approved / posted are
  never changed; if such a period is added late, review the next month's journals.
* Restoration provision at the natural end of a lease stays in the books (unwinding stops) until the
  actual cost is booked manually (or settled through a termination entry).
