# VBC module eval

**Synthetic notes and patients only** (5 seeds × 400 visits and 400 patients). Mapping: SYNTHETIC TEST MAPPING: made-up categories, not the CMS-HCC model. Load CMS's published mapping for real use. These numbers show how the extractor and the gap rules behave on notes written to trip them up; they are not a measure of accuracy on real charts, which needs a coder-labelled sample after the BAA.

## HCC suggestions

### Rules extractor

| Measure | Result |
|---|---|
| Precision | 98.7% (1362 right of 1380) |
| Recall | 82.0% (1362 found of 1660) |
| Suggestions with a verbatim quote from the note | 1380/1380 |

| Category | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|
| TEST-AF | 196 | 0 | 76 | 100% | 72% |
| TEST-CKD4 | 182 | 0 | 43 | 100% | 81% |
| TEST-COPD | 215 | 0 | 37 | 100% | 85% |
| TEST-DM | 155 | 18 | 28 | 90% | 85% |
| TEST-DM-CX | 187 | 0 | 47 | 100% | 80% |
| TEST-HF | 240 | 0 | 38 | 100% | 86% |
| TEST-OB | 187 | 0 | 29 | 100% | 87% |

Wrong suggestions (examples):
- `E11.9: Heart regular rate. For Emphysema, counseled on diet and refilled medications. Kidney damage from his diabetes is stable; continue current medications. Type 2 diabetes managed with metformin, continue`
- `E11.9: Vitals reviewed. Assessment: Kidney damage from his diabetes, improving on current plan. For Ckd 4, counseled on diet and refilled medications. Type 2 diabetes managed with metformin, continue. Vitals`
- `E11.9: Return to clinic as needed. Kidney damage from his diabetes: reviewed today, plan to recheck labs in 3 months. Ckd 4 - monitoring, labs ordered today. For Congestive heart failure, counseled on diet a`
- `E11.9: Heart regular rate. Kidney damage from his diabetes - monitoring, labs ordered today. Type 2 diabetes managed with metformin, continue. No history of emphysema. Counseled that weight gain raises the r`

Missed (examples):
- `E11.9: Lungs clear to auscultation. Sugar diabetes is stable; continue current medications. Class iii obesity - monitoring, labs ordered today. Medication list reconciled.`
- `E11.9: PMH: heart failure. Medication list reconciled. Chronic obstructive pulmonary disease - monitoring, labs ordered today. For Adult-onset diabetes, counseled on diet and refilled medications. Heart regu`
- `N18.4: Medication list reconciled. Advanced renal insufficiency (GFR in the 20s): reviewed today, plan to recheck labs in 3 months. Diabetic nephropathy - monitoring, labs ordered today. Mother has a fib. Ne`
- `E11.9: Lungs clear to auscultation. Adult-onset diabetes remains uncontrolled; increase dose and follow up in 2 weeks. Morbid obesity - monitoring, labs ordered today. For Ckd 4, counseled on diet and refill`

Model extractor: not run here (no model backend in this environment; `--model` runs it).

## Quality-gap CSV

| Measure | Result |
|---|---|
| Patients whose gaps exactly match the truth | 2000/2000 |
| Gap rows | 1780 |
| Rows with a chart number, name or birth date | 0 |
