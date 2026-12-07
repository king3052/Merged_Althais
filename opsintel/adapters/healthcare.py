"""Healthcare adapter: clinical encounters, claims and payer remittances.

Source tables (columns read; everything else, including patient names, birth dates, MRNs and member IDs, is dropped
before anything is stored):

    encounters   encounter_id, dos, provider, payer, visit_type, note, updated_at
    claims       claim_id, encounter_id, payer, codes ("99213-25|87880"), charge, status, submitted_at, updated_at
    remits       remit_id, claim_id, code, modifiers, billed, paid, carc, group, paid_at, updated_at

Graph: encounter -billed_as-> claim -includes-> code; encounter -seen_by-> provider; claim -billed_to-> payer;
remit lines are events on the claim.

The visit note is kept (sealed) because the documented-services rule reads it; it never leaves this server, and no
rule here calls a model. The rules reuse the code that already runs in the product: services.add_documented (what
Code a Note adds) and lost_money's reason-code tables (what the Lost Money Report uses).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Dict, List, Tuple

from opsintel import roi
from opsintel.graph import GraphView
from opsintel.registry import ActionType, Adapter, DatasetSpec, Stage
from opsintel.types import AgentTemplate, Finding, ImpactEstimate, Record

PREVENTABLE = {"fix", "bundle", "coverage", "auth"}      # lost_money.CARC_KIND kinds a check before sending can catch
MIN_RECURRING = 3                                       # a denial pattern seen at least this often is "recurring"
FOLLOW_UP_DAYS = 30                                     # a claim with no payer answer this long after it went out needs chasing
OUTLIER_MIN_LINES = 20
OUTLIER_P = 0.01
OUTLIER_MIN_GAP = 0.10


def _f(v) -> float:
    try:
        return float(str(v).replace("$", "").replace(",", "") or 0)
    except ValueError:
        return 0.0


def _codes(raw: str) -> List[dict]:
    out = []
    for part in re.split(r"[|;,\s]+", raw or ""):
        part = part.strip().upper()
        if not part:
            continue
        code, _, mods = part.partition("-")
        if re.fullmatch(r"[A-Z0-9]{4,5}", code):
            out.append({"code": code, "mods": [x for x in mods.split("-") if x] if mods else []})
    return out


class Healthcare(Adapter):
    name = "healthcare"
    label = "Healthcare (encounters, claims, remittances)"
    entity_types = {"encounter": "A patient visit (no patient identity kept)", "claim": "A claim sent to a payer",
                    "code": "A CPT/HCPCS service code", "provider": "The clinician who saw the patient", "payer": "The insurer billed"}
    relation_types = {"billed_as": "encounter → the claim that billed it", "includes": "claim → a code on it",
                      "seen_by": "encounter → provider", "billed_to": "claim → payer"}
    tables = {"encounters": ["encounter_id", "dos", "provider", "payer", "visit_type", "note", "updated_at"],
              "claims": ["claim_id", "encounter_id", "payer", "codes", "charge", "status", "submitted_at", "updated_at"],
              "remits": ["remit_id", "claim_id", "code", "modifiers", "billed", "paid", "carc", "group", "paid_at", "updated_at"]}

    # ── normalize ──────────────────────────────────────────────────────────────────────────────────────────────
    def normalize(self, rows: List[dict]) -> Tuple[List[Record], List[Tuple[int, str]]]:
        recs: List[Record] = []
        bad: List[Tuple[int, str]] = []
        seen_nodes = set()

        seen_edges = set()

        def node(etype: str, ext_id: str, attrs=None):
            if (etype, ext_id) in seen_nodes and not attrs:
                return
            seen_nodes.add((etype, ext_id))
            recs.append(Record(kind="entity", etype=etype, ext_id=ext_id, attrs=attrs or {}))

        def edge(rtype, st, sid, dt_, did, ev):
            k = (rtype, st, sid, dt_, did)
            if k in seen_edges:
                return
            seen_edges.add(k)
            recs.append(Record(kind="relation", etype=rtype, src_type=st, src_ext_id=sid, dst_type=dt_, dst_ext_id=did, evidence=ev))

        for i, r in enumerate(rows):
            t = r.get("_table")
            if t == "encounters":
                eid = str(r.get("encounter_id") or "").strip()
                if not eid:
                    bad.append((i, "encounter without encounter_id"))
                    continue
                node("encounter", eid, {"dos": r.get("dos", ""), "provider": r.get("provider", ""), "payer": r.get("payer", ""),
                                        "visit_type": r.get("visit_type", ""), "note": r.get("note", "")})
                if r.get("provider"):
                    node("provider", r["provider"])
                    edge("seen_by", "encounter", eid, "provider", r["provider"], "encounters.provider")
            elif t == "claims":
                cid = str(r.get("claim_id") or "").strip()
                if not cid:
                    bad.append((i, "claim without claim_id"))
                    continue
                codes = _codes(r.get("codes", ""))
                node("claim", cid, {"payer": r.get("payer", ""), "codes": codes, "charge": _f(r.get("charge")),
                                    "status": r.get("status", ""), "submitted_at": r.get("submitted_at", "")})
                if r.get("encounter_id"):
                    edge("billed_as", "encounter", str(r["encounter_id"]), "claim", cid, "claims.encounter_id = encounters.encounter_id")
                if r.get("payer"):
                    node("payer", r["payer"])
                    edge("billed_to", "claim", cid, "payer", r["payer"], "claims.payer")
                for c in codes:
                    node("code", c["code"])
                    edge("includes", "claim", cid, "code", c["code"], "claims.codes")
            elif t == "remits":
                cid = str(r.get("claim_id") or "").strip()
                code = str(r.get("code") or "").strip().upper()
                if not cid or not code:
                    bad.append((i, "remit line without claim_id or code"))
                    continue
                recs.append(Record(kind="event", etype="remit_line", entity_type="claim", entity_ext_id=cid, at=r.get("paid_at", ""),
                                   attrs={"remit_id": r.get("remit_id", ""), "code": code,
                                          "mods": [x for x in re.split(r"[-|;, ]+", r.get("modifiers", "") or "") if x],
                                          "billed": _f(r.get("billed")), "paid": _f(r.get("paid")),
                                          "carc": str(r.get("carc", "") or "").strip().upper(), "group": r.get("group", "")}))
            else:
                bad.append((i, f"unknown table {t!r}"))
        return recs, bad

    # ── process (computed from the records' timestamps) ───────────────────────────────────────────────────────
    process_anchor = "encounter"
    finding_stage = {"missing_billable_service": "claim", "recurring_preventable_denial": "denied", "provider_denial_outlier": "denied",
                     "claims_without_response": "claim"}

    departments = {"visit": "Clinical", "claim": "Billing", "response": "Revenue cycle", "paid": "Revenue cycle", "denied": "Revenue cycle"}

    def process_stages(self) -> List[Stage]:
        return [Stage("visit", "Visit documented", None, _visit_at, "The encounter's date of service"),
                Stage("claim", "Claim submitted", "visit", _claim_at, "The claim that billed the encounter was sent"),
                Stage("response", "Payer responded", "claim", _response_at, "The first remittance line for the claim"),
                Stage("paid", "Paid in full", "response", _paid_at, "Every line on the claim was paid"),
                Stage("denied", "Denied line", "response", _denied_at, "At least one line came back unpaid with a reason code")]

    def record_label(self, etype, ext_id, attrs):
        if etype == "encounter":
            return f"Encounter {ext_id}", " · ".join(x for x in (attrs.get("dos", ""), attrs.get("visit_type", ""), attrs.get("provider", "")) if x)
        if etype == "claim":
            codes = ", ".join(c["code"] + ("-" + "-".join(c["mods"]) if c.get("mods") else "") for c in attrs.get("codes", []))
            return f"Claim {ext_id}", " · ".join(x for x in (attrs.get("payer", ""), codes) if x)
        if etype in ("provider", "payer", "code"):
            return ext_id, self.entity_types.get(etype, "")
        return super().record_label(etype, ext_id, attrs)

    # ── rules ──────────────────────────────────────────────────────────────────────────────────────────────────
    def rules(self):
        return [("missing_billable_service", missing_billable_service),
                ("recurring_preventable_denial", recurring_preventable_denial),
                ("provider_denial_outlier", provider_denial_outlier),
                ("claims_without_response", claims_without_response)]

    def agent_templates(self) -> List[AgentTemplate]:
        return TEMPLATES

    def actions(self) -> List[ActionType]:
        return ACTIONS

    def datasets(self) -> Dict[str, DatasetSpec]:
        return {d.task: d for d in DATASETS}


def _visit_at(g, eid, enc):
    return enc.get("dos", "")


def _claim_of(g, eid):
    cl = g.related("encounter", eid, "billed_as")
    return cl[0] if cl else (None, None)


def _claim_at(g, eid, enc):
    cid, c = _claim_of(g, eid)
    return (c or {}).get("submitted_at", "") if cid else ""


def _lines(g, eid):
    cid, _ = _claim_of(g, eid)
    return g.events_of.get(("claim", cid), []) if cid else []


def _response_at(g, eid, enc):
    ats = [ev["at"] for ev in _lines(g, eid) if ev.get("at")]
    return min(ats) if ats else ""


def _paid_at(g, eid, enc):
    ls = _lines(g, eid)
    return _response_at(g, eid, enc) if ls and all(ev.get("paid", 0) > 0 for ev in ls) else ""


def _denied_at(g, eid, enc):
    ls = _lines(g, eid)
    return _response_at(g, eid, enc) if any(ev.get("paid", 0) == 0 and ev.get("carc") for ev in ls) else ""


def _paid_by_code(g: GraphView) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = defaultdict(list)
    for ev in g.events("remit_line"):
        if ev.get("paid", 0) > 0:
            out[ev["code"]].append(ev["paid"])
    return out


def missing_billable_service(g: GraphView) -> List[Finding]:
    """Services the visit note documents as done in the clinic that the claim doesn't bill (services.add_documented)."""
    import services
    paid = _paid_by_code(g)
    by_code: Dict[str, List[dict]] = defaultdict(list)
    for eid, enc in g.entities("encounter"):
        note = enc.get("note") or ""
        if not note:
            continue
        for cid, claim in g.related("encounter", eid, "billed_as"):
            have = [{"code": c["code"], "modifier": ",".join(c.get("mods", []))} for c in claim.get("codes", [])]
            out, _ = services.add_documented(have, note)
            billed = {c["code"] for c in have}
            for c in out:
                code = str(c.get("code", "")).upper()
                if code and code not in billed:
                    by_code[code].append({"encounter": eid, "claim": cid, "code": code, "documented": c.get("description", ""), "units": c.get("units", 1)})
    findings = []
    for code, hits in sorted(by_code.items()):
        rate = roi.typical(paid.get(code, []))
        units = sum(int(h.get("units") or 1) for h in hits)
        if rate is not None:
            impact = ImpactEstimate(dollars=round(rate * units, 2), basis="estimated",
                                    method="units documented but not billed × this organization's median paid amount for the code",
                                    inputs={"units": units, "median_paid": rate, "paid_examples": len(paid.get(code, []))},
                                    assumptions=["Each missing line would have been paid at the median of what payers paid this organization for it.",
                                                 "Payers' timely filing limits may already have passed for older visits."])
        else:
            impact = ImpactEstimate(dollars=0.0, basis="estimated", method="no dollar estimate",
                                    inputs={"units": units, "paid_examples": len(paid.get(code, []))},
                                    assumptions=[f"Fewer than {roi.MIN_SAMPLES} paid examples of {code} in these records, so no typical rate is claimed."])
        what = hits[0]["documented"] or code
        findings.append(Finding(
            rule="missing_billable_service", status="verified",
            title=f"{code} documented in the note but not billed ({len(hits)} visit{'s' if len(hits) != 1 else ''})",
            cause=f"The note documents {what} as done in the clinic, and the claim has no code from that family. "
                  "Likely cause: the charge isn't captured when the service is done (no charge-capture step for it).",
            frequency=len(hits), confidence=0.85,
            evidence=sorted({f"encounter:{h['encounter']}" for h in hits} | {f"claim:{h['claim']}" for h in hits}),
            impact=impact, intervention="Check each visit note for services done in the clinic before the claim is created; "
                                        "add the documented line (a corrected claim for ones already sent, within the filing limit).",
            agent_template="documented_services_check", difficulty="low", risk="low", details=hits[:200]))
    return findings


