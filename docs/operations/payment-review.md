# Payment Review

Payment Review compares accounts payable exports in one authenticated workspace. It reads
snapshots and records decisions. It has no facility to release, cancel or recover a payment,
contact a supplier or run a model. Finance must take and verify any action in the source system.

## Five-minute walkthrough

Build the console and start `make dev` using the [quick start](../../README.md#quick-start).
In an empty local workspace, open [Payment Review](http://127.0.0.1:8000/app/payment-review).

1. Download the [example export](../../frontend/public/payment-review-example.csv), choose
   **Import payments** and select the file. Its source column already identifies both systems.
2. Select Harbor Supply. The ledger has paid USD 1,000 against `INV-1042`. A bank batch proposes
   USD 1,000 against `INV1042` one day later. The queue shows **USD 1,000** of possible exposure.
   Fern Print is a separate EUR 425.80 case.
3. Compare the IDs, dates, supplier key, amounts and match reasons. **Refer to finance** assigns
   responsibility and records notes. **Mark as separate bills** dismisses a false positive.
4. For the local example, record a simulated void with reference `V-908` under **Add evidence**.
   Verify the amount. Only this last step increases verified prevention. A live deployment
   requires someone other than the person who supplied the evidence to verify it.
5. Import the CSV again. The two cases and one confirmed outcome remain. Download
   **Export verified CSV** and compare the voucher reference with the review history.
   Reopening a verified decision removes its value from the register pending review.

Use synthetic data for demonstrations. The ledger persists across browser sessions and restarts.
An import is a workspace transaction. A bad record rejects the entire batch.

## Export contract

Send UTF-8 CSV or TSV, one values-only XLSX sheet, or JSON records. Use up to 100 file columns,
25,000 input rows per batch, 100 source systems per import and 100,000 postings per workspace.
The API request-size limit also applies. Split on posting boundaries. Keep identifiers as text
to preserve leading zeroes. Extra columns are ignored. Duplicate aliases are rejected.

| Field | Meaning |
| --- | --- |
| `source` | Stable name of the accounting system. A row value takes precedence over the import form. |
| `entity` | Legal entity. Defaults to `default`. Supply this for every row when processing multiple entities. |
| `posting_id` | Required, stable transaction ID, unique within entity and source. Use the same ID for a proposal and its settlement. |
| `supplier` | Required supplier name. `vendor` is accepted. |
| `supplier_key`, `supplier_id` | Optional shared supplier master key and source-local supplier ID, respectively. |
| `invoice_id`, `invoice_date` | Required reference and date in YYYY-MM-DD format. `invoice_number` and `date` are aliases. |
| `amount`, `currency` | Required decimal and three-letter code. Use strings for decimal JSON values. Excess precision is rejected. |
| `payment_status` | Required. Use `paid` or `proposed` for payments. Use a separate linked posting for corrections. |
| `line_id` | Required on each line of a multi-line posting. The lines must agree on invoice details and sum to the posting amount. |
| `invoice_total`, `installment_id` | Declare the complete bill amount for partial payments and identify legitimate installments. |
| `contract_id` | Optional contract reference. Different known contracts prevent a duplicate match. |
| `related_posting_id`, `related_source`, `evidence_ref` | Link a correction to the original posting. Source defaults to the correction's source. Give each voucher a unique reference per entity. |

A stable posting ID makes repeat imports idempotent even when rows move. A proposal can become
paid with the same immutable details. Replaying an old proposal cannot undo settlement.
Changing another field on an existing posting returns a conflict. Corrections require their
own posting ID, matching entity, supplier, invoice and currency, and a link to a payment in the
batch or ledger. Use `void` for a proposal, or `refund`, `credit` or `reversal` for a paid posting.
Enter a voucher once, either by import or manually. Reusing it as a different posting fails.

## Matching and amounts

The ledger holds suppliers, contract references, invoices and payment postings independently
of workflow results. Source row numbers and import IDs remain available in the evidence view.
Each finding has a versioned rule, explanation, original posting and excess posting.
The review history records actors, times and reasons.

- Matching is confined to one workspace, entity and currency. Strong supplier keys take
  precedence. Conflicting known keys prevent a match. Normalized names and conservative
  name similarity support exports without shared keys.
- The duplicate rule checks equal amounts and installment IDs. Normalized invoice references
  can match up to 90 days apart. A possible single-character error or adjacent transposition
  is considered within seven days for references of 5–32 characters. A single digit replaced
  by another digit is excluded. Scores rank review candidates and have no probability meaning.
- For declared totals, keep the same supplier identity, invoice reference, date, contract and
  currency on all installments. Only the amount over the bill total is flagged. Full payments
  are still compared across sources when the invoice date or vendor ID differs. Disputing or
  reinstating a credit recalculates the affected installments in the same transaction.
  A change to material evidence can reopen or supersede a case.
- Amounts use integer minor units and exact decimal formatting. The register keeps currencies
  separate without currency conversion. Potential exposure, pending evidence and verified
  prevention are distinct. Only verified refunds count as **cash recovered**. Verified credits
  and reversals have their own breakdown. The CSV includes the evidence type and reviewer.
- A match is a reason to investigate. Independent review is especially important when one
  real transaction is mirrored across two systems, vendor IDs are missing, or bills recur.
  Historical run-level risk signals may overlap. They do not populate this register.

## API and responsibilities

All routes below use the `/payment-review` prefix and existing authentication. The server
takes the organization and active workspace from the authenticated user. The queue accepts
`search`, `currency`, `status`, `limit` and `offset`. Filters narrow the list while the totals
describe the workspace.

| Access | Routes |
| --- | --- |
| Read | GET at the prefix itself, `GET /cases/{id}`, `GET /register.csv` |
| Write | `POST /imports` (multipart), `POST /imports/records` (JSON object with `source` and `records`), `POST /imports/runs/{id}` |
| Write | `POST /cases/{id}/decisions` with `assign`, `refer`, `dismiss`, `evidence` or `reopen` |
| Approve | Same decision endpoint with `verify` or `dispute` and an `outcome_id`. Reopening financial evidence requires both write and approve. |
| Admin | `GET /audit?limit=50&offset=0`, `GET /retention`, `PUT /retention`, `DELETE /ledger` |

Decisions require `action`, the latest integer `version` and a `reason`. Refresh on a stale
version (HTTP 409). Evidence requires a `kind`, `amount` and `reference`. Use references to
documents held by finance. Keep credentials, bank details and personal data out of these fields.
Stored run imports require an authorized, size-bounded upload or cloud snapshot whose bytes
match the server's fingerprint. Upload a fresh file for legacy snapshots without a fingerprint.

### Retention

An administrator can set `{"days": 90}` or disable the inactivity threshold with `{"days": null}`.
Inspect `eligible_at` and `eligible` with GET. Imports and review activity restart the window.
The policy makes the entire inactive ledger eligible for operator-initiated deletion.
It does not run a background purge.

Deletion requires a JSON body such as `{"confirmation":"DELETE acme/finance","expired_only":true}`
matching the current organization and workspace exactly. The default checks expiry.
Explicitly setting `expired_only` to false permits immediate erasure. This removes all payment
data and event history in that workspace and leaves the policy and a purge event. Preserve any
required records first. Original run artifacts, source files, job data and backups each require
their own retention procedure.

## Deployment

Local `make dev` uses the SQLite run database and local job files. With an in-memory run
repository, `AEAI_PAYMENT_DB_PATH` controls the separate local ledger. Restrict access to the
database and its backups to the service account.

1. Back up the database and pause workers. Set `AEAI_RUN_REPOSITORY_BACKEND=sqlalchemy`,
   `AEAI_RUN_REPOSITORY_CREATE_SCHEMA=false` and the same PostgreSQL `AEAI_DATABASE_URL`
   (using the `postgresql+psycopg` driver) for the API, migrations and workers. Use token
   profiles or OIDC and secure headers in staging and production.
2. Run `make db-upgrade` then `make db-validate` before starting the new services.
   Revision `20261222_0004` adds the payment ledger. Revision `20261223_0005` adds shared
   source registration, monitor schedules, alerts, risk checkpoints and worker leases.
   Downgrading these revisions drops those tables. Restore from a tested backup if necessary.
3. Re-register sources and schedules that previously lived in local JSON or SQLite.
   Complete or restart old jobs separately. Previous run-level alerts do not become verified
   cases. Import the historical AP exports to seed the ledger.
4. In a shared environment mount approved local files under `data/<organization>/<workspace>/`
   at the same paths on every worker, or use authorized cloud snapshots. Keep mounted inputs
   read-only. Configure cloud access and per-workspace prefixes before accepting uploads.
5. Deployed connector installations require operator-managed `AEAI_CONNECTOR_GRANTS` or
   `AEAI_CONNECTOR_GRANTS_FILE`. Provide a JSON array of exact matches for `organization_id`,
   `workspace_id`, `connector_id`, `credential_reference` and `configuration`.
   Give the same grants to API and workers. Only supply secret-provider references here.
   The registry checks the destination and reference again when resolving the installation.
   Absent grants deny access.

## Regression checks

Run from the repository root with the development environment activated. The browser
test uses a disposable local API and requires Chrome and a built console. The PostgreSQL
script runs an isolated Docker container and cleans it up on exit.

```sh
PYTHONPATH=src python scripts/evaluate_payment_review.py
python -m pytest tests/test_payment_review.py tests/test_payment_analytics.py
PYTHON="$(command -v python)" bash scripts/test_payment_postgres.sh
(cd frontend && npm ci && npm run build && PYTHON="$(command -v python)" npm run test:payments)
```

The [labeled examples](../../examples/payment_review/evaluation_v1.json) are synthetic.
The evaluator reports unexpected findings, missed postings and wrong amounts and exits
nonzero for any of them. Review a separately labeled customer sample before using the
scores for a pilot.
