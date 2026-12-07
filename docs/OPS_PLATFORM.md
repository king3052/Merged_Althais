# Operational intelligence platform: audit, plan and status

This is the plan for turning Althais's healthcare revenue tools into an industry-agnostic operational intelligence
platform (connect, understand, discover, estimate, intervene, learn) without changing what the existing coding and claims
features do. It starts with what the repository already has, because most of the hard parts already exist.

**Status: Phase 1 (integration and discovery engines) is built. Every connector is read-only. All data in the demos is
synthetic and labeled that way. Nothing here is production-ready or certified for any regulatory regime. That needs a
separate review.**

---

## 1. Repository audit

### What exists and is reused

| Need | Already in the repo | How the platform uses it |
|---|---|---|
| Tenant isolation | `org_key` on every table; `billing_activation.org_of(user)`; Postgres row-level security keyed on `app.org_key` (`agent_loop.enable_rls`, `agent_loop.scope`) | Every new table carries `org_key`, every query filters on it, and the new tables get the same RLS policy, so `agent_loop.scope()` pins them as well |
| Auth and roles | `auth.require_user`, `ROLE_LEVELS` (viewer < provider < biller < admin), per-clinic areas and products | Read: biller and up (same as Lost Money and Agent review). Connector changes and syncs: admin only |
| Encryption | `crypto_box.seal_text/open_text` (AES-256-GCM, per-purpose keys, KMS envelope via `key_store`) | Record attributes and evidence are sealed under purpose `ops` before storage |
| Audit logging | `audit.middleware` logs every `/api/...` call; `agent_loop.audit` is a hash-chained, HMAC-signed append-only log | New APIs are under `/api/ops/...` (logged automatically); consequential actions also go to `agent_loop.audit` |
| PHI and AI | `agent_model.call` refuses unless the provider is BAA-covered (Vertex) and runs `check_payload` (deid) on every payload; `deid.py` | The only model door. Phase 1 makes **no** model calls |
| Healthcare rules | `services.add_documented` (billable services the note shows), `lost_money.CARC/CARC_KIND/PLAYBOOK` (denial reasons and fixes) | The healthcare adapter's discovery rules call these directly instead of copying them |
| Agents | `agent_loop` (task → proposal → human approval → idempotent sandbox send → reconcile), `precheck`, `recovery`, Code a Note | Registered as agent templates; the platform recommends them, it doesn't replace them |
| Cross-clinic learning | `network.py`: only hashed patterns, no amounts or patients | Model for the Learning engine's opt-in sharing |
| Connectors | `emr_connect.EmrConnector` + CSV import, DrChrono/athena/Tebra pulls, browser extension API | The new connector interface wraps these shapes; EMR claims keep flowing to `OrgClaim` unchanged |
| UI | v4 app shell (`static/v4/ui.js` nav, `app14.js` framed pages), shared `lost_money.STYLE` design tokens (IBM Plex, light/dark) | The new dashboard is one server-drawn page framed in v4, using the same tokens |

### Gaps and risks found

- **No migration tool.** Schema changes are `create_all` plus `ALTER TABLE ... ` in `try/except` at import time. Phase 1
  adds a small versioned migration runner (`opsintel/migrations.py`, table `ops_schema_migrations`) for the new tables
  only. It's not Alembic, because adding Alembic for the whole app is a separate decision for the team.
- **Flat module layout** (~110 top-level `.py` files). New platform code lives in one package, `opsintel/`, so the core
  can't grow hidden dependencies on healthcare modules: only `opsintel/adapters/healthcare.py` imports them.
- **`auth.py` creates the engine at import time** and many modules import `main` lazily. The new package imports only
  `auth` (Base, engine, SessionLocal), `crypto_box` and `agent_loop` (scope, audit).
- **Groq has no BAA** (`ai_client.py`). Any LLM use in the platform must go through `agent_model.call`, which already
  refuses non-Vertex providers and payloads with identifiers.
- **RLS doesn't bind if the app's database user is a superuser** (`agent_loop.rls_status` says so). That's a deployment
  setting to check, not something code can fix.

---

## 2. Architecture