def recurring_preventable_denial(g: GraphView) -> List[Finding]:
    """The same reason code denying the same service again and again, when the reason is one a pre-send check catches."""
    import lost_money as lm
    paid = _paid_by_code(g)
    groups: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    for ev in g.events("remit_line"):
        carc = ev.get("carc", "")
        if ev.get("paid", 0) == 0 and lm.CARC_KIND.get(carc) in PREVENTABLE:
            groups[(carc, ev["code"])].append(ev)
    findings = []
    for (carc, code), evs in sorted(groups.items()):
        if len(evs) < MIN_RECURRING:
            continue
        kind = lm.CARC_KIND[carc]
        claims = sorted({ev["entity"][1] for ev in evs})
        rate = roi.typical(paid.get(code, []))
        billed = round(sum(ev.get("billed", 0) for ev in evs), 2)
        if rate is not None:
            impact = ImpactEstimate(dollars=round(rate * len(evs), 2), basis="estimated",
                                    method="denied lines × this organization's median paid amount for the code when it was paid",
                                    inputs={"denied_lines": len(evs), "median_paid": rate, "billed_on_denied_lines": billed},
                                    assumptions=["Had the claim gone out correct, the line would have been paid at the median rate.",
                                                 "Some of these may still be recoverable by a corrected claim or appeal; that money is not double-counted here."])
        else:
            impact = ImpactEstimate(dollars=0.0, method="no dollar estimate", inputs={"denied_lines": len(evs), "billed_on_denied_lines": billed},
                                    assumptions=[f"Fewer than {roi.MIN_SAMPLES} paid examples of {code}, so no typical rate is claimed (billed charges aren't what payers pay)."])
        cause = f"Payers denied {code} {len(evs)} times with reason {carc} ({lm.CARC.get(carc, 'unlisted')})."
        if kind == "bundle":
            no25 = 0
            for cid in claims:
                c = g.get("claim", cid) or {}
                codes = c.get("codes", [])
                em = [x for x in codes if x["code"] in lm.EM_ALL]
                if em and any(lm._proc_needs_25(x["code"]) for x in codes) and not any("25" in x.get("mods", []) for x in em):
                    no25 += 1
            if no25:
                cause += f" On {no25} of {len(claims)} claims the visit code had no modifier 25 while a procedure was billed the same day: the likely cause."
        else:
            cause += " Likely cause: the claim goes out without the check that catches this reason."
        findings.append(Finding(
            rule="recurring_preventable_denial", status="verified",
            title=f"{code} denied {len(evs)} times for reason {carc}: {lm.CARC.get(carc, '')}"[:255],
            cause=cause, frequency=len(evs), confidence=0.9, evidence=[f"claim:{c}" for c in claims], impact=impact,
            intervention=lm.PLAYBOOK[kind][0] + ". Prevent it: run the pre-send check on every claim so this reason is caught before the payer sees it.",
            agent_template="claim_precheck", difficulty="low", risk="low",
            details=[{"claim": ev["entity"][1], "code": ev["code"], "mods": ev.get("mods", []), "carc": carc, "billed": ev.get("billed", 0)} for ev in evs][:200]))
    return findings


