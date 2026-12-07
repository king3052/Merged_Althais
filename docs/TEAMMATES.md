# AI teammates: how the bots fit together

Althais's "bots" are not a new engine. They are names over two engines that already exist, wired so a problem found by
one is fixed through the other and proven by the payer's next payment:

```
 the clinic's 837/835 files in Althais
        │  connector kind "althais" (opsintel/adapters/healthcare_althais.py): read-only, own clinic only, no patient identity
        ▼
 opsintel discovery ──► case ──► develop ──► validate ──► deploy        (Kevin's engine: opsintel/engine.py)
        │                                                   │
        │                                 claim change? ────┤ execution.CHANNELS: the review-queue channel
        │                                                   ▼ (opsintel/adapters/healthcare_claims.py)
        │                                agent_loop fix_claim tasks ──► proposals in Agent review
        │                                                   │  a biller approves EACH claim (nothing is sent without it)
        │                                                   ▼
        │                                agent_loop.submit: one idempotent send (sandbox / Claim.MD test account)
        │                                                   │
        │                                ERA from Claim.MD ─┤ agent_loop.payments_arrived (within the hour)
        │                                                   ▼
        │                                agent_loop.reconcile ──► HOOKS ──► the engine's action + case get what was PAID
        ▼
 Overview: "Your teammates" + "Needs a yes"; Chat: agents post progress; morning brief; extension cards
```

## The teammates (teammates.py)

| Teammate | What it is underneath | What a person does |
|---|---|---|
| **Denials** | agent_loop (corrected claims, resends, appeal letters from the chart) + the engine's corrected claims | Approve / edit / reject each in Agent review |
| **Pre-send** | the engine's `claim_precheck` agent: after a denial recurs, it installs a check; `precheck.py` and the extension apply it to new claims | Fix the claim before it goes out |
| **Follow-up** | the engine's `claim_follow_up` agent: claims sent 30+ days ago with no payer answer, oldest first | Check status / approve a resend |
| **Coding** | the engine's `documented_services_check` and `provider_coding_feedback` agents | Review |

Status comes from real rows: **Needs a yes** (something waits for a person), **Working** (work in flight), **Idle**, **Paused**.

## Rules that hold everywhere

- **No claim goes to a payer without a person's yes, claim by claim.** The engine only *prepares* corrected claims; the
  review-queue channel's `authorize` says so, and agent_loop refuses to send anything not approved.
- **Verified savings = what payers paid on the 835.** Estimates are never savings. A test-mode clinic's simulated payer
  answer is labelled SIMULATED everywhere and counted separately (`simulated_paid`), never as savings.
- **One clinic only.** The "althais" connector reads its own clinic's files; creating one for another clinic is refused,
  and the API always fills in the caller's clinic.
- **No patient data** in rows the engine stores, in the brief, in the needs-yes list or in extension cards: claim
  numbers, codes, payers, dates, dollars.
- **Learned checks stop when the agent is paused** (the emergency stop).
- **The morning brief** goes only to users of that clinic, once a day, counts and dollars only.

## Endpoints

| | |
|---|---|
| `POST /api/ops/connectors {"kind": "althais"}` | admin: connect this clinic's own files (Integrations → "Connect this clinic's claims and payments") |
| `GET /api/team` | the roster with statuses and counts |
| `GET /api/team/needs-yes` | everything waiting for a person, with where to decide it |
| `GET/PUT /api/team/brief`, `POST /api/team/brief/send` | the morning brief: preview, recipients (admin), send now (admin) |
| `POST /api/team/demo` | admin, **test-mode clinics only**: reset and load the teammates demo |
| `POST /api/extension/check` | now also returns `teammates`: cards for the claim on screen |

## Demo script (test-mode clinic; about 3 minutes)

1. **/ops → Overview → "Load teammates demo".** Four teammates appear with real statuses; "Needs a yes" lists the fixes
   waiting for a person. Say: *"Discovery read this clinic's own claim and payment files and found two problems."*
2. **Chat → Discovery.** *"99214 denied 4 times for reason 97"* and *"2 claims with no payer answer"*, each handed to a
   teammate, with the arithmetic behind the dollars.
3. **Chat → Pre-send claim check.** It validated, deployed, prepared 4 corrected claims *in Agent review*, and installed
   a pre-send check. Say: *"It prepared the fixes. It didn't send anything. A person approves every claim."*
4. **/agent-review.** Approve the four Aetna corrected claims (modifier 25 added; rules-checked). Then **"Simulate the
   payer's answer"** (test mode). Point at the ledger.
5. **Back to /ops.** The case is **Resolved: paid $560 on 4 of 4 corrected claims, verified on the payer's 835**,
   labelled SIMULATED. Say: *"In a real clinic that number comes from the payer's actual payment file, within the hour."*
6. **The extension** on a claim with 99214 + 12002 and no 25: the Pre-send card says this clinic's payers denied it
   before. *"The bot learned it from this clinic's denials and now catches it before it's sent."*

Never click "Send through Althais" on a real clinic in a demo. Don't call simulated dollars savings.

## What's honest to say

- Built and running end to end **on test data**: find → prepare → human yes → send (sandbox) → payer answer → proven.
- Not yet: real clinic data (needs a signed BAA), the Claim.MD test account (key not set), writing into an EHR (we
  don't: fixes go through the clearinghouse), computer use, learning by demonstration.
