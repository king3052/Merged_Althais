"""The autonomous lifecycle over synthetic data: Discover -> Investigate -> Develop -> Validate -> Deploy -> Execute -> Learn.
Autonomy modes, the boundaries agents can't cross (policy written only by people, adapter ceilings, limits, the emergency
stop), idempotent execution, rollback, suspension, and the model promotion gate."""
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from opsintel import autonomy, engine, ingest, jobs, modeling, registry, synthetic
from opsintel import models as m


@pytest.fixture(autouse=True, scope="module")
def _schema():
    from opsintel import migrations
    migrations.migrate()


def _org(industry, plant=True, history=0):
    import auth
    org = f"eng-{industry}-{uuid.uuid4().hex[:8]}"
    with auth.SessionLocal() as db:
        al.scope(db, org)
        row = ingest.create_connector(db, org, name=f"SYNTHETIC {industry}", kind="csv", industry=industry, actor="t@example.test",
                                      synthetic=True, simulated=True,
                                      config={"tables": synthetic.GENERATORS[industry](plant=plant, history=history), "cursor_fields": synthetic.CURSORS[industry]})
        ingest.sync(db, org, row, "t@example.test")
        engine.tick(db, org)
        db.commit()
    return org


def _run():
    jobs.run_until_idle(200)


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def _cases(db, org):
    return db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org)).all()


def _set(org, **kw):
    with _db(org) as db:
        autonomy.set_policy(db, org, "admin@example.test", **kw)
        engine.tick(db, org)
        db.commit()


def test_observe_is_the_default_and_changes_nothing():
    org = _org("healthcare")
    _run()
    with _db(org) as db:
        cs = _cases(db, org)
        assert cs and all(c.stage == "investigating" and c.waiting == engine.OBSERVE_WAIT for c in cs)
        assert not db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)).all()
        assert not db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)).all()
        inv = engine.data(cs[0])["investigation"]
        assert inv["systems"] == ["SYNTHETIC healthcare"] and inv["evidence"] > 0


def test_agents_cannot_change_their_own_policy():
    org = _org("aerospace")
    with _db(org) as db:
        for actor in ("engine", "system", "agent", ""):
            with pytest.raises(PermissionError):
                autonomy.set_policy(db, org, actor, mode="autonomous")
        assert autonomy.get(db, org).mode == "observe"


def test_supervised_healthcare_end_to_end():
    org = _org("healthcare")
    _set(org, mode="supervised")
    _run()
    with _db(org) as db:
        agents = {a.template_key: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
        assert {"documented_services_check", "claim_precheck", "provider_coding_feedback"} <= set(agents)
        acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)).all()
        by = {}
        for a in acts:
            by.setdefault(a.action_key, []).append(a)
        # claim changes always wait for a person (the healthcare ceiling); internal low-risk ones ran
        assert all(a.status == "awaiting_approval" for a in by["add_documented_line"])
        assert all(a.status == "done" and not a.external for a in by["install_presend_rule"] + by["provider_feedback_report"])
        assert agents["claim_precheck"].approach in ("rules", "ml")
        miss = by["add_documented_line"][0]
        case = db.get(m.OpsCase, miss.case_id)
        assert case.stage == "requires_attention" and "approval" in case.waiting
        assert engine.data(case)["validation"]["tested"]["add_documented_line"] is True   # the dry run ran on a copy
        engine.approve(db, org, miss.id, "biller@example.test")
        db.commit()
        mid = miss.id
    _run()
    with _db(org) as db:
        miss = db.get(m.OpsAction, mid)
        case = db.get(m.OpsCase, miss.case_id)
        f = db.get(m.OpsFinding, case.finding_id)
        assert miss.status == "done" and miss.simulated
        assert case.stage == "resolved" and f.state == "resolved"
        out = m.unseal(miss.result)["outcome"]
        assert out["fixed"] == out["targeted"] > 0
        assert engine.data(case)["outcome"]["simulated"] is True
        # executing again does nothing: idempotent
        jobs.HANDLERS["execute"](db, org, {"action": miss.id})
        evs = db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.action_id == miss.id,
                                                           m.OpsLifecycleEvent.event == "action_executed")).all()
        assert len(evs) == 1
        # roll it back: the rows are restored and the problem is back in the records
        engine.rollback(db, org, miss.id, "admin@example.test")
        db.commit()
        db.refresh(f)
        assert f.state == "open" and db.get(m.OpsAction, mid).status == "rolled_back"


