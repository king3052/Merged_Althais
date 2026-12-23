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
- **Never a production clearinghouse.** Test-mode clinics (`BILLING_SANDBOX_ORGS`) send to the sandbox, or to Claim.MD's test account when they are also in `CLAIMMD_TEST_ORGS`. A real clinic's fix is handed to the clinic to send (docs/AGENT_ROLLOUT.md).
- **Exactly once.** `agent_submissions.idempotency_key` is unique, derived from the clinic, the proposal and the approved edits (not the file bytes, which carry a timestamp). It is committed before the clearinghouse call.
  - A definite rejection can be retried, and the attempt count goes up.
  - A timeout or crash leaves the send as `unknown`, and it is never retried until a person checks Claim.MD.
- **No PHI to models.** Phase 1 makes no model calls (`MODEL = "none (deterministic rules)"`).
- **No PHI in the audit log.** Proposals are encrypted (crypto_box, purpose `agent`). The audit log holds ids, actions, versions and a SHA-256 of the inputs.
- **Tamper-evident audit log.** It is hash-chained per clinic and HMAC-signed, and `verify_audit()` finds a changed, inserted or deleted row.
- **No credentials in profiles.** `save_profile` refuses keys that look like secrets.

## Running it

- Test mode: put the clinic in `BILLING_SANDBOX_ORGS`. Then upload an 837 and its 835 on the Agent review tab, approve a proposal, and upload the payer's answering 835.
- Eval: `python agent_eval.py`. It exits non-zero if any case is wrong. Run it before and after any change to the rules, a model or a prompt.

## Phase 2: the appeal agent and playbooks

**The model's one door: `agent_model.py`.** Every call goes through `call()`, which does four things:
- **Off unless switched on:** it refuses unless `AGENT_MODEL=on` and `AI_PROVIDER=vertex` (BAA-covered).
- **Payload guard:** it refuses a payload with names, dates, phone numbers or long ID-like numbers, and any identifier the caller passes in `forbid` (claim number, payer claim number, patient, member ID, date of service).
- **Fixed answer shape:** it asks for JSON and validates it with pydantic, retries once, then gives up.
- **Versioning:** every answer comes back tagged with the model name and the prompt version (`PROMPTS`, e.g. `appeal-v1.1`).

**Appeal agent: `agent_letters.py`.** It is opt-in per clinic: add `appeal` and `reconsideration` to the profile's `enabledPlaybooks`.
- **Who writes what:** code fills the letter's header from the case (recovery.draft_letter). The model writes only the argument, from codes, reason codes, the payer's name, dollars and policy references.
- **Checks on the model's argument:**
  - an invented number blocks the proposal;
  - a citation it wasn't shown blocks it;
  - anything left in [brackets] blocks approval until a person fills it in (Edit).
- **Fallback:** with the model off, the argument is the fixed template.
- **Approving a letter sends nothing.** The clinic sends it, and the ledger waits for the payer's answer.

**Playbooks: `agent_playbook_rules`.** These are learned from reviewers' decisions, with no model involved.
- **Suggestions:** the same added modifier in `PLAYBOOK_MIN_SUPPORT` (default 3) edits for one payer becomes a suggested "always add" rule. The same fix rejected 3 times for a payer and reason code becomes a suggested "stop proposing" rule.
- **Switching on:** an admin turns a suggestion on. Active rules shape every later proposal, and the audit log records each use.

**Eval:** `python agent_eval.py --appeals` scores the argument on 10 denials with a stand-in model. `--appeals --live` scores the real model. The rubric:
- the payload passed the guard;
- the answer fit the schema;
- it names the service;
- it leaves chart facts in brackets;
- it invents no numbers;
- it cites only references it was shown;
- no identifier comes back in its text;
- the length is reasonable.

**Visit notes.** A letter can be argued from the chart.
- **Where the note comes from:** either one attached in Agent review (paste it, or upload a .txt or .pdf; it's stored encrypted with the Recovery case), or the note of the claim built in Althais with the same claim number.
- **What the model sees:** the note with the patient's identity removed (`agent_letters.clean_note_for_model`: deid.py plus every part of the patient's name). Prompt `appeal-v2.1-chart` asks for the argument plus `chart_quotes`, words copied from the note.
- **The quote check:** a quote that isn't in the note word for word blocks the letter. The quotes appear under the letter as "From the chart".
- **Redrafting:** attaching a note retires the current draft (status `superseded`) and drafts again.
- **Test clinic:** "Use the made-up test chart" fills in data/demo_chart.txt for claim DEMO1007.

**Turning the model on, one clinic at a time.** `AGENT_MODEL_ORGS` lists clinics separated by `|`. `AGENT_MODEL=on` turns it on for everyone. Both still need `AI_PROVIDER=vertex`.

**Live eval from the admin console.** `POST /api/admin/agent/eval` with `{"suite": "appeals"}` runs the 13 made-up appeal cases (10 without a chart, 3 with) against real Gemini, even while the model is off for clinics. `{"suite": "rules"}` runs the 50 claim cases. The appeal eval calls `agent_letters.argue()`, the same function clinics get.

**Also fixed:** `/api/appeal-letter` (the Appeals page) sent the claim ID and the date of service to the model. Both are now placeholders that are put back after.

## Known gaps

- Notes are linked by claim number or attached by hand. Notes from EMR connectors (DrChrono, Tebra) aren't pulled in automatically yet.
- The live appeal eval hasn't been run against the real model yet: `AGENT_MODEL=on python agent_eval.py --appeals --live`.
- `crypto_box.reseal_stores` doesn't include `agent_proposals`. Under row-level security a reseal has to walk one clinic at a time.
- The eval labels are correct by construction (made-up situations). Real accuracy needs de-identified real claims labeled by a certified coder.
- Uploads go through the app (`/api/agent/upload`), not a storage bucket event. A GCS bucket with Eventarc can call the same `on_upload`.
