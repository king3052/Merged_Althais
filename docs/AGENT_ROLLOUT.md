# Rolling the agents out to a real clinic

Code: `agent_rollout.py`. Your page: `/admin/agents`. The clinic's page: Agent review.

| Stage | What the clinic can do | To move up (every check must pass) |
|---|---|---|
| **Shadow** (every real clinic starts here) | Review proposals. Nothing leaves Althais. | Signed BAA on file; 837 and 835 files loaded; the agent scores 95% on its test set; 10 proposals decided, 90% approved unchanged; audit log intact |
| **Pilot** | Send up to 10 approved fixes a day | 10 payer answers, 70% paid; nothing left ready for more than 3 days; audit log intact |
| **Live** | Up to 100 a day | |

Only an Althais admin moves a clinic up. Moving down is always allowed.

## Starting a clinic

1. Sign the BAA. The clinic's admin records it at **Clinic setup**. Until then Agent review refuses files.
2. In Clinic setup, enter the appeal windows for its main payers. Deadlines are estimates until then.
3. The biller uploads 90 days of 837 and 835 files on **Agent review**.
4. **Read the first proposals yourself before the clinic does.** Real payer files haven't been through the parser yet.
5. The biller works the queue. When every check is green on `/admin/agents`, move the clinic to pilot.

## How a fix leaves

Approve (with a tick that the visit note supports any coding change) -> **Ready to send**, with the exact steps and the 837 file -> the clinic sends it from its own system and clicks **I sent it** -> the next 835 shows whether it was paid.

An approved fix is never counted as sent until the clinic says so. If its system gave the corrected claim a new number, the biller enters it, so the payment still matches.

## Stopping

**Pause the agents** (clinic admin, on Agent review) or **Pause** (Althais, on `/admin/agents`) stops new proposals, dispatches, hand-offs and EHR work at once. Payments are still matched to fixes already sent. Only Althais can lift a pause Althais made.

## Not covered yet

- Althais doesn't send real claims itself: that needs a Claim.MD production account and the clinic's enrollment.
- Agents that type into an EHR run on test systems only. A real EHR needs the vendor's written permission.
- The thresholds are starting points, set in `agent_rollout.py` (`CAP`, `MIN_*`).
- The Lost Money page accepts uploads without checking for a recorded BAA; Agent review checks.