```
 sources ──► Integration engine ──► Understanding engine ──► Discovery engine ──► ROI engine ──► Agent engine ──► Learning engine
 (CSV, REST,   connectors (read-only)   graph: entities,        rules + stats over    estimate, rank,   templates, dry run,   outcomes,
  webhook, DB,  + industry adapter       events, relations,      the graph; verified   method shown      replay, approval,     before/after,
  extension)    normalize → records      provenance              vs. hypothesis                          rollback              corrections
```

**The core never imports an industry.** An *industry adapter* (`opsintel/adapters/<industry>.py`) supplies:

1. `normalize(raw records)`: source rows → typed `Record`s (entities, events, relations), whitelisting fields (so a
   healthcare adapter drops patient names before anything is stored)
2. `rules`: discovery rules, each a function `(GraphView) -> list[Finding]`
3. `agent_templates`: specialized agents it can recommend, with tools, permissions, triggers, validation and metrics
4. `impact_defaults`: the assumptions its ROI estimates use, each with a stated source

Adding aerospace manufacturing touched only `opsintel/adapters/aerospace.py` and `opsintel/synthetic.py`. The core,
the API and the UI were unchanged. `tests/test_opsintel_core.py::test_core_has_no_industry_imports` checks this.

### Engines and their rules

| Engine | Phase | Deterministic | LLM | Hard rules |
|---|---|---|---|---|
| Integration | 1 ✅ | parsing, mapping, cursors, health | none | read-only by default; a write-capable connector cannot be created in Phase 1 |
| Understanding | 1 ✅ (graph + provenance), 3 (workflow inference) | relations from keys and timestamps | semantic labels (Phase 3, via `agent_model.call`) | every inferred edge stores its evidence and method |
| Discovery | 1 ✅ | SQL/rules/statistics | hypotheses only (Phase 3) | `verified` needs deterministic evidence; LLM output is always `hypothesis` |
| ROI | 1 ✅ (per-finding estimate, ranking) | arithmetic on evidence | none | every number shows inputs and method; estimated ≠ verified |
| Agent | 2 | registry, dry run, replay | proposals via existing agents | no production writes or generated code without explicit authorization |
| Learning | 4 | before/after, corrections | none | per-org; cross-org only with explicit opt-in, patterns only (as `network.py`) |

---

## 3. Database schema (new tables, all with `org_key` + RLS)

| Table | Purpose | Key columns |
|---|---|---|
| `ops_connectors` | A configured source | `kind` (csv, rest, webhook, database, extension), `industry`, `access` (always `read`), `config` (sealed), `cursor`, `health`, `synthetic` |
| `ops_sync_runs` | One sync | `connector_id`, `status`, `started/finished`, `received/created/updated/rejected`, `cursor_before/after`, `error` |
| `ops_entities` | Graph nodes | `etype` (encounter, claim, part, supplier...), `ext_id` (unique per org+type), `attrs` (sealed), `source_run_id`, `record_hash` |
| `ops_events` | Timestamped facts | `etype`, `entity_id`, `at`, `attrs` (sealed), `source_run_id` |
| `ops_relations` | Graph edges | `src_id`, `dst_id`, `rtype`, `method` (key_match, timestamp, llm), `confidence`, `evidence` |
| `ops_findings` | Discovery output | `rule`, `status` (verified, hypothesis), `title`, `cause`, `frequency`, `confidence`, `impact_est`, `impact_method` (sealed JSON), `evidence` (record ids, sealed), `intervention`, `agent_template`, `state` (open, accepted, dismissed) |
| `ops_schema_migrations` | Applied migrations | `version`, `applied_at` |

Phase 2 adds `ops_agents` (configured instance of a template: version, config, state proposed → testing → approved →
active ⇄ paused, approver) and `ops_agent_runs` (dry run, replay, live; results vs. history). Phase 4 adds
`ops_outcomes` (verified dollars and time, linked to a finding and agent, with the record ids that prove it).

Graph storage is relational (Postgres, already in production). A graph database isn't justified at clinic scale.
Revisit only if a measured query needs it.

---

## 4. Directory structure

