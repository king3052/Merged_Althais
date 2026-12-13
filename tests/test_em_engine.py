"""em_engine.py: facts in, the E/M level by rule out, in both directions, with every fact quoted from the note.
No model here: these facts are written by hand, the way the extraction step must produce them."""
import em_engine as em

STREP = """SUBJECTIVE: 32F with sore throat and fever to 101.2 for 2 days. No cough.
OBJECTIVE: T 100.9. Tonsillar exudates, tender anterior cervical nodes. Rapid strep antigen performed in clinic: positive.
ASSESSMENT: Streptococcal pharyngitis.
PLAN: Amoxicillin 500 mg twice daily for 10 days. Return if worse."""
STREP_FACTS = {
    "problems": [{"text": "strep pharyngitis", "type": "acute_uncomplicated", "addressed": True, "quote": "ASSESSMENT: Streptococcal pharyngitis."}],
    "tests": [{"name": "rapid strep", "action": "ordered", "read_billed_here": False, "quote": "Rapid strep antigen performed in clinic: positive"}],
    "external_notes": [], "independent_historian": None, "independent_interpretation": [], "discussion_with_external": None,
    "risk": [{"type": "rx_drug_management", "detail": "amoxicillin", "quote": "Amoxicillin 500 mg twice daily for 10 days"}],
    "total_minutes": None, "procedures": [{"type": "poc_test", "what": "rapid strep", "quote": "Rapid strep antigen performed in clinic"}],
}

CHRONIC = """58M here for follow-up of hypertension and type 2 diabetes. Both stable on current meds.
Reviewed A1c from last week: 6.9. Reviewed BMP: creatinine 1.0, K 4.2.
BP 128/78. Plan: continue lisinopril 20 mg daily and metformin 1000 mg twice daily; refills sent. Recheck in 3 months."""
CHRONIC_FACTS = {
    "problems": [{"text": "hypertension", "type": "stable_chronic", "addressed": True, "quote": "follow-up of hypertension"},
                 {"text": "type 2 diabetes", "type": "stable_chronic", "addressed": True, "quote": "type 2 diabetes. Both stable on current meds"}],
    "tests": [{"name": "A1c", "action": "reviewed", "read_billed_here": False, "quote": "Reviewed A1c from last week: 6.9"},
              {"name": "BMP", "action": "reviewed", "read_billed_here": False, "quote": "Reviewed BMP: creatinine 1.0, K 4.2"}],
    "external_notes": [], "independent_historian": None, "independent_interpretation": [], "discussion_with_external": None,
    "risk": [{"type": "rx_drug_management", "detail": "lisinopril, metformin refills", "quote": "continue lisinopril 20 mg daily and metformin 1000 mg twice daily; refills sent"}],
    "total_minutes": None, "procedures": [],
}

COLD = """24M with runny nose and congestion for 3 days, no fever. Lungs clear. Viral URI. Rest, fluids, OTC pseudoephedrine as needed."""
COLD_FACTS = {
    "problems": [{"text": "viral URI", "type": "self_limited_minor", "addressed": True, "quote": "Viral URI"}],
    "tests": [], "external_notes": [], "independent_historian": None, "independent_interpretation": [], "discussion_with_external": None,
    "risk": [{"type": "otc_drug", "detail": "pseudoephedrine", "quote": "OTC pseudoephedrine as needed"}], "total_minutes": None, "procedures": [],
}

CHEST = """61M with crushing substernal chest pain for 1 hour, diaphoretic. ECG obtained and reviewed: ST elevation in II, III, aVF.
Discussed with Dr. Ramos, ED attending at Mercy, who accepts transfer. Aspirin 324 mg given. Called EMS for transport to the ED for admission."""
CHEST_FACTS = {
    "problems": [{"text": "possible STEMI", "type": "threat_to_life_or_function", "addressed": True, "quote": "crushing substernal chest pain for 1 hour, diaphoretic"}],
    "tests": [{"name": "ECG", "action": "reviewed", "read_billed_here": False, "quote": "ECG obtained and reviewed"}],
    "external_notes": [], "independent_historian": None,
    "independent_interpretation": [{"test": "ECG", "billed_by_this_clinic": False, "quote": "ST elevation in II, III, aVF"}],
    "discussion_with_external": {"with": "ED attending", "quote": "Discussed with Dr. Ramos, ED attending at Mercy"},
    "risk": [{"type": "hospitalization_decision", "detail": "transfer for admission", "quote": "transport to the ED for admission"}],
    "total_minutes": None, "procedures": [],
}

