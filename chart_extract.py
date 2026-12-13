"""
chart_extract.py: AI chart review, step 3. A visit note in, documented facts out, then the rules (em_engine.py) decide.

    note ─► de-identify (deid.py) ─► model fills em_engine.FACTS_SCHEMA (facts + verbatim quotes, never a level or code)
         ─► em_engine.review(): quote check, MDM/time rules, under/over, documented-but-not-billed
         ─► quotes put back into the note's own words for the coder (deid.restore)

Backends (any of them, chosen by the caller; the eval compares them on the same notes):
  gemini     Gemini on Vertex through ai_client (production's provider; covered by the Google Cloud BAA when
             AI_PROVIDER=vertex). Model: CHART_MODEL, default ai_client.VERTEX_MODEL.
  openai     Any OpenAI-compatible chat server: vLLM, Ollama, a Model Garden endpoint, Cloud Run with a GPU. This is how
             MedGemma 2 runs. CHART_BASE_URL, CHART_MODEL, and CHART_API_KEY (or CHART_GCLOUD_TOKEN=1 to use
             `gcloud auth print-access-token`, for a Model Garden endpoint).

Privacy rules, enforced here, not left to callers:
  * A real note (synthetic=False) is only sent to a backend marked BAA-covered: gemini when AI_PROVIDER=vertex, or an
    openai backend only when CHART_BACKEND_BAA=1 (a server running inside Althais's own GCP project). Otherwise it raises.
  * The model only ever sees the de-identified note. Nothing here logs note text or model output.
  * No fine-tuning, no training: the note goes in for one answer and is not kept by this module.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from typing import Callable, List, Optional

import em_engine as em

PROMPT_VERSION = "chart-extract-v1"

SYSTEM = f"""You read one urgent care visit note and extract what it DOCUMENTS, as facts, into the JSON schema given.
You never choose a visit level or any billing code: rules outside you do that from your facts.

Rules:
- Every fact needs "quote": words copied exactly from the note (a short phrase is enough). If you can't quote it, leave the
  fact out. Never paraphrase inside a quote. Never add a fact the note doesn't say.
- problems: each problem the clinician EVALUATED OR TREATED at this visit (addressed=true). A problem only listed in the
  history (PMH) and not managed today is addressed=false. Pick its type:
{chr(10).join(f"    {k}: {v[1]}" for k, v in em.PROBLEM_TYPES.items())}
  An acute illness with systemic symptoms means fever, chills, tachycardia or similar whole-body effects from it.
- tests: each UNIQUE test ordered, or whose result was reviewed, once per test (a test ordered and reviewed counts once).
  read_billed_here=true only for imaging or an ECG done in this clinic whose reading this clinic bills.
- external_notes: prior records from another clinician or facility that were reviewed, one per source.
- independent_historian: someone other than the patient (parent, family, caregiver) gave the history.
- independent_interpretation: the clinician's own read of a test another clinician performs and bills (e.g. images
  brought from another hospital). billed_by_this_clinic=true if this clinic bills that reading.
- discussion_with_external: the clinician discussed management with an outside physician or appropriate source.
- risk: management decisions, each with its type:
{chr(10).join(f"    {k}: {v[1]}" for k, v in em.RISK_TYPES.items())}
  rx_drug_management = a prescription drug started, continued, stopped or changed (including one given in clinic).
  hospitalization_decision = sending to or discussing the ED/admission, whether or not the patient agrees.
- total_minutes: only if the note states the clinician's total time on the date (a number of minutes). Otherwise null.
- procedures: services done in clinic: injection (with the drug and dose), nebulizer (with the drug), venipuncture,
  poc_test (point-of-care test), other (laceration repair, I&D, splinting...). "what" names it, including the drug.