def _z_p(x1: int, n1: int, x2: int, n2: int) -> float:
    """One-sided p-value that group 1's rate is higher than group 2's (two-proportion z-test)."""
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2)) if 0 < p < 1 else 0
    if not se:
        return 1.0
    z = (x1 / n1 - x2 / n2) / se
    return 0.5 * math.erfc(z / math.sqrt(2))


def provider_denial_outlier(g: GraphView) -> List[Finding]:
    """A provider whose claims are denied markedly more often than everyone else's. A pattern, so a hypothesis."""
    lines: Dict[str, List[dict]] = defaultdict(list)
    for ev in g.events("remit_line"):
        cid = ev["entity"][1]
        encs = g.related("claim", cid, "billed_as", direction="in")
        prov = encs[0][1].get("provider") if encs else ""
        if prov:
            lines[prov].append(ev)
    total_n = sum(len(v) for v in lines.values())
    total_x = sum(1 for v in lines.values() for ev in v if ev.get("paid", 0) == 0 and ev.get("carc"))
    findings = []
    for prov, evs in sorted(lines.items()):
        n1 = len(evs)
        x1 = sum(1 for ev in evs if ev.get("paid", 0) == 0 and ev.get("carc"))
        n2, x2 = total_n - n1, total_x - x1
        if n1 < OUTLIER_MIN_LINES or n2 < OUTLIER_MIN_LINES:
            continue
        r1, r2 = x1 / n1, x2 / n2
        p = _z_p(x1, n1, x2, n2)
        if p >= OUTLIER_P or r1 - r2 < OUTLIER_MIN_GAP:
            continue
        denied = sorted({ev["entity"][1] for ev in evs if ev.get("paid", 0) == 0 and ev.get("carc")})
        findings.append(Finding(
            rule="provider_denial_outlier", status="hypothesis",
            title=f"{prov}: {r1:.0%} of lines denied vs {r2:.0%} for other providers",
            cause="Hypothesis, not a confirmed cause: a statistical difference in denial rates (two-proportion z-test, "
                  f"p = {p:.4f}). It may reflect documentation or coding habits, or a different mix of patients and payers.",
            frequency=x1, confidence=round(min(0.8, 1 - p), 2), evidence=[f"claim:{c}" for c in denied],
            impact=ImpactEstimate(dollars=0.0, method="not added", inputs={"lines": n1, "denied": x1, "others_lines": n2, "others_denied": x2, "p_value": round(p, 5)},
                                  assumptions=["These denials' dollars are already counted in the denial findings, so none are added here."]),
            intervention="Review a sample of this provider's denied claims with them; if a habit explains it, feed the corrections back to coding.",
            agent_template="provider_coding_feedback", difficulty="medium", risk="low"))
    return findings


