"""
agent_model.py: the agents' only door to a language model.

Every model call an agent makes goes through call(). It:
  * refuses unless the model is switched on (AGENT_MODEL=on) and the service is one covered by Google Cloud's BAA
    (AI_PROVIDER=vertex). A test passes its own fake client instead.
  * refuses a payload that still carries patient identifiers. Agents build payloads from codes, reason codes, payer
    names, dollars and reference text, never names, member IDs, claim numbers or dates; check_payload() is the guard
    that catches a mistake (deid.py finds what a person would recognize as identifying, plus the clinic's own claim
    numbers passed in `forbid`).
  * asks for JSON in a fixed shape and validates it with a pydantic schema; one retry with the validation error, then
    it gives up. Nothing that doesn't validate reaches a person.
  * returns the model name and the prompt version with the answer, so every proposal records exactly what wrote it.

Prompts live in PROMPTS with a version each. Changing a prompt means changing its version, and the eval
(agent_eval.py --appeals) is how the change is judged.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from typing import List, Optional, Type

from pydantic import BaseModel, ValidationError


class ModelOff(RuntimeError):
    """The model isn't available for agents: switched off, or not a BAA-covered service."""


class UnsafePayload(ValueError):
    """The payload still carries something that identifies a patient."""


class BadAnswer(ValueError):
    """The model's answer didn't fit the schema, twice."""


@dataclass
class Meta:
    model: str
    prompt: str
    prompt_version: str
    input_hash: str
    seconds: float
    attempts: int


PROMPTS = {
    "appeal_argument": ("appeal-v1.1", """You write the argument section of an insurance appeal letter for a medical clinic's biller.

Facts you have (and the only facts you may state):
{facts}

Payer policy and coding references (cite by id; use only what applies):
{references}

Rules:
- Write 2 to 4 short paragraphs arguing why the denial should be overturned, for this reason code and this service.
- State only facts given above. Anything the biller must supply from the chart or the payer (clinical details,
  authorization numbers, dates, plan provisions) goes in square brackets as an instruction, e.g.
  [From the visit note: the findings that made the test necessary]. Never invent clinical facts, numbers or dates.
- No patient names, member IDs, claim numbers or dates of service: the letter's header adds those.
- No dollar amounts: the payer pays its own fee schedule.
- Don't state what a payer's policy or contract says unless the references above say it; otherwise put it in brackets
  for the biller to cite.
- Don't describe the enclosures (the letter lists them after your paragraphs) and don't say what is attached.
- Plain, professional language. No markdown.

Answer with JSON only, in exactly this shape:
{{"paragraphs": ["...", "..."], "needs_from_biller": ["...", "..."], "citations": ["reference id", "..."]}}"""),
    "appeal_argument_chart": ("appeal-v2.1-chart", """You write the argument section of an insurance appeal letter for a medical clinic's biller.

Facts about the claim (state only these):
{facts}

The visit note, with the patient's identity removed ([PATIENT], [DATE 2026] and similar are placeholders; leave them as they are):
---
{note}
---

Payer policy and coding references (cite by id; use only what applies):
{references}

Rules:
- Write 2 to 4 short paragraphs arguing why the denial should be overturned, for this reason code and this service, using
  what the visit note documents: the findings, test results, decisions and any statement that a problem was separately
  evaluated. Paraphrase plainly; don't add anything the note doesn't say.
- For every clinical point you rely on, copy the supporting words from the note exactly into "chart_quotes" (short
  phrases, word for word, at least 4 words each).
- What the note doesn't answer and the biller must supply goes in square brackets as an instruction. Never invent
  clinical facts, numbers or dates.
- No patient names, member IDs, claim numbers or dates of service: the letter's header adds those.
- No dollar amounts: the payer pays its own fee schedule.
- Don't state what a payer's policy or contract says unless the references above say it; otherwise put it in brackets
  for the biller to cite.
- Don't describe the enclosures (the letter lists them after your paragraphs) and don't say what is attached.
- Plain, professional language. No markdown.

Answer with JSON only, in exactly this shape:
{{"paragraphs": ["...", "..."], "chart_quotes": ["...", "..."], "needs_from_biller": ["..."], "citations": ["reference id"]}}"""),
    "ops_chat": ("ops-chat-v1", """You are {agent_name}, an operational agent inside Althais, talking with a member of the organization's staff.
{agent_about}

What Althais knows about this organization right now (the only facts about the organization you may state):
---
{facts}
---

The conversation so far:
{history}

The person now asks:
{question}

Rules:
- Answer whatever they ask. If it's about this organization (its operations, problems found, money, records, agents,
  actions, outcomes), use only the facts above. If the facts don't cover it, say so plainly and say where in Althais to
  look (Discovery, Chat, Agents, Workflows, Intelligence, Integrations, Impact, Permissions). Never invent numbers,
  records, actions, outcomes or policies.
- For general questions (what a term means, how something works, advice, anything else), answer from general knowledge
  and make clear when the answer isn't drawn from their records.
- Say whether a dollar figure is observed in the records or estimated. Only call savings verified if the facts do.
- This chat can't take actions, approve changes or change permissions. If asked, explain how that's done in Althais
  (approvals in Discovery or Chat cards, permissions by an admin under Permissions).
- Placeholders in brackets, like [PATIENT] or [DATE 2026], stand for removed details: keep them, don't guess them, and
  never ask for patient identifiers.
- Be brief and plain. Markdown lists and **bold** are fine. Refer to findings as #id.

Answer with JSON only, in exactly this shape:
{{"answer": "...", "findings_used": [finding ids you relied on], "about_records": true or false}}"""),
}