Return only the JSON object."""


class BackendError(RuntimeError):
    pass


class NotCovered(PermissionError):
    pass


# ── backends: each is a function (system, user_text) -> raw JSON text ──

def gemini_backend(model: Optional[str] = None, timeout: int = 90) -> Callable[[str, str], str]:
    import ai_client
    client = ai_client.make_client(timeout=timeout)
    name = model or os.environ.get("CHART_MODEL") or ai_client.VERTEX_MODEL

    def call(system: str, user: str) -> str:
        r = client.chat.completions.create(
            model=name, temperature=0, max_completion_tokens=4000,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_schema", "json_schema": {"name": "visit_facts", "strict": True, "schema": em.FACTS_SCHEMA}})
        return r.choices[0].message.content or ""
    call.label = f"gemini:{name}"
    call.covered = getattr(ai_client, "PROVIDER", "") == "vertex"
    return call


def _gcloud_token() -> str:
    import subprocess
    return subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, timeout=30, check=True).stdout.strip()


def openai_backend(base_url: Optional[str] = None, model: Optional[str] = None, api_key: Optional[str] = None,
                   timeout: int = 180) -> Callable[[str, str], str]:
    """An OpenAI-compatible /chat/completions server (vLLM, Ollama, a Model Garden endpoint). The schema is sent as
    response_format json_schema, which vLLM and recent Ollama enforce while decoding."""
    base = (base_url or os.environ.get("CHART_BASE_URL") or "http://localhost:11434/v1").rstrip("/")
    name = model or os.environ.get("CHART_MODEL") or "medgemma2"
    key = api_key or os.environ.get("CHART_API_KEY", "")

    def call(system: str, user: str) -> str:
        token = _gcloud_token() if os.environ.get("CHART_GCLOUD_TOKEN") == "1" else key
        body = {"model": name, "temperature": 0, "max_tokens": 4000,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "visit_facts", "strict": True, "schema": em.FACTS_SCHEMA}}}
        req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read())
        except Exception as e:                       # never include the request body: it holds the note
            raise BackendError(f"{name} at {base}: {type(e).__name__}: {str(e)[:200]}") from None
        return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    call.label = f"openai:{name}"
    call.covered = os.environ.get("CHART_BACKEND_BAA") == "1"
    return call


def backend_from_env() -> Callable[[str, str], str]:
    return openai_backend() if os.environ.get("CHART_BACKEND", "gemini") == "openai" else gemini_backend()


# ── parsing what came back ──

def parse_facts(text: str) -> dict:
    """The model's JSON, tolerating a code fence or a thinking preamble. Missing keys become empty, never guessed."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    if not t.startswith("{"):
        m = re.search(r"\{.*\}", t, re.S)
        t = m.group(0) if m else "{}"
    try:
        data = json.loads(t)
    except json.JSONDecodeError as e:
        raise BackendError(f"not JSON ({e.msg})") from None
    if not isinstance(data, dict):
        raise BackendError("not a JSON object")
    out = {k: data.get(k) for k in em.FACTS_SCHEMA["required"]}
    for k in ("problems", "tests", "external_notes", "independent_interpretation", "risk", "procedures"):
        out[k] = [x for x in (out[k] or []) if isinstance(x, dict)]
    for k in ("independent_historian", "discussion_with_external", "total_minutes"):
        out[k] = out[k] if isinstance(out[k], dict) else None
    return out


# ── one visit ──

def review_note(note: str, billed_codes: List[str], backend: Callable[[str, str], str], synthetic: bool = False,
                header: str = "") -> dict:
    """Facts from the note by the model, the level and missed services by the rules. A suggestion for a coder."""
    if not synthetic and not getattr(backend, "covered", False):
        raise NotCovered(f"{getattr(backend, 'label', 'this backend')} isn't covered by a BAA: real notes can't be sent to it.")
    import deid
    s = deid.scrubber(header, note)
    clean = s.scrub(note)
    started = time.monotonic()
    raw = backend(SYSTEM, f"Visit note (identifiers removed):\n\n{clean}")
    seconds = round(time.monotonic() - started, 2)
    facts = parse_facts(raw)
    out = em.review(facts, clean, billed_codes)          # quotes are checked against the note the model saw
    out.update({"prompt": PROMPT_VERSION, "backend": getattr(backend, "label", ""), "seconds": seconds, "facts": facts,
                "n_facts": _count(facts)})
    if out.get("em"):
        out["em"]["evidence"] = [dict(ev, quote=s.restore(ev["quote"])) for ev in out["em"]["evidence"]]
    out["missed"] = [dict(m, quote=s.restore(m.get("quote", ""))) for m in out["missed"]]
    return out


def _count(facts: dict) -> int:
    n = sum(len(facts.get(k) or []) for k in ("problems", "tests", "external_notes", "independent_interpretation", "risk", "procedures"))
    return n + sum(1 for k in ("independent_historian", "discussion_with_external", "total_minutes") if facts.get(k))