def test_autonomous_aerospace_within_grants():
    org = _org("aerospace")
    _set(org, mode="autonomous")
    _run()
    with _db(org) as db:
        reopen = [a for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)) if a.action_key == "reopen_for_inspection"]
        assert reopen and reopen[0].status == "awaiting_approval" and "Not preauthorized" in reopen[0].reason
    _set(org, grants_in={"reopen_for_inspection": {"allowed": True, "max_per_day": 5, "max_dollars": 0}})
    with _db(org) as db:
        a = db.get(m.OpsAction, reopen[0].id)
        engine.approve(db, org, a.id, "quality@example.test")     # this one a person approves...
        db.commit()
    _run()
    with _db(org) as db:
        a = db.get(m.OpsAction, reopen[0].id)
        case = db.get(m.OpsCase, a.case_id)
        assert a.status == "done" and case.stage == "resolved"
        # ...and with the grant in place, a new decision is "execute" inside the limits, "approval" past them
        act = registry.all_actions()["reopen_for_inspection"]
        assert autonomy.decide(db, org, act, 0, tested=True)[0] == "execute"
        assert autonomy.decide(db, org, act, 50, tested=True)[0] == "approval"           # over max_dollars
        assert autonomy.decide(db, org, act, 0, tested=False)[0] == "approval"           # not dry-run tested
        claims = registry.all_actions()["add_documented_line"]
        assert autonomy.decide(db, org, claims, 0, tested=True)[0] == "approval"         # ceiling: always a person


def test_emergency_pause_stops_execution():
    org = _org("healthcare")
    _set(org, mode="supervised", paused=True)
    _run()
    with _db(org) as db:
        acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)).all()
        assert acts and not any(a.status == "done" for a in acts)
        assert any(a.status == "planned" for a in acts)              # waiting for the stop to lift
    _set(org, paused=False)
    with _db(org) as db:
        for j in db.scalars(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.status == "queued")):
            j.next_run_at = m.now()
        db.commit()
    _run()
    with _db(org) as db:
        assert any(a.status == "done" for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)))


def test_agent_suspended_after_failures():
    org = _org("aerospace")
    _set(org, mode="autonomous", grants_in={"reopen_for_inspection": {"allowed": True, "max_per_day": 50, "max_dollars": 0}})
    _run()
    with _db(org) as db:
        a = next(x for x in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)) if x.action_key == "reopen_for_inspection")
        assert a.status == "done"
        engine.rollback(db, org, a.id, "admin@example.test")
        agent = db.get(m.OpsAgent, a.agent_id)
        fake = m.OpsAction(org_key=org, case_id=a.case_id, agent_id=agent.id, action_key=a.action_key, external=1, status="rolled_back",
                           idempotency_key="test-second-failure")
        db.add(fake)
        db.flush()
        assert engine.check_suspension(db, org, agent.id) and agent.status == "suspended"
        with pytest.raises(PermissionError):
            engine.set_agent_paused(db, org, agent.id, False, "biller@example.test", admin=False)
        engine.set_agent_paused(db, org, agent.id, False, "admin@example.test", admin=True)
        assert agent.status == "active"


