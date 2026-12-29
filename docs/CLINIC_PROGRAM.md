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

### Change 1: execution hierarchy
Every registry step lists its paths in order (clearinghouse/X12 → EHR API → screen automation) with "API available?"
(`registry.paths_for` / `choose`; shown on the Findings page). EHR-API *writes* are never available in this build.
The path a step used goes into the audit log (`program_path` on dispatch; agent_loop's submission entries now end
"path: clearinghouse (X12 837)", a letter "path: none (a letter the clinic mails or faxes)").

### Change 2: Recorder → agent (`recorder.py`, `recorder_driver.py`, extension-observe 0.3.0)
- **Recording**: in the Ops Observer popup, "Record this task" → the employee does the task once → "Stop and send" with
  a name. Each step is a template: screen (ids collapsed to `:x`), control (label, role, and a name/id only when it
  looks stable), action, and for a field a variable slot `{subscriber_id}`. The value typed is never read. The server
  refuses the whole recording if any step carries anything else (a `value` key, a label that looks like a person or a
  number, a literal in the variable slot). Needs the clinic's recorded consent.
- **Compiling** (admin, Observation period page → Recorded tasks): preconditions per step (right screen, no dialog
  open, exactly one matching control), read-back after every fill, and the stop list.
- **Running**: `dry_run` first (finds every control, writes nothing); `live` only after a clean dry run, only with a
  named approver, only on a test host (127.0.0.1 / the mock EMR). Stops and escalates on: a dialog,
  an unexpected screen, a missing or ambiguous control, a read-back mismatch. The run log holds variable names, never
  values. Each run is audited with mode, outcome, path and approver.
- **athenahealth is refused outright** (`vendor_blocks.py`), Preview included: it doesn't allow browser add-ons, so no
  permission can be recorded for it. Use its API.
- **Vendor terms**: hosts for Epic (incl. MyChart), Oracle Health and Experity are blocked
  unless an admin records the vendor's written permission (`/api/program/vendor-permissions`). Epic's terms are the
  strictest; do not automate an Epic screen without it.
- **Not built yet**: a per-clinic service account and secret for a live sandbox login (the runner takes an already
  signed-in page), and a scheduled runner. Live runs are invoked from code/tests today, not from the UI. Deliberate:
  the first live run against a real sandbox should be watched.

### Change 3: value-based care (`vbc.py`; Clinic tools → Value-based care)
- **HCC suggestions**: notes in (`/api/program/vbc/visits`), conditions the note documents *and addresses* (MEAT) but
  the visit didn't code, each with a verbatim sentence from the note. Negated, family-history, past-history-list and
  "risk of / screen for" mentions are skipped; a more specific code replaces the general one. Two extractors: rules
  (default, no model) and model (chart_extract's backends; BAA-covered only for real notes; de-identified; a quote not
  found verbatim drops the suggestion). Evidence is sealed at rest. A coder accepts or rejects each (reject needs a
  reason); nothing is put on a claim.
- **Quality gaps**: structured facts per patient in, CSV out (`/api/program/vbc/gaps.csv`): pseudonymous patient ref
  (HMAC with a key derived from the clinic data key), measure, gap, last date. No names, chart numbers or birth dates.
- **Acceptance**: accepted / rejected / waiting and rate per category and per extractor.
- **Gate**: patient data only in a test-mode clinic or after Althais confirms the signed BAA (same flag as observation).
- **Licensing**: the shipped mapping is a SYNTHETIC TEST MAPPING (made-up categories). For real use load CMS's
  published CMS-HCC ICD-10 mapping for the payment year with `vbc.load_mapping()` (US government work; ICD-10-CM is
  CDC/NCHS; both free). The three measures are simplified from CMS eCQMs CMS122, CMS165, CMS130 on structured fields;
  the official value sets come from VSAC (free UMLS licence) and include CPT (AMA licence, not signed), so none are
  shipped. HEDIS is NCQA's and is not implemented.

