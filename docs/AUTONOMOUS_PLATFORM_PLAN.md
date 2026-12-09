# Althais as an autonomous AI engineering platform: plan and status

The cycle is **Observe → Understand → Discover → Quantify → Engineer → Validate → Deploy → Optimize**. This document
records what the repository already does, what each phase adds, and the status of every capability, using one
vocabulary:

- **Implemented**: built, tested and working against real inputs. Inputs may be synthetic, and are then labeled so.
- **Experimental**: works, but on narrow inputs or heuristics that haven't been validated on a real organization.
- **Future**: not built. Where the UI mentions it, the UI says so.

The older plan, [OPS_PLATFORM.md](OPS_PLATFORM.md), covers the connector, graph, discovery, lifecycle and model engines
that this plan builds on.

---

## 1. What exists today, and how this plan reuses it

| Spec area | Already in the repo | Status |
|---|---|---|
| Tenant isolation | `org_key` on every ops table; Postgres row-level security (`opsintel/models.enable_rls`, `agent_loop.scope`) | Implemented |
| Auth, roles | `auth.py` sessions, `ROLE_LEVELS` viewer < provider < biller < admin, MFA, session timeout | Implemented |
| Encryption at rest | `crypto_box` AES-256-GCM with per-purpose keys and KMS envelope (`key_store`) | Implemented |
| Audit | Access log for every `/api/` call (`audit.py`); hash-chained, signed agent audit (`agent_loop.audit`) | Implemented |
| Versioned migrations | `opsintel/migrations.py` (`ops_schema_migrations`) | Implemented |
| Method C, direct integrations | `opsintel/connectors.py`: CSV, REST, signed webhooks, read-only Postgres/SQLite database, push. Read-only is enforced | Implemented (OAuth: future) |
| Normalized org data model | `ops_entities / ops_events / ops_relations` with provenance and industry adapters (healthcare, aerospace) | Implemented |
| Discovery | `opsintel/discovery.py` rules + statistics; findings with evidence, confidence and an ROI method | Implemented (rule-based; the open-ended agent is Phase 3) |
| Lifecycle, durable jobs | `opsintel/engine.py`, `jobs.py` (leased queue, retries, idempotency), cases, actions, approvals, rollback | Implemented |
| Model engineering | `opsintel/ml.py`, `modeling.py`: holdout evaluation, promotion gate, training runs | Implemented for small tabular models; LLM fine-tuning is future |
| Browser extension | `extension/`: the healthcare Claim Check extension (reads claims when asked; not an observer) | Implemented; kept as is |
| Product shell | `/ops` app (`opsintel/page.py`, `static/ops/*.js`): Command Center, Discovery, Engineering, Models, Intelligence, Workflows, Impact, Integrations, Governance | Implemented |

**Not in the repo yet:** an observation extension, employee enrollment, observation policies, an event ingestion API,
an observation store, process mining, a sandboxed engineering agent, a desktop app, and an Intelligence Vault.

### Decisions where this plan departs from the recommended stack

| Recommended | Decision | Why |
|---|---|---|
| Next.js / React / TypeScript frontend | Keep the existing `/ops` shell (server-rendered HTML plus vanilla JS modules) | The spec says to use existing infrastructure. Every product page already lives there, with light and dark mode and roles. A framework rewrite adds risk and adds no capability. New UI is added as modules in `static/ops/`. |
| Supabase | Plain PostgreSQL through SQLAlchemy (`DATABASE_URL`) | Production is already Postgres with row-level security. Supabase is a Postgres host and can be pointed at with no code change. Tests run on SQLite. |
| LangGraph, Temporal | `opsintel/jobs.py` (leased, retried, idempotent queue) until a workflow needs long human waits across deploys | The queue already survives restarts. Temporal is introduced in Phase 4 only if sandbox runs need it. |
| Manifest V3 + TypeScript extension | Done as specified: `extension-observe/src/*.ts`, compiled to `extension-observe/*.js` and committed, so **Load unpacked** works without a build | |
| Tauri / Rust desktop app | Phase 6, as the spec orders | Needs code signing and an Accessibility/UI Automation review per OS. |

---

## 2. Services

```
 Browser extension ─┐                                   ┌─► Process intelligence (Phase 2): sessions → semantic steps →
 (MV3, observer)    ├─► /api/observe/* ingestion ──►    │    clusters → process graphs (PM4Py) → inefficiencies
 Desktop app (P6) ──┘   ops_obs_events (Postgres) ──────┤
                                                        ├─► Discovery agent (Phase 3): read-only SQL/Python over
 Connectors ──────────► ops_entities/events/relations ──┘    events + financial data → ranked opportunities
                                                                         │
            Intelligence Vault (P5) ◄── Deployed solutions (P5) ◄── Engineering agent in a sandbox (P4) ◄──┘
```