class OpsChatAnswer(BaseModel):
    answer: str
    findings_used: List[int] = []
    about_records: bool = True


class AppealArgument(BaseModel):
    paragraphs: List[str]
    needs_from_biller: List[str] = []
    citations: List[str] = []
    chart_quotes: List[str] = []


def enabled(org: Optional[str] = None) -> bool:
    """On for every clinic with AGENT_MODEL=on, or only for the clinics listed in AGENT_MODEL_ORGS (separated by |),
    and only on a BAA-covered service (Vertex)."""
    import ai_client
    if ai_client.PROVIDER != "vertex":
        return False
    if os.environ.get("AGENT_MODEL", "").lower() == "on":
        return True
    listed = {o.strip() for o in os.environ.get("AGENT_MODEL_ORGS", "").split("|") if o.strip()}
    return bool(org) and org in listed


def model_name() -> str:
    import ai_client
    return ai_client.VERTEX_MODEL if ai_client.PROVIDER == "vertex" else "(none)"


_IDLIKE = re.compile(r"\b[A-Z]{1,4}-?\d{6,}\b|\b\d{9,}\b")   # member/account-style numbers (form names like CMS-20027 are fine)
_DATE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")


def check_payload(payload: dict, forbid: Optional[List[str]] = None) -> None:
    """Raise UnsafePayload if the payload carries an identifier. Codes (CPT, HCPCS, ICD-10, CARC) are fine."""
    import deid
    text = json.dumps(payload, ensure_ascii=False)
    for f in forbid or []:
        if f and len(f) >= 3 and f.lower() in text.lower():
            raise UnsafePayload("The payload contains the clinic's claim number or another identifier it was told to keep out.")
    if _DATE.search(text):
        raise UnsafePayload("The payload contains a date. Dates of service and birth stay out of model calls.")
    if _IDLIKE.search(text):
        raise UnsafePayload("The payload contains something that looks like a member, account or claim number.")
    for v in _strings(payload):
        s = deid.scrubber(v)
        if s.scrub(v) != v:
            raise UnsafePayload("The payload contains patient identifiers (" + ", ".join(sorted(s.found)) + ").")


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def _parse(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        t = t.rsplit("```", 1)[0]
    m = re.search(r"\{.*\}", t, re.S)
    if not m:
        raise ValueError("no JSON object in the answer")
    return json.loads(m.group(0))


def call(prompt_name: str, fields: dict, schema: Type[BaseModel], *, forbid: Optional[List[str]] = None, client=None,
         timeout: int = 40, org: Optional[str] = None, synthetic: bool = False):
    """(validated answer, Meta). `fields` fill the prompt; all of them are checked for identifiers first.
    synthetic=True is for the eval's made-up cases only: it runs on Vertex even while the agents' model is off."""
    version, template = PROMPTS[prompt_name]
    check_payload(fields, forbid)
    if client is None:
        import ai_client
        if not (enabled(org) or (synthetic and ai_client.PROVIDER == "vertex")):
            raise ModelOff("The agents' model is off (AGENT_MODEL=on, or the clinic in AGENT_MODEL_ORGS, with AI_PROVIDER=vertex).")
        import ai_client
        client = ai_client.make_client(timeout=timeout)
        name = model_name()
    else:
        name = getattr(client, "model_name", "test-model")
    prompt = template.format(**fields)
    t0 = time.time()
    messages = [{"role": "user", "content": prompt}]
    last = ""
    for attempt in (1, 2):
        r = client.chat.completions.create(model=name, messages=messages, response_format={"type": "json_object"}, temperature=0.2)
        last = r.choices[0].message.content or ""
        try:
            out = schema.model_validate(_parse(last))
            return out, Meta(model=name, prompt=prompt_name, prompt_version=version,
                             input_hash=hashlib.sha256(prompt.encode()).hexdigest(), seconds=round(time.time() - t0, 2), attempts=attempt)
        except (ValueError, ValidationError) as e:
            messages = messages + [{"role": "assistant", "content": last[:4000]},
                                   {"role": "user", "content": f"That didn't match the required JSON shape ({str(e)[:300]}). Answer again with the JSON only."}]
    raise BadAnswer("The model's answer didn't fit the required shape twice; nothing was proposed.")