```
opsintel/
  __init__.py
  types.py           typed records: Record, Finding, ImpactEstimate, AgentTemplate (pydantic)
  models.py          SQLAlchemy tables above, RLS
  migrations.py      versioned migration runner for the ops_* tables
  connectors.py      Connector interface + CSV, webhook, REST, read-only database, extension connectors
  ingest.py          sync: connector → adapter.normalize → upsert with provenance; health
  graph.py           GraphView: an org's records in memory, for rules
  discovery.py       run every rule of the org's adapters, rank, store findings
  roi.py             impact estimate helpers + ranking
  registry.py        adapter registry (core looks adapters up by name; never imports them)
  synthetic.py       SYNTHETIC data generators (healthcare, aerospace), deterministic
  api.py             /api/ops/... and the /ops page
  page.py            the dashboard's HTML and script (shared app style)
  adapters/
    healthcare.py    encounters, claims, remits; uses services.py and lost_money.py
    aerospace.py     work orders, inspections, nonconformances, suppliers (synthetic)
tests/test_opsintel_*.py
```

---

## 5. Phases and acceptance criteria

### Phase 1: integration and discovery ✅ (this change)

- [x] Connector interface with CSV, webhook (HMAC-signed), REST (simulated unless configured), read-only database and
      extension connectors. Every connector reports `access: "read"`
- [x] Incremental sync with a cursor; a re-sync of the same rows creates nothing new
- [x] Connector health: last run, status, error, record counts
- [x] Normalized graph with provenance (connector, sync run, source row hash) for every entity, event and relation
- [x] Healthcare adapter: encounters, claims and remits linked encounter → claim → remit; finds (a) services the note
      documents but the claim lacks, (b) recurring preventable denials; impact from the clinic's own paid amounts
- [x] Aerospace adapter: work orders, inspections and nonconformances; finds recurring defects by part and supplier, and
      work orders closed without a required inspection. Same core, no core changes
- [x] Clean data produces zero findings (no fabricated problems)
- [x] Every finding carries evidence ids, frequency, confidence, cause, method and `verified` or `hypothesis`
- [x] Two orgs never see each other's records, through the API or the engine
- [x] PHI fields are sealed at rest; patient names are never stored by the healthcare adapter
- [x] `/ops` dashboard: Overview, Discover, Knowledge, Agents, Systems, Impact, inside the v4 app (Intelligence menu)

### Phase 2: agent engine

- Agent instances from templates with version history; states proposed → testing → approved → active ⇄ paused
- **Historical replay**: run the agent's rules over past records and report what it would have caught and the dollars
  (healthcare: `services.add_documented` over past encounters; `agent_eval` cases as a fixed benchmark)
- Dry run with no side effects; approval by an admin is required to go from testing to approved; rollback to the
  previous version
- Healthcare actions go through the existing `agent_loop` (human review, sandbox or test clearinghouse only)
- Acceptance: no code path can set `access: write` or activate an agent without an admin approval row in the audit log

### Phase 3: understanding and ROI depth

- Workflow inference from event sequences (process mining on timestamps: typical paths, missing steps, wait times)
- LLM semantic labels and root-cause hypotheses **only via `agent_model.call`** (Vertex, de-identified payloads);
  output stored as `hypothesis` with the prompt version
- ROI: implementation cost, payback period, difficulty and risk in the ranking
- Interactive knowledge graph (entities, not just types)

### Phase 4: learning engine and impact

- Outcomes linked to findings and agents; before/after comparison over matched periods
- Reviewer corrections feed rule thresholds (as `agent_loop.learn_playbooks` already does)
- Cross-org patterns only with an explicit org opt-in setting, hashed as in `network.py`
- Impact page shows **verified** dollars only, each traceable to the records that prove it

---

### Chat (`opsintel/chat.py`, `static/ops/chat.js`)

One conversation per agent, under Discovery in the /ops sidebar. Discovery finds problems; Chat is where you talk to the
agent that would fix each one.

- **Who is listed:** Discovery itself, plus every registry agent for the org's connected industries. An agent is
  *proposed* while an open finding recommends it. None is *active*, because nothing runs before Phase 2.