| Service | Module | Phase |
|---|---|---|
| Observation policy, enrollment, ingestion | `opsintel/observe.py`, `opsintel/observe_api.py` | 1 |
| Observation extension | `extension-observe/` | 1 |
| Synthetic freight application (SYNTHETIC) | `opsintel/freight_app.py` at `/synthetic/freight/` | 1 (used through Phase 4) |
| Process intelligence | `opsintel/process/` (segmentation, interpretation, clustering, PM4Py reconstruction) | 2 |
| Financial intelligence, discovery agent | `opsintel/discovery_agent.py`, read-only SQL tool, sandboxed Python tool | 3 |
| Engineering agent | `opsintel/engineer/` with an E2B sandbox driver and a local Docker driver for development | 4 |
| Deployment, monitoring, Vault | `opsintel/deploy.py`, `opsintel/vault.py` | 5 |
| Desktop observer, OAuth connectors, post-training | `desktop-observe/` (Tauri), `opsintel/connectors_oauth.py`, `opsintel/posttrain/` | 6 |

---

## 3. Database migrations (all `ops_*`, all with `org_key` and row-level security)

| Step | Tables | Phase |
|---|---|---|
| 7 | `ops_obs_policies` (one per org: status, approved sites, capture switches, healthcare mode, retention), `ops_obs_invites` (hashed one-time codes), `ops_obs_enrollments` (pseudonymous employee, hashed device token, status), `ops_obs_events` (the standard event schema, unique `(org_key, event_id)`) | 1 |
| 8 | `ops_obs_sessions`, `ops_obs_steps` (interpreted business actions with source event ids), `ops_workflows`, `ops_workflow_variants`, `ops_workflow_corrections` | 2 |
| 9 | `ops_opportunities` (problem, evidence, impact split into labor capacity vs. cash, cost, risks, rank), `ops_investigations` (hypotheses, queries run, results) | 3 |
| 10 | `ops_eng_projects`, `ops_eng_runs` (sandbox id, logs, artifacts, test results), `ops_artifacts` | 4 |
| 11 | `ops_deployments` (version, approval, shadow results, monitoring, rollback), `ops_vault_items` (sharing scope) | 5 |

---

## 4. Dependencies by phase

| Phase | New dependencies | Notes |
|---|---|---|
| 1 | none on the server; `typescript` at build time for the extension only | |
| 2 | `pm4py`, `numpy` (already present) | Interpretation goes through the existing model gateway (`agent_model.call` for PHI; `ai_client` otherwise) |
| 3 | `sqlglot` (read-only query validation) | Python runs in the same sandbox as Phase 4 |
| 4 | `e2b` (or Docker locally), `playwright` server-side | |
| 6 | `torch`, `transformers`, `trl`, `peft` (training workers only, not the web dyno) | |

---

## 5. Phases

### Phase 1: observation foundation: implemented

Implemented:
- **Observation policy per organization**: active, paused or terminated; approved websites (host and optional path
  prefix, each named as an application); capture switches (clicks, fields, forms, navigation, tabs, clipboard metadata,
  idle); healthcare mode (on by default for healthcare organizations); retention period.
- **Enrollment**: an admin creates a single-use invite code (hashed at rest, expires in 7 days). An employee enters it in
  the extension, sees exactly what will be captured, and consents. The server issues a device token (hashed at rest)
  and a pseudonymous employee id. Admins can pause, resume or revoke an enrollment. Employees can pause themselves or
  leave.
- **Extension** (`extension-observe/`, MV3, TypeScript, Chrome and Edge): observes only approved sites the employee has
  granted, registered as dynamic content scripts. It captures clicks with their semantic labels, field focus and change
  (label, type, keystroke count, pasted or typed, never the value), form submissions, navigation, tab switches,
  copy/paste metadata (never clipboard text), form-level task start and end, and active and idle time. Before an event
  leaves the browser, the extension redacts emails, phone numbers, long digit runs, card and SSN shapes and tokens, and
  strips query strings and record ids from paths. It never reads password, payment, one-time-code or token fields. Events
  are queued in local storage, batched, retried with backoff and deduplicated by event id. The toolbar badge always shows
  whether it is observing.
- **Ingestion** (`POST /api/observe/events`): bearer-token authenticated, at most 500 events per batch, rate limited.
  It re-applies the policy and redaction on the server, rejects sites that aren't approved, deduplicates on
  `(org_key, event_id)`, isolates by organization (the org comes from the token, never the body), and purges events
  past retention.
