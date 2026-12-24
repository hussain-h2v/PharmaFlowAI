# Status against PRD v0.1

Checked on 24 December 2026 on a development machine with invented data. Nothing here has run in production.

## Functional requirements

| ID | State | How it is met | Tests |
| --- | --- | --- | --- |
| FR-01 Tenants and roles | Built | Row-level security plus a permission check on each route. Foreign keys carry the tenant. | `test_isolation.py` |
| FR-02 Product and batch stock | Built | Append-only ledger. Each movement has SKU, batch, quantity, person and reason. | `test_workflow.py` |
| FR-03 Order intake | Built | Bad product, customer or quantity is refused with a reason for each line. | `test_workflow.py` |
| FR-04 Availability | Built | On hand minus reserved, held by a database constraint and row locks. | `test_concurrency.py` |
| FR-05 Credit analysis | Built | Overdue from terms and invoices. Exposure also counts approved orders with no invoice yet. | `test_workflow.py` |
| FR-06 Recommendation | Built | Fixed schema with evidence, confidence, uncertainties and proposed action. | `test_agents.py` |
| FR-07 Approval | Built | Role by type of exception, expiry, and a second check on fresh data. | `test_workflow.py` |
| FR-08 Execution | Built | Idempotency keys. One transaction for reservation, state and audit. | `test_concurrency.py` |
| FR-09 Audit | Built | Append-only by grants and by trigger. | `test_isolation.py` |
| FR-10 CSV import | Built | Preview, errors by row, remembered column mapping, safe to repeat. An API connector is not built. | `test_imports.py` |
| FR-11 Alerts | Built | Filter by type, status and date. Shown in the app only. | `test_workflow.py` |
| FR-12 Agent evaluation | Built, not yet run on a real model | Eight scenarios with hand-written answers, against a simulated model. | `evals/run.py` |

## Release gates in section 12

| Gate | State |
| --- | --- |
| Cross-tenant and privilege tests, with agent tool calls | Passing |
| Concurrent reservation, rollback, duplicate retry | Passing |
| Expired batch, short stock, stale approval, licence exception | Passing |
| Prompt injection through notes and imported text | Passing. That text is never sent to the model. |
| Model outage | Passing. Orders also work with the whole agent process stopped. |
| Person can explain each recommendation from linked records | Built. Needs a real operator to judge. |

## Not built, and needed before a live pilot

- **Sign-in through an identity provider (OIDC) and MFA.** Sign-in is a password per workspace for now.
- **Hosting:** TLS, encryption at rest, secret store, backups and a restore drill.
- **Rate limits** beyond failed sign-ins, which are counted in each API process.
- **Retention, deletion and export policies per tenant.**
- **Alerting on cost and latency.** The Today page shows runs, failures, median time and tokens only.
- **A load test at the pilot's size.** With the small demo data and 10 users at once, reads took 52 ms at p95.
- **A platform operator console.** Workspaces are created from the command line.

Celery and Redis are not used. The queue is a PostgreSQL table, which is enough for one distributor.

## Choices to confirm with the domain lead

These are my placeholders where the PRD leaves the decision open. All but the last two are on the Settings page.

| Choice | Set to |
| --- | --- |
| Shelf life a batch needs before it can be sold | 60 days |
| Who approves an order with no exceptions, or a part fill | Owner or operations |
| Who approves an overdue or over-limit customer | Owner or finance |
| Who approves a controlled product | Owner |
| Several exceptions at once | Someone allowed for all of them, otherwise the owner |
| Approving exceptions on an order you entered | Not allowed |
| How long an approval request lasts | 4 hours |
| Missing or expired customer licence | Blocks the order |
| Units that cannot be filled | Dropped from the order. There are no back orders. |

The "controlled product" flag is a yes or no on each product. It does not implement any schedule or register, and
the licence, GST and controlled-product rules still need a qualified adviser, as section 9 of the PRD says.
