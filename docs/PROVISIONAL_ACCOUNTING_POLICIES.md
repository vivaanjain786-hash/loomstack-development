# Provisional Accounting Policies (PENDING CA REVIEW)

> **Status:** `PROVISIONAL_PENDING_CA_REVIEW` (`ca_approved = false`)
>
> None of the defaults below have been approved by a Chartered Accountant. They exist solely for Neon validation testing and must be formally reviewed and approved before production cutover.

## Seeded Company Chart (Validation Only)
Source: [provisional_company_ledgers.sql](database/seeds/provisional_company_ledgers.sql)
- Companies: **Solo Fashion (`SOLO`)** and **Meghaji & Co. (`MEGHAJI`)**
- Per company: **5 account groups**, **23 ledger accounts**, **27 accounting source mappings** (totals: 10 groups, 46 accounts, 54 mappings)
- Zero opening balances, zero real bank account numbers, zero fictitious historical transactions.

## Provisional Policy Defaults
| Policy Area | Provisional Default | Status |
|---|---|---|
| Accounting basis | `ACCRUAL` | Pending CA review |
| Inventory valuation | `WEIGHTED_AVERAGE` (never infers taka/roll lengths from aggregate metres) | Pending CA review |
| Financial year | April 1 – March 31 (12 monthly periods) | Pending CA review |
| GST rounding | Explicit signed `rounding_adjustment` mapped to `4190` (gain) / `5190` (loss) | Pending CA review |
| Eligible ITC | `1201` CGST, `1202` SGST, `1203` IGST | Pending CA review |
| Ineligible ITC | `5110` Ineligible ITC - provisional expense | Pending CA review |
| Pending-review ITC | `1204` ITC pending review clearing (reclassified via `POST /api/v1/accounting/v2/itc/reclassify`) | Pending CA review |
| Excess credit notes | `2310` Customer refund liability | Pending CA review |
| Payment-mode fallback | `CASH` → `1120`, `BANK`/`NEFT`/`RTGS`/`IMPS`/`UPI`/`CHEQUE` → `1130`, unclassified → `1110` Receipt clearing | Pending CA review |
| Period reopening | `SOFT_CLOSED` → `OPEN` only with `CONFIGURE` capability, ≥5-char reason, and immutable `accounting_period_reopen_audit` row | Pending CA review |
| Tally migration | Historical staging only (`tally_*` tables); never a parallel accounting ledger | Pending CA review |