- **Unprompted messages** are posted once each and timestamped when the event happened. They cover:
  - an agent being recommended for a finding, with an Accept/Dismiss card
  - Discovery handing a problem to an agent
  - a failed or partial sync
  - someone accepting or dismissing an agent's finding

  Agents never say they completed a task, because none can run yet.
- **Ask anything (the model is on by default; `OPS_CHAT_MODEL=off` turns it off).** `chat.model_route` picks the model:
  - `AI_PROVIDER=vertex` (BAA-covered): any org.
  - Groq (no BAA, needs `GROQ_API_KEY`): only an org whose every connected system is SYNTHETIC demo data. Model
    `OPS_CHAT_GROQ_MODEL`, default `openai/gpt-oss-120b`.
  - Otherwise there is no model, and Chat says exactly what is missing.

  Questions go through `agent_model.call("ops_chat", …)`. Prompt `ops-chat-v1` gets:
  - a fact sheet from `chat.facts()`: autonomy mode, connected systems, the agent's permissions, actions and decision
    method, up to 20 findings with their arithmetic and lifecycle stage, its actions and outcomes, and verified savings
    ($0). No record ids, dates, evidence rows or notes are included.
  - the last 8 messages of the conversation, so follow-up questions work.
  - the question.

  Every field is cleaned before it is sent: dates and long numbers are replaced, names after a title ("Dr. …") or a
  cue ("my patient …") are replaced, and deid runs over all of it. `check_payload` then refuses anything that still
  looks like an identifier.

  The model must use only the facts for anything about the org, and must flag general knowledge (`about_records:
  false`). Chat shows a caption under each answer: "Answered from your records", "General knowledge, not from your
  records" or "From your records". Finding ids the model cites are kept only if they exist in the thread's scope. The
  model name and prompt version are stored with the answer and written to the audit.
- **Without the model** (or if the call fails or is refused), each question is matched to what it asks (problems,
  evidence, money, actions, needs, "who are you"). It is answered from stored findings, their sealed evidence and the
  adapter's record labels. Anything else gets a note that free-form questions need the model, plus the questions it
  can answer.
- **Limit:** a name typed with no cue (just "Alan Smith was denied") can get past the cleaning. The composer asks
  people to leave patient names and numbers out.
- **Streaming:** the answer is worked out and stored first, then sent as NDJSON (`question`, `delta`…, `done`).
- **Storage and access:**
  - `ops_chat_messages`: sealed bodies, RLS. A person's questions and the answers to them are visible only to that
    person; unprompted messages are visible to the whole org.
  - `ops_chat_reads` tracks unread messages.
  - Each question is audited (thread and intent, never its text).
  - Biller and above only.

## 7. Autonomous lifecycle (Discover → Investigate → Develop → Validate → Deploy → Execute → Learn)

### Architecture audit (before this change)

| Area | What existed | Used for the lifecycle |
|---|---|---|
| Background work | `main.py` startup loops; `billing_jobs` (persistent, leased, retried, idempotency keys); `agent_loop` task state machine with `move()` and transition tables | Same queue pattern → `ops_jobs`; same state-machine pattern → `engine.TRANSITIONS`; a new `_ops_engine` startup loop |
| Audit | `agent_loop.audit`, hash-chained, no patient data | Every stage change and action is audited as `ops_<event>` |
| Agent registry | `AgentTemplate` per adapter, "recommend only" | Templates become blueprints the engine develops into per-org `ops_agents` |
| Discovery | Rules → findings with evidence and impact arithmetic | Every live finding opens a case |
| Models | `agent_model.call` (the only door to an LLM: BAA, de-identification); `agent_eval` scorecards; **no ML runtime** (no numpy or sklearn) | No LLM is used. A pure-Python trainer and a promotion gate in `modeling.py` |
| Writes to systems | Connectors are read-only by design (`ingest` refuses other access); `agent_loop` sends to a clearinghouse only after human approval, test accounts only | A separate write channel (`execution.py`). Healthcare claim changes keep "a person approves" as an adapter ceiling |

### What runs

