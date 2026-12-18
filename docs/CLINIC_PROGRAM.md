# Clinic program: Observe → Discover → Dispatch

Built from Kanishk's spec (Dec 18, 2026) and its addendum. This file is the repo map, the gap analysis, the plan that was
built, and how to run it. Code: `clinic_program/`. Endpoints: `/api/program/*`. Ops console: **Findings** and
**Observation period** pages. Tests: `tests/test_clinic_program_*.py`. Eval: `python -m clinic_program.evaluate`.

## 1. What already existed (and what each piece does)

| Piece | What it does today | How the program uses it |
|---|---|---|
| `extension-observe/` + `opsintel/observe.py`, `observe_api.py` | The **Ops Observer**: per-employee enrollment with consent, approved sites only, redaction in the browser and again on the server, pause/resume by the employee (badge ON / II), `ops_obs_events` (session, page template with IDs stripped, action, duration, redacted label) | One of two event sources. A generic ingest hook (no industry code in opsintel's core) hands each accepted event to the program, which keeps only the allowed fields |
| `observer/` + `observe.py`, `observe_mining.py` | The **clinic Observer** behind Clinic tools → Task mining: admin records each person's written consent and pairs their browser, vocabulary-only labels, RLS, 30-day retention, screen map and repeated workflows | The other event source, through the same kind of hook |
| `opsintel/discovery.py`, `engine.py`, `discovery_agent.py` | Kevin's engine: rules over the graph → findings → cases → develop → validate → deploy. The Discovery Agent investigates findings, asks questions, keeps shared memory | The program does **not** auto-develop. Unmatched findings become *engineering cases* that a person builds (spec: nothing auto-deploys) |
| `agent_loop.py` (+ `agent_review.py`) | The revenue loop: `fix_claim` tasks → proposal → a person approves → one idempotent send (sandbox / Claim.MD test) → 835 reconciliation, hash-chained audit, RLS | Dispatch creates `fix_claim` tasks through `agent_loop.new_task` / `run_task`, unchanged: same approval gate, idempotency keys, audit and reconciliation |
| `teammates.py`, `docs/TEAMMATES.md` | Names (Denials, Pre-send, Follow-up, Coding) over the two engines; "Needs a yes" | The agent registry's entries point at these agents |
| `lost_money.py`, `monitor.py`, `money_checks.py`, `assessment.py`, `recovery.py` | 837/835 parsing, the Lost Money analysis (denials with CARC, underpayments vs. the payer's own rates, missed paired codes, no answer, coding risks), Recovery cases, the 90-day assessment | Day-1 value (Phase 0), the **rules** reference point, and the claim side of the **outcomes** reference point |
| `agent_model.py` | The only door to a model: BAA provider only (Vertex), identifier check on every payload, JSON schema, prompt versions | The optional hypothesis step goes through it, de-identified aggregates only |
| `agent_eval.py`, `evals/` | 50 synthetic claims with known answers for the denial agent; chart-review eval | Registry eval scores come from it; the program gets its own synthetic clinic + eval |

## 2. Gaps (what was missing)

1. No **observation period**: nothing tied a clinic's observation to a start/end, a clinic-level consent record and a
   lifecycle (pending_consent → active → paused → complete).
2. No single **workflow_events** stream in the spec's minimal shape (both observers store more: labels, element roles).
3. No **staff role** on events (needed for handoffs and "same task, different staff").
4. Discovery had no **reference points**: it compared the clinic with itself. No outcome linkage (paid vs denied by
   claim attributes), no internal-variance benchmark (best performers), no robust per-payer×CPT baselines (median/MAD), no
   control charts for payer behaviour shifts, no peer-benchmark interface.
5. No unified, clinic-facing **Finding** with dollars *and* hours, confidence, reference point, and a
   proposed → confirmed/rejected → dispatched → resolved lifecycle that staff drive.
6. No **agent registry** with problem types, eval score and shadow / approval_required / disabled status, and no
   dispatch from a confirmed finding to the right agent.
7. No synthetic clinic with **injected** workflow + claim problems and an eval that scores detection and dispatch.

## 3. Conflicts with current code, and how they were resolved

| Spec says | Code had | Resolution |
|---|---|---|
| Observation captures only action, screen template, times, durations, staff role/ID | Both observers also store redacted element labels | The program's `workflow_events` never has a label column; the projection drops labels. While a period is active the program also switches the Ops Observer's new `labels` capture switch off, so the extension stops sending them |
| Clinic consent before enabling | Per-employee consent existed; no clinic-level record | `observation_periods` holds the clinic consent (signer, title, date, document reference, who recorded it). Events are refused until it's recorded and the period is active; the Ops Observer policy is held at *paused* until then |
| Engine auto-develops agents for new findings | Spec: nothing auto-deploys | The program never calls the engine's develop step. Unmatched findings open an engineering case (status open → building → testing → approved/declined) that a person moves |
| Shadow mode for new agents | agent_loop puts every proposal in the review queue | Shadow dispatches compute the would-be proposals **in memory** (`tool_propose_fix` is read-only) and store a sealed summary; nothing enters Agent review and nothing can be sent |
| Workflow paths → paid/denied outcomes | Workflow events carry no claim id (by design: no PHI) | Outcomes are measured on claim attributes (payer × CPT × modifiers × provider × lag). Workflow-to-outcome linkage is stated as not measurable without an identifier and is **not** faked |

## 4. Data model (all tables carry `org_key`; RLS with the agent tables' policy on Postgres)

- `observation_periods` — clinic, start/end, status, consent (signer name/title, date, document ref, recorded by/at),
  BAA confirmed (yes/no + by/at), day-1 assessment summary (counts and dollars only).
- `workflow_events` — clinic, staff_ref (pseudonymous), role, screen_template, action_type, ts, duration_ms,
  session_id, source, source_event_id (unique per clinic: a retried event is stored once).
- `program_staff_roles` — clinic, staff_ref, role (front_desk | biller | coder | clinician | manager | other).
- `phi_rejections` — clinic, when, source, reason, count. Never the content.
- `program_findings` — the unified Finding: finding_type, clinic, title, evidence (human text + counts JSON),
  estimated_dollars, estimated_hours_per_month, confidence, reference_point_used, suggested_fix, matched_agent_id,
  status, fingerprint (stable across re-runs), decided_by/at, decision note.
- `program_finding_events` — every status change with who and why (feeds the playbooks).
- `agent_registry` — agent_id, name, problem_types, tools/permissions, execution paths per step with "API available?",
  eval score + eval set, status (shadow | approval_required | disabled), what it runs on.
- `program_dispatches` — finding → agent (or engineering case), mode (live | shadow), agent_loop task ids, sealed
  shadow summary, status.
- `engineering_cases` — finding type, evidence summary, status, owner, notes. A person builds the agent.

## 5. Discovery: the four reference points

1. **Outcomes** (highest weight): denial rate by payer × CPT × modifier pattern and by provider, against the clinic's
   own overall rate, with lift and a two-proportion test; CARC-category root cause with lift. Dollars = denied charges
   that the payer pays elsewhere at the clinic's median rate.
2. **Internal variance**: the same task (a screen-sequence variant) done by different staff; the benchmark is the
   clinic's best performers (25th percentile of staff medians, needing ≥ 3 staff and ≥ 5 runs each). Excess hours per
   month = (staff median − benchmark) × runs per month. Plus rework loops (a screen revisited inside one task),
   waits and handoffs between roles.
3. **Rules**: the Lost Money rules (missed paired codes, modifier 25/QW, deleted codes, timely filing, no answer) and
   NCCI through the existing engines.
4. **Peer benchmarks**: an interface only (`clinic_program/peers.py`): de-identified aggregates with a minimum group of
   11 clinics; the only implementation returns nothing. No cross-clinic sharing is built.

Also: per payer × CPT robust baselines (median / MAD) for underpayments, and a p-chart per payer for denial-rate shifts
(week over week, 3-sigma). An optional model step drafts a one-sentence *hypothesis* for a computed finding from
de-identified aggregates (agent_model, Vertex, off unless AGENT_MODEL=on); it never adds a number.

## 6. Dispatch

Confirmed finding → registry agent for its type:
- `approval_required` agent → agent_loop `fix_claim` tasks for the finding's claims → proposals in Agent review →
  a person approves each → the usual idempotent send and 835 reconciliation.
- `shadow` agent → in-memory proposals, sealed summary, no review queue.
- `disabled` or no agent → an engineering case.

## 7. Addendum (built after the above)

- **Execution hierarchy**: every registry step lists its paths in order (clearinghouse/X12 → EHR API → screen
  automation) with "available?"; the path a step used is written to the audit log.
- **Recorder → agent**: explicit "record this task" mode producing step templates with typed variable slots (no
  values, no screenshots), compiled to a parameterized workflow with preconditions, read-back verification and
  stop-and-escalate. Runs as a dry run against the mock EMR / athena sandbox only; writes need approval. Epic and other
  vendors whose terms may forbid automation are blocked without written permission.
- **Value-based care**: HCC suggestions from chart evidence with verbatim quotes (coder approves), quality-gap lists
  from a payer CSV, and acceptance tracking. Mapping files and licensing are documented where they're used.

## 8. Ground rules this code enforces (tests prove each)

Read-only observation; nothing written to an EHR or sent to a payer by this build; synthetic data in development;
no PHI in workflow_events, logs or alerts (rejected events are counted, never stored); every query scoped by clinic;
human approval before consequential actions; exactly-once submission stays agent_loop's; every step audited; no
auto-generated agents deployed.