- **Observation page** in `/ops`: policy controls, approved applications, enrolled employees, invite codes, extension
  download, event counts by application, action and day, and recent events. Every number comes from stored events.
- **Synthetic freight application** at `/synthetic/freight/`: a mailbox with shipment requests, a transportation
  management system and a rate sheet. It is labeled SYNTHETIC on every screen and is the observation target for the
  Phase 1–4 demo.

Acceptance (tests in `tests/test_observe.py`, plus an end-to-end browser run with the unpacked extension): enrollment is
single-use and expires; events arrive and are stored; a resent batch stores nothing twice; unapproved sites, sensitive
fields and paused or revoked enrollments store nothing; redaction holds on the server even if the client sends raw text;
two organizations never see each other's events.

**Verified on 2026-12-08.** The unit and API tests pass. The end-to-end run loaded the extension in Chromium, enrolled it
with a key from the Observation page, and approved the three synthetic freight apps. Booking one shipment (read the
request in Relay Mail, filter Contract Rates, fill and save the FreightDesk form, reply in Relay Mail) produced 28 stored
events: clicks by accessible name ("Open message", "Filter rates", "Save shipment"), nine field changes with keystroke
counts, a task start and end around the form (5 fields, 134 ms in automation), navigation, a copy and tab switches. No
field values were stored. The only test-specific change was pre-granting `*://localhost/*` in the manifest, because
automation can't click Chrome's permission prompt.

Not in Phase 1: store listing and enterprise-policy install, capture inside iframes, the desktop observer, and any
analysis of events. Workflows are Phase 2; this phase only collects and shows counts.

### Phase 2: process intelligence (future)
Session segmentation (idle gaps, application transitions, form boundaries) → semantic interpretation of sanitized step
sequences by an LLM into business actions, with the source event ids kept on every step → embeddings and sequence
similarity to cluster recurring tasks → PM4Py process graphs and variants → frequency, active and waiting time, rework,
exceptions and confidence → admin review and correction → inefficiency detection, each citing event ids. The shipment
workflow must come out of observed events, never a hardcoded template.

### Phase 3: financial intelligence and the discovery agent (future)
Schema mapping and entity resolution across connectors (extending the adapter model). An agent loop with a read-only
SQL tool (validated with `sqlglot`, run through a read-only connection with a statement timeout) and sandboxed Python:
hypothesis → query → supporting and contradicting evidence → root cause stated as a hypothesis unless it is
deterministically verified → impact split into labor capacity and cash → feasibility → ranking. Demo: synthetic
invoices plus shipments with seeded undercharges the agent isn't told about.

### Phase 4: engineering agent (future)
A persistent sandbox per project (E2B; Docker driver locally), with tools for terminal, files, git, package install and
tests. The solution type is chosen explicitly (deterministic code, API integration, workflow, third-party product,
agent, ML model, post-trained LLM). Generated code and tests are stored as artifacts. Demo: an integration that turns a
synthetic shipment request into a TMS shipment through the freight application's API, tested against it.

### Phase 5: validation, deployment, Vault (future)
Historical replay and shadow mode, permission validation, explicit approval, a versioned deployment with monitoring,
approval thresholds, rollback and an emergency stop. Measured outcome vs. projection: the manual events per shipment
before and after deployment. Vault items carry a sharing scope (org-only by default).

### Phase 6: desktop observer, broader connectors, post-training (future)
Tauri observer (Windows UI Automation, macOS Accessibility) with a visible status and exclusions, sending the same
event schema to the same endpoint. OAuth connectors (Salesforce, QuickBooks, Snowflake, athenahealth). LoRA/SFT with
TRL on held-out data, only with explicit data authorization and when the expected gain pays for the run.

---

## 6. The operations team (persistent Discovery Agent, onboarding, shared memory, AI employees)

The product lifecycle is **Connect → Learn → Discover → Quantify → Engineer → Deploy AI employees → Measure → Improve**.
This section records what the operations-team layer adds on top of the engine above, and the status of each piece in
the same vocabulary. Verified on 2026-12-08: `tests/test_discovery_agent.py` (12 tests), the full suite (562 passed,
3 skipped), and every new page loaded in Chromium against the local server with no script errors.

### What was already there and is reused