### Change 4: evals
- `python -m clinic_program.evaluate --seeds 10` → `docs/CLINIC_PROGRAM_EVAL.md` (discovery + dispatch).
- `python -m clinic_program.recorder_eval` → `docs/RECORDER_EVAL.md`: replay on the mock portal with a real browser
  (10/10), 7/7 injected UI changes handled (a moved button proceeds; a renamed field, popup, duplicate control, a field
  that rewrites its value, an alert after submit, the wrong screen all stop), 0 writes without approval, path choice
  48/48 with 0 screen steps while an API path was available.
- `python -m clinic_program.vbc_eval` → `docs/VBC_EVAL.md`: rules extractor 98.7% precision, 82.0% recall, 100% of
  quotes verbatim; gap CSV exact on 2000/2000 synthetic patients. The notes are written to trip the extractor (unknown
  phrasings, risk mentions, negated-but-addressed). The "risk of" filter and the "no X exacerbation" rule were added
  after the first run showed those errors (first run: 94.8% / 77.0%), so this eval is not blind; real accuracy needs
  a coder-labelled sample of real notes after the BAA.

## 8. Ground rules this code enforces (tests prove each)

Read-only observation; nothing written to an EHR or sent to a payer by this build; synthetic data in development;
no PHI in workflow_events, logs or alerts (rejected events are counted, never stored); every query scoped by clinic;
human approval before consequential actions; exactly-once submission stays agent_loop's; every step audited; no
auto-generated agents deployed.

## 9. Observation v2 (frames, by-role reporting, automation candidates)

**Frames.** The Ops Observer (0.4.0) registers its content script with `allFrames: true`. Chrome injects it only into
frames whose own address matches an approved site, so a third-party frame inside an approved page is never observed;
each frame checks its own address again before sending anything. Events from a frame carry `meta.frame = 1` (the only
new field the server accepts). The screen is the frame's own path, which is what changes in EHRs that keep a fixed
shell and draw each screen in a frame. The recorder's replay finds controls in the page and every frame inside it (more
than one visible match anywhere = ambiguous = stop) and checks the expected screen against the page and its frames.
`static/mock-emr/portal-frame.html` is a test shell that puts the portal in a frame.

**By role, never by person.** Slow-task findings name a role only when at least `ROLE_MIN` (3) people in it did the
task; smaller groups are pooled as "other staff", so a one-person role can't be read as that person. No staff reference
appears in any finding. Each staff member sees their own numbers in the extension's options page ("What was recorded
about you", `GET /api/program/me` with the device token): steps kept, by kind, and each task's typical time against the
clinic's fastest quarter (only where 3+ people did it). Managers never see that page.

**Automation candidates** (`mining.automation`, finding type `automation_candidate`, reference point `volume`): tasks
done 15+ times, adding up to 4+ hours a month, and routine: 60%+ of runs on the same path of screens with a steady
number of steps. The hours an agent could take over = total hours x routine share. They are opportunities, not
problems: a clean clinic has them too, and the eval doesn't count them as false positives; it checks instead that the
built-in non-routine task (working denials: same screens, a different back-and-forth each run) is never offered.
Confirming one and pressing "Ask billers to record it" creates a recording request for that role
(`program_record_requests`). The extension shows it in the popup ("Althais asks: record ..."), "Record it now" starts
a recording linked to the request, and the upload marks the request recorded. From there it's the recorder's usual
path: compile, dry run, approved live runs on test hosts.

**Payer shifts, fixed in the same branch.** Weekly windows are now 7-day windows counted back from the newest date in
the data (calendar weeks left a part-week of a few lines when data ended mid-week, and chance looked like a spike;
the tests started failing on a Saturday). The decision uses the exact binomial tail (one-sided 3-sigma, p < 0.00135)
instead of the normal approximation, which misfires on rare outcomes in small weeks. The last two windows are also
tested together, so a two-week policy change shows even where one small week can't. The finding's fingerprint uses the
calendar week, so a re-run the next day keeps the same finding and its decision.