def test_model_gate_never_promotes_without_beating_the_incumbent():
    small = _org("healthcare")
    with _db(small) as db:
        r = modeling.train(db, small, "healthcare", "claim_line_denial")      # 150 visits: too few denials to learn from
        assert not r["trained"] and r["run"]["status"] == "insufficient_data" and "positive examples" in r["why"]
    org = _org("healthcare", history=synthetic.HISTORY["healthcare"])
    with _db(org) as db:
        r = modeling.train(db, org, "healthcare", "claim_line_denial")
        assert r["trained"] and r["model"]["metrics"]["baseline"]["n"] == r["model"]["n_test"]
        run = r["run"]
        assert run["status"] == "done" and {c["kind"] for c in run["candidates"]} == {"logreg", "gbt", "mlp", "rules"}
        assert sum(run["dataset"]["split"].values()) == run["dataset"]["rows"]
        # every candidate is a stored, executable artifact
        for c in run["candidates"]:
            if c["model_id"]:
                p = modeling.predict(db, org, c["model_id"], {"payer": "AETNA", "code": "99213", "is_em": 1, "mod25": 0, "proc_same_claim": 1,
                                                              "em_no25_with_proc": 1, "provider": "Dr. B. Okafor (SYNTHETIC)", "n_lines": 2})
                assert 0 <= p["probability"] <= 1 and p["prediction"] in (0, 1)
        mm = r["model"]["metrics"]
        assert {"auc", "brier", "ece", "importance", "profile", "latency_us_per_prediction"} <= set(mm)
        assert modeling.drift(db, org, db.get(m.OpsModel, r["model"]["id"]))["status"] == "stable"     # same records: no drift
        mm = r["model"]["metrics"]
        if r["promoted"]:
            assert mm["f1"] >= mm["baseline"]["f1"] + modeling.PROMOTE_MARGIN
        else:
            assert r["model"]["status"] == "rejected" and "Not promoted" in r["why"]
        r2 = modeling.train(db, org, "healthcare", "claim_line_denial")      # same data again: can't beat itself by the margin
        assert not r2["promoted"]
        assert r["promoted"], r["why"]           # the payer patterns the rule misses: the model must find them
        prod = db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.status == "production")).all()
        assert len(prod) <= 1


def test_forecast_and_weak_signal_are_reported_honestly():
    org = _org("aerospace", history=synthetic.HISTORY["aerospace"])
    with _db(org) as db:
        f = modeling.train(db, org, "aerospace", "station_cycle_time")
        assert f["trained"] and f["model"]["kind"] == "holt"
        assert f["promoted"] == (f["model"]["metrics"]["mae"] <= f["model"]["metrics"]["baseline"]["mae"] * (1 - modeling.FORECAST_GAIN))
        p = modeling.predict(db, org, f["model"]["id"], {"group": "HEAT-TREAT-2", "value": 500})
        assert p["forecast"] > 0 and p["anomaly"] is True
        d = modeling.train(db, org, "aerospace", "wo_defect")
        assert d["trained"]
        if not d["promoted"]:
            assert "floor" in d["why"] or "Not promoted" in d["why"]
    _set(org, mode="supervised")                 # the engine schedules both as model opportunities without an agent asking
    with _db(org) as db:
        engine.tick(db, org)
        db.commit()
    jobs.run_until_idle()
    with _db(org) as db:
        kinds = {j.kind for j in db.scalars(select(m.OpsJob).where(m.OpsJob.org_key == org))}
        assert "model_opportunity" in kinds


def test_workspaces_have_their_own_mode_and_stop():
    org = _org("healthcare")
    _set(org, mode="supervised")
    with _db(org) as db:
        autonomy.set_policy(db, org, "admin@example.test", workspace="aerospace", mode="observe")
        autonomy.set_policy(db, org, "admin@example.test", workspace="healthcare", paused=True)
        db.commit()
        hc, ae = autonomy.get(db, org, "healthcare"), autonomy.get(db, org, "aerospace")
        assert hc.mode == "supervised" and hc.paused and ae.mode == "observe" and not ae.paused
        assert not autonomy.get(db, org).paused                                   # the organization itself isn't stopped
        rule = registry.all_actions()["install_presend_rule"]
        assert autonomy.decide(db, org, rule, 0, tested=True)[0] == "execute"     # supervised + internal low risk
        flow = registry.all_actions()["flow_watch"]
        assert autonomy.decide(db, org, flow, 0, tested=True)[0] == "block"       # aerospace is in observe
        with pytest.raises(PermissionError):
            autonomy.set_policy(db, org, "engine", workspace="aerospace", mode="autonomous")
        with pytest.raises(ValueError):
            autonomy.set_policy(db, org, "admin@example.test", workspace="nope", mode="observe")
        autonomy.set_policy(db, org, "admin@example.test", workspace="aerospace", mode="inherit")
        assert autonomy.get(db, org, "aerospace").mode == "supervised"