def claims_without_response(g: GraphView) -> List[Finding]:
    """Claims sent more than FOLLOW_UP_DAYS ago that no payer has answered: lost, rejected at the front door, or stuck.
    Verified: the records show a sent claim and no remittance line for it. The dollars are what payers usually pay this
    organization for the codes on those claims, an estimate (the claim may still be paid, or denied)."""
    import datetime as dt
    paid = _paid_by_code(g)
    today = dt.date.today()
    late: List[dict] = []
    for cid, c in g.entities("claim"):
        sent = str(c.get("submitted_at") or "")[:10]
        try:
            age = (today - dt.date.fromisoformat(sent)).days
        except ValueError:
            continue
        if age < FOLLOW_UP_DAYS or g.events_of.get(("claim", cid)):
            continue
        late.append({"claim": cid, "payer": c.get("payer", ""), "days": age, "codes": [x["code"] for x in c.get("codes", [])],
                     "charge": c.get("charge", 0)})
    if not late:
        return []
    known, dollars = 0, 0.0
    for x in late:
        rates = [roi.typical(paid.get(code, [])) for code in x["codes"]]
        if x["codes"] and all(r is not None for r in rates):
            dollars += sum(rates)
            known += 1
    late.sort(key=lambda x: -x["days"])
    by_payer: Dict[str, int] = defaultdict(int)
    for x in late:
        by_payer[x["payer"] or "unknown payer"] += 1
    impact = ImpactEstimate(dollars=round(dollars, 2), basis="estimated",
                            method="for each claim with no answer: the sum of this organization's median paid amount for its codes",
                            inputs={"claims": len(late), "claims_with_typical_rates": known, "oldest_days": late[0]["days"],
                                    "by_payer": dict(by_payer)},
                            assumptions=["A claim with no answer would be paid at the usual rate once the payer processes it.",
                                         "Claims whose codes have fewer than %d paid examples add no dollars." % roi.MIN_SAMPLES,
                                         "The sent date is when the claim file reached Althais (or the export's submitted date)."])
    return [Finding(
        rule="claims_without_response", status="verified",
        title=f"{len(late)} claim{'s' if len(late) != 1 else ''} sent {FOLLOW_UP_DAYS}+ days ago with no answer from the payer",
        cause=f"No remittance line for {len(late)} sent claim{'s' if len(late) != 1 else ''} (oldest {late[0]['days']} days). Likely causes: "
              "the payer never received it (rejected by the clearinghouse or the payer's front end), it's pended for information, "
              "or the payment hasn't been posted.",
        frequency=len(late), confidence=0.9, evidence=[f"claim:{x['claim']}" for x in late], impact=impact,
        intervention="Check each claim's status with the payer (clearinghouse claim status or the payer portal), oldest first, "
                     "and resend or correct the ones the payer doesn't have before the filing limit passes.",
        agent_template="claim_follow_up", difficulty="low", risk="low", details=late[:200])]


