import csv, random, sys
sys.path.insert(0, '.')
import trials as T
from fpdf import FPDF
pdf = FPDF(); pdf.set_auto_page_break(True, 18); pdf.add_page()
def para(t, size=10, bold=False, h=5):
    pdf.set_font("Helvetica", "B" if bold else "", size); pdf.multi_cell(0, h, t, new_x="LMARGIN", new_y="NEXT")
para("A Phase 3, Randomized, Double-Blind Study of EXM-401 Once Weekly Compared With Placebo in Adults With Type 2 Diabetes and Obesity", 14, True, 7)
para("Protocol EXM-401-302  |  Version 1.0  |  MADE-UP EXAMPLE FOR DEMONSTRATION: not a real study", 9)
pdf.ln(2); para("4. STUDY DESIGN", 11, True, 7)
para("Approximately 600 participants will be randomized 1:1 to EXM-401 or placebo for 52 weeks.")
pdf.ln(2); para("5. STUDY POPULATION", 11, True, 7); para("5.1 Inclusion Criteria", 10, True, 6)
para("Participants are eligible to be included in the study only if all of the following criteria apply:")
inc = ["Male or female participants aged 18 to 70 years, inclusive, at the time of signing informed consent.",
       "Diagnosed with type 2 diabetes mellitus at least 180 days before screening.",
       "HbA1c between 7.0% and 10.0% (both inclusive) at screening.",
       "Body mass index (BMI) >= 27.0 kg/m2 at screening.",
       "Stable treatment with metformin for at least 90 days before screening."]
exc = ["eGFR < 45 mL/min/1.73 m2 at screening.",
       "History of chronic or acute pancreatitis.",
       "Personal or family history of medullary thyroid carcinoma or multiple endocrine neoplasia syndrome type 2 (MEN2).",
       "Female participants who are pregnant, breastfeeding or intend to become pregnant during the study.",
       "Treatment with insulin within 90 days before screening.",
       "Use of any GLP-1 receptor agonist within 90 days before screening.",
       "ALT > 3 times the upper limit of normal at screening.",
       "Any condition which, in the opinion of the investigator, makes the participant unsuitable for the study."]
for i, t in enumerate(inc, 1): para(f"{i}. {t}")
para("5.2 Exclusion Criteria", 10, True, 6)
para("Participants are excluded from the study if any of the following criteria apply:")
for i, t in enumerate(exc, 1): para(f"{i}. {t}")
pdf.ln(2); para("6. STUDY INTERVENTION", 11, True, 7)
para("EXM-401 2 mg or matching placebo will be administered subcutaneously once weekly.")
pdf.output("static/demo/example-protocol.pdf")
pts = T.cohort(n=120, seed=21)
LOINC = {"a1c": ("Hemoglobin A1c", "4548-4", "%"), "egfr": ("eGFR (CKD-EPI 2021)", "98979-8", "mL/min/1.73m2"),
         "ldl": ("LDL Cholesterol", "13457-7", "mg/dL"), "alt": ("ALT (SGPT)", "1742-6", "U/L")}
yn = lambda v: {True: "Y", False: "N"}.get(v, "")
with open("static/demo/ehr-patients.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["MRN", "Patient Name", "DOB", "Sex", "BMI", "Systolic BP", "Pregnant", "Smoker"])
    for p in pts:
        w.writerow([p.display["mrn"], p.display["name"], p.display["dob"], p.sex, p.labs.get("bmi", ""), p.labs.get("sbp", ""),
                    yn(p.facts.get("pregnant")), yn(p.facts.get("smoker"))])
with open("static/demo/ehr-problems.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["MRN", "ICD10 Code", "Status"])
    for p in pts:
        for c in p.conditions: w.writerow([p.display["mrn"], c, "Active"])
with open("static/demo/ehr-medications.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["MRN", "Medication Name", "Status"])
    for p in pts:
        for m in p.meds: w.writerow([p.display["mrn"], m + " (as prescribed)", "Active"])
rng = random.Random(3)
with open("static/demo/quest-labs.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["Patient ID", "Test Name", "LOINC", "Result Value", "Units", "Collected Date"])
    for p in pts:
        for k, (nm, lc, u) in LOINC.items():
            if k in p.labs:
                w.writerow([p.display["mrn"], nm, lc, p.labs[k], u, f"2026-{rng.randint(6, 11):02d}-{rng.randint(1, 28):02d}"])
        if rng.random() < 0.4:
            w.writerow([p.display["mrn"], "Vitamin D, 25-Hydroxy", "1989-3", rng.randint(12, 60), "ng/mL", "2026-10-03"])