ASTHMA = """7M brought by mother, who reports wheezing and cough for 2 days, worse at night; known asthma, using albuterol inhaler 4x/day.
Exam: diffuse expiratory wheezes, O2 sat 94%. DuoNeb nebulizer treatment given in clinic, improved to 97%.
Assessment: asthma exacerbation. Plan: prednisolone 1 mg/kg daily for 5 days, continue albuterol. Total time 42 minutes."""
ASTHMA_FACTS = {
    "problems": [{"text": "asthma exacerbation", "type": "chronic_with_exacerbation", "addressed": True, "quote": "Assessment: asthma exacerbation"}],
    "tests": [], "external_notes": [],
    "independent_historian": {"who": "mother", "quote": "brought by mother, who reports wheezing"},
    "independent_interpretation": [], "discussion_with_external": None,
    "risk": [{"type": "rx_drug_management", "detail": "prednisolone", "quote": "prednisolone 1 mg/kg daily for 5 days"}],
    "total_minutes": {"minutes": 42, "quote": "Total time 42 minutes"},
    "procedures": [{"type": "nebulizer", "what": "DuoNeb nebulizer treatment", "quote": "DuoNeb nebulizer treatment given in clinic"}],
}


def test_strep_supports_99213_as_billed():
    r = em.compare(STREP_FACTS, "99213", STREP)
    assert r.direction == "match" and r.mdm["level"] == "low" and r.supported == "99213"
    assert r.mdm["risk"]["level"] == "moderate" and r.mdm["data"]["level"] == "straightforward"


def test_two_stable_chronic_with_labs_and_refills_is_moderate_so_99213_is_undercoded():
    r = em.compare(CHRONIC_FACTS, "99213", CHRONIC)
    assert r.mdm["problems"]["level"] == "moderate" and r.mdm["data"]["level"] == "low"
    assert r.direction == "under" and r.supported == "99214" and r.levels_apart == 1 and r.by == "mdm"
    assert any(ev["element"] == "risk" for ev in r.evidence) and all(em.quote_found(ev["quote"], CHRONIC) for ev in r.evidence)


def test_a_cold_billed_99214_is_overcoded():
    r = em.compare(COLD_FACTS, "99214", COLD)
    assert r.direction == "over" and r.supported == "99212" and r.levels_apart == -2
    assert "coded too high" in r.note


def test_threat_to_life_with_discussion_and_interpretation_is_high():
    r = em.compare(CHEST_FACTS, "99204", CHEST)
    assert r.mdm["data"]["level"] == "high" and r.mdm["level"] == "high" and r.supported == "99205" and r.direction == "under"


def test_time_can_set_a_higher_level_than_mdm():
    r = em.compare(ASTHMA_FACTS, "99214", ASTHMA)
    assert r.mdm["level"] == "moderate" and r.time_level == "high"
    assert r.by == "time" and r.supported == "99215" and r.direction == "under"


def test_a_fact_the_note_doesnt_say_is_dropped_and_the_level_falls():
    invented = dict(CHRONIC_FACTS, tests=CHRONIC_FACTS["tests"] + [{"name": "lipid panel", "action": "ordered", "read_billed_here": False, "quote": "Ordered fasting lipid panel"}],
                    risk=[{"type": "hospitalization_decision", "detail": "x", "quote": "admit to the hospital"}])
    r = em.compare(invented, "99213", CHRONIC)
    assert r.dropped == 2 and r.mdm["risk"]["level"] == "straightforward" and r.mdm["data"]["level"] == "low"
    clean, dropped = em.check_quotes(dict(ASTHMA_FACTS, total_minutes={"minutes": 60, "quote": "Total time 42 minutes"}), ASTHMA)
    assert clean["total_minutes"] is None and dropped[-1]["why"] == "minutes not in the quote"


def test_unknown_types_are_dropped_not_guessed():
    clean, dropped = em.check_quotes(dict(COLD_FACTS, problems=[{"text": "x", "type": "very_bad", "addressed": True, "quote": "Viral URI"}]), COLD)
    assert clean["problems"] == [] and dropped[0]["why"] == "unknown type"