def plan_follow_up_list(b: dict, g: GraphView) -> List[dict]:
    rows = [{"claim": d.get("claim"), "payer": d.get("payer"), "days": d.get("days")} for d in b.get("details", []) if d.get("claim")]
    if not rows:
        return []
    return [{"artifact": {"kind": "follow_up_list", "claims": rows,
                          "description": f"Follow-up worklist: {len(rows)} claims with no payer answer, oldest first, grouped by payer."},
             "evidence": list(b.get("evidence", [])), "summary": f"prepare a follow-up worklist of {len(rows)} claims with no payer answer"}]


# ── interventions ───────────────────────────────────────────────────────────────────────────────────────────────
# Anything that changes a claim has ceiling "supervised": a clinic attests to what it bills, so a person approves every
# claim change whatever autonomy the organization allows (the same rule as agent_loop: no auto-submit).

def _codes_str(codes: List[dict]) -> str:
    return "|".join(c["code"] + ("-" + "-".join(c["mods"]) if c.get("mods") else "") for c in codes)


def _median(b: dict) -> float:
    return float((b.get("impact", {}).get("inputs") or {}).get("median_paid") or 0)


def plan_add_documented_line(b: dict, g: GraphView) -> List[dict]:
    steps = []
    for d in b.get("details", []):
        cid, code = d.get("claim"), d.get("code")
        claim = g.get("claim", cid or "") if cid else None
        if not claim or not code or any(c["code"] == code for c in claim.get("codes", [])):
            continue
        codes = [dict(c) for c in claim.get("codes", [])] + [{"code": code, "mods": []}]
        steps.append({"table": "claims", "key_field": "claim_id", "key": cid, "set": {"codes": _codes_str(codes), "status": "corrected"},
                      "evidence": [f"claim:{cid}", f"encounter:{d.get('encounter')}"], "dollars": round(_median(b) * int(d.get("units") or 1), 2),
                      "summary": f"add {code} (documented: {d.get('documented') or code}) to claim {cid} as a corrected claim"})
    return steps