**Still not built:** desktop EHRs and Citrix (browser only); getting the extension installed (Web Store listing or
managed install); screen-name maps per EHR family; tuning on a real clinic.

## 10. OpenEMR demo clinic and agent work inside the EHR (`openemr.py`, extension 0.5.0)

**The same clinic on both sides.** `python -m clinic_program.openemr_seed > seed.sql` builds the synthetic clinic in a
fresh OpenEMR 8.4 database: the demo clinic's facility, three providers, four payers, 200 ZZTEST patients and 600
visits with their fee sheets, in one transaction. "Load OpenEMR demo clinic" (Findings, test-mode clinics) loads the
837/835 files for the same visits (fixed end date `openemr.END`, seed `openemr.SEED`, patient names on the claims) and
approves `localhost:8300` for the extension. Claim S00042 is OpenEMR visit 100042.

**EHR fix jobs.** On a confirmed finding Althais has an EHR workflow for (today: an E/M code denied as bundled because it
was billed with no modifier), "Fix these visits in OpenEMR" creates one job per affected visit (5 at a time), each
waiting for a person's approval. The Ops Observer runs approved jobs only when the person using that browser has
turned "Let agents work here" on in its popup, one at a time, in its own tab, with a banner naming the visit, the
step and the approver. Workflow `openemr_add_modifier`: open the visit (`encounter_top.php?set_pid&set_encounter`),
open its fee sheet (`load_form.php?formname=fee_sheet`), check the screen and that no popup is open, type the
modifier in the Modifiers cell of the E/M line (found by row text and column header: OpenEMR's fee-sheet inputs have no
labels), read it back, Save, re-open, check it stayed. It stops and hands the visit to a person on a popup, the wrong
screen (including OpenEMR's sign-in page), a missing, locked or ambiguous field, or a value that doesn't read back. A
billed line's Modifiers cell is locked in OpenEMR; the seed leaves one denied visit billed, so the demo shows a real
stop. Jobs go only to test hosts (localhost, 127.0.0.1, *.test). Values (patient and visit numbers) go only to an
enrolled browser; lists show visit numbers. Every approval, start and outcome is in the audit log, with the path
("screen (OpenEMR fee sheet)").

**Tested** with the real extension in Chromium against a stand-in that reproduces OpenEMR's addresses and fee-sheet
markup (`tests/fake_openemr.py`, `tests/test_ehr_agent_e2e.py`): 3 visits fixed and verified, the locked one and one
with a popup stopped and left untouched, nothing before approval. The seed is checked against OpenEMR 8.4's schema
(every column exists; all 3,249 statements parse). Not yet run against a live OpenEMR from here (Docker Hub isn't
reachable from the build workspace); the runbook's first step on the demo laptop does that.

## 11. Office work: the discovery map and the insurance check agent (extension 0.7.0)

**Demo clinic with no claims.** "Front desk only", under "Other demos" (Findings, test-mode clinics; `POST /api/program/demo?dataset=office`)
loads five days of made-up office work for seven people (`synthetic.office_workflow`) and no 837/835 files. Discovery finds
the injected problems from watched steps alone: a routine task, uneven times, a rework loop, double entry and a slow
handoff. Until a clinic has claim files (`has_claims`), billing agents and the day-1 revenue assessment are hidden.

**The map** (`taskmap.py`, `GET /api/program/map`) is on the Discovery Agent and Findings pages: each task's runs, median
time, hours a month, usual path and median time per screen. Counts only; a role is named at 3+ people, a person never.
A day with under a tenth of the usual steps isn't counted as a working day.

**Insurance check** (`openemr.INSURANCE`): 14 steps per appointment. Read the member ID and date of birth from the chart, ask
the payer portal, stop unless coverage is active, write a note on the appointment, save, re-open, check. An existing
note is added to, never replaced. Values read from a page stay in the browser: never in the banner, an address, a report
or Althais. The portal is Althais's own made-up page (`/static/mock-emr/eligibility.html`), not a real payer. The eight
appointments are the seed's (`openemr.APPOINTMENTS`); reading a real clinic's schedule isn't built. EHR runs stay limited to
test hosts, a person confirms the finding and approves the jobs, and the registry can turn the agent off.

    python -m clinic_program.openemr_seed --appointments > appointments.sql     # before each demo: next workday, notes cleared

**Fixed on the way:** in healthcare mode, a site approved by path (`site.com/provider`) was never recorded, because the
privacy filter blanked the approved path before the approval check. Clinics need extension 0.6.0 or later for this.

**Tested** on a real OpenEMR 8.4.1 (6 of 8 appointments noted and read back, 2 handed to a person) and end to end against
the stand-in (`tests/test_insurance_agent_e2e.py`, `tests/test_office_agents.py`).

## 12. Watching a real clinic, start to finish

1. **The clinic signs up.** Connecting a system can be skipped. Setup ends at **Watch your clinic** (`guide.py`, `/api/program/setup`).
2. **The clinic sets it up:** agreement, dates, which sites to watch, and one personal link per staff member (7 days, one person).
3. **Althais confirms the signed BAA** at `/admin` (Overview, then the clinic). Collection can't start before this. The same page lists every clinic, who joined, and screens we didn't recognise.
4. **Staff join** at `/observer` (public; the key is in the URL fragment, so it never reaches the server log). `/observer/consent` is the printable form. Set `OBSERVER_STORE_URL` once the add-on is in the Chrome Web Store.
5. **It runs itself** (`upkeep.py`, hourly from `main.py`): discovery about once a day when new steps arrived, counting steps up to 3 days late; the period ends on its last day after one more discovery; steps past the retention are deleted.
6. **The clinic confirms a finding** and presses **Ask Althais to fix this**. That opens an engineering case and alerts the team. It does not run an agent.

Agents that work inside an EHR run only for clinics in `BILLING_SANDBOX_ORGS`; the server refuses the rest (`openemr._test_only`). Lifting that for a clinic needs its EHR vendor's permission.

Not supported: EHRs that aren't web pages, a live payer connection, and reading a real EHR's schedule.

## 13. Who sees what (`home.py`, `monitor_page.py`)

- **Home** (`/ops`, `GET /api/program/home`) is for everyone. Admins and billers see what waits for them, where the time goes and the agents. Front desk, providers and viewers see insurance checks an agent handed back, tasks they were asked to show, and the agents; never findings, dollars or error details. Each API still checks its own role.
- **The menu** is Home, Findings, Agents, Approvals, Ask Althais, the tools, Watch your clinic and Settings. Everything else is reached from Settings (`HIDDEN` in `opsintel/page.py` says which page each belongs to).
- **`/admin`** is Althais's side: Overview (what needs us, every clinic, agents with something going on; refreshes every 15 seconds), Requests (fixes clinics asked for; only Althais moves them), and each clinic's live state, BAA, stage and pause. `/admin/watching` and `/admin/agents` redirect there.
- In `admin_console.py`, put a clinic's name into an `onclick` only through `q()`: names come from sign-up.

### The floating orb (extension 0.7.0)

When "Let Althais agents work in this browser" is on, every approved page shows a small orb with a line of text: Ready, Working (which
appointment and step), Done, Needs a person, or Not connected. It's told by the extension's background worker each time something really
happens (a job started, a step began, a job finished or stopped, Althais had no more), never by a timer. Staff can drag it anywhere, open it
for each appointment's result, or hide it (the popup shows it again). It shows appointment times and results only: no names, member IDs or
dates of birth. `extension-observe/althais-orb.js` is a copy of `static/ops/althais-orb.js`; a test keeps them the same.

Fixed with it: work the agent did in its own tab could be recorded as staff clicks after a settings refresh or between two appointments.

## 12. One app: how the console's pages fit together

- `opsintel/page.py` holds the frame: the menu, `header()`, the path bar and, at the end of its styles, the block "One look for every page". Change type,
  spacing and form fields there, not on a page. Tools that are their own pages take the same values through `static/ops/embed.css`.
- The menu follows the work: Watch your clinic, Findings, Approvals, Agents. The same four are the path bar on those pages and on Home, with live
  numbers from `GET /api/program/home`. Agent work waiting for a yes shows on Findings and on Approvals; results also show on Agents.
- A page's title is the name of the link that opens it. `tests/test_one_app_ui.py` walks every page and link and fails if one drifts or is dead.
- Your account and People and roles are pages here (`static/ops/people.js`). Drafted claims still open the billing app at `/agent-review`.

## 13. Finding every everyday problem, booking to getting paid (extension 0.8.0)

**What the discovery agent looks for now**, besides slow tasks, loops, waits between roles, double entry and routine work: work sent back and
resubmitted, checking with nothing to do yet, started and not finished, done after hours, only one person does it, a skipped step, copying between
systems by hand, time lost searching, a queue that grows, interruptions, waiting on a slow system. Each compares the clinic with itself, counts
from observed steps, and is reported by role, never by person. Work that ends in a clinician's judgement (visit notes, results, prescriptions,
vitals, problem lists) is never offered to an agent.

