"""The chart-review eval set (evals/chart_review_cases.py) and the coder's packet (evals/chart_review_packet.py)."""
import os
import re
import sys
from collections import Counter

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "evals"))
import chart_review_cases as crc      # noqa: E402
import chart_review_packet as pk     # noqa: E402
import em_engine as em               # noqa: E402


def test_every_case_is_synthetic_and_well_formed():
    ids = [c["id"] for c in crc.CASES]
    assert len(ids) == len(set(ids)) == 35
    for c in crc.CASES:
        assert c["note"].startswith("SYNTHETIC"), c["id"]
        assert c["kind"] in ("new", "est") and c["source"] in ("grid", "clinician", "borderline")
        if c["intended"] != "none":
            kind, _ = em.LEVEL_OF[c["intended"]]
            assert kind == c["kind"], c["id"]
        assert any(b in em.LEVEL_OF for b in c["billed"]), c["id"]
        # nothing that looks like a real identifier
        assert not re.search(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{10}\b|@|\(\d{3}\)", c["note"]), c["id"]


def test_the_grid_covers_both_directions_and_the_traps():
    def direction(c):
        if c["intended"] == "none":
            return "no_em"
        billed = next(b for b in c["billed"] if b in em.LEVEL_OF)
        d = em.LEVELS.index(em.LEVEL_OF[c["intended"]][1]) - em.LEVELS.index(em.LEVEL_OF[billed][1])
        return "under" if d > 0 else "over" if d < 0 else "match"
    dirs = Counter(direction(c) for c in crc.CASES)
    assert dirs["under"] >= 8 and dirs["over"] >= 5 and dirs["match"] >= 15 and dirs["no_em"] >= 1
    traps = {c["trap"] for c in crc.CASES}
    for t in ("time", "two_stable_chronic", "unaddressed_pmh", "own_xray", "historian", "sdoh", "bloated_documentation",
              "em_with_minor_procedure", "abbreviations", "unbilled_nebulizer", "unbilled_venipuncture", "injection_billed_correctly"):
        assert t in traps, t
    levels = Counter(em.LEVEL_OF[c["intended"]][1] for c in crc.CASES if c["intended"] != "none")
    assert all(levels[l] >= 4 for l in em.LEVELS)
    assert sum(1 for c in crc.CASES if c["kind"] == "new") >= 5


def test_packet_is_blind_and_round_trips(tmp_path):
    from openpyxl import load_workbook
    path = pk.build(str(tmp_path / "packet.xlsx"))
    wb = load_workbook(path)
    ws = wb["Notes"]
    text = "\n".join(str(c.value or "") for row in ws.iter_rows() for c in row)
    for c in crc.CASES:                                     # never the trap names or the intended level
        if "_" in c["trap"]:
            assert c["trap"] not in text
    assert "intended" not in text.lower() and "99214" not in "\n".join(str(r[2].value or "") for r in ws.iter_rows(min_row=2))
    assert [r[0].value for r in ws.iter_rows(min_row=2)] != [c["id"] for c in crc.CASES]     # shuffled
    assert ws.max_row == 36
    # a coder fills two rows
    rows = {ws.cell(row=i, column=1).value: i for i in range(2, 37)}
    for cid, vals in (("CR02", ["99214", "Moderate", "Low", "Moderate", "MDM", "", ""]),
                      ("CR07", ["99214", "Moderate", "Low", "Moderate", "MDM", "94640, j7620", "neb given"])):
        for j, v in enumerate(vals, 4):
            ws.cell(row=rows[cid], column=j, value=v or None)
    wb.save(path)
    labels = pk.read_labels(path)
    assert set(labels) == {"CR02", "CR07"}
    assert labels["CR07"]["services"] == ["94640", "J7620"] and labels["CR02"]["data"] == "low" and labels["CR02"]["by"] == "mdm"
    ws.cell(row=rows["CR03"], column=4, value="99299")
    wb.save(path)
    with pytest.raises(ValueError, match="CR03"):
        pk.read_labels(path)


def test_deid_takes_the_made_up_names_out():
    import deid
    for c in crc.CASES:
        name = re.search(r"(?:Patient|Pt): ([A-Z][a-z]+ [A-Z][a-z]+)", c["note"]).group(1)
        scrubbed = deid.scrubber(c["note"]).scrub(c["note"])
        assert name.split()[1] not in scrubbed, (c["id"], scrubbed[:120])


def test_deid_header_names_with_age_apostrophes_and_hyphens():
    import deid
    for text, name in (("Patient: Jane Doe, 45F", "Doe"), ("Pt: Abe Fiction 31M. visit", "Fiction"),
                       ("Patient name: O'Brien, Sean (MRN 1234)\nO'Brien reports pain", "O'Brien"),
                       ("Patient: Ana Smith-Jones\nSmith-Jones and Jones family history", "Jones")):
        out = deid.scrubber(text).scrub(text)
        assert name not in out, out