def plan_add_modifier_25(b: dict, g: GraphView) -> List[dict]:
    import lost_money as lm
    steps = []
    for key in b.get("evidence", []):
        et, _, cid = key.partition(":")
        claim = g.get("claim", cid) if et == "claim" else None
        if not claim:
            continue
        codes = [dict(c, mods=list(c.get("mods", []))) for c in claim.get("codes", [])]
        em = [c for c in codes if c["code"] in lm.EM_ALL and "25" not in c["mods"]]
        if not em or not any(lm._proc_needs_25(c["code"]) for c in codes):
            continue
        em[0]["mods"].append("25")
        steps.append({"table": "claims", "key_field": "claim_id", "key": cid, "set": {"codes": _codes_str(codes), "status": "corrected"},
                      "evidence": [key], "dollars": _median(b), "summary": f"add modifier 25 to {em[0]['code']} on claim {cid} as a corrected claim"})
    return steps


def plan_presend_rule(b: dict, g: GraphView) -> List[dict]:
    d = (b.get("details") or [{}])[0]
    code, carc = d.get("code", ""), d.get("carc", "")
    if not code or not carc:
        return []
    return [{"artifact": {"kind": "presend_rule", "code": code, "carc": carc,
                          "description": f"Before a claim with {code} is sent, check it for what reason {carc} denies; hold it with the fix if it fails."},
             "evidence": list(b.get("evidence", [])), "summary": f"add a pre-send check for {code} / reason {carc} to the agent's rule set"}]


