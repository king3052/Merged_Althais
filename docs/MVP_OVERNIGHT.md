# The overnight MVP (Dec 15, 2026): what's built, how to try it, what's left

Branch `mvp` on top of main: the overnight commits, plus three from the day after the Amity meeting (trials v2,
Capture from this page, task-mining suggestions; sections marked **v2**). Everything runs on made-up data; nothing sends anything to a payer or an EHR
on its own.

**Where to try it:** pushing `mvp` deploys to **test.althais.com** (its own service and database; set up once with
`deploy/gcloud-test-setup.sh`, see `docs/TEST_SITE.md`). The live app only changes when `main` changes.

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

**v2 (the meeting's lead use case: read the sponsor's criteria, cross-reference all the clinic's data, rank patients):**
- **Upload a protocol**: a sponsor's protocol or synopsis as PDF, Word or text. It finds the Inclusion and Exclusion
  sections, joins wrapped lines, and turns each criterion into a rule or a "confirm at screening" item. Try it with
  `/static/demo/example-protocol.pdf` (a made-up protocol, EXM-401-302). Limits written relative to normal
  ("ALT > 3 x ULN") are kept as text, never guessed.
- **Several exports at once**: patients, problem list, medication list and lab results (e.g. a Quest file) as separate
  CSV/.xlsx files, joined on the patient id; the newest lab wins. It reports labs it couldn't match and patients without
  an age. Demo files are linked in the dialog (120 made-up patients).
- **Ranked**: every patient gets a match score (eligible 100; others by the share of rules met), sorted most to least
  likely, with **near misses** (one lab away) as their own tile, and for each patient what's missing from the record.
  Text-only criteria never decide anything: they're listed once as "to confirm at screening".
- **Names and MRNs** show only for real data with the BAA recorded (or made-up names in demo data). The CSV export for
  the clinic has rank, name, MRN; the **sponsor pre-screening log (.xlsx)** never has identifiers: counts, the funnel
  and one row per pre-screened patient by number.

## 2. Autofill: `/autofill` (EMR › Autofill) and the extension (0.12.0)

- **Web forms**: reload the Claim Check extension (chrome://extensions › reload), open its side panel › **Autofill**.
  Try it on `/static/mock-emr/register.html`: pick a made-up patient, **Fill this page** (14 fields filled, outlined
  green; a field that already had something is left alone, amber). **Set up this page** shows every match; **Pick** +
  click a field fixes one; **Save setup** remembers where fields are on that site (never any values).
  It never presses Save, Submit or any button.
- **Excel**: upload a template you already use: a table (a header row) gets one row per patient; a form (labels with
  an empty cell beside them) gets the cells filled. Formatting and formulas are kept; nothing is stored.
- **Record sets**: upload any CSV/.xlsx of patients; columns are matched to fields and you can correct each match.
- **v2, Capture from this page**: on a patient's chart in one system, press **Capture from this page**; the fields the
  setup knows (or matches by label) are read and saved as a record (encrypted, in "Captured from browser"; the same MRN
  is merged, not duplicated). Then open the other system and press **Fill this page**. Try it:
  `/static/mock-emr/patient.html` (a made-up chart) then `/static/mock-emr/portal.html` (a made-up payer portal whose
  labels are all different: Subscriber ID, Primary ICD-10, a date picker, an uppercase gender list): 10 fields filled,
  nothing submitted. Capturing is patient data, so it works only with the clinic's BAA recorded on Clinic Setup, or in
  test mode.
- **v2, What task mining saw being typed twice** (top of `/autofill`): from the clinic's recording, each kind of field
  typed into more than one system in the same task, how often a week, in which tasks, which autofill fields it becomes,
  and which sites still need **Set up this page** (orange). This is the meeting's "calibrate for 2-3 weeks, then
  auto-populate" loop: mining finds the re-typing, autofill removes it.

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

- Autofill for desktop (non-browser) EHRs. (Web EHRs and portals: done, including reading values out with Capture.)
- A live EHR connection for trial panels (today: the clinic's exports, uploaded).
- Trial matching on notes (free text). Today it uses structured fields: diagnoses, medications, labs, age, sex.
- Denial appeals that go out without a person approving them. Not planned: every payer action needs a person's OK
  (that's the rule the product is built on, and what the meeting's "staff don't touch denials" has to mean in practice:
  staff only approve).
- Tuning MedGemma on clinic data. Not planned: no training on patient data. Prompting and rules on top of a BAA-covered
  model instead.
- AI chart review on real notes (built and evaluated on synthetic notes; waits for a clinic's BAA and the coder's labels).