```
discover ─► investigate ─► develop ─► (train) ─► validate ─► deploy ─► execute ─► verify/learn
   │            │ observe mode rests here      │ fail → Requires Attention   │ outside policy → approval
   └ every 6 h per org (worker tick)           └ promotion gate             └ no write channel → blocked
```

| Module | Job |
|---|---|
| `jobs.py` | Persistent queue: one run per idempotency key, 5-minute lease, exponential backoff, `Defer` (paused), failure hook marks the case |
| `engine.py` | Stage machine plus one handler per step; people's operations (approve, decline, rollback, pause, "not a problem"); `tick()` scheduling; display stage |
| `development.py` | Generic agent spec: capabilities, systems read/written, reuse, approach (rules / ml / llm with reasons), validation criteria |
| `modeling.py` | Dataset from the adapter, deterministic 80/20 split, trainers, benchmark versus baseline and incumbent, promotion gate, versioned registry |
| `autonomy.py` | Org policy (mode, emergency stop, per-action grants and limits) and `decide()` |
| `execution.py` | Write channels (today: the sandbox for simulated connectors), before-images, rollback, offline dry runs |
| `workforce.py` | Read models for the feed, cases, agents and stats |

**Adapters add:** `actions()` (an `ActionType` with plan, permission, risk, reversibility, ceiling and outcome timing) and `datasets()` (a `DatasetSpec` with a baseline). The core names no industry; the import-guard test covers every new module.

### Boundaries agents can't cross

- **Policy:** written only by `autonomy.set_policy`, which refuses the engine's actors (`engine`, `system`, `agent`, …). It is exposed only through the admin API, and every change is audited.
- **Mode:** Observe = investigate only; Supervised = develop, validate and deploy, with external changes approved; Autonomous = run inside grants and limits.
- **Adapter ceiling:** `ceiling="supervised"` means a person approves every one. Healthcare claim changes use it, matching agent_loop's no-auto-submit rule.
- **Untested changes:** an external change that couldn't be dry-run on a copy of the records always needs approval.
- **Re-authorization:** checked again at execution time, against limits per day and dollars per action.
- **Emergency stop:** the org-level stop defers every execution. Per-agent pause is also available.
- **Automatic suspension:** after 2 failed or rolled-back changes in the agent's last 5. Only an admin can resume it.
- **Model promotion:** never without the gate (margin over the incumbent, no precision regression, at least 30 held-out records).

### Honest limits of this increment

- **The only write channel is the sandbox:** connectors marked `simulated` (the demo data). Real systems show "Blocked: no write integration" and the change is listed for a person to make. Each real write integration is a new connector class with its own credentials and tests. The engine doesn't change.
- **No real money is verified yet:** "Verified savings" stays $0 until a real payment or cost record shows the difference. Sandbox fixes are counted separately as "fixes verified in the records (simulated)", and their dollar value stays an estimate.
- **Trainers:** pure-Python logistic regression only. Open-weight fine-tuning is registered but unavailable until a GPU backend (`OPS_FINETUNE_BACKEND`) exists. On the synthetic data, the gate decides whether a candidate beats the rule; it may well not.
- **Internal actions are stored, not yet applied:** pre-send rules, feedback reports and watches are kept in the agent's rule set. Wiring pre-send rules into `precheck.py` for live claims is the next step. Until then those cases say "Monitoring", with what they're waiting for.
- **No cross-customer learning:** none. Everything is per org.

### Next increments

1. **Real write channels:** the clearinghouse corrected-claim path through `agent_loop` (approval kept), then REST write connectors.
2. **Apply internal rules:** installed pre-send rules screen new claims in `precheck.py`; outcomes come from the next 835.
3. **Outcome-based retraining:** with real labels, plus regression suites per model task.
4. **Opt-in, de-identified cross-tenant priors.**

## 8. How to try it

