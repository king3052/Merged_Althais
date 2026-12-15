# Two-clinic pilot

What it takes to put Althais into two real independent clinics, who does each step, and how we'll know it worked. The
live checklist for each clinic is **Settings › Pilot readiness** (`/pilot`), which reads the real state of every step.

## What the pilot uses

| Piece | What the clinic sees | Data it needs |
|---|---|---|
| Revenue Assessment | Verified dollars still recoverable, why claims get denied, estimated staff time | 90 days of 835 + 837 files |
| Billing employee | Fixes and appeals drafted for review; a person approves each before anything goes to a payer | Claim and payment files (clearinghouse) |
| Task mining | Where the billing team's hours go, repeated workflows, re-keying between systems | The Observer extension on consenting staff's browsers |
| Autofill | A patient's details filled into the EHR, payer portals and Excel templates | A spreadsheet of patients, or the EHR's own export |
| Trial and medicine eligibility | Which patients may qualify for a study or a medicine program | A de-identified panel export (optional in the pilot) |

## Choosing the two clinics

- Independent urgent care or primary care, 2 to 10 providers, a web-based EHR (the extensions only work in a browser).
- A biller or office manager who will spend 30 minutes a week with us and answer "is this right?".
- Their clearinghouse can give us 835 and 837 files (Claim.MD, Availity, Office Ally, or their EHR's built-in one).
- Someone who can sign a BAA in the first week.
- Rohith's network (Midland Health and the clinics around it) is the obvious first place to ask.

## Before day one (week 0): paperwork, only people can do this

| Step | Who |
|---|---|
| BAA between the clinic and Althais, signed | Clinic owner + Kevin |
| Pilot agreement: free during the pilot, then a share of verified recovered revenue; either side can stop | Kevin |
| Observation consent form signed by each staff member who'll be observed (task mining is opt-in per person) | Clinic office manager |
| The clinic's clearinghouse login or a file export, set up by the clinic (we never type their passwords) | Clinic biller |
| Althais switches the clinic out of test mode once the BAA is recorded | Althais |
| Google Cloud BAA in place (accepted Nov 11, 2026) and production AI models GA, not preview | Althais (done / check) |
| Clearinghouse test account key set (CLAIMMD_TEST_ACCOUNT_KEY) | Althais (done) |
| AMA CPT license signed before any CPT-coded report leaves the screen (PDF, share link with codes, export) | Althais |

## Week 1: the assessment and installs

1. Clinic admin creates accounts for the biller and the front desk (Team), each turns on two-step login.
2. Upload 90 days of 835 + 837 files, build the Revenue Assessment, walk the clinic through it (30 min call).
3. Install the Claim Check extension on the billing and front-desk browsers, press Connect This Browser.
4. Install the Observer extension on each consenting person's browser; list the billing sites on Workflow observation;
   leave healthcare mode on (it keeps only interface words: no patient names, ever).

## Weeks 2 to 6: the work

- **Billing employee** works Section A of the assessment: drafts fixes and appeals; the biller approves each one in
  Agent review before it goes out. Recovered dollars count only when a payer's 835 shows the payment.
- **Autofill**: set up the EHR's registration screen and the payer portal the clinic uses most; load the clinic's patient
  spreadsheet; the front desk uses Fill this page for new patients.
- **Task mining**: after a week of recording, review the repeated workflows with the people who do them ("Matches how I
  work"), then hand the confirmed ones to an Althais teammate.
- **Weekly report** (Mondays): claims fixed, dollars recovered (verified), denial-rate trend, hours of work taken over.

## How we'll know it worked

| Measure | Source | Target for a pilot |
|---|---|---|
| Verified recovered dollars | 835 payments matched to our fixes (ledger) | More than the pilot's cost to us; a number the clinic agrees with |
| Denial rate, before vs. after | 835 files | Down, on the clinic's own payers |
| Approval rate of drafted fixes | Agent review | Above 80% approved without edits |
| Staff hours taken over | Task mining: the same workflow's hours, before vs. after | A measurable drop on at least one workflow |
| Autofill use | Audit log (counts only) | Used on most new-patient registrations |
| Would they pay a share of recovered revenue | Ask, week 6 | Yes from at least one clinic |

## Things that can stop a pilot, and what we do

- **No BAA**: nothing real is uploaded. Show the made-up demo only.
- **Desktop (non-web) EHR**: the extensions can't see it. Assessment and billing still work from files; task mining and
  autofill wait for a desktop version.
- **A staff member doesn't consent to observation**: they're never observed; the workflow numbers say how many people
  they cover.
- **Something looks wrong in an approved fix**: the person who approves is the safeguard; we look at every rejected draft
  and fix the rule or prompt that made it.

## What isn't built yet (and isn't needed for the pilot)

- Autofill for desktop EHRs and reading values *out* of an EHR into Excel (today: records come from a spreadsheet).
- Live connection to the clinic's EHR for patient panels (today: a de-identified CSV export).
- AI chart review (E/M from notes) on real notes: built and evaluated on synthetic notes; turns on per clinic after its
  BAA, once a certified coder's labels show it's accurate enough.
