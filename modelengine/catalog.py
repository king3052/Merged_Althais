"""Models the engine can start from, and which to try for a workload. License, size and revision were read from each model's
Hugging Face page on 2026-12-30; a revision is pinned so a repository can't change under us."""
from __future__ import annotations

import os
from typing import Dict, List, Optional

GB = 1024 ** 3
MODELS: Dict[str, dict] = {m["repo"]: m for m in [
    {"family": "MiniLM", "repo": "sentence-transformers/all-MiniLM-L6-v2", "params": 22713728, "license": "apache-2.0", "rev": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41", "use": "embedding"},
    {"family": "BGE", "repo": "BAAI/bge-small-en-v1.5", "params": 33360000, "license": "mit", "rev": "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a", "use": "embedding"},
    {"family": "E5", "repo": "intfloat/e5-small-v2", "params": 33360000, "license": "mit", "rev": "ffb93f3bd4047442299a41ebb6fa998a38507c52", "use": "embedding"},
    {"family": "SmolLM", "repo": "HuggingFaceTB/SmolLM2-135M-Instruct", "params": 134515008, "license": "apache-2.0", "rev": "12fd25f77366fa6b3b4b768ec3050bf629380bac", "use": "llm"},
    {"family": "SmolLM", "repo": "HuggingFaceTB/SmolLM2-360M-Instruct", "params": 361821120, "license": "apache-2.0", "rev": "a10cc1512eabd3dde888204e902eca88bddb4951", "use": "llm"},
    {"family": "Qwen", "repo": "Qwen/Qwen2.5-0.5B-Instruct", "params": 494032768, "license": "apache-2.0", "rev": "7ae557604adf67be50417f59c2c2f167def9a775", "use": "llm"},
    {"family": "Qwen", "repo": "Qwen/Qwen2.5-1.5B-Instruct", "params": 1543714304, "license": "apache-2.0", "rev": "989aa7980e4cf806f80c7fef2b1adb7bc71aa306", "use": "llm"},
    {"family": "DeepSeek", "repo": "deepseek-ai/DeepSeek-R1-Distill-Qwen-1.5B", "params": 1777088000, "license": "mit", "rev": "ad9f0ae0864d7fbcd1cd905e3c6c5b069cc8b562", "use": "llm"},
    {"family": "Mistral", "repo": "mistralai/Mistral-7B-Instruct-v0.3", "params": 7248023552, "license": "apache-2.0", "rev": "c170c708c41dac9275d15a8fff4eca08d52bab71", "use": "llm"},
    {"family": "Gemma", "repo": "google/gemma-3-270m-it", "params": 268098176, "license": "gemma", "rev": "ac82b4e820549b854eebf28ce6dedaf9fdfa17b3", "use": "llm", "gated": True},
    {"family": "Gemma", "repo": "google/gemma-3-1b-it", "params": 999885952, "license": "gemma", "rev": "dcc83ea841ab6100d6b47a070329e1ba4cf78752", "use": "llm", "gated": True},
    {"family": "Llama", "repo": "meta-llama/Llama-3.2-1B-Instruct", "params": 1235814400, "license": "llama3.2", "rev": "9213176726f574b556790deb65791e0c5aa438b6", "use": "llm", "gated": True},
]}
OPEN = ("apache-2.0", "mit")                      # no extra terms to accept; Gemma's and Llama's licenses are for a person to agree to


def memory() -> int:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return 8 * GB


BYTES = {"lora": 10, "sft": 18, "qlora": 1.6}      # memory to train, per weight: full precision with activations; plus gradients and Adam's two moments; 4-bit


def why_not(m: dict, method: str = "lora", gb: Optional[float] = None) -> str:
    """'' when this machine (or a rented GPU with `gb` of memory) can train it, else the reason."""
    if m["license"] not in OPEN:
        return f"Its {m['license']} license has terms your company must accept first"
    need = m["params"] * (BYTES[method] if m["use"] == "llm" else 4)
    have = gb * GB * 0.9 if gb else memory() * 0.6
    if need > have:
        return f"Training needs about {need / GB:.0f} GB of memory; this server has {memory() / GB:.0f} GB"
    return ""


def table() -> List[dict]:
    return [{**{k: m.get(k) for k in ("family", "repo", "params", "license", "use")}, "blocked": why_not(m) and why_not(m, "qlora")} for m in MODELS.values()]


def _c(kind: str, repo: str = "", **k) -> dict:
    m = MODELS.get(repo)
    return {"kind": kind, "base": repo or None, "revision": m["rev"] if m else None, "license": m["license"] if m else "Your own model (scikit-learn, BSD)", **k}


def plan(kind: str, round_no: int, seconds: float) -> List[dict]:
    """What to try in this round. Cheap models first; language models only where the task needs one or the cheap ones fell short."""
    ok = [r for r, m in MODELS.items() if m["use"] == "llm" and not why_not(m)]
    small, mid = "HuggingFaceTB/SmolLM2-135M-Instruct", "Qwen/Qwen2.5-0.5B-Instruct"
    embed = "sentence-transformers/all-MiniLM-L6-v2"
    if kind == "classification":
        rounds = [[_c("linear", trials=12, seconds=45), _c("embed", embed, trials=12, seconds=45)],
                  [_c("linear", trials=40, seconds=90), _c("embed", embed, trials=40, seconds=90), _c("lora", small, epochs=4, lr=2e-4)],
                  [_c("lora", mid, epochs=4, lr=1e-4)]]
    else:
        rounds = [[_c("base", mid), _c("lora", small, epochs=3, lr=2e-4)],
                  [_c("lora", mid, epochs=3, lr=2e-4)],
                  [_c("lora", mid, epochs=6, lr=1e-4, r=32)]]
    if round_no >= len(rounds):
        return []
    out = [c for c in rounds[round_no] if c["base"] is None or c["base"] == embed or c["base"] in ok]
    llms = sum(c["kind"] == "lora" for c in out)
    for n, c in enumerate(out):
        c["key"] = f"r{round_no + 1}c{n + 1}"
        if c["kind"] == "lora":
            c["seconds"] = max(30, int(seconds * 0.6 / max(1, llms)))        # leave time for testing
    return out


LMS = ("lora", "qlora", "sft", "base")
SMALL, MID, LARGE = "HuggingFaceTB/SmolLM2-135M-Instruct", "Qwen/Qwen2.5-0.5B-Instruct", "Qwen/Qwen2.5-1.5B-Instruct"
HUGE = "mistralai/Mistral-7B-Instruct-v0.3"
MINI, BGE, E5 = "sentence-transformers/all-MiniLM-L6-v2", "BAAI/bge-small-en-v1.5", "intfloat/e5-small-v2"


def signature(c: dict) -> str:
    """Two candidates with the same signature are the same experiment."""
    return "|".join(str(c.get(k)) for k in ("kind", "base", "data", "lr", "r", "epochs", "trials", "student", "teacher"))


def options(kind: str, cause: str, best: dict, data: List[str], gb: Optional[float]) -> List[dict]:
    """Experiments that address one cause, most promising first. `data` names the dataset configurations that exist;
    `best` is the leading candidate so far."""
    top = {k: best[k] for k in ("kind", "base") if k in best}
    clf, same = kind == "classification", best["kind"] if best["kind"] in ("linear", "embed", "lora", "qlora", "sft") else "lora"
    base = best["base"] or (MINI if clf else SMALL)
    again = (lambda **k: _c(same, "" if same == "linear" else base, **k))       # the leader's own recipe, with one thing changed
    lm = [_c("lora", MID, epochs=4, lr=1e-4), _c("lora", LARGE, epochs=3, lr=1e-4), _c("qlora", LARGE, epochs=3, lr=2e-4), _c("qlora", HUGE, epochs=2, lr=2e-4)]
    if cause == "data":
        out = ([again(data="synthetic", trials=20, seconds=60) if same in ("linear", "embed") else again(data="synthetic", epochs=3)] if "synthetic" in data else [])
        if "pool" in data and same != "linear":
            out.append(_c("distill", "" if clf else base, student="linear" if clf else "lm", teacher=best.get("pid", ""), epochs=3))
        return out + ([] if clf else [_c("lora", MID, epochs=3, lr=2e-4)])
    if cause == "examples":
        return [again(data="clean", trials=20, seconds=60)] if "clean" in data and same in ("linear", "embed") else [again(data="clean", epochs=3)] if "clean" in data else []
    if cause == "settings":
        if same in ("linear", "embed"):
            return [again(trials=60, seconds=120)]
        return [again(epochs=8, lr=2e-4), again(epochs=5, lr=5e-5, r=32), again(epochs=5, lr=5e-4)]
    heads = [_c("embed", BGE, trials=20, seconds=60), _c("embed", E5, trials=20, seconds=60)] if clf else []
    return heads + ([_c("lora", SMALL, epochs=4, lr=2e-4)] if clf else []) + lm[:1] + [_c("sft", SMALL, epochs=4, lr=5e-5)] + lm[1:]


def footprint(c: dict) -> float:
    """Roughly how many megabytes a candidate's weights take when it runs."""
    p = (MODELS.get(c.get("base") or "") or {}).get("params", 0) / 1e6
    return 0.1 if c["kind"] == "linear" or c.get("student") == "linear" else p * (4 if c["kind"] == "embed" else .6 if c["kind"] in ("qlora", "quant") else 2)


def smaller(kind: str, c: dict) -> List[dict]:
    """What to train when someone asks for a smaller version of model `c`. Empty when it is already the smallest there is."""
    if kind == "classification":
        out = [_c("linear", trials=40, seconds=90), _c("embed", MINI, trials=20, seconds=60)]
    else:
        out = [_c("lora", SMALL, epochs=4, lr=2e-4), _c("qlora", SMALL, epochs=4, lr=2e-4)]
    out = [x for x in out if footprint(x) < .9 * footprint(c)][:1]
    return [{**x, "key": f"r1c{n + 1}"} for n, x in enumerate(out)]


def stronger(kind: str, c: dict) -> List[dict]:
    """What to train first when someone asks for a more accurate version of model `c`."""
    if kind == "classification":
        out = [_c("embed", BGE, trials=40, seconds=90), _c("embed", MINI, trials=60, seconds=90)]
        if c["kind"] in LMS:
            out.append(_c("lora", MID, epochs=4, lr=1e-4))
    else:
        out = [_c("lora", SMALL, epochs=6, lr=2e-4)] if c.get("base") == SMALL else [_c("lora", MID, epochs=6, lr=1e-4, r=32)]
    return [{**x, "key": f"r1c{n + 1}"} for n, x in enumerate(x for x in out if runnable(x, None))]


def runnable(c: dict, gb: Optional[float]) -> bool:
    """Can this candidate be trained: here for the small ones, on the rented GPU (gb) or here for a language model."""
    m = MODELS.get(c["base"] or "")
    return m is None or m["use"] == "embedding" or not why_not(m, c["kind"] if c["kind"] in BYTES else "lora", gb)
