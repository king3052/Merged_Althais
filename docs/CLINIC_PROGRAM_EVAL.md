# Clinic program eval (synthetic)

Generated 2026-12-19T15:30:50Z by `python -m clinic_program.evaluate` (10 seeds per scenario).

**These are synthetic results.** The clinics, staff, claims and payers are made up, and the problems were built in on purpose. They show the detectors find what was injected and stay quiet on a clean clinic. They are **not** real-world accuracy: real clinics mix tasks, have partial data and payers that don't behave like a generator.

## Strong problems (as built in synthetic.py)

| Problem | Finding type | Detected | Dispatched correctly | Expected dispatch | Median estimate error |
|---|---|---|---|---|---|
| slow_biller | `slow_task` | 10/10 | 10/10 | engineering | 1.0% |
| rework_loop | `rework_loop` | 10/10 | 10/10 | engineering | 2.9% |
| slow_handoff | `slow_handoff` | 10/10 | 10/10 | engineering | n/a (no dollar/hour truth) |
| aetna_bundle | `denial_pattern` | 10/10 | 10/10 | denials | 0.8% |
| uhc_shift | `payer_shift` | 10/10 | 10/10 | pre_send | n/a (no dollar/hour truth) |
| missed_drug | `missed_charges` | 10/10 | 10/10 | denials | n/a (no dollar/hour truth) |
| bcbs_underpaid | `underpayment` | 10/10 | 10/10 | appeals | 0.5% |

False positives: **0** across 10 runs.

## Subtle problems (weaker versions)

| Problem | Finding type | Detected | Dispatched correctly | Expected dispatch | Median estimate error |
|---|---|---|---|---|---|
| slow_biller | `slow_task` | 10/10 | 10/10 | engineering | 2.9% |
| rework_loop | `rework_loop` | 10/10 | 10/10 | engineering | 6.8% |
| slow_handoff | `slow_handoff` | 10/10 | 10/10 | engineering | n/a (no dollar/hour truth) |
| aetna_bundle | `denial_pattern` | 9/10 | 9/10 | denials | 0.2% |
| uhc_shift | `payer_shift` | 6/10 | 6/10 | pre_send | n/a (no dollar/hour truth) |
| missed_drug | `missed_charges` | 10/10 | 10/10 | denials | n/a (no dollar/hour truth) |
| bcbs_underpaid | `underpayment` | 10/10 | 10/10 | appeals | 0.4% |

False positives: **0** across 10 runs.

## Clean clinic (nothing injected)

False positives: **0** across 10 runs (every problem finding on a clean clinic counts as one).

## Automation candidates

Opportunities, not problems: a clean clinic still has routine work worth handing to an agent, so they aren't false positives. The check is that the non-routine task built in (working denials: the same screens, a different back-and-forth every run) is never offered.

| Scenario | Candidates per run | Non-routine task offered |
|---|---|---|
| strong | 3.5 | 0 |
| subtle | 4.0 | 0 |
| clean | 4.0 | 0 |

## How to read this

- **Detected** means a finding with the exact key (payer + code + modifiers, the task, the handoff) of the injected problem.
- **Secondary findings** an injected problem legitimately causes (AETNA's missing modifier 25 is also a coding risk and a set of fixable denials) are not counted as false positives; anything else is.
- **Dispatch** uses default registry statuses: the denials agent is `approval_required` (it scores 50/50 on `agent_eval.py`); appeals, pre-send, coding feedback and Autofill start in `shadow` until their evals pass; workflow problems have no agent and become engineering cases.
- **Estimate error** compares the finding's monthly hours or dollars with the number the problem was built with (e.g. 18 extra minutes x 4 charge entries a day x 21.7 working days for the slow biller).