def test_listed_but_not_addressed_problems_dont_count():
    f = dict(COLD_FACTS, problems=COLD_FACTS["problems"] + [{"text": "diabetes", "type": "chronic_severe_exacerbation", "addressed": False, "quote": "Viral URI"}])
    assert em.problems_level(f)[0] == "straightforward"


def test_data_categories():
    base = {"tests": [], "external_notes": [], "independent_historian": None, "independent_interpretation": [], "discussion_with_external": None}
    t = lambda *n: [{"name": x, "action": "ordered", "quote": "q"} for x in n]
    assert em.data_level(dict(base, tests=t("cbc")))[0] == "straightforward"
    assert em.data_level(dict(base, tests=t("cbc", "cbc ")))[0] == "straightforward"      # the same test once
    assert em.data_level(dict(base, tests=t("cbc", "bmp")))[0] == "low"
    assert em.data_level(dict(base, independent_historian={"who": "mom", "quote": "q"}))[0] == "low"
    assert em.data_level(dict(base, tests=t("cbc", "bmp"), independent_historian={"who": "mom", "quote": "q"}))[0] == "moderate"
    own_xray = [{"test": "xray", "billed_by_this_clinic": True, "quote": "q"}]
    assert em.data_level(dict(base, independent_interpretation=own_xray))[0] == "straightforward"
    assert em.data_level(dict(base, tests=t("a", "b", "c"), discussion_with_external={"with": "x", "quote": "q"}))[0] == "high"


def test_new_patient_codes_99211_and_ed_codes_are_not_levelled():
    assert em.compare(CHRONIC_FACTS, "99203", CHRONIC).supported == "99204"
    for code in ("99211", "99283"):
        assert em.compare(COLD_FACTS, code, COLD).direction == "not_assessed"


def test_documented_but_not_billed():
    m = em.missed_procedures(ASTHMA_FACTS, ["99214"])
    assert [x["missing"] for x in m] == [["94640"], ["J7620"]]
    assert em.missed_procedures(ASTHMA_FACTS, ["99214", "94640", "J7620"]) == []
    assert em.missed_procedures(STREP_FACTS, ["99213"])[0]["missing"] == ["87880"]
    assert em.missed_procedures(STREP_FACTS, ["99213", "87880"]) == []
    vac = em.missed_procedures({"procedures": [{"type": "injection", "what": "Tdap vaccine", "quote": "Tdap given"}]}, ["99213"])
    assert vac[0]["codes"] == [] and "Coder" in vac[0]["note"]
    tor = em.missed_procedures({"procedures": [{"type": "injection", "what": "Toradol 60 mg IM", "quote": "Toradol 60 mg IM given"}]}, ["99213", "96372"])
    assert [x["missing"] for x in tor] == [["J1885"]]


def test_review_bundles_both_and_reports_drops():
    out = em.review(ASTHMA_FACTS, ASTHMA, ["99213", "94640"])
    assert out["em"]["direction"] == "under" and out["em"]["levels_apart"] == 2
    assert [x["missing"] for x in out["missed"]] == [["J7620"]] and out["dropped"] == []


def test_schema_has_no_level_or_code_field():
    import json
    s = json.dumps(em.FACTS_SCHEMA)
    for banned in ('"level"', '"code"', '"cpt"', '"em_level"'):
        assert banned not in s


def test_own_xray_doesnt_count_toward_data():
    base = {"tests": [], "external_notes": [], "independent_historian": None, "independent_interpretation": [], "discussion_with_external": None}
    two = [{"name": "ankle xray", "action": "ordered", "read_billed_here": True, "quote": "q"},
           {"name": "cbc", "action": "ordered", "read_billed_here": False, "quote": "q"}]
    assert em.data_level(dict(base, tests=two))[0] == "straightforward"
    two[0]["read_billed_here"] = False
    assert em.data_level(dict(base, tests=two))[0] == "low"


def test_em_billed_with_a_minor_procedure_is_flagged():
    lac = {"problems": [{"text": "forearm laceration", "type": "acute_uncomplicated", "addressed": True, "quote": "q"}]}
    assert "modifier 25" in em.em_with_procedure(lac, ["99213", "12002"])
    two = {"problems": lac["problems"] + [{"text": "otitis", "type": "acute_uncomplicated", "addressed": True, "quote": "q"}]}
    assert em.em_with_procedure(two, ["99213", "12002"]) is None
    assert em.em_with_procedure(lac, ["99213"]) is None
