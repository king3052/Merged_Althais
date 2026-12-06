# Agent loop, Phase 1

Phase 1 makes the revenue loop measurable: a clinic's files come in, the agents propose fixes, a person approves them, each approved fix is sent exactly once, and the next payment file shows whether it was paid.

```
835/837 upload or nightly sweep
  -> analyze task (monitor.analyse: Lost Money findings -> Recovery cases; ledger reconciled)
  -> one fix_claim task per READY case
  -> proposal: claim as sent vs. as corrected, evidence, dollars, versions (rules check it again)
  -> review queue: Approve | Edit (rebuilt and rechecked) | Reject (reason required)
  -> submission: unique idempotency key, committed before the clearinghouse is called
  -> ledger: expected vs. paid when a newer 835 answers
```

## Where things are

| File | What |
| --- | --- |
| `agent_loop.py` | Tables, state machine, tools, runner, submission, reconciliation, audit, clinic profile, row-level security |
| `agent_review.py` | Review queue page (`/v4/revenue/review`) and the `/api/agent/*` endpoints |
| `agent_eval.py`, `evals/claim_cases.json` | 50 made-up claims with known answers, and the scorer |
| `tests/test_agent_loop.py`, `test_agent_rls.py`, `test_agent_eval.py` | The loop end to end, RLS on real Postgres, the eval |

## Task states

`fix_claim`: queued → running → proposed → approved | edited | rejected → submitted → reconciled | failed. A failure before anything was sent can be retried (at most 3 times). Nothing that reached the clearinghouse is ever retried automatically.

`analyze_upload`, `nightly_sweep`: queued → running → done | failed.

## Rules the code enforces

- **One clinic at a time.** Every table has `org_key`, and every query filters on it. On Postgres the six tables have row-level security with FORCE. A session sees only the clinic set by `agent_loop.tenant()` or `scope()`. `GET /api/admin/agent/status` says whether the policies actually bind the app's database user (a superuser or `BYPASSRLS` role ignores them).
- **No auto-submit.** Only approved or edited proposals are sent, from a person's click.
- **Never production in Phase 1.** Sends go to the sandbox (clinics in `BILLING_SANDBOX_ORGS`) or to Claim.MD's test account (`CLAIMMD_TEST_ACCOUNT_KEY`, kept in Secret Manager). With neither set, an approval waits.
- **Exactly once.** `agent_submissions.idempotency_key` is unique, derived from the clinic, the proposal and the approved edits (not the file bytes, which carry a timestamp). It is committed before the clearinghouse call.
  - A definite rejection can be retried, and the attempt count goes up.
  - A timeout or crash leaves the send as `unknown`, and it is never retried until a person checks Claim.MD.
- **No PHI to models.** Phase 1 makes no model calls (`MODEL = "none (deterministic rules)"`).
- **No PHI in the audit log.** Proposals are encrypted (crypto_box, purpose `agent`). The audit log holds ids, actions, versions and a SHA-256 of the inputs.
- **Tamper-evident audit log.** It is hash-chained per clinic and HMAC-signed, and `verify_audit()` finds a changed, inserted or deleted row.
- **No credentials in profiles.** `save_profile` refuses keys that look like secrets.

## Running it

- Test mode: put the clinic in `BILLING_SANDBOX_ORGS`, or set `CLAIMMD_TEST_ACCOUNT_KEY`. Then upload an 837 and its 835 on the Agent review tab, approve a proposal, and upload the payer's answering 835.
- Eval: `python agent_eval.py`. It exits non-zero if any case is wrong. Run it before and after any change to the rules, a model or a prompt.

## Known gaps (Phase 2)

- No model calls yet, so no note excerpts. Proposals come only from payment and claim files.
- `crypto_box.reseal_stores` doesn't include `agent_proposals`. Under row-level security a reseal has to walk one clinic at a time.
- The eval labels are correct by construction (made-up situations). Real accuracy needs de-identified real claims labeled by a certified coder.
- Uploads go through the app (`/api/agent/upload`), not a storage bucket event. A GCS bucket with Eventarc can call the same `on_upload`.
