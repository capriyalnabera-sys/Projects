# Phase 3 validation

Phase 3 (GL reconciliation, month-end closure, period lock, reopening) was validated in two ways:

1. **Independent accounting checks**: test 22 rebuilds a full GL ledger from every month's journals
   (April 2024 to April 2027) and confirms it equals the schedule balances used by the reconciliation,
   for all five balance-sheet accounts and four year-to-date P&L accounts. Tests 23-24 exercise
   closing, the lock and reopening.
2. **Independent code review** of the Phase 3 code by a separate reviewer, who tried to break the lock
   and the closure rules. Every confirmed finding was reproduced, fixed, and now has a regression test
   (test 44).

| # | Finding | Fix |
|---|---|---|
| 1 | A future-dated escalation or rent-free period added after a close silently restated closed months (they are measured from commencement) | Escalation and rent-free changes are refused for any lease that commenced in the closed period; such changes must be recorded as a lease modification, or the months reopened |
| 2 | Adding a later deposit movement made the lease-master (implicit) original deposit disappear, changing closed balances | The lease-master deposit stays unless an *Original* movement is recorded |
| 3 | Months could be closed out of order (e.g. June before May), leaving May inside the locked range but still changeable | Months close strictly in sequence; every month up to the latest closed month is locked |
| 4 | Reopening a month was allowed while a later month's journals were approved / posted | Refused until the later month is reverted or reversed |
| 5 | Excel import was not all-or-nothing when one row fell in a closed period | The period lock is checked in the validation pass; nothing is imported if any row fails |
| 6 | Company-level and entity-level GL uploads were added together ("all entities") | Company view uses the company-level upload if present, otherwise the sum of entity uploads |
| 7 | A warning acknowledgement never expired | An acknowledgement applies only to the exact warning acknowledged; a new warning needs a new review |
| 8 | Data changes after journals were approved were not caught by step 9 | Step 9 compares the stored journals with a fresh calculation; approved journals that no longer agree fail the step. New **Revert to draft** (approved, not posted) with reason |
| 9 | An invalid tolerance setting crashed the reconciliation screens | Validated on save; safe default when reading |
| 10 | Exporting a Draft batch completed step 13 | Only an export of the approved / posted batch counts |
| also | Entity-level open differences did not block closing; GL upload not atomic; account codes shown as keys for closed months | Step 11 covers every entity with an upload; upload runs in one transaction; codes shown |

Result: **180 independent checks pass** (`docs/Accounting_Test_Results.xlsx`).
