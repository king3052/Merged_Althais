"""The optional model step: a one-sentence hypothesis for a computed finding, from de-identified aggregates only.

The model never creates a finding and never states a number: it gets the finding's type, title and its counts (codes,
payer names, rates, minutes; no claim numbers, dates, staff refs or names), and answers in a fixed JSON shape through
agent_model.call, which refuses unless the provider is the BAA-covered one (Vertex) and the model is switched on, and
checks the payload for identifiers. Its text is stored as a labelled hypothesis next to the computed evidence.

GA status: Gemini on Vertex AI (generateContent) is generally available and listed under Google Cloud's BAA; nothing here
uses a Preview feature. With the model off (the default) this step does nothing.
"""
from __future__ import annotations

import json
import re
from typing import List

from pydantic import BaseModel, Field, field_validator

import agent_model

PROMPT = "program_hypothesis"
agent_model.PROMPTS.setdefault(PROMPT, ("program-hypothesis-v1", """You help a medical clinic's billing team understand a problem that
Althais's analysis found in the clinic's own records. The numbers below were computed from the records; they are facts.

Problem type: {finding_type}
Summary: {title}
Computed evidence (aggregates only): {counts}

Write ONE sentence (at most 40 words) with the most likely operational cause worth checking first, phrased as a
hypothesis ("Likely ...", "Possibly ..."). Do not state any number, percentage, dollar amount or date. Do not invent
facts about specific patients or claims.

Answer as JSON: {{"hypothesis": "..."}}"""))


class Hypothesis(BaseModel):
    hypothesis: str = Field(min_length=10, max_length=320)

    @field_validator("hypothesis")
    @classmethod
    def no_numbers(cls, v: str) -> str:
        if re.search(r"\d", v):
            raise ValueError("The hypothesis must not contain numbers.")
        return v.strip()


SAFE_COUNT_KEYS = {"lines", "denied", "rate", "baseline_rate", "z", "carc", "carc_kind", "lift", "usual_paid", "staff", "runs",
                   "benchmark_min", "looped", "extra_min_per_loop", "handoffs", "median_wait_hours", "fastest_quarter_hours",
                   "from_role", "to_role", "paid_lines", "short_lines", "median", "items", "apps", "median_min"}


def payload(f: dict) -> dict:
    """What the model may see: the type, the title, and whitelisted aggregate counts. No claim ids, staff refs or dates."""
    counts = {k: v for k, v in ((f.get("evidence") or {}).get("counts") or {}).items() if k in SAFE_COUNT_KEYS}
    title = re.sub(r"\b(?:the week of|the (?:7|14) days to) \S+", "a recent week", f.get("title") or "")
    return {"finding_type": f.get("finding_type", ""), "title": title[:200], "counts": json.dumps(counts, default=str)[:1500]}


def annotate(org: str, found: List[dict], client=None, limit: int = 10) -> int:
    """Add a hypothesis to the top findings. Returns how many got one. Silent no-op while the model is off."""
    if client is None and not agent_model.enabled(org):
        return 0
    n = 0
    for f in found[:limit]:
        try:
            ans, meta = agent_model.call(PROMPT, payload(f), Hypothesis, client=client, org=org)
        except Exception:                        # noqa: BLE001  (model off, identifier found, bad answer: no hypothesis)
            continue
        f["hypothesis"] = f"Hypothesis ({meta.model}, {meta.prompt_version}): {ans.hypothesis}"
        n += 1
    return n