1. Sign in as an admin and open `/ops`.
2. Under **Integrations**, load the synthetic healthcare or aerospace demo. The worker discovers and investigates within 30 seconds (Observe mode is the default).
3. Under **Agents › Configure Permissions**, choose Supervised. Agents are developed, validated and deployed by themselves. Claim changes wait for approval in **Discovery** or **Chat**.
4. Approve one. It is applied to the simulated system, re-synced, verified and marked Resolved, with the full timeline under **View Activity**. An admin can roll it back.
5. Autonomous mode: grant an action (e.g. *Reopen work orders closed without inspection*) with limits, and validated changes inside those limits run without approval.

API: `GET /api/ops/overview`, `GET/POST /api/ops/connectors`, `POST /api/ops/connectors/{id}/sync`,
`POST /api/ops/webhook/{id}` (HMAC), `POST /api/ops/discover`, `GET /api/ops/findings`, `GET /api/ops/graph`,
`GET /api/ops/agents`, `POST /api/ops/demo/{industry}`. Lifecycle: `GET /api/ops/feed`, `GET /api/ops/cases/{id}`,
`GET /api/ops/workforce[/{id}]`, `POST /api/ops/workforce/{id}/{pause|resume}`, `POST /api/ops/actions/{id}/{approve|decline|rollback}`,
`POST /api/ops/findings/{id}/incorrect`, `GET/PUT /api/ops/policy`, `GET /api/ops/models`, `POST /api/ops/engine/run`.

## 9. The platform: Connect → Understand → Discover → Investigate → Engineer → Train → Validate → Deploy → Execute → Measure → Learn

### Audit before the rebuild

| Area | Found | Done |
|---|---|---|
| Intelligence graph | `W is not a function` on load: the minimap's local `W`/`H` constants shadowed the node-size helpers in `graph.js` | Renamed; every view mounts without errors |
| Navigation | 8 flat pages; Overview was a set of stat cards; Workflows was a Kanban of lifecycle stages | 11 pages in 5 sections plus a workspace switcher; Engineering owns engineering progress, Workflows shows the business process |
| Models | One trainer (logistic regression), selection by a single split, no data-quality checks, no inference, no drift; the demo had too few labelled rows to train honestly | `ml.py` + rebuilt `modeling.py` (below) |
| Workspaces | One policy per organization; pages mixed industries | Per-industry workspaces: every page and API takes `?ws=`; each workspace can set its own mode and emergency stop |
| Integrations | CSV form only | Catalog with supported vs planned connectors, schema and field-mapping view, sync history, Excel import |
| Discovery | A finding that grew (more records) stayed live beside its replacement once accepted | Discovery supersedes an accepted finding when a newer one for the same rule covers half or more of its records |

### Pages (`opsintel/page.py` shell, `static/ops/platform.js`, read models in `opsintel/platform.py`)

- **Command Center:** operational health, opportunity, verified impact, engineering sessions, models, agents, things that need a person, a live feed from the lifecycle log, and a relationship map (systems → processes → discoveries → models and rules → agents) built from stored rows. Solid lines are verified; dashed lines are inferred or recommended.
- **Discovery:** problems ranked by priority, computed as expected value × feasibility × risk factor. Every factor is shown. Lifecycle: Discovered → Investigating → Engineering → Validating → Deploying → Monitoring → Resolved. The investigation workspace shows:
  - root-cause hypotheses, marked verified, hypothesis or correlation
  - weekly trend of affected records
  - entity concentration
  - source records
  - intervention, prioritization and the investigation log
- **Engineering:** one session per case, plus one per model-engineering run. Ten steps, from problem through architecture (the alternatives with the one selected), implementation, training, tests, sandbox, policy and rollback. Implementation shows the actual detection-rule and action source code and the change set generated for this problem. The execution timeline comes from lifecycle events and background jobs.
- **Models:** a card per prediction task, the registry, and a workspace per model:
  - held-out metrics against the baseline
  - every candidate in its run
  - permutation feature importance and a reliability table
  - drift (PSI), versions, and a live "Try it" form that calls the inference endpoint
