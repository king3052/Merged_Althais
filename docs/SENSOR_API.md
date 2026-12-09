# Sensor API (Ops Agents → Althais)

Code: `opsintel/sensor_api.py`, `opsintel/phi_guard.py`. Tables: `ops_sensor_tokens` and `ops_sensor_items`, created by migration step 10, which only adds tables.

## Tokens

- An admin creates tokens in **/ops#integrations → Ops Agents**.
- Format: `alt_sensor_` + `secrets.token_urlsafe(32)`.
- The raw token is shown once. Only its SHA-256 is stored.
- Each token belongs to the org of the admin who made it.
- Revoking a token takes effect on the next request.

`ops_sensor_tokens` is not under row-level security. A request is matched to its token by hash before the org is known, then the session is scoped to that token's org (`agent_loop.scope`). `ops_sensor_items` is in `TENANT_TABLES`.

## Auth and limits

Every `/api/ingest/*` call sends `Authorization: Bearer alt_sensor_…`.

| Case | Response |
|---|---|
| Unknown, malformed or revoked token | 401 |
| More than 500 items in a batch | 413 |
| Body over 1 MB | 413 |
| An item missing `external_id` | 400 |
| Anything that looks like PHI | 422 `{error, fields: ["items[2].detail", …]}`; nothing is stored |

Every successful call updates the token's `last_seen_at`.

## Endpoints

| Method | Path | Body | Notes |
|---|---|---|---|
| POST | `/api/ingest/heartbeat` | `{sensor_version, hostname, sent_at}` | Online means a heartbeat in the last 2 minutes |
| POST | `/api/ingest/events` | `{items:[{external_id,type,severity,title,detail,occurred_at,source}]}` | Upserts |
| POST | `/api/ingest/issues` | `{items:[{external_id,title,severity,status,detail,first_seen,last_seen}]}` | Upserts |
| POST | `/api/ingest/actions` | `{items:[{external_id,issue_external_id,title,description,risk,status}]}` | Upserts. `status` of `pending_approval`, `pending`, `proposed` or `awaiting_approval` makes it a pending approval. A decision made in Althais is never overwritten by a resend |
| GET | `/api/ingest/actions/decisions?since=<iso>` | none | Returns `[{external_id, decision: approved\|rejected, decided_by, decided_at, note}]`, oldest first, `decided_at > since` |
| POST | `/api/ingest/actions/{external_id}/result` | `{status: done\|failed, output, finished_at}` | Only for an approved action (otherwise 409) |

Batches are idempotent: they upsert on (token's org, kind, `external_id`).

## PHI guard (`phi_guard.scan`)

A request is refused when:

- **A key is blocked:** `patient_name`, `dob`, `ssn`, `mrn`, `member_id`, `insurance_id` or `address`. camelCase and dashes are normalised first.
- **A string value matches one of these:**
  - SSN
  - MRN-like text
  - a DOB label next to a date, or a person-like name within 40 characters of a birth-plausible date (1900–2015)
  - a phone number
  - an email address
  - a street address

Only field paths are returned, logged or audited.

## For people

| Method | Path | Who |
|---|---|---|
| GET | `/api/ops/sensor` | biller and up: tokens, online status, recent events and issues |
| POST | `/api/ops/sensor/tokens` `{name}` | admin |
| POST | `/api/ops/sensor/tokens/{id}/revoke` | admin |
| POST | `/api/ops/sensor/actions/{id}/approve\|reject` `{note}` | biller and up; records `decided_by` and the note |

## Where the data shows up

- The Command Center gets `home.sensor` (issues and events with an "Ops Agents" badge, plus online/offline).
- The Approval Center gets `approvals.sensor` (pending) and `approvals.sensor_decided` (with results). The nav badge counts these too.
- Governance shows these audit entries:
  - `ops_sensor_token_created`
  - `ops_sensor_token_revoked`
  - `ops_sensor_ingest_summary`: one per sensor per hour (batches, events, issues, actions, awaiting approval, rejected),
    counted in `ops_sensor_rollups` and written once the hour is over (migration step 11, additive)
  - `ops_sensor_phi_rejected` (paths only)
  - `ops_sensor_action_{approved,rejected}`
  - `ops_sensor_action_result`
