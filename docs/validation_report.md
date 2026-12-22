# ABC Manufacturing GmbH · validation as of 2026-12-17

All eight CSV exports match the workbook. Primary keys are unique and all customer and invoice references match. Dates, terms, tax, dispute limits, reminder timing and response category coverage passed.

## Records

| Measure | Result |
|---|---:|
| Customers | 200 |
| Invoices | 1,000 |
| Payments | 524 |
| Credit Notes | 155 |
| Disputes | 72 |
| Collection History | 1,790 |
| Customer Emails | 702 |
| Collection Rules | 6 |

## Primary groups

| Measure | Result |
|---|---:|
| Settled | 400 |
| Unpaid not due | 200 |
| Unpaid 1–30 | 150 |
| Unpaid 31–90 | 100 |
| Unpaid over 90 | 50 |
| Active dispute | 50 |
| Partial without dispute | 50 |

## Reconciliation in EUR

| Measure | Result |
|---|---:|
| Gross | 12,858,594.09 |
| Payments | 5,950,542.89 |
| Approved credits | 46,307.05 |
| Outstanding | 6,861,744.15 |
| Difference | 0.00 |

## Outstanding by due date in EUR

| Measure | Result |
|---|---:|
| Not due | 2,355,661.93 |
| Due today | 0.00 |
| 1–30 days | 2,087,832.09 |
| 31–90 days | 1,555,008.51 |
| Over 90 days | 863,241.62 |

Aging includes partial and disputed balances. Only approved credits count. Future due dates are contractual. VAT and collection policies are simplified as described in the README. No live ERP or Google Sheets integration was tested.