- **AI Workforce:** agents with their process, systems, tools, error rate, escalation rate and contribution (verified $0, estimated shown apart).
- **Intelligence:** the existing graph workspace, scoped to the workspace.
- **Workflows:** the business process reconstructed from record timestamps. Each step shows its department, cases, share of cases, median and p90 cycle time, issues, the bottleneck and decision points, with the exception path drawn separately. "With Althais interventions" overlays agents and models on the steps where they act. Measured changes say plainly when nothing can be measured yet.
- **Impact:** verified savings, revenue recovered, estimated opportunity, error reduction, operating cost (CPU time at the Cloud Run price) and net ROI. Also: weekly history, intervention-level attribution (none, observed in a SIMULATED system, attributed, or pending) and department breakdown. Labour hours are reported as not measured, because no time-tracking data is connected.
- **Integrations:** connected systems with schema, mapped/unmapped columns, cursor and sync history; catalog.
- **Governance:** per-workspace mode (or inherit), organization- and workspace-level emergency stop, action permissions with risk class and limits, model deployment requirements, roles and the audit log.
- **Ask Althais:** the chat. Its main thread ("Althais") also gets facts about models, engineering sessions, workflows and impact.

### Model engineering (`opsintel/ml.py`, `opsintel/modeling.py`)

- **Learners** (pure Python: no ML runtime is installed):
  - logistic regression
  - gradient-boosted trees (depth 2, log-loss)
  - a neural network (one hidden layer of 16 units)
  - Holt exponential smoothing for forecasts
  - robust-z anomaly detection
- **A run** (`ops_training_runs`) records each step:
  - dataset quality report: rows, positives, duplicates, missing values; too little data ends the run as `insufficient_data`
  - deterministic split: 20% test, the rest for development
  - each candidate scored by 4-fold cross-validation, threshold tuned on the out-of-fold scores, then refit
  - selection on the cross-validated score
  - one evaluation on the test set: precision, recall, F1, AUC, Brier, ECE, latency, cost, permutation importance
- **The gate:** a candidate is promoted only if, on 30+ held-out records:
  - it beats the incumbent or rule by 0.02 F1
  - it loses no more than 0.02 precision
  - it reaches precision 0.5 and F1 0.3

  Forecasts must cut MAE by 5%.
- **Registry:** every candidate is an `ops_models` row with sealed parameters (the artifact) and a training profile for drift.
- **Inference:** `POST /api/ops/models/{id}/predict`.
- **Scheduling:**
  - An agent's own task trains during its development step.
  - Every other dataset is a *model opportunity*: the engine trains it when the data has grown.
  - Admins can also press Train now.

### Demonstrations (SYNTHETIC data, labelled everywhere)

The demo loader adds history, `synthetic.HISTORY`: earlier visits and work orders with the same planted problems, plus patterns a single rule misses.

| Task | Result on the demo | Why |
|---|---|---|
| Healthcare: will this claim line be denied? | Promoted (≈ F1 0.99 vs 0.88–0.90 for the modifier-25 rule) | The model also learns the payer- and provider-specific denials (UNITED/99214, Medicare 87880 without QW) |
| Aerospace: will this work order raise an NCR? | Not promoted: precision under the 0.5 floor | Defects are noisy (at most 55% even in the worst part/station/shift); the run says more history or features are needed |
| Aerospace: cycle time per station | Promoted (MAE ≈ 2.8 h vs 3.9 h for the station average) | HEAT-TREAT-2 slows down over the history; smoothing follows it, the average can't |

### Needs credentials, infrastructure or data

- **Free-form Ask Althais:**
  - On real data, it needs `AI_PROVIDER=vertex` (BAA).
  - On synthetic-only workspaces, it needs `GROQ_API_KEY`.
- **Fine-tuning an open-weight language model:** a GPU training backend (`OPS_FINETUNE_BACKEND`). It is listed as unavailable and never selected.
- **Connectors:**
  - MySQL needs the `pymysql` driver.
  - SQL Server needs `pyodbc` with an ODBC driver.
  - FHIR R4 needs an Encounter/Claim/ExplanationOfBenefit mapping.
  - EMR, ERP, MES and QMS need vendor APIs.

  All are shown as planned.
- **Writing back to real systems:** only the sandbox channel to SIMULATED connectors exists. Real write integrations need per-system connectors and credentials.
- **Realized savings:** they need payment or cost records after an intervention.
- **Labour hours:** they need time-tracking data.