**How well**: `python -m clinic_program.practice --clinics 400 --from 9000` makes random clinics with hidden problems, half of them with no pauses
between tasks, most sent the way the real extension sends them, and scores the agent. These are made-up clinics: the score says the arithmetic
holds up on messy data, not how accurate it is in a real clinic. Nobody knows that until a real one is watched and its staff say what was right.

**What the real feed taught it**: the extension marks a "task" at every form on every page, and saves often move the page on by themselves.
Neither is a step of the job; `mining.py` leaves them out.

**OpenEMR**: its screens are recognised by the file its code gives each (`screens.py`, the same table in `redact.ts`); nothing else in the address is
used. Hidden tabs send nothing. A Save that a script submits is counted. `python -m tests.robot_clinic <url> <user> <password>` does all 22 demo
tasks in a real OpenEMR with the real extension and checks each arrives as the task the seeded week has.

**Demo**: "Load demo clinic" is the whole line (`full_clinic.py`, `EXPECT` is the answer key); the small front-desk one is under "Other demos".
`python -m clinic_program.openemr_seed --today` writes the waiting work for OpenEMR's own boards. The outside systems are made-up pages in
`static/mock-emr`.


## 14. Discovery in the records (extension 0.9.0)

The other half of discovery. Watching (section 13) shows how people work; this shows what the work left behind. A biller or admin presses
"Look through the records" on Findings, and the Discovery Agent opens eleven of OpenEMR's own lists in the browser where it's signed in,
reads the tables and counts sixteen kinds of mishap, booking to getting paid: never-closed appointments, no-shows never rebooked, double
bookings, visits never opened, not signed, not charged or not sent, referrals with no answer, no insurance or phone on file, double
registrations, tests with no result, results nobody reviewed, old messages, late recalls, old balances. Rules: clinic_program/records.py.

What leaves the browser: per check, lines read, matches, and the age of the oldest in days. No names, numbers or dates of patients.
It fills in only a report's date fields and presses its own Submit. It never saves. One thing to know: OpenEMR's Recall board removes the
recalls of patients who are already booked, whoever opens it; that's OpenEMR's housekeeping, and opening the board triggers it.

Limits: OpenEMR only, demo and test clinics only, English column names. A list that's laid out differently is reported as not read,
never as "nothing wrong". It counts what the lists show; it can't tell why, and it doesn't judge what a result means.

Checking it: `clinic_program/messy.py` makes messy made-up clinics (a seed each) and holds an answer key asked of the database itself;
`tests/robot_records.py` runs the real extension in a real OpenEMR and compares. Made-up clinics only: this says the rules are applied
correctly, not how often a real clinic's lists look like these.
