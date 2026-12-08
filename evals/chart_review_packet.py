"""
The coder's labeling packet for the chart-review eval, and the import of their answers.

    python evals/chart_review_packet.py build  [-o chart_review_packet.xlsx]
    python evals/chart_review_packet.py import labeled.xlsx      writes evals/chart_review_labels.json

The packet is blind: the coder sees the note and whether the patient is new or established, never what was billed or
what the note was written to support. Cases are shuffled (fixed seed) so the set's order says nothing. The coder fills
the yellow columns. Missed services are worked out later by comparing the coder's documented procedures with the claim.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from typing import Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from chart_review_cases import CASES  # noqa: E402

LABELS_PATH = os.path.join(HERE, "chart_review_labels.json")
EM_CHOICES = ["99202", "99203", "99204", "99205", "99212", "99213", "99214", "99215", "No separate E/M"]
LEVEL_CHOICES = ["Straightforward", "Low", "Moderate", "High"]
BASIS_CHOICES = ["MDM", "Time"]
COLUMNS = [  # header, width, fill-in?
    ("Case", 8, False), ("Patient type", 13, False), ("Visit note", 90, False),
    ("Supported E/M code", 16, True), ("Problems", 15, True), ("Data", 15, True), ("Risk", 15, True),
    ("Level set by", 12, True), ("Billable services documented (codes, comma-separated)", 26, True), ("Comments", 30, True),
]


def order(seed: int = 20261208) -> List[dict]:
    cases = list(CASES)
    random.Random(seed).shuffle(cases)
    return cases


def build(path: str) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    font, bold = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
    fill = PatternFill("solid", start_color="FFF2CC")
    wb = Workbook()
    ins = wb.active
    ins.title = "Instructions"
    lines = [
        ("Chart review labeling: synthetic urgent care notes", True),
        ("Every note is made up. No real patient, clinician or clinic.", False),
        ("", False),
        ("For each note on the Notes tab, fill the yellow cells:", True),
        ("Supported E/M code: the office/outpatient E/M the documentation supports (2021+ AMA rules: MDM or total time, whichever is higher).", False),
        ("   Pick 'No separate E/M' when only a minor procedure was done and no separate problem was evaluated.", False),
        ("Problems / Data / Risk: your level for each MDM element (Straightforward, Low, Moderate, High).", False),
        ("Level set by: MDM or Time.", False),
        ("Billable services documented: codes for any procedure, injection, drug, nebulizer, venipuncture or point-of-care test the note", False),
        ("   documents, comma-separated (e.g. 96372, J1885). Leave blank if none. Don't include the E/M code.", False),
        ("Comments: anything a reviewer should know, especially when the documentation is ambiguous.", False),
        ("", False),
        ("You won't see what was billed: please code from the note alone.", True),
        ("", False),
        ("Example (not a real case):", True),
    ]
    for i, (t, b) in enumerate(lines, 1):
        ins.cell(row=i, column=1, value=t).font = bold if b else font
    ex_row = len(lines) + 1
    example = ["EX", "Established", "Sore throat x2d, fever 101... Rapid strep positive... Amoxicillin x10 days.", "99213",
               "Low", "Straightforward", "Moderate", "MDM", "87880", "Rx drug management; 1 test (billed separately)."]
    for j, ((h, _, _), v) in enumerate(zip(COLUMNS, example), 1):
        ins.cell(row=ex_row, column=j, value=h).font = bold
        c = ins.cell(row=ex_row + 1, column=j, value=v)
        c.font = font
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ins.column_dimensions["A"].width = 120

    ws = wb.create_sheet("Notes")
    for j, (h, w, fillin) in enumerate(COLUMNS, 1):
        c = ws.cell(row=1, column=j, value=h)
        c.font = bold
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if fillin:
            c.fill = fill
        ws.column_dimensions[c.column_letter].width = w
    ws.freeze_panes = "D2"
    dv_em = DataValidation(type="list", formula1='"' + ",".join(EM_CHOICES) + '"', allow_blank=True)
    dv_lv = DataValidation(type="list", formula1='"' + ",".join(LEVEL_CHOICES) + '"', allow_blank=True)
    dv_by = DataValidation(type="list", formula1='"' + ",".join(BASIS_CHOICES) + '"', allow_blank=True)
    for dv in (dv_em, dv_lv, dv_by):
        ws.add_data_validation(dv)
    cases = order()
    for i, case in enumerate(cases, 2):
        vals = [case["id"], "New" if case["kind"] == "new" else "Established", case["note"]]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=i, column=j, value=v)
            c.font = font
            c.alignment = Alignment(wrap_text=True, vertical="top")
        for j in range(4, len(COLUMNS) + 1):
            c = ws.cell(row=i, column=j)
            c.fill = fill
            c.font = font
            c.alignment = Alignment(wrap_text=True, vertical="top")
        dv_em.add(f"D{i}")
        dv_lv.add(f"E{i}:G{i}")
        dv_by.add(f"H{i}")
        ws.row_dimensions[i].height = min(400, 15 * (case["note"].count("\n") + 2 + len(case["note"]) // 110))
    wb.save(path)
    return path


def read_labels(path: str) -> Dict[str, dict]:
    """The coder's answers, checked. Raises ValueError listing every problem, so a bad sheet never half-imports."""
    from openpyxl import load_workbook
    ws = load_workbook(path, data_only=True)["Notes"]
    head = [str(c.value or "").strip() for c in ws[1]]
    if head[:len(COLUMNS)] != [h for h, _, _ in COLUMNS]:
        raise ValueError("This isn't the labeling packet (the Notes tab's columns don't match).")
    known = {c["id"] for c in CASES}
    out, errors = {}, []
    lv = {x.lower(): x.lower() for x in LEVEL_CHOICES}
    for row in ws.iter_rows(min_row=2, values_only=True):
        cid = str(row[0] or "").strip()
        if not cid:
            continue
        if cid not in known:
            errors.append(f"{cid}: not a case in the set")
            continue
        code = str(row[3] or "").strip()
        if not code:
            continue                                   # not labeled yet
        if code not in EM_CHOICES:
            errors.append(f"{cid}: '{code}' isn't one of {', '.join(EM_CHOICES)}")
            continue
        levels = {}
        for name, v in zip(("problems", "data", "risk"), row[4:7]):
            v = str(v or "").strip().lower()
            if v and v not in lv:
                errors.append(f"{cid}: {name} '{v}' isn't a level")
            levels[name] = lv.get(v, "")
        by = str(row[7] or "").strip().lower()
        services = sorted({s.strip().upper() for s in str(row[8] or "").replace(";", ",").split(",") if s.strip()})
        out[cid] = {"em": "none" if code == "No separate E/M" else code, **levels, "by": by if by in ("mdm", "time") else "",
                    "services": services, "comments": str(row[9] or "").strip()}
    if errors:
        raise ValueError("Fix these in the sheet and import again:\n  " + "\n  ".join(errors))
    return out


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("-o", "--out", default="chart_review_packet.xlsx")
    im = sub.add_parser("import")
    im.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(build(a.out))
        return 0
    labels = read_labels(a.path)
    with open(LABELS_PATH, "w") as f:
        json.dump({"labeled_by": "certified coder (CPC)", "cases": labels}, f, indent=1, sort_keys=True)
    print(f"{len(labels)} of {len(CASES)} cases labeled -> {LABELS_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