def plan_provider_feedback(b: dict, g: GraphView) -> List[dict]:
    provider = b.get("title", "").split(":")[0].strip()
    by_reason: Dict[str, int] = defaultdict(int)
    by_code: Dict[str, int] = defaultdict(int)
    for key in b.get("evidence", []):
        cid = key.partition(":")[2]
        for ev in g.events_of.get(("claim", cid), []):
            if ev.get("paid", 0) == 0 and ev.get("carc"):
                by_reason[ev["carc"]] += 1
                by_code[ev["code"]] += 1
    if not provider or not by_reason:
        return []
    return [{"artifact": {"kind": "provider_feedback", "provider": provider, "claims": len(b.get("evidence", [])),
                          "denied_by_reason": dict(by_reason), "denied_by_code": dict(by_code),
                          "description": f"Summary of {provider}'s denied lines by reason and code, for the billing lead to review with them."},
             "evidence": list(b.get("evidence", [])), "summary": f"prepare a coding feedback summary for {provider}"}]


ACTIONS = [
    ActionType("follow_up_worklist", "Prepare a claim follow-up worklist", ("claims_without_response",),
               "A worklist inside Althais of claims no payer has answered, oldest first. Contacts no one and changes no claim.",
               "create:reports", external=False, risk="low", reversible=True, ceiling="autonomous", outcome="delayed",
               plan=plan_follow_up_list),
    ActionType("add_documented_line", "Add the documented service as a corrected claim", ("missing_billable_service",),
               "Adds the service the visit note documents to the claim and marks it for a corrected claim.",
               "write:claims", external=True, risk="high", reversible=True, ceiling="supervised", outcome="immediate",
               plan=plan_add_documented_line, table="claims"),
    ActionType("add_modifier_25", "Add modifier 25 and prepare corrected claims", ("recurring_preventable_denial",),
               "Adds modifier 25 to the visit code on claims billed with a same-day procedure, as corrected claims.",
               "write:claims", external=True, risk="high", reversible=True, ceiling="supervised", outcome="delayed",
               plan=plan_add_modifier_25, table="claims"),
    ActionType("install_presend_rule", "Add a pre-send check to the agent's rule set", ("recurring_preventable_denial",),
               "A check inside Althais for future claims. Changes no connected system.",
               "configure:agent_rules", external=False, risk="low", reversible=True, ceiling="autonomous", outcome="delayed",
               plan=plan_presend_rule),
    ActionType("provider_feedback_report", "Prepare a provider coding feedback summary", ("provider_denial_outlier",),
               "A report inside Althais for the billing lead. Changes no connected system and contacts no one.",
               "create:reports", external=False, risk="low", reversible=True, ceiling="autonomous", outcome="delayed",
               plan=plan_provider_feedback),
]


# ── a prediction task the modeling engine can train for ───────────────────────────────────────────────────────

def denial_rows(g: GraphView):
    import lost_money as lm
    ids, X, y = [], [], []
    for i, ev in enumerate(g.events("remit_line")):
        cid = ev["entity"][1]
        claim = g.get("claim", cid) or {}
        codes = claim.get("codes", [])
        encs = g.related("claim", cid, "billed_as", direction="in")
        mods = set(ev.get("mods") or [])
        line = next((c for c in codes if c["code"] == ev["code"]), None)
        if line:
            mods |= set(line.get("mods", []))
        is_em = ev["code"] in lm.EM_ALL
        proc = any(lm._proc_needs_25(c["code"]) for c in codes)
        ids.append(f"{cid}:{ev['code']}:{i}")
        X.append({"payer": claim.get("payer", ""), "code": ev["code"], "provider": encs[0][1].get("provider", "") if encs else "",
                  "is_em": int(is_em), "mod25": int("25" in mods), "proc_same_claim": int(proc),
                  "em_no25_with_proc": int(is_em and proc and "25" not in mods), "n_lines": len(codes),
                  "mods": "-".join(sorted(mods)) or "none"})
        y.append(int(ev.get("paid", 0) == 0 and bool(ev.get("carc"))))
    return ids, X, y


DATASETS = [DatasetSpec("claim_line_denial", "Will this claim line be denied?", ("claim_precheck",), denial_rows,
                        baseline=lambda x: bool(x.get("em_no25_with_proc")),
                        baseline_label="Rule: a visit code billed with a same-day procedure and no modifier 25 is denied",
                        objective="Predict which claim lines a payer will deny before the claim is sent, so they're fixed first.", stage="claim")]


