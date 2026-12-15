# The overnight MVP (Dec 15, 2026): what's built, how to try it, what's left

Branch `mvp`, five commits on top of main. Everything runs on made-up data; nothing sends anything to a payer or an EHR
on its own.

## 1. Trial and medicine eligibility: `/trials` (EMR › Trial eligibility)

- Pick a program on the left: 5 made-up trials, 2 medicine programs (an oral COVID antiviral screen, typical
  weight-medicine plan criteria). Against a made-up panel of 300 patients you see: may be eligible / needs review / not
  eligible, the **funnel** (patients left after each criterion: the feasibility view a sponsor asks for), which criterion
  rules most people out, and each patient's criterion-by-criterion result. **Export candidates (CSV)**: pseudonymous ids.
- **Add a ClinicalTrials.gov study**: type an NCT id (or paste the study's JSON). Ages, sex and the criteria lines that
  match a clear pattern (lab ranges, ages, diagnoses, pregnancy) become rules; the rest are "needs review". **Read the
  text criteria with AI** turns those into rules too, from the protocol text only (never a patient), each marked for
  checking.
- **Upload patients**: a de-identified CSV (columns listed in the dialog). Files with names, birth dates, addresses,
  phone numbers or MRNs are refused. Real data needs the BAA box.
- Decisions are rules, not a model: every "eligible" is a screening result a clinician confirms.

## 2. Autofill: `/autofill` (EMR › Autofill) and the extension (0.12.0)

- **Web forms**: reload the Claim Check extension (chrome://extensions › reload), open its side panel › **Autofill**.
  Try it on `/static/mock-emr/register.html`: pick a made-up patient, **Fill this page** (14 fields filled, outlined
  green; a field that already had something is left alone, amber). **Set up this page** shows every match; **Pick** +
  click a field fixes one; **Save setup** remembers where fields are on that site (never any values).
  It never presses Save, Submit or any button.
- **Excel**: upload a template you already use: a table (a header row) gets one row per patient; a form (labels with
  an empty cell beside them) gets the cells filled. Formatting and formulas are kept; nothing is stored.
- **Record sets**: upload any CSV/.xlsx of patients; columns are matched to fields and you can correct each match.

## 3. Task mining: `/observe` (Workflow observation) and Kevin's Observer extension

- The Workflow observation page, with **Load a made-up recording** (test-mode clinics), shows repeated workflows, hours
  a week, re-keying between systems (now linking to Autofill) and the process map. Checked end to end tonight.
- **Fixed in `extension-observe` (Kevin's extension)**: in healthcare mode it could send a patient's name (a clicked
  name on a schedule, a "Chart: Jane Doe" heading, /patients/jane-doe in a path). Healthcare mode is now an allowlist in
  the browser and again on the server: only interface words ("Save", "Denial worklist") and route words survive.
  Kevin should review this commit: it changes what his extension sends.
- There are still **two** trackers (`observer/` with its process maps, and Kevin's `extension-observe` feeding the
  Discovery Agent). For a pilot, pick one with Kevin. Mine has the process-map page and the Chromium leak suite; his
  feeds the Discovery Agent.

## 4. Pilot kit: `/pilot` (Settings › Pilot readiness) and `docs/PILOT.md`

- A live checklist per clinic: 17 required steps across paperwork, billing, the assessment, the extension, autofill
  and task mining, plus Althais's side. Each says who does it and links to where.
- `docs/PILOT.md`: choosing the two clinics, week 0 paperwork, weeks 1-6, the measures that say it worked.

## What only people can do (the pilot is blocked on these, not on code)

1. Two clinics to agree, and a **BAA signed** with each (Kevin + clinic owner).
2. Each observed staff member's **written consent**.
3. Each clinic's **clearinghouse files** (90 days of 835 + 837) or their clearinghouse login, entered by them.
4. The **AMA CPT license** before any CPT-coded report leaves the screen.
5. Confirm production's Gemini models are **GA, not preview** (Model Garden).
6. Agree with Kevin which observation extension the pilot uses.

## Not built (and not needed to start)

- Autofill for desktop (non-browser) EHRs, and reading values out of an EHR into Excel.
- A live EHR connection for trial panels (today: a de-identified CSV export).
- AI chart review on real notes (built and evaluated on synthetic notes; waits for a clinic's BAA and the coder's labels).
