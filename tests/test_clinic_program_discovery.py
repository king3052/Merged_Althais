"""Discovery against reference points (clinic_program/mining.py, discover.py, peers.py, hypotheses.py). Pure: no database."""
import datetime as dt
import json
import types

import pytest

import lost_money as lm
from clinic_program import discover, evaluate, hypotheses, mining, peers, synthetic as sy


@pytest.fixture(scope="module")
def strong():
    ev = sy.workflow(days=10, seed=3)
    files, truth = sy.claims(seed=3)
    a = lm.analyze(files, dt.date.today())
    return ev, a, truth, discover.run(a, ev)


@pytest.fixture(scope="module")
def clean():
    ev = sy.workflow(days=10, seed=3, inject=False)
    files, _ = sy.claims(seed=3, inject=False)
    return discover.run(lm.analyze(files, dt.date.today()), ev)


def _one(fs, ftype):
    got = [f for f in fs if f["finding_type"] == ftype]
    assert len(got) == 1, (ftype, [f["title"] for f in fs])
    return got[0]


# ── mining ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_tasks_split_on_idle_and_collapse_loops():
    e = lambda t, s, a="view": {"staff_ref": "s", "session_id": "x", "screen_template": s, "action_type": a, "ts": t, "duration_ms": 0, "role": "biller"}  # noqa: E731
    evs = [e(0, "a:/x"), e(60_000, "a:/y"), e(120_000, "a:/x"), e(180_000, "a:/z", "submit"),
           e(180_000 + mining.IDLE_MS + 1, "a:/x"), e(180_000 + mining.IDLE_MS + 60_000, "a:/y", "submit")]
    ts = sorted(mining.tasks(evs), key=lambda t: t["start"])
    assert len(ts) == 2
    assert ts[0]["path"] == ["a:/x", "a:/y", "a:/x", "a:/z"] and ts[0]["task_key"] == "a:/x > a:/y > a:/z" and ts[0]["loops"] == 1
    assert ts[1]["task_key"] == "a:/x > a:/y" and ts[1]["loops"] == 0


def test_robust_stats():
    assert mining.median([1, 2, 100]) == 2 and mining.mad([1, 2, 3, 4, 100]) == 1
    assert mining.quantile([1, 2, 3, 4, 5], 0.25) == 2


# ── each reference point finds its injected problem, with the right numbers ────────────────────────────────────

def test_outcomes_denial_pattern_with_lift_and_dollars(strong):
    _, a, truth, fs = strong
    f = _one(fs, "denial_pattern")
    c = f["evidence"]["counts"]
    assert f["reference_point_used"] == "outcomes" and c["carc"] == "97" and c["carc_kind"] == "bundle"
    assert c["denied"] == truth["aetna_bundle_denied"] and c["z"] >= discover.DENIAL_MIN_Z and c["lift"] > 1
    want = truth["aetna_bundle_denied"] * truth["aetna_usual_99214"] / discover._months(a)
    assert abs(f["estimated_dollars"] - want) / want < 0.05
    assert "modifier 25" in f["suggested_fix"] and len(f["evidence"]["claims"]) == truth["aetna_bundle_denied"]


def test_outcomes_payer_shift_on_a_control_chart(strong):
    f = _one(strong[3], "payer_shift")
    c = f["evidence"]["counts"]
    assert f["title"].startswith("UHC's") and c["rate"] > c["ucl"] > c["baseline_rate"]


def test_rules_underpayment_against_a_median_mad_baseline(strong):
    _, a, truth, fs = strong
    f = _one(fs, "underpayment")
    c = f["evidence"]["counts"]
    assert f["reference_point_used"] == "rules" and c["short_lines"] == truth["underpaid_lines"] and abs(c["median"] - 95) < 2
    assert abs(c["shortfall"] - truth["underpaid_gap"]) / truth["underpaid_gap"] < 0.05


def test_rules_missed_charges_from_lost_money(strong):
    f = _one(strong[3], "missed_charges")
    assert f["evidence"]["counts"]["items"] >= strong[2]["missed_drug"] and f["reference_point_used"] == "rules"


def test_variance_best_performers_are_the_benchmark(strong):
    f = _one(strong[3], "slow_task")
    c = f["evidence"]["counts"]
    assert c["staff"] == 4 and [r["role_name"] for r in c["by_role"]] == ["billers"] and c["by_role"][0]["named"]
    assert abs(c["benchmark_min"] - sy.CHARGE_MIN) < 1 and "billers" in f["title"] and "up to" in f["title"]
    ratio = float(f["title"].split("up to ")[1].split("x")[0])
    assert 3.3 <= ratio <= 4.7
    truth = (sy.CHARGE_MIN * sy.SLOW_FACTOR - sy.CHARGE_MIN) / 60 * 4 * 21.7
    assert abs(f["estimated_hours_per_month"] - truth) / truth < 0.15


def test_variance_rework_and_handoff(strong):
    r = _one(strong[3], "rework_loop")
    assert 0.25 <= r["evidence"]["counts"]["rate"] <= 0.6 and r["estimated_hours_per_month"] > 0
    h = _one(strong[3], "slow_handoff")
    c = h["evidence"]["counts"]
    assert (c["from_role"], c["to_role"]) == ("front_desk", "biller") and c["median_wait_hours"] >= 2
    assert h["estimated_hours_per_month"] == 0 and h["estimated_dollars"] == 0      # delay, not labor


def test_a_clean_clinic_has_no_problem_findings(clean):
    assert [f for f in clean if f["finding_type"] not in discover.OPPORTUNITIES] == []