| Capability | Where | Status before |
|---|---|---|
| Rule-based discovery with evidence, confidence and ROI method | `discovery.py`, `roi.py`, adapters | Implemented |
| Lifecycle engine: investigate → develop → validate → deploy → execute → verify, durable jobs, approvals, rollback | `engine.py`, `jobs.py`, `autonomy.py` | Implemented |
| Agents developed per template, with stats and outcomes | `ops_agents`, `workforce.py` | Implemented |
| Organization graph (systems → processes → discoveries → solutions → agents) | `platform.relationship_map` | Implemented |
| Agent chat threads, including a "discovery" thread | `chat.py` | Implemented |
| Opt-in browser observation | `observe.py`, `extension-observe/` | Implemented (Phase 1) |

### What this adds

| Spec item | Module / table | Status |
|---|---|---|
| Persistent Discovery Agent: hourly and event-driven cycles (new data, answers, decisions, activation, hiring) | `discovery_agent.run`, job `discovery_agent`, `ops_agent_runs` | Implemented |
| Investigations with deterministic checks (concentration, trend, impact method), case progress, conclusion | `ops_investigations` | Implemented |
| Questions to employees and workflow-demonstration requests, deduplicated by audience and text | `ops_questions`, `Adapter.questions()` | Implemented |
| Memory of decisions: a dismissed recommendation is closed and not asked about again | `ops_knowledge` (`decision:*`) | Implemented |
| Post-deployment monitoring per case (actions, problem still in records, outcome, compute cost) | `discovery_agent.monitor` | Implemented |
| Changes prepared under older rules are re-planned and withdrawn before sending if a step is no longer supported | `discovery_agent.recheck_pending` | Implemented |
| Shared organizational memory: versioned statements with sources, verified vs. inferred, department scope, workspace | `ops_knowledge` | Implemented |
| Permission-aware retrieval (role → departments; employees read their department only) | `discovery_agent.recall`, `team_api.KNOWLEDGE_SCOPES` | Implemented (keyword BM25; embedding search is **future**, because it would send this text to an outside model) |
| Guided onboarding: organization, connect, permissions (default read-only = observe mode), activate, assessment, deploy | `ops_org_profiles`, `#onboarding` | Implemented. OAuth connectors are **future**; CSV, REST, webhook, database and the Althais claims connector work |
| Command Center: customer metrics, daily briefing, Discovery Agent, workforce, opportunities, approvals, graph with evidence inspector, live activity | `/api/ops/home`, `static/ops/team.js` | Implemented. Hours saved shows "not measured" until a finding carries an hours estimate |
| Structured opportunity: problem, evidence, root cause and its basis, workflow, impact method and inputs, solution type and why, requirements, execution cost, risk, success criteria | `discovery_agent.opportunity` | Implemented |
| AI employees as persistent roles over the developed agents: responsibilities, access, memory, queue, history, exceptions, approval rules, performance | `ops_employees`, `discovery_agent.ROLES` | Implemented for roles whose skills exist |
| Healthcare roles | Insurance Verification, Claims, Medical Coding, Denial Management | Implemented |
| | Revenue Cycle (coordination), Prior Authorization, Scheduling | **Future**: shown as "not available yet", with the reason |
| Reusable skills across organizations (rule + template + actions + criteria; no records, dollars or names; salted org hashes only to count) | `ops_skills` (shared, not tenant-scoped by design) | Experimental |
| Navigation: Workspace / Intelligence / Configuration; Engineering, Models, Agents, Observation and the old console under Advanced Engineering | `opsintel/page.py` | Implemented |

### Healthcare demonstration changes

- **Eligibility.** The SYNTHETIC clinic now plants BCBS coverage denials (CARC 27 and 31). A new rule,
  `eligibility_denials`, reports them per payer as verified facts, and states "coverage isn't verified before the
  visit" as a hypothesis. It recommends the Insurance Verification Employee, whose action is a pre-visit eligibility
  check plus a rebill list inside Althais (`eligibility_worklist`). No real 270/271 runs, because no clearinghouse is
  connected in the demo.
- **What coverage denials are kept out of.** They are excluded from the provider outlier test and from the
  claim-line denial model. They come from the patient's coverage on file, not from documentation or coding.
- **Modifier 25 requires documentation.** `add_modifier_25` plans a claim only when the note documents a significant,
  separately identifiable E/M (`separate_em_documented`): an explicit statement, or two or more assessed problems.
  Every other claim goes to a coder review list (`em_documentation_review`) that changes nothing. The SYNTHETIC
  laceration notes document one problem, so the demo no longer proposes modifier 25 for them.
- **Workspace scoping.** Aerospace (work-order) items no longer appear in the healthcare workspace. Approvals,
  employees, knowledge and the agent page are all scoped to the selected workspace.

### Not claimed

Althais is not HIPAA-certified, SOC 2-certified or production-ready on the strength of this work. Observation remains
opt-in per employee, on approved sites only, with no screen recording.
