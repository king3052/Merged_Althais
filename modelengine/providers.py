"""The only way the engine talks to an outside AI company. Off until an admin authorizes it and adds the company's own keys.
Used for: measuring those models on the held-out test rows, answering what a specialized model isn't sure of, and passing on
requests from the company's programs that name one of those models. Each company's own API is used, so token counts are its own."""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from typing import List, Optional, Tuple

import httpx

# a fixed list, so a setting can't point the server at an arbitrary address
HOSTS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com", "groq": "https://api.groq.com/openai/v1",
         "google": "https://generativelanguage.googleapis.com/v1beta"}
OPENAI_STYLE = ("openai", "groq")
# $ per million tokens in and out: standard list prices from each company's own price page, read 2026-12-30. Discounts for cached or
# batched tokens aren't applied, so a cost worked out here is at most what the company is billed.
PRICES = {
    "openai/gpt-6.3-astra": (8, 40), "openai/gpt-6.2-sol": (2, 10), "openai/gpt-6.1-terra": (1, 5), "openai/gpt-6-luna": (.1, .5), "openai/gpt-5.1": (1.25, 10),
    "openai/gpt-4.1": (2, 8), "openai/gpt-4.1-mini": (.4, 1.6), "openai/gpt-4o": (2.5, 10), "openai/gpt-4o-mini": (.15, .6),
    "anthropic/claude-fable-5-2": (8, 40), "anthropic/claude-opus-5-6": (4, 20), "anthropic/claude-opus-5-5": (4, 20), "anthropic/claude-sonnet-5-6": (2, 10),
    "anthropic/claude-sonnet-5-5": (2, 10), "anthropic/claude-haiku-5-5": (.1, .5), "anthropic/claude-haiku-4-5": (1, 5),
    "google/gemini-4-carbon": (4, 20), "google/gemini-4-neon": (3, 15), "google/gemini-3.8-flash": (1.5, 7.5), "google/gemini-3.5-flash-lite": (.3, 2.5),
}
FAMILY = ((r"(gpt-|o\d|chatgpt)", "openai"), (r"claude-", "anthropic"), (r"gemini-", "google"))
ROOM = 8000             # these models think before they answer, and that counts against the limit; only what is used is billed


class Refused(RuntimeError):
    pass


class Failed(RuntimeError):
    """The provider answered with an error. `code` is its HTTP status; the message never holds its body, which can echo the request."""

    def __init__(self, msg: str, code: int = 0):
        super().__init__(msg)
        self.code = code


def connections(cfg: dict) -> dict:
    """{provider: {key, may_train}}: the fallback provider set up before there could be several counts too."""
    out = {k: v for k, v in (cfg.get("connections") or {}).items() if k in HOSTS and v.get("key")}
    p = cfg.get("provider") or {}
    if p.get("name") in HOSTS and p.get("key"):
        out[p["name"]] = {**out.get(p["name"], {}), "key": p["key"]}
    return out


def split(cfg: dict, name: str) -> Optional[Tuple[str, str]]:
    """'openai/gpt-x', or just 'gpt-x' as a program already sends it -> (provider, model)."""
    a, _, b = (name or "").partition("/")
    if a in HOSTS and b:
        return a, b
    for pat, who in FAMILY:
        if re.match(pat, name or ""):
            return who, name
    p = cfg.get("provider") or {}
    return (p["name"], name) if name and name == p.get("model") and p.get("name") in HOSTS else None


def why_not(cfg: dict, who: str = "") -> str:
    """'' when requests may go to `who` (or, unnamed, to the fallback provider)."""
    p = cfg.get("provider") or {}
    if not cfg.get("external_ok"):
        return "Sending to outside AI providers isn't authorized (Security and Permissions)."
    if (who and who not in connections(cfg)) or (not who and (p.get("name") not in HOSTS or not p.get("key") or not p.get("model"))):
        return f"{who} isn't connected (Security and Permissions)." if who else "No outside AI provider is set up (Security and Permissions)."
    if os.environ.get("K_SERVICE") and os.environ.get("ALLOW_UNCOVERED_AI") != "1":      # the same rule as ai_client.make_client
        return "This server holds real clinic data, so it only calls AI services covered by a business associate agreement."
    return ""


def rate(cfg: dict, who: str, model: str) -> Optional[Tuple[float, float]]:
    """($ per million tokens in, out): what the admin typed for the fallback model, else the list price, else not known."""
    p = cfg.get("provider") or {}
    if (who, model) == (p.get("name"), p.get("model")) and cfg.get("price_in") is not None and cfg.get("price_out") is not None:
        return cfg["price_in"], cfg["price_out"]
    own = (cfg.get("prices") or {}).get(f"{who}/{model}")
    if own:
        return tuple(own)
    if (who, model) == ("google", "gemini-3.8-flash") and dt.date.today() < dt.date(2027, 1, 1):      # its introductory price
        return .75, 3.75
    return PRICES.get(f"{who}/{model}")