TEMPLATES = [
    AgentTemplate(
        key="claim_follow_up", acts_at=["claim"], name="Claim follow-up", industry="healthcare",
        purpose="Chase claims that went out and never got an answer, before the filing limit passes.",
        instructions=["Every night, list claims sent more than 30 days ago with no remittance, oldest first, by payer.",
                      "Check each one's status (clearinghouse claim status, or the payer portal) and say what the payer has.",
                      "Resend or correct only after a person approves; never contact a payer without approval."],
        tools=["read:claims", "read:remits", "clearinghouse.responses"],
        permissions=["read:claims", "read:remits", "create:reports"],
        triggers=["nightly sweep", "835 uploaded"],
        validation=["Every listed claim has a sent date and no remittance line", "A person approves any resend"],
        success_metrics=["claims older than 30 days with no answer", "dollars paid on chased claims"],
        existing_module="lost_money.py (claim and payment matching), agent_loop.py (resend proposals)"),
    AgentTemplate(
        key="documented_services_check", acts_at=["claim"], name="Documented services check", industry="healthcare",
        purpose="Catch services the note documents as done in the clinic that the claim leaves off.",
        instructions=["For each signed visit note, list services documented as done in the clinic (tests, X-rays, injections, procedures).",
                      "Compare with the codes on the draft claim; propose the missing line with the sentence that documents it.",
                      "Never add a service sent out to a lab or only ordered."],
        tools=["services.add_documented", "read:encounter_note", "read:claim_draft"],
        permissions=["read:encounters", "read:claims", "propose:claim_lines"],
        triggers=["visit note signed", "claim drafted"],
        validation=["The rule needs the service and words saying it was done here", "A biller approves each added line",
                    "Replay over past encounters before turning on"],
        success_metrics=["missed-service rate per 100 visits", "dollars paid on lines it added"],
        existing_module="services.py (used by Code a Note and the claim builder in main.py)"),
    AgentTemplate(
        key="claim_precheck", acts_at=["claim"], name="Pre-send claim check", industry="healthcare",
        purpose="Stop claims that would be denied for a preventable reason before they're sent.",
        instructions=["Run every claim through the money checks, NCCI edits and payer memory before sending.",
                      "Hold claims with a blocking issue and say which rule found it and how to fix it."],
        tools=["precheck.check_batch", "money_checks.check", "ncci_checker"],
        permissions=["read:claims", "read:remits", "propose:claim_hold"],
        triggers=["claim batch ready to send"],
        validation=["Every hold names the rule and reference", "Replay over last quarter's denials: share it would have caught"],
        success_metrics=["preventable denial rate", "first-pass acceptance rate"],
        existing_module="precheck.py, money_checks.py"),
    AgentTemplate(
        key="corrected_claim_agent", acts_at=["denied"], name="Corrected claim agent", industry="healthcare",
        purpose="Propose corrected claims and appeal letters for denials worth recovering.",
        instructions=["For each recoverable denial, build the corrected claim from the original 837, checked by the rules engine.",
                      "A person approves, edits or rejects; one idempotent send to the sandbox or the clearinghouse's test account."],
        tools=["agent_loop.tool_propose_fix", "agent_letters"],
        permissions=["read:claims", "read:remits", "propose:corrected_claim"],
        triggers=["835 uploaded", "nightly sweep"],
        validation=["agent_eval.py scorecard on 50 labeled cases", "Human approval on every send"],
        success_metrics=["dollars recovered", "approval rate", "days to payment"],
        existing_module="agent_loop.py, agent_review.py"),
    AgentTemplate(
        key="provider_coding_feedback", acts_at=["visit"], name="Provider coding feedback", industry="healthcare",
        purpose="Show a provider the corrections and denials on their own claims so habits change.",
        instructions=["Summarize the provider's corrected and denied lines by reason, with examples from their notes."],
        tools=["code_feedback"], permissions=["read:claims", "read:remits"], triggers=["monthly"],
        validation=["Reviewed by the clinic's billing lead before it's shared"],
        success_metrics=["provider's denial rate over the next 90 days"], existing_module="code_feedback.py"),
]

ADAPTER = Healthcare()

# The clinic's own Althais files as a connector, and the write channel that sends claim changes to the agents' review
# queue (agent_loop): imported here so they register whenever the healthcare adapter is in use.
from opsintel.adapters import healthcare_althais as _althais          # noqa: E402,F401
from opsintel.adapters import healthcare_claims as _claims            # noqa: E402,F401
