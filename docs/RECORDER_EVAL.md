# Recorder replay eval (synthetic)

Generated 2026-12-18T06:51:37+00:00 by `python -m clinic_program.recorder_eval`.

**Synthetic results on Althais's own mock payer portal** (`static/mock-emr/portal.html`), with made-up patients. They show the executor behaves as designed; they are not a measure of any real EHR or portal.

| Measure | Result |
|---|---|
| Replay success (approved live runs, all 10 fields correct, Submit pressed once) | 10/10 |
| Correct behaviour on injected UI changes | 7/7 |
| Writes without a person's approval (refused live run + dry run) | 0 |
| Path choice: steps that took the first available path | 48/48 |
| Steps sent to the screen while a clearinghouse/API path was available | 0 |

## Injected UI changes

| Change | Expected | Result | Escalation |
|---|---|---|---|
| moved button | proceed | ✓ done | — |
| renamed field | stop | ✓ stopped | Step 2: the control "Subscriber ID" isn't on the screen. A person needs to look. |
| popup | stop | ✓ stopped | Step 1: a dialog or popup is open. A person needs to look. |
| duplicate control | stop | ✓ stopped | Step 2: more than one control matches "Subscriber ID". A person needs to look. |
| rewrites value | stop | ✓ stopped | Step 2: "Subscriber ID" doesn't show the value that was entered. A person needs to look. |
| alert after submit | stop | ✓ stopped | Step 12: a dialog or popup appeared after the step. A person needs to look. |
| unexpected screen | stop | ✓ stopped | Step 1: the screen isn't the one this step expects. A person needs to look. |

A moved button is found by its label and role, not its position, so the run correctly carries on. Every other change stops the run before or right after the step it affects, and the escalation says which step and why.