def _post(url: str, headers: dict, body: dict, transport, who: str) -> dict:
    with httpx.Client(timeout=120, transport=transport) as c:
        r = c.post(url, headers=headers, json=body)
    if r.status_code != 200:
        raise Failed(f"{who} answered {r.status_code}", r.status_code)
    return r.json()


def _openai(who, key, model, messages, room, extra, transport):
    d = _post(HOSTS[who] + "/chat/completions", {"Authorization": "Bearer " + key},
              {"max_completion_tokens" if who == "openai" else "max_tokens": room, **extra, "model": model, "messages": messages}, transport, who)
    u, ch = d.get("usage") or {}, (d.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    return msg.get("content") or "", u.get("prompt_tokens"), u.get("completion_tokens"), {"finish": ch.get("finish_reason") or "stop", "message": msg}


def _anthropic(who, key, model, messages, room, extra, transport):
    import anthropic
    system = "\n\n".join(m["content"] for m in messages if m["role"] in ("system", "developer"))
    try:
        with anthropic.Anthropic(api_key=key, base_url=HOSTS[who], max_retries=0, timeout=120, http_client=httpx.Client(transport=transport, timeout=120) if transport else None) as c:
            r = c.messages.create(model=model, max_tokens=room, messages=[m for m in messages if m["role"] in ("user", "assistant")], **({"system": system} if system else {}))
    except anthropic.APIStatusError as e:
        raise Failed(f"{who} answered {e.status_code}", e.status_code)
    except anthropic.APIConnectionError:
        raise Failed(f"{who} couldn't be reached")
    u = r.usage
    tin = (u.input_tokens or 0) + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
    text = "" if r.stop_reason == "refusal" else "".join(b.text for b in r.content if b.type == "text")
    return text, tin, u.output_tokens, {"finish": {"max_tokens": "length", "refusal": "content_filter"}.get(r.stop_reason, "stop")}


def _google(who, key, model, messages, room, extra, transport):
    if not re.fullmatch(r"[\w.\-]+", model):
        raise Refused("That isn't a model name.")
    system = "\n\n".join(m["content"] for m in messages if m["role"] in ("system", "developer"))
    body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in messages if m["role"] in ("user", "assistant")],
            "generationConfig": {"maxOutputTokens": room}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    d = _post(f"{HOSTS[who]}/models/{model}:generateContent", {"x-goog-api-key": key}, body, transport, who)
    u, c = d.get("usageMetadata") or {}, (d.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []) if not p.get("thought"))
    return text, u.get("promptTokenCount"), (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0) if u else None, \
        {"finish": "length" if c.get("finishReason") == "MAX_TOKENS" else "stop"}


def call(cfg: dict, messages: List[dict], max_tokens: int = ROOM, transport=None, to: Optional[Tuple[str, str]] = None, extra: Optional[dict] = None) -> dict:
    """{o, ms, cost, tin, tout, provider, model, finish}. The text must already be redacted by the caller. `to` is (provider, model);
    without it the fallback provider is used. `extra` is passed on to OpenAI-style providers as it is."""
    bad = why_not(cfg, to[0] if to else "")
    if bad:
        raise Refused(bad)
    who, model = to or (cfg["provider"]["name"], cfg["provider"]["model"])
    t = time.perf_counter()
    o, tin, tout, more = (_anthropic if who == "anthropic" else _google if who == "google" else _openai)(
        who, connections(cfg)[who]["key"], model, messages, max_tokens, extra or {}, transport)
    ms, r = (time.perf_counter() - t) * 1000, rate(cfg, who, model)
    return {"o": o.strip(), "ms": ms, "tin": tin, "tout": tout, "provider": who, "model": model, **more,
            "cost": None if r is None or tin is None or tout is None else (tin * r[0] + tout * r[1]) / 1e6}


def instructions(kind: str, system: str, known: List[str]) -> str:
    """What the comparison model is told, so it gets a fair chance: the task's own prompt plus the allowed answers."""
    if kind == "classification":
        return (system + "\n\n" if system else "") + "Answer with exactly one of these labels and nothing else:\n" + "\n".join(known)
    if kind == "extraction":
        return (system + "\n\n" if system else "") + "Answer with one JSON object with exactly these keys and nothing else: " + ", ".join(known)
    return system
