"""
Chart-review eval set (step 2 of AI chart review): synthetic urgent care visit notes, every one made up. No real patient,
clinician or clinic: names, dates and numbers are invented, and each header says SYNTHETIC.

How the set is built (so it can't just reward one model's writing habits):
  * 35 "grid" notes written to a plan: visit type (new/established) x the level the note was written to support x a
    trap. Traps are the ways real coding goes wrong: time that supports more than the decision making, problems listed but
    not addressed, a bloated copied-forward exam on a simple visit, the clinic's own X-ray read, an independent historian,
    social determinants, services documented but not billed, an E/M billed with a minor procedure, heavy abbreviations.
  * 10 "clinician" notes to be added by a practising clinician (source="clinician"), written their own way.
  * 5 "borderline" notes where coders may reasonably disagree, added with the clinician notes.
  * A certified coder labels every note WITHOUT seeing `billed` or `intended` (evals/chart_review_packet.py builds the
    blind spreadsheet). The coder's label is the truth for the eval; `intended` is only the author's plan, used to check
    the set covers the grid.

Fields: id, source (grid | clinician | borderline), kind (new | est), billed (codes on the claim), intended (the E/M code
the author wrote the note to support, or "none" when no separate E/M is billable), trap, note.
"""

CASES = [
    {"id": "CR01", "source": "grid", "kind": "est", "billed": ["99213", "81003"], "intended": "99213", "trap": "match",
     "note": """SYNTHETIC — Patient: Marisol Testa, 28F. DOS 2026-10-02.
CC: burning with urination x 2 days.
HPI: Dysuria and frequency for 2 days. No fever, no flank pain, no vaginal discharge. Not pregnant (LMP 2 wks ago).
Exam: Afebrile. Abdomen soft, mild suprapubic tenderness, no CVA tenderness.
UA dip in clinic: + leukocyte esterase, + nitrites, trace blood.
A/P: Acute uncomplicated cystitis. Nitrofurantoin 100 mg BID x 5 days. Fluids. Return if fever or back pain."""},

    {"id": "CR02", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99214", "trap": "two_stable_chronic",
     "note": """SYNTHETIC — Patient: Dale Faux, 61M. DOS 2026-10-03.
Here for med refills; PCP retired. Hypertension and hyperlipidemia, both stable per patient, no chest pain, no headaches.
Reviewed lipid panel from Quest dated 9/20: LDL 96, HDL 44. Reviewed BMP same date: Cr 0.9, K 4.4.
BP 132/80, HR 72.
Assessment: 1) Essential hypertension, stable on amlodipine. 2) Hyperlipidemia, at goal on atorvastatin.
Plan: Continue amlodipine 10 mg daily and atorvastatin 40 mg daily, 90-day refills sent. Establish with new PCP."""},

    {"id": "CR03", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99212", "trap": "overcoded",
     "note": """SYNTHETIC — Patient: Jonah Placeholder, 24M. DOS 2026-10-03.
Runny nose and congestion x 3 days. No fever, no sore throat, mild cough.
Exam: Nasal mucosa boggy, clear rhinorrhea. Lungs clear.
Dx: Viral URI.
Plan: Rest, fluids, OTC saline spray and pseudoephedrine as needed. Expect improvement in 7-10 days."""},

    {"id": "CR04", "source": "grid", "kind": "est", "billed": ["99212"], "intended": "99212", "trap": "match",
     "note": """SYNTHETIC — Patient: Ava Sampleton, 35F. DOS 2026-10-04.
Itchy rash on both forearms after gardening 2 days ago. No fever, no facial swelling.
Exam: Linear vesicular streaks on bilateral forearms. No signs of infection.
Assessment: Contact dermatitis, likely poison ivy.
Plan: OTC hydrocortisone 1% cream BID, cool compresses, oral antihistamine OTC at night."""},

    {"id": "CR05", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99214", "trap": "time",
     "note": """SYNTHETIC — Patient: Ruben Mockley, 44M. DOS 2026-10-05.
Low back pain after lifting boxes at work yesterday. No numbness, no weakness, no bowel or bladder changes.
Exam: Paraspinal tenderness L4-5 bilaterally, negative straight leg raise, strength 5/5, reflexes symmetric.
Assessment: Acute lumbar strain without radiculopathy.
Plan: OTC ibuprofen 600 mg TID with food, heat, gentle walking. Long discussion of lifting mechanics, red-flag symptoms,
work restrictions and a graded return-to-work plan; note written for employer.
Total time on the date of the encounter, including counseling and documentation: 32 minutes."""},

    {"id": "CR06", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99213", "trap": "historian",
     "note": """SYNTHETIC — Patient: Leo Fakename, 4M. DOS 2026-10-06.
History from mother: right ear pain since last night, pulling at ear, low-grade temp 100.1 at home, eating and drinking well.
Exam: T 99.4 in clinic. Right TM bulging and erythematous with loss of landmarks. Left TM normal. Lungs clear.
Assessment: Acute otitis media, right.
Plan: Amoxicillin 90 mg/kg/day divided BID x 10 days. Acetaminophen as needed. Recheck if not better in 48-72 hours."""},

    {"id": "CR07", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99214", "trap": "unbilled_nebulizer",
     "note": """SYNTHETIC — Patient: Mia Notreal, 7F. DOS 2026-10-06.
Brought by father, who reports wheezing and cough for 2 days, worse at night. Known asthma, using albuterol inhaler 4x/day.
Exam: Diffuse expiratory wheezes, mild subcostal retractions, O2 sat 93% on room air.
DuoNeb nebulizer treatment given in clinic; after treatment wheezes decreased, O2 sat 97%.
Assessment: Asthma exacerbation, moderate.
Plan: Prednisolone 2 mg/kg daily x 5 days, continue albuterol every 4 hours x 48 hours, then as needed. Asthma action plan reviewed."""},

    {"id": "CR08", "source": "grid", "kind": "est", "billed": ["99214", "81003", "96372"], "intended": "99214", "trap": "unbilled_drug",
     "note": """SYNTHETIC — Patient: Grant Imaginary, 38M. DOS 2026-10-07.
Sudden severe left flank pain radiating to the groin since 5 am, nausea, no fever. No prior stones.
Exam: Afebrile, uncomfortable, left CVA tenderness. Abdomen soft, non-peritoneal.
UA dip: large blood, no leukocytes, no nitrites.
Assessment: Left flank pain with hematuria, suspected nephrolithiasis; uncertain, rule out other causes.
Ketorolac 30 mg IM given in clinic with relief.
Plan: CT abdomen/pelvis without contrast ordered (outpatient imaging today). Tamsulosin 0.4 mg daily and ondansetron 4 mg
ODT as needed prescribed. Strain urine. ED if fever, uncontrolled pain or vomiting."""},

    {"id": "CR09", "source": "grid", "kind": "est", "billed": ["99213", "73610"], "intended": "99213", "trap": "own_xray",
     "note": """SYNTHETIC — Patient: Priya Pretend, 19F. DOS 2026-10-08.
Rolled right ankle playing volleyball 2 hours ago. Able to bear weight with pain.
Exam: Swelling and tenderness over anterior talofibular ligament, no bony tenderness at malleoli posteriorly or base of 5th.
Right ankle X-ray, 3 views, done in clinic and read by me: no fracture, soft tissue swelling laterally.
Assessment: Right ankle sprain, grade I-II.
Plan: Ankle brace, RICE, OTC ibuprofen as needed, weight bearing as tolerated. Follow up if not improving in 1 week."""},

    {"id": "CR10", "source": "grid", "kind": "est", "billed": ["99214", "87880"], "intended": "99212", "trap": "overcoded",
     "note": """SYNTHETIC — Patient: Owen Dummy, 30M. DOS 2026-10-09.
Sore throat x 2 days with cough and runny nose. No fever.
Exam: Mild pharyngeal erythema, no exudate, no lymphadenopathy.
Rapid strep in clinic: negative.
Assessment: Viral pharyngitis, self-limited.
Plan: Warm salt-water gargles, OTC acetaminophen or ibuprofen, lozenges."""},

    {"id": "CR11", "source": "grid", "kind": "new", "billed": ["99204"], "intended": "99204", "trap": "match",
     "note": """SYNTHETIC — Patient: Hector Madeup, 45M, new patient. DOS 2026-10-10.
Redness and swelling of the left lower leg for 3 days, now with fever and chills since last night.
Exam: T 101.3, HR 104. 12 x 8 cm area of warm, tender erythema of the left shin, no fluctuance, no crepitus.
Borders marked with skin marker.
Assessment: Cellulitis of left lower leg with systemic symptoms (fever, tachycardia).
Plan: Cephalexin 500 mg QID and doxycycline 100 mg BID x 7 days. Recheck in 48 hours; ED if spreading past the marked line,
worsening fever, or confusion."""},

    {"id": "CR12", "source": "grid", "kind": "new", "billed": ["99203", "81003", "36415"], "intended": "99204", "trap": "unbilled_injection_and_hospitalization_decision",
     "note": """SYNTHETIC — Patient: Ruth Specimen, 70F, new patient. DOS 2026-10-11.
History mostly from daughter: 2 days of urinary frequency, today fever and new confusion, right flank pain.
Exam: T 101.8, HR 108, BP 118/70. Right CVA tenderness. Oriented to person only (baseline fully oriented per daughter).
UA dip: + leukocytes, + nitrites, moderate blood. Urine culture sent. CBC and BMP drawn by venipuncture and sent to lab.
Assessment: Acute pyelonephritis with systemic symptoms and acute confusion.
Ceftriaxone 1 g IM given in clinic.
Discussed ED transfer for admission given age and confusion; patient and daughter decline admission, daughter will stay
with her. Ciprofloxacin 500 mg BID x 7 days. Labs to be called tomorrow. Return to ED immediately if worse."""},

    {"id": "CR13", "source": "grid", "kind": "est", "billed": ["99214", "93000"], "intended": "99215", "trap": "high_ed_transfer",
     "note": """SYNTHETIC — Patient: Victor Phantom, 61M. DOS 2026-10-12.
Crushing substernal chest pain for 1 hour, radiating to left arm, diaphoretic.
ECG done in clinic: ST elevation in II, III, aVF.
Discussed with Dr. Lane Unreal, ED attending at County General, who accepts the patient.
Aspirin 324 mg chewed in clinic. EMS called for emergent transport to the ED for cardiac catheterization and admission.
Assessment: Acute inferior STEMI."""},

    {"id": "CR14", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99214", "trap": "match",
     "note": """SYNTHETIC — Patient: Norma Fictive, 67F. DOS 2026-10-12.
Known COPD, 4 days of increased dyspnea, cough now productive of green sputum. No chest pain. Using albuterol more often.
Exam: Scattered rhonchi and expiratory wheezes, O2 sat 92% (baseline 94%), no accessory muscle use.
Chest X-ray ordered at outside imaging center, to be read by radiology.
Assessment: COPD exacerbation.
Plan: Prednisone 40 mg daily x 5 days, azithromycin 500 mg day 1 then 250 mg days 2-5, continue albuterol. ED if worse."""},

    {"id": "CR15", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99212", "trap": "unaddressed_pmh",
     "note": """SYNTHETIC — Patient: Felix Notaperson, 58M. DOS 2026-10-13.
PMH: type 2 diabetes, CHF, CKD stage 3 — followed by PCP and cardiology, not addressed today.
CC: stuffy nose and mild cough x 4 days. No fever, no shortness of breath beyond baseline.
Exam: Clear rhinorrhea, lungs clear, no edema.
Assessment: Viral upper respiratory infection.
Plan: Saline rinses, OTC guaifenesin. Avoid decongestants given BP. Follow up with PCP as scheduled."""},

    {"id": "CR16", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99214", "trap": "two_stable_chronic",
     "note": """SYNTHETIC — Patient: Iris Simulated, 52F. DOS 2026-10-14.
Needs refills while between PCPs. Hypothyroidism, GERD and mild intermittent asthma, all stable.
Reviewed TSH from 9/28: 2.1.
Exam: Unremarkable. Lungs clear.
Assessment: 1) Hypothyroidism, stable. 2) GERD, controlled. 3) Mild intermittent asthma, controlled.
Plan: Refill levothyroxine 88 mcg daily, omeprazole 20 mg daily and albuterol HFA as needed."""},

    {"id": "CR17", "source": "grid", "kind": "est", "billed": ["99213", "12002"], "intended": "none", "trap": "em_with_minor_procedure",
     "note": """SYNTHETIC — Patient: Nate Invented, 26M. DOS 2026-10-15.
Cut left forearm on sheet metal 1 hour ago. Tetanus up to date (2023). No numbness.
Exam: 3.2 cm linear laceration of the left volar forearm, no tendon exposure, full strength and sensation distally.
Procedure: Lidocaine 1% local, irrigated, explored, closed with 6 simple interrupted 4-0 nylon sutures. Tolerated well.
Assessment: Simple laceration of the left forearm, 3.2 cm.
Plan: Wound care reviewed, suture removal in 10 days, return for signs of infection."""},

    {"id": "CR18", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99215", "trap": "time",
     "note": """SYNTHETIC — Patient: Tess Doesntexist, 33F. DOS 2026-10-16.
Follow-up of asthma after urgent care visit last week; now improved, finishing prednisone.
Exam: Lungs clear, O2 sat 98%.
Assessment: Asthma, improving after recent exacerbation.
Plan: Detailed asthma education: inhaler and spacer technique demonstrated and observed, written asthma action plan
created with the patient, trigger avoidance at home and work, when to go to the ED. Albuterol refilled.
I personally spent 42 minutes on this date in counseling, education and documentation."""},

    {"id": "CR19", "source": "grid", "kind": "est", "billed": ["99215"], "intended": "99213", "trap": "overcoded",
     "note": """SYNTHETIC — Patient: Carl Unreal, 40M. DOS 2026-10-17.
Out of albuterol inhaler; asthma well controlled, uses it about once a week. No recent exacerbations.
Exam: Lungs clear.
Assessment: Mild intermittent asthma, well controlled.
Plan: Albuterol HFA refilled."""},

    {"id": "CR20", "source": "grid", "kind": "new", "billed": ["99202"], "intended": "99202", "trap": "match",
     "note": """SYNTHETIC — Patient: Lucy Fakerson, 22F, new patient. DOS 2026-10-17.
Mosquito bites on legs from camping, itchy. No fever, no spreading redness.
Exam: Multiple small papules on lower legs, no warmth, no drainage.
Assessment: Insect bites.
Plan: OTC hydrocortisone cream and oral antihistamine as needed. Avoid scratching."""},

    {"id": "CR21", "source": "grid", "kind": "new", "billed": ["99204"], "intended": "99203", "trap": "overcoded",
     "note": """SYNTHETIC — Patient: Sam Nonesuch, 37M, new patient. DOS 2026-10-18.
Nasal congestion and facial pressure for 5 days, no fever.
Exam: Mild maxillary tenderness, purulent-appearing nasal discharge.
Assessment: Acute rhinosinusitis, likely viral.
Plan: Saline irrigation, OTC fluticasone nasal spray and acetaminophen. Antibiotics not indicated now; return if over
10 days or worsening after improving."""},

    {"id": "CR22", "source": "grid", "kind": "est", "billed": ["99213", "87804"], "intended": "99214", "trap": "unbilled_poc_test",
     "note": """SYNTHETIC — Patient: Bea Hypothetical, 29F. DOS 2026-10-19.
Fever 102.4, body aches, chills and cough since yesterday.
Exam: T 102.1, HR 102, lungs clear.
Rapid flu A/B in clinic: positive for influenza A. Rapid COVID antigen in clinic: negative.
Assessment: Influenza A with systemic symptoms.
Plan: Oseltamivir 75 mg BID x 5 days, fluids, OTC acetaminophen. Return if shortness of breath."""},

    {"id": "CR23", "source": "grid", "kind": "est", "billed": ["99215"], "intended": "99215", "trap": "match_high",
     "note": """SYNTHETIC — Patient: Eli Pseudonym, 21M. DOS 2026-10-20.
Periumbilical pain since last night, now right lower quadrant, nausea, anorexia, low-grade fever.
Exam: T 100.6. RLQ tenderness with guarding, positive Rovsing sign.
Assessment: Acute abdominal pain, concerning for acute appendicitis.
Discussed with Dr. Mo Invented, surgeon on call at County General, who requests ED evaluation now.
Plan: Sent to the ED for evaluation and likely surgery; nothing by mouth; patient's roommate driving him directly."""},

    {"id": "CR24", "source": "grid", "kind": "est", "billed": ["99213", "96372", "J0696"], "intended": "99213", "trap": "injection_billed_correctly",
     "note": """SYNTHETIC — Patient: Kai Testcase, 9M. DOS 2026-10-21.
Father reports ear pain continuing after 3 days of amoxicillin, still febrile at home.
Exam: T 100.9. Left TM bulging, purulent.
Assessment: Acute otitis media, left, not responding to amoxicillin.
Ceftriaxone 50 mg/kg IM given in clinic.
Plan: Recheck tomorrow for possible second dose. Acetaminophen for fever."""},

    {"id": "CR25", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99213", "trap": "match",
     "note": """SYNTHETIC — Patient: Zoe Mockup, 26F. DOS 2026-10-21.
Red right eye with yellow discharge since yesterday, eyelids stuck together this morning. No vision change, no pain.
Exam: Conjunctival injection right eye, mucopurulent discharge, visual acuity 20/20, cornea clear.
Assessment: Acute bacterial conjunctivitis, right eye.
Plan: Erythromycin ophthalmic ointment QID x 5 days. Hand hygiene. Return if vision changes or pain."""},

    {"id": "CR26", "source": "grid", "kind": "est", "billed": ["99214", "96372", "J1885"], "intended": "99214", "trap": "second_drug_unbilled",
     "note": """SYNTHETIC — Patient: June Notreal, 34F. DOS 2026-10-22.
Known migraines; typical migraine for 2 days not relieved by her usual sumatriptan, now with vomiting. Neuro baseline.
Exam: Photophobic, normal neuro exam, no meningismus.
Ketorolac 30 mg IM and promethazine 25 mg IM given in clinic; pain from 8/10 to 3/10 after 40 minutes.
Assessment: Migraine without aura, intractable episode, improved.
Plan: Rest in dark room, hydrate. Rimegepant 75 mg prescribed for next attacks. ED if worst headache or neuro change."""},

    {"id": "CR27", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99214", "trap": "unbilled_venipuncture",
     "note": """SYNTHETIC — Patient: Paul Nobody, 47M. DOS 2026-10-23.
Fatigue and 10 lb unintentional weight loss over 2 months, night sweats.
Exam: Thin, no lymphadenopathy, no hepatosplenomegaly.
Assessment: Fatigue with unintentional weight loss, cause undetermined.
Plan: Blood drawn in clinic for CBC with differential, CMP and TSH, sent to reference lab. Chest X-ray ordered at outside
imaging. Will call with results; establish with PCP for further workup."""},

    {"id": "CR28", "source": "grid", "kind": "est", "billed": ["99214", "82962", "36415"], "intended": "99214", "trap": "match",
     "note": """SYNTHETIC — Patient: Olga Fabricated, 56F. DOS 2026-10-24.
Type 2 diabetes, out of metformin for 2 weeks, thirst and frequent urination. No vomiting, no abdominal pain.
Fingerstick glucose in clinic: 412. BMP drawn and sent.
Exam: Alert, mucous membranes slightly dry, no Kussmaul breathing.
Assessment: Type 2 diabetes with hyperglycemia from missed medication.
Plan: Discussed ED evaluation for IV fluids and labs today; patient declines, prefers outpatient care, understands risks.
Restart metformin 500 mg BID and titrate. Results tomorrow. ED immediately if vomiting, confusion or abdominal pain."""},

    {"id": "CR29", "source": "grid", "kind": "est", "billed": ["99213", "87880"], "intended": "99213", "trap": "abbreviations",
     "note": """SYNTHETIC — Pt: Abe Fiction 31M. DOS 10/25/26.
pt c/o ST x3d, +fever 101 at home, -cough. no sick contacts.
PE: tonsils 2+ w/ exudate, +ant cerv LAD, no trismus, uvula midline.
RST neg, throat cx sent.
dx: pharyngitis, viral vs strep pending cx.
plan: supportive, OTC APAP/IBU, f/u cx result, will call if + and start abx."""},

    {"id": "CR30", "source": "grid", "kind": "new", "billed": ["99204"], "intended": "99205", "trap": "time",
     "note": """SYNTHETIC — Patient: Martin Imaginario, 62M, new patient. DOS 2026-10-26.
New to area. Right knee pain and swelling for 1 week after a fall, also asking about elevated home BP readings.
Exam: Right knee effusion, medial joint line tenderness, stable ligaments. BP 152/94.
Assessment: 1) Right knee effusion after fall, suspected meniscal injury. 2) Elevated blood pressure without diagnosis.
Plan: Knee immobilizer, OTC naproxen, orthopedic referral, MRI ordered. Home BP log for 2 weeks; PCP to follow.
Extensive counseling on knee injury, BP monitoring, NSAID risks and finding a PCP.
Total time spent on the day of the visit: 65 minutes."""},

    {"id": "CR31", "source": "grid", "kind": "est", "billed": ["99214"], "intended": "99212", "trap": "bloated_documentation",
     "note": """SYNTHETIC — Patient: Dina Facsimile, 41F. DOS 2026-10-27.
CC: itchy rash on wrist after new watch band.
ROS: Constitutional neg. Eyes neg. ENT neg. Cardiovascular neg. Respiratory neg. GI neg. GU neg. Musculoskeletal neg.
Skin: see HPI. Neuro neg. Psych neg. Endocrine neg. Heme/lymph neg. Allergic/immunologic neg.
Exam: General well appearing. HEENT normal. Neck supple. Heart RRR, no murmur. Lungs clear. Abdomen soft, non-tender.
Extremities no edema. Neuro grossly intact. Skin: well-demarcated erythematous patch on dorsal left wrist matching watch band.
Assessment: Allergic contact dermatitis (nickel).
Plan: Remove watch band, OTC hydrocortisone 1% BID x 7 days."""},

    {"id": "CR32", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99213", "trap": "independent_interpretation_alone",
     "note": """SYNTHETIC — Patient: Hugo Nonexistent, 15M. DOS 2026-10-28.
Mother present. Follow-up of right wrist buckle fracture treated at another hospital 3 weeks ago; brought disc of X-rays.
I personally reviewed the outside X-ray images: distal radius buckle fracture, no displacement.
Exam: Mild tenderness distal radius, full finger motion, neurovascularly intact.
Assessment: Healing buckle fracture of the right distal radius.
Plan: Continue removable splint 1 more week, OTC acetaminophen as needed, then gradual return to activity."""},

    {"id": "CR33", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99214", "trap": "sdoh",
     "note": """SYNTHETIC — Patient: Rosa Ejemplo, 59F. DOS 2026-10-29.
Headache and home BP readings 170s/100s. Stopped valsartan 1 month ago because she lost insurance and cannot afford it.
Exam: BP 168/102, neuro normal, no chest pain, no vision change.
Assessment: Hypertension, uncontrolled, due to inability to afford medication.
Plan: Changed to lisinopril 10 mg daily from the $4 generic list because cost limits options. Referred to the county
clinic and to the social worker for insurance enrollment. Recheck BP in 1 week."""},

    {"id": "CR34", "source": "grid", "kind": "est", "billed": ["99215", "94640", "J7620"], "intended": "99215", "trap": "match_high_neb_billed",
     "note": """SYNTHETIC — Patient: Wes Hypothesis, 27M. DOS 2026-10-30.
Severe asthma attack since this morning, speaking in short phrases.
Exam: O2 sat 89% on room air, diffuse wheezes, accessory muscle use.
DuoNeb nebulizer treatment x 3 given back to back; O2 sat 91%, still dyspneic.
Discussed with Dr. Ana Placeholder, ED physician at County General, who accepts transfer.
Assessment: Severe asthma exacerbation not responding to treatment.
Plan: EMS transport to the ED for continuous nebulizers and likely admission."""},

    {"id": "CR35", "source": "grid", "kind": "est", "billed": ["99213"], "intended": "99213", "trap": "match",
     "note": """SYNTHETIC — Patient: Tom Madeupname, 49M. DOS 2026-10-31.
Found an engorged deer tick on his thigh this morning after hiking in a high-risk area; attached about 48 hours.
Exam: Small erythematous papule at the bite site, no target rash.
Assessment: Tick bite, high-risk Lyme exposure.
Plan: Doxycycline 200 mg single dose given as a prescription. Watch for rash or fever over 30 days."""},
]


def by_id() -> dict:
    return {c["id"]: c for c in CASES}
