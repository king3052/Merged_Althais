"""
agent_letters.py: the appeal agent. Denials that need a letter (not a corrected claim) become letter proposals in the
same review queue as everything else.

How a letter is made
  1. The header comes from recovery.draft_letter: payer, Re: line, patient, member ID, claim numbers, date of service,
     clinic and NPI. These are filled in by code from the case, never by a model.
  2. The argument is the model's, when the agents' model is on (agent_model.enabled()): it gets only codes, reason
     codes and their meaning, the payer's name, dollars and payer-policy references (policy_knowledge.py). No names,
     member IDs, claim numbers or dates go to it, and agent_model.check_payload() refuses a payload that has them.
     With the model off, the argument is recovery.py's fixed template for that kind of denial.
  3. Checks on the model's argument: every number it states has to appear in the facts or the references it was
     given (an invented number blocks the proposal), and it may cite only references it was shown.
  4. Anything a person must supply stays in [square brackets]. A letter with brackets left can't be approved: the
     biller edits it in the queue first.

Approval doesn't send anything: the clinic mails, faxes or uploads the letter. The ledger still waits for the payer's
answer in the next 835 and records what was paid.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

import lost_money as lm

LETTER_KINDS = ("appeal", "reconsideration")
_NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")


def appeal_facts(case) -> str:
    """The facts the model may use: no identifiers, no dates."""
    carc = case.carc or ""
    kind = lm.CARC_KIND.get(carc, "review")
    lines = [f"Payer: {case.payer or 'the payer'}",
             f"Service (procedure code): {case.code or 'not given'}",
             f"Denial reason code: CARC {carc} ({lm.CARC.get(carc, 'meaning not on file')})" if carc else "Denial reason code: none on the remittance",
             f"Kind of denial: {kind}",
             f"Amount the clinic expects if overturned: ${case.expected or 0:,.2f}"]
    if (case.payer or "").lower().startswith("medicare") and "advantage" not in (case.payer or "").lower():
        lines.append("This is Original Medicare: the appeal is a redetermination (form CMS-20027).")
    return "\n".join(lines)


def references(case, k: int = 4) -> List[dict]:
    try:
        import policy_knowledge as pk
        q = " ".join(x for x in (case.payer, case.code, f"CARC {case.carc}", lm.CARC.get(case.carc or "", ""),
                                 lm.CARC_KIND.get(case.carc or "", ""), "appeal") if x)
        return [{"id": h.id, "text": h.text[:900]} for h in pk.search(q, k=k)]
    except Exception:
        return []


def invented_numbers(paragraphs: List[str], allowed_text: str) -> List[str]:
    """Numbers in the argument that appear nowhere in what the model was given."""
    def norm(x):
        return x.replace("$", "").replace(",", "").rstrip("%").rstrip(".")
    allowed = {norm(m) for m in _NUM.findall(allowed_text)}
    out = []
    for p in paragraphs:
        for m in _NUM.findall(re.sub(r"\[[^\]]*\]", "", p)):
            n = norm(m)
            if n and n not in allowed and n not in out:
                out.append(n)
    return out


def placeholders(text: str) -> List[str]:
    return re.findall(r"\[[^\]]{2,300}\]", text or "")


def compose(template: str, paragraphs: List[str]) -> str:
    """The template letter with its argument replaced by the model's paragraphs."""
    head, sep, rest = template.partition("To whom it may concern:\n\n")
    if not sep:
        return template
    _, sep2, tail = rest.partition("\n\nEnclosed:")
    return head + sep + "\n\n".join(p.strip() for p in paragraphs if p.strip()) + (sep2 + tail if sep2 else "")


def propose_letter(db, org: str, case, client=None) -> Tuple[dict, dict]:
    """(proposal fields, meta). The letter, its open placeholders, flags and what wrote it."""
    import agent_model
    import billing_activation as ba
    import recovery
    doc = recovery._open(case)
    _, profile = ba.load_profile(db, org, create=False)
    template = recovery.draft_letter(case, doc, profile or {})
    flags, citations, needs = [], [], []
    meta = {"model": "none (template)", "prompt_version": "", "input_hash": ""}
    letter = template
    use_model = case.kind == "appeal" and (client is not None or agent_model.enabled())
    if use_model:
        facts = appeal_facts(case)
        refs = references(case)
        ref_text = "\n".join(f"[{r['id']}] {r['text']}" for r in refs) or "(none found)"
        forbid = [x for x in (case.claim_id, case.payer_claim_id, doc.get("patient"), doc.get("member_id"), case.dos) if x]
        try:
            out, m = agent_model.call("appeal_argument", {"facts": facts, "references": ref_text}, agent_model.AppealArgument,
                                      forbid=forbid, client=client)
            meta = {"model": m.model, "prompt_version": m.prompt_version, "input_hash": m.input_hash}
            bad = invented_numbers(out.paragraphs, facts + "\n" + ref_text)
            if bad:
                flags.append({"severity": "error", "code": "invented_number",
                              "message": f"The draft states numbers it wasn't given ({', '.join(bad[:5])}). Check them against the chart, or remove them."})
            unknown = [c for c in out.citations if c not in {r["id"] for r in refs}]
            if unknown:
                flags.append({"severity": "error", "code": "unknown_citation", "message": f"The draft cites references it wasn't shown ({', '.join(unknown[:3])})."})
            citations = [c for c in out.citations if c not in unknown]
            needs = out.needs_from_biller
            letter = compose(template, out.paragraphs)
        except agent_model.UnsafePayload as e:          # never send it; fall back to the template
            flags.append({"severity": "warn", "code": "model_skipped", "message": f"The model wasn't used: {e}"})
        except (agent_model.ModelOff, agent_model.BadAnswer) as e:
            flags.append({"severity": "warn", "code": "model_skipped", "message": f"The model wasn't used: {e}"})
    open_ = placeholders(letter)
    return ({"letter": letter, "placeholders": open_, "citations": citations, "needs_from_biller": needs, "flags": flags,
             "blocked": any(f["severity"] == "error" for f in flags)}, meta)