def test_routine_tasks_are_automation_candidates_and_non_routine_ones_are_not(clean, strong):
    for fs in (clean, strong[3]):
        cands = [f for f in fs if f["finding_type"] == "automation_candidate"]
        assert cands and all(f["evidence"]["counts"]["same_path"] >= mining.AUTO_MIN_SAME for f in cands)
        assert not any("denials" in json.dumps(f["evidence"]) for f in cands)       # same screens, varied back-and-forth
        assert all(f["estimated_hours_per_month"] <= f["evidence"]["counts"]["hours_month"] for f in cands)


def test_findings_carry_no_patient_identity(strong):
    blob = json.dumps(strong[3])
    assert "DOE" not in blob and "PAT" not in blob.replace("PATEL", "") and "MS" + "0" not in blob


def test_ranking_weights_reference_points():
    base = {"estimated_dollars": 100.0, "estimated_hours_per_month": 0.0, "confidence": "high", "finding_type": "x", "fingerprint": "f"}
    out = discover.rank([dict(base, reference_point_used="variance", fingerprint="v"), dict(base, reference_point_used="outcomes", fingerprint="o")])
    assert [f["fingerprint"] for f in out] == ["o", "v"]


def test_a_rerun_keeps_fingerprints_stable(strong):
    ev, a, _, fs = strong
    again = discover.run(a, ev)
    assert [f["fingerprint"] for f in again] == [f["fingerprint"] for f in fs]


# ── peers: interface only, minimum group 11 ────────────────────────────────────────────────────────────────────

def test_no_peer_data_exists_today(strong):
    assert all(f["peer"] is None for f in strong[3])
    assert peers.NoPeers().aggregate("denial_pattern", {}) is None


def test_peer_groups_below_eleven_are_refused():
    f = {"finding_type": "denial_pattern", "evidence": {"counts": {"rate": 0.8, "carc": "97"}}}

    class Ten:
        def aggregate(self, t, k):
            return {"value": 0.1, "group_size": 10, "p25": 0.05, "p75": 0.2}

    class Eleven:
        def aggregate(self, t, k):
            return {"value": 0.1, "group_size": 11, "p25": 0.05, "p75": 0.2}
    assert peers.compare(Ten(), f) is None
    assert peers.compare(Eleven(), f) == {"metric": "rate", "clinic": 0.8, "peers": 0.1, "p25": 0.05, "p75": 0.2, "group_size": 11}


# ── the optional model step ────────────────────────────────────────────────────────────────────────────────────

class _Client:
    model_name = "fake-gemini"

    def __init__(self, text):
        self.text, self.prompts = text, []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=self.text))])


def test_hypotheses_see_aggregates_only_and_never_add_numbers(strong):
    fs = [dict(f) for f in strong[3]]
    c = _Client('{"hypothesis": "Likely the visit and the repair are billed without the separate-service modifier."}')
    n = hypotheses.annotate("org_x", fs, client=c, limit=3)
    assert n == 3 and fs[0]["hypothesis"].startswith("Hypothesis (fake-gemini, program-hypothesis-v1): Likely")
    for p in c.prompts:
        assert "S0" not in p and "DOE" not in p and "claims\": [" not in p and "staff_ref" not in p
    bad = _Client('{"hypothesis": "Likely 19 claims were denied."}')
    fs2 = [dict(f) for f in strong[3]][:1]
    assert hypotheses.annotate("org_x", fs2, client=bad) == 0 and "hypothesis" not in fs2[0]


def test_hypotheses_are_off_by_default(strong):
    assert hypotheses.annotate("org_x", [dict(f) for f in strong[3]]) == 0


# ── the eval itself ────────────────────────────────────────────────────────────────────────────────────────────

def test_eval_strong_all_detected_and_dispatched_clean_no_false_positives():
    res = evaluate.run(seeds=2)
    s = res["summary"]
    assert s["clean"]["false_positives"] == 0
    for k, v in s["strong"]["problems"].items():
        assert v["detected"] == v["runs"] and v["dispatch_ok"] == v["runs"], k
    md = evaluate.markdown(res)
    assert "not** real-world accuracy" in md


def test_slow_tasks_are_reported_by_role_never_by_person(strong):
    f = _one(strong[3], "slow_task")
    blob = json.dumps(f)
    assert sy.ref(sy.SLOW_BILLER) not in blob and sy.ref(sy.SLOW_BILLER)[:6] not in blob and "Staff " not in blob


def test_a_role_with_too_few_people_is_pooled_as_other_staff():
    v = {"slow": [{"staff_ref": "a" * 16, "role": "coder", "median_min": 12.0, "excess_hours_month": 5.0},
                  {"staff_ref": "b" * 16, "role": "biller", "median_min": 9.0, "excess_hours_month": 3.0}],
         "people_by_role": {"coder": 1, "biller": 3}}
    roles = discover._role_view(v)
    assert [(r["role_name"], r["named"]) for r in roles] == [("billers", True), ("other staff", False)]
    assert "a" * 6 not in json.dumps(roles)


def test_payer_shift_does_not_depend_on_the_weekday_the_data_ends():
    for k in range(7):
        end = dt.date(2026, 12, 14) + dt.timedelta(days=k)
        files, _ = sy.claims(seed=1, end=end)
        assert [f["title"].split("'")[0] for f in discover.payer_shifts(lm.analyze(files, end))] == ["UHC"], end
        files, _ = sy.claims(seed=1, end=end, inject=False)
        assert discover.payer_shifts(lm.analyze(files, end)) == [], end


def test_a_small_week_with_a_few_chance_denials_is_not_a_shift():
    assert discover._binom_tail(3, 20, 0.03) > discover.SHIFT_P          # 3 of 20 at 3%: chance
    assert discover._binom_tail(10, 40, 0.03) < discover.SHIFT_P         # 10 of 40 at 3%: a shift
