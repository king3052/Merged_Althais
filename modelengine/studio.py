"""The Models chat: someone says what they want, and this reads it, looks at their data, and calls the engine's own functions.

Understanding a message is done here with rules (`intent`, `options`, `fields`), so it needs no outside AI and the same words always do the
same thing. If an admin lets the outside model help write (assistant_external), it is asked only what a message the rules can't place means,
and may only pick from the same list. Every number in a reply is read from what the engine measured."""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Dict, List, Optional

from sqlalchemy import func, select

import agent_loop as al
import deid
from modelengine import catalog, cloud, data, gateway, providers, runner, samples, scoring, store
from modelengine import models as m

MAX_TEXT, KEEP_ROWS = 6000, 5000


# ── understanding a message ─────────────────────────────────────────────────────────────────────────────────────────

NOT = r"(?:do(?:n'?t| not)|never|without|no need to)\s+(?:\w+\s+)?"
INTENTS = [                                                  # first match wins; `needs` a model unless marked
    ("explain", r"\b(step|try|trial)s?\s*#?\d+\b|\bwhat happened\b|^why did\b|\b(best|worst|lowest|highest) (step|try|score|loss)\b|\bsummar\w+\b"),
    ("undeploy", r"\b(un-?deploy|take (it|this|that|the model) (offline|down)|stop (using|serving))\b"),
    ("finetune", r"\bfine[- ]?tun\w*\b|\btrain (a|the) (small )?(language model|llm)\b"),
    ("stop", r"\b(stop|cancel|abort|halt)\b"),
    ("mistakes", r"\b(mistakes?|errors?|wrong|misclassif\w*|failures?|fails?|confus\w*|weak(ness\w*| spots?)?|struggl\w*)\b"),
    ("api", r"\b(api|endpoint|curl|integrate|code snippet|call (it|the model|this) from)\b"),
    ("export", r"\b(export|download)\b"),
    ("deploy", r"\b(deploy|publish|go live|make (it|this) live|put (it|this|that|the model|v\w* ?\d+)\b.{0,30}\b(live|into use|in use|production))\b"),
    ("results", r"^(how|what|is|are|did|show|which)\b.*\b(accura\w*|good|results?|scores?|status|progress|going|metrics|perform\w*|versions?)\b|^(status|progress|results?|versions?)\b|\bcompare\b.*\bversions?\b"),
    ("smaller", r"\b(small(er|est)?|tiny|tinier|shrink|compress|light(er|weight)|compact|faster|quanti[sz]e\w*|cheaper)\b"),
    ("accurate", r"\b(accurate|accuracy|better|improve\w*|smarter|stronger|higher quality|optimi[sz]e)\b"),
    ("retrain", r"\b(re-?train\w*|re-?build|train (it |this |the model )?again|start over)\b"),
    ("data", r"\b(use|add|attach|upload|here('s| is| are)|more|additional|another)\b.{0,30}\b(data(set)?s?|examples|files?|rows|spreadsheet)\b"),
    ("another", r"\b(build|train|create|make)\b.{0,20}\b(new|another|different)\b"),
]
BUILD = re.compile(r"(?i)\b(build|train|create|make|need|want|model|classif\w+|extract\w*|sort\w*|detect\w*|predict\w*|categor\w+|route|tag|label\w*|identif\w+|read|pull)\b")
TRY = re.compile(r"(?is)^\s*(?:test|try|run|predict|classify|extract)\b[^:\n]{0,40}:\s*(.+)$")
CANT = re.compile(r"(?i)\b(images?|photos?|pictures?|videos?|speech|audio|voice)\b")


def intent(text: str, has_model: bool, running: bool) -> str:
    t = re.sub(rf"(?i){NOT}(deploy|publish)\w*", "", text.strip())
    if TRY.match(t):
        return "test"
    for name, pat in INTENTS:
        if re.search("(?i)" + pat, t):
            if name == "stop" and not running:
                continue
            if not has_model and name not in ("explain", "stop", "results", "retrain", "data"):
                continue
            return name
    return "build" if BUILD.search(t) else ""


def options(text: str) -> dict:
    """What a message says about how to do it: {target, minutes, place, deploy}. Only what it really says."""
    t, o = text.lower(), {}
    p = re.search(r"(\d{2}(?:\.\d+)?)\s*(?:%|percent)", t)
    if p and re.search(r"accura|right|correct|target|reach|least|precis", t):
        o["target"] = min(.995, max(.5, float(p.group(1)) / 100))
    p = re.search(r"\b(?:within|under|in|at most|up to|max(?:imum)?(?: of)?|no more than|less than|for)\s+(\d+|an?|one|half an)\s*(minutes?|mins?|hours?|hrs?)\b", t)
    if p:
        n = {"a": 1, "an": 1, "one": 1, "half an": .5}.get(p.group(1)) or float(p.group(1))
        o["minutes"] = min(240, max(1, n * (60 if p.group(2)[0] == "h" else 1)))
    if re.search(r"\b(in|on|using|use) (the |a )?(cloud|gpu)\b|\bcloud (gpu|training)\b", t):
        o["place"] = "cloud"
    elif re.search(r"\b(locally|on this (server|computer|machine)|local (training|gpu|model)|on[- ]prem\w*)\b", t):
        o["place"] = "local"
    if re.search(NOT + r"(deploy|publish)", t):
        o["deploy"] = False
    return o


def place_words(db, org: str, cfg: dict, text: str) -> str:
    """A message the rules can't place. Only when an admin allowed the outside model to help, and it can only choose from the list."""
    if not cfg["assistant_external"] or providers.why_not(cfg):
        return ""
    names = [n for n, _ in INTENTS] + ["build"]
    try:
        f = providers.call(cfg, [{"role": "system", "content": "A person is working on a small AI model in a chat. Answer with the one word from this list that names what they are asking for, or none: " + ", ".join(names)},
                                 {"role": "user", "content": deid.scrubber(text).scrub(text)}])
    except (providers.Failed, providers.Refused):
        return ""
    db.add(m.Call(org_key=org, route="fallback", reason="The Models chat asked what a message means", ms=f["ms"], cost=f["cost"], provider=f["provider"], ai_model=f["model"], tokens_in=f["tin"], tokens_out=f["tout"],
                  sealed=m.seal({"system": "", "i": "", "o": ""})))
    w = re.sub(r"[^a-z]", "", f["o"].lower())
    return w if w in names else ""


# ── understanding a dataset ─────────────────────────────────────────────────────────────────────────────────────────

IN = data.ALIASES["i"] + ("description", "body", "content", "clause", "email", "ticket", "document", "comment", "comments", "notes", "narrative")
OUT = data.ALIASES["y"] + data.ALIASES["ai"] + ("category", "class", "intent", "target", "topic", "type", "reason", "status", "result", "tag", "sentiment", "priority", "department")


def _key(c) -> str:
    return re.sub(r"[\s\-]+", "_", str(c).strip().lower())


def _said(col: str, text: str) -> bool:
    w = re.escape(_key(col)).replace("_", r"[\s_\-]+")
    return bool(re.search(rf"(?i)(?<![a-z0-9]){w}s?(?![a-z0-9])", text))


def fields(rows: List[dict], text: str = "", answer: Optional[List[str]] = None) -> dict:
    """Which columns are the input and which the answer: {input, output, columns, why, choose}. `choose` is set, with the likely ones, when
    only a person can say. Names come first, then what the values look like."""
    if any(isinstance(r.get(k), list) for r in rows[:5] for k in ("messages",)) or any(isinstance(r.get("request"), dict) for r in rows[:5]):
        return {"input": ["messages"], "output": ["the assistant's answer"], "columns": ["messages"], "why": "Saved conversations", "chat": True, "choose": []}
    look, cols = rows[:400], list(dict.fromkeys(k for r in rows[:400] for k in r if str(k).strip()))
    v = {c: [data._text(r.get(c)) for r in look] for c in cols}
    cols = [c for c in cols if sum(map(bool, v[c])) >= .05 * len(look)]
    if len(cols) < 2:
        raise ValueError("That file has one column. A model needs examples of both the input and the right answer, so add a column with the answers.")
    size = {c: sum(map(len, v[c])) / max(1, sum(map(bool, v[c]))) for c in cols}
    kinds = {c: len({x.lower() for x in v[c] if x}) for c in cols}
    few = [c for c in cols if 2 <= kinds[c] <= max(2, min(80, len(look) // 4)) and size[c] <= 60]
    for c in answer or []:
        if c not in cols:
            raise ValueError(f"There is no column called {c}.")
    named_in = [c for a in IN for c in cols if _key(c) == a and c not in (answer or [])]
    rest = [c for c in cols if c not in (answer or [])]
    first = named_in[0] if named_in and size[named_in[0]] >= 12 else max(rest, key=size.get)
    wide = size[first] < 20 and len(cols) > 2                # no column of text: the row itself, "column: value", is the input
    others = [c for c in cols if c != first]
    inside = [] if wide else [c for c in others if sum(bool(x) and x.lower() in t.lower() for x, t in zip(v[c], v[first])) >= .6 * max(1, sum(map(bool, v[c]))) and kinds[c] > 2 and not v[c][0].startswith("{")]
    said = [c for c in others if _said(c, text)]
    alias = [c for a in OUT for c in others if _key(c) == a]
    why, choose = "", []
    if answer:
        out, why = answer, "You chose it"
    elif said and (len(said) == 1 or all(c in inside for c in said)):
        out, why = said, "Named in your request"
    elif alias:
        out, why = alias[:1], "By its name"
    elif inside:
        out, why = inside, "Their values appear in the text"
    elif len(others) == 1:
        out, why = others, "The only other column"
    elif len([c for c in few if c != first]) == 1:
        out, why = [c for c in few if c != first], "The only column with a short list of values"
    else:
        out, choose = [], ([c for c in few if c != first] or others)[:8]
    if wide:
        first_in = [c for c in cols if c not in out and not (kinds[c] == len(look) and size[c] < 12)]
    else:
        first_in = [first]
    if len(out) == 1:
        x = [q for q in v[out[0]] if q]
        if out[0] not in inside and sum(data._num(q) is not None for q in x) > .9 * len(x) and kinds[out[0]] > max(20, len(x) // 10):
            raise ValueError(f"The answers in {out[0]} are amounts, and I can't build a model that estimates numbers. I can sort text into categories, pull values out of text, or write short text.")
    return {"input": first_in, "output": out, "columns": cols, "why": why, "choose": choose, "json": len(out) > 1 or (len(out) == 1 and out[0] in inside and out[0] not in few)}


def pairs(rows: List[dict], f: dict) -> List[dict]:
    """The file's rows as examples. Several answers become one JSON object."""
    out = []
    for r in rows:
        x = {"system": "", "task": "", "i": "", "ai": "", "y": "", "failed": False, "cost": None, "ms": None, "model": ""}
        if f.get("chat"):
            d = data._record(r)
            x.update(i=(d["system"] + "\n" + d["i"]).strip(), y=d["y"] or d["ai"])
        else:
            t = {c: data._text(r.get(c)) for c in f["input"]}
            x["i"] = next(iter(t.values())) if len(t) == 1 else "\n".join(f"{c}: {v}" for c, v in t.items() if v)
            a = {c: data._text(r.get(c)) for c in f["output"]}
            x["y"] = (json.dumps(a, ensure_ascii=False) if any(a.values()) else "") if f.get("json") else next(iter(a.values()), "")
        out.append(x)
    return out


# ── a conversation ──────────────────────────────────────────────────────────────────────────────────────────────────

class Chat:
    """One message being answered."""

    def __init__(self, db, org: str, s: m.Studio, by: str = "", admin: bool = False):
        self.db, self.org, self.s, self.by, self.admin = db, org, s, by, admin
        self.d, self.cfg, self.steps, self.blocks = m.unseal(s.sealed), runner.settings(db, org), [], []

    # what the conversation is about
    @property
    def w(self) -> Optional[m.Workload]:
        return self.db.scalar(select(m.Workload).where(m.Workload.org_key == self.org, m.Workload.id == self.s.workload_id)) if self.s.workload_id else None

    def versions(self) -> List[m.Model]:
        """The model each build chose, newest first."""
        return self.db.scalars(select(m.Model).where(m.Model.org_key == self.org, m.Model.workload_id == (self.s.workload_id or -1), m.Model.chosen.is_(True)).order_by(m.Model.id.desc())).all()

    def running(self) -> Optional[m.Run]:
        return self.db.scalar(select(m.Run).where(m.Run.org_key == self.org, m.Run.workload_id == (self.s.workload_id or -1), m.Run.status.in_(("queued", "running"))))

    def pick(self, text: str) -> m.Model:
        n = re.search(r"(?i)\bv(?:ersion)?\s*\.?(\d+)\b", text)
        if n:
            x = self.db.scalar(select(m.Model).where(m.Model.org_key == self.org, m.Model.workload_id == self.s.workload_id, m.Model.version == int(n.group(1))))
            if x is None:
                raise ValueError(f"There is no version {n.group(1)} here.")
            return x
        return self.versions()[0]

    # what the reply holds
    def step(self, tool: str, title: str, *facts) -> None:
        self.steps.append({"tool": tool, "title": title, "facts": [[k, str(v)] for k, v in facts if v not in (None, "")]})

    def say(self, text: str, **more) -> None:
        self.blocks.append({"t": "text", "text": text, **more})

    def offer(self, *says) -> None:
        """Buttons that send these words."""
        self.blocks.append({"t": "offer", "items": [x if isinstance(x, dict) else {"say": x} for x in says]})

    def save(self, role: str = "assistant") -> m.Turn:
        blocks = ([{"t": "steps", "items": self.steps}] if self.steps else []) + self.blocks
        t = m.Turn(org_key=self.org, studio_id=self.s.id, role=role, sealed=m.seal({"blocks": blocks}))
        self.s.sealed, self.s.updated_at = m.seal(self.d), m.now()
        self.db.add(t)
        self.db.commit()
        self.steps, self.blocks = [], []
        return t


def need_admin(c: Chat) -> None:
    if not c.admin:
        raise ValueError("Only an admin can add data, train, deploy or export. You can still test the model and look at its results.")


def message(db, org: str, user, sid: int, text: str, files=(), sample: str = "", opts: Optional[dict] = None, mode: str = "") -> Chat:
    """Answer one message. files: [(name, bytes)]. mode "test" sends the text to the model as it is."""
    s = db.scalar(select(m.Studio).where(m.Studio.org_key == org, m.Studio.id == sid, m.Studio.user == user.email, m.Studio.hidden.is_(False))) if sid else None
    if sid and s is None:
        raise LookupError
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise ValueError(f"Messages can have up to {MAX_TEXT:,} characters. Attach longer text as a file.")
    seen = deid.scrubber(text)
    shown = seen.scrub(text)
    if runner.refuses(seen.found):
        raise ValueError("This looks like patient information. This server isn't approved to process it yet (Engine details, Security and Permissions).")
    if sample and sample not in samples.SAMPLES:
        raise ValueError("There is no such sample.")
    if s is None:
        s = m.Studio(org_key=org, user=user.email, sealed=m.seal({"title": "", "objective": "", "opts": {"deploy": True, "place": "local"}}))
        db.add(s)
        db.flush()
    c = Chat(db, org, s, user.email, user.role == "admin")
    c.d["opts"].update({k: v for k, v in (opts or {}).items() if k in ("deploy", "place")})
    if not c.d["title"]:
        c.d["title"] = (samples.SAMPLES[sample]["name"] if sample else re.sub(r"(?i)^(please |can you |i (want|need) (you )?(to |a model (that|to) )?|(build|train|create|make) (me )?(a |an )?(small )?(ai )?(model|classifier) (that |to |which |for )?)+", "", shown) or shown or (files[0][0] if files else "New model"))[:70].strip().capitalize()
    if files:
        c.blocks.append({"t": "files", "names": [n[:120] for n, _ in files]})
    if sample:
        c.blocks.append({"t": "files", "names": [samples.SAMPLES[sample]["name"] + " (sample data)"]})
    if text and mode != "test" and not c.d["objective"] and not c.w and BUILD.search(text) and (files or not CANT.search(text)):
        c.d["objective"] = shown[:600]                       # kept even if the file that came with it can't be used
    if shown:
        c.say(shown, **({"to": "model"} if mode == "test" else {}))
    c.save("user")
    try:
        answer(c, text, files, sample, mode)
    except ValueError as e:                                  # a reason a person can act on: it is the reply
        db.rollback()
        al.scope(db, org)
        s = db.scalar(select(m.Studio).where(m.Studio.org_key == org, m.Studio.id == s.id))
        c = Chat(db, org, s, user.email, c.admin)
        c.say(str(e), bad=True)
    c.save()
    return c


def answer(c: Chat, text: str, files, sample: str, mode: str) -> None:
    said, has, busy = options(text), bool(c.versions()), c.running()
    if mode == "test":
        return test(c, text)
    c.d["opts"].update(said)
    if files or sample:
        need_admin(c)
        return use_data(c, text, files, sample)
    if c.d.get("waiting"):                                   # a file is here, and we asked which column holds the answers
        cols = c.d["waiting"]["columns"]
        got = [x for x in cols if _said(x, text)]
        if got:
            need_admin(c)
            return use_data(c, "", [], "", answer_cols=got)
    what = intent(text, has, bool(busy)) or place_words(c.db, c.org, c.cfg, text)
    if what == "build" and not has and not c.w and CANT.search(text):
        c.say("I can only build models that read text. I can sort text into categories, pull values out of it, or write short text.")
        return c.offer(*_sample_buttons(text))
    if not c.w:
        return ask_for_data(c, text, what == "build")
    if what in ("accurate", "smaller", "retrain", "finetune", "build") and busy:
        c.say("A build is already running. Wait for it to finish, or stop it first.")
        return c.offer("Stop training")
    if what in ("build", "retrain") and not has:
        need_admin(c)
        return begin(c, "Asked for in the chat")
    if what == "data":
        c.say("Attach the file with the paperclip, or drop it on this page. I'll check it, add it to what this model learned from, and train again.")
        return None
    if not has and what not in ("explain", "stop", "results"):
        c.say("There's no model in this session yet." + (" One is being built now." if busy else " Say \"train the model\" to start."))
        return None
    do = {"test": lambda: test(c, TRY.match(text).group(1)), "stop": lambda: stop(c), "explain": lambda: explain(c, text), "mistakes": lambda: mistakes(c, text), "api": lambda: api(c, text), "export": lambda: export(c, text), "deploy": lambda: deploy(c, text),
          "undeploy": lambda: undeploy(c), "results": lambda: results(c), "smaller": lambda: smaller(c, text), "accurate": lambda: accurate(c, text), "retrain": lambda: again(c), "finetune": lambda: finetune(c)}.get(what)
    if do:
        if what in ("stop", "export", "deploy", "undeploy", "smaller", "accurate", "retrain", "finetune"):
            need_admin(c)
        return do()
    if what in ("another", "build"):
        c.say("Each session is about one model. Start a new session for a different one. To change this one, tell me what to change.")
        return c.offer({"act": "new", "label": "New model"}, "Make this model more accurate", "Train a smaller version")
    c.say("I didn't understand that. If you meant it as text for the model, choose \"Test the model\" below the message box, or press the button here. I can also do these:")
    c.offer({"act": "test", "label": "Send it to the model", "text": deid.scrubber(text).scrub(text)}, "Show me where the model makes mistakes", "Make this model more accurate", "Train a smaller version", "Export the model")
    return None


def _sample_buttons(text: str) -> List[dict]:
    keys = samples.match(text) or list(samples.SAMPLES)
    return [{"act": "sample", "key": k, "label": samples.SAMPLES[k]["name"]} for k in keys[:3]]


def ask_for_data(c: Chat, text: str, clear: bool) -> None:
    if not clear and not c.d["objective"]:
        c.say("Tell me what the model should do, for example \"sort support messages by topic\" or \"pull the total out of invoices\", and attach examples with the right answers. Or start from sample data:")
        return c.offer(*_sample_buttons(text))
    c.d["objective"] = c.d["objective"] or deid.scrubber(text).scrub(text)[:600]
    near = samples.match(text)
    c.step("read_request", "Read your request", ("Goal", c.d["objective"]), *_opts(c))
    c.say("I need examples to learn from: at least " + str(runner.MIN_EXAMPLES) + " rows, each with an input and the right answer. Attach a CSV, Excel, JSON or JSON Lines file."
          + (" There's also sample data for something like this. It's invented, so it shows how this works but doesn't replace your own:" if near else " To see how this works first, start from invented sample data:"))
    c.offer(*_sample_buttons(text))
    return None


def _opts(c: Chat) -> list:
    o = c.d["opts"]
    return [("Accuracy to reach", f"{o.get('target', c.cfg['target']):.0%}"), ("Time limit", f"{o.get('minutes', c.cfg['minutes']):g} minutes"),
            ("Train on", "GPU cloud, for language models" if o["place"] == "cloud" else "this server"), ("Deploy", "if it passes every check" if o["deploy"] else "only when you say so")]


# ── data ────────────────────────────────────────────────────────────────────────────────────────────────────────────

KIND = {"classification": "Sort text into categories", "extraction": "Pull values out of text", "generation": "Write short text"}


def use_data(c: Chat, text: str, files, sample: str, answer_cols: Optional[List[str]] = None) -> None:
    if c.running():
        raise ValueError("A build is running. Wait for it to finish, or stop it, and then add the data.")
    if text:
        c.d["objective"] = c.d["objective"] or deid.scrubber(text).scrub(text)[:600]
    if sample and c.w and not c.d.get("sample"):
        raise ValueError("This model learned from your own data. Mixing in invented sample data would make it worse, so start a new session for the sample.")
    if c.d.get("sample") and files:
        raise ValueError("This session uses sample data. Start a new session for your own file, so invented examples don't mix with real ones.")
    if c.d.get("sample") and sample:
        raise ValueError("This session already has sample data. Start a new session for another sample.")
    if sample:
        c.d["sample"], c.d["objective"] = sample, c.d["objective"] or samples.SAMPLES[sample]["ask"]
        got = [(samples.SAMPLES[sample]["name"] + " (sample data)", [dict(r) for r in samples.rows(sample)])]
    elif answer_cols:
        got = [(c.d["waiting"]["name"], c.d["waiting"]["rows"])]
    else:
        got = []
        for name, blob in files:
            if name.lower().endswith((".pdf", ".txt")):
                raise ValueError(f"{name} has no answers to learn from. Use a CSV, Excel, JSON or JSON Lines file where each row has an input and the right answer.")
            got.append((name, data.table(name, blob)))
    first = not c.w
    if first or not c.steps:
        c.step("read_request", "Read your request", ("Goal", c.d["objective"] or "Learn the answers in the attached data"), *_opts(c))
    for name, rows in got:
        if not rows:
            raise ValueError(f"{name} has no rows.")
        f = fields(rows, "" if sample else c.d["objective"], answer_cols or (["label"] if sample and "label" in rows[0] else [k for k in rows[0] if k != "text"] if sample else None))
        if f["choose"]:
            if len(got) > 1:
                raise ValueError(f"I can't tell which column in {name} holds the right answers. Attach it on its own, so I can ask.")
            clean, found = [], Counter()
            for r in rows[:KEEP_ROWS]:                       # it has to wait for the answer: only its redacted text is kept
                t = {k: data._text(v) for k, v in r.items()}
                sc = deid.scrubber(*t.values())
                clean.append({k: sc.scrub(v) for k, v in t.items()})
                found.update(sc.found)
            if runner.refuses(found):
                raise ValueError("This file has patient information. This server isn't approved to process it yet (Engine details, Security and Permissions).")
            c.d["waiting"] = {"name": name, "rows": clean, "columns": f["columns"]}
            c.step("inspect_dataset", f"Looked at {name}", ("Rows", f"{len(rows):,}"), ("Columns", ", ".join(f["columns"])))
            c.say(f"Which column in {name} holds the right answers?" + (f" I kept its first {KEEP_ROWS:,} rows." if len(rows) > KEEP_ROWS else ""))
            return c.offer(*[{"say": f"The answer is in {x}", "label": x} for x in f["choose"]])
        c.d.pop("waiting", None)
        take_in(c, name, rows, f)
    n = c.db.scalar(select(func.count(m.Example.id)).where(m.Example.org_key == c.org, m.Example.workload_id == c.s.workload_id, m.Example.status == "ok"))
    if n < runner.MIN_EXAMPLES:
        c.say(f"There are {n} usable examples so far, and training needs at least {runner.MIN_EXAMPLES}. Attach more and I'll start. A few hundred gives much better results.")
        return None
    return begin(c, "Built from the chat" if first else f"New data: {', '.join(x for x, _ in got)}")


def take_in(c: Chat, name: str, rows: List[dict], f: dict) -> None:
    """Add one file's rows to this session's workload, making the workload the first time."""
    ps, w = pairs(rows, f), c.w
    ys = [p["y"] for p in ps if p["y"]]
    if not ys:
        raise ValueError(f"The answer column in {name} is empty.")
    kind, known = runner._kind([data.scrub_answer(deid.scrubber(y), y) for y in ys]) if len(ys) < 3000 else runner._kind(ys)
    if w is not None:
        old = m.unseal(w.sealed)
        if kind != w.kind or (kind == "extraction" and set(known) != set(old["known"])):
            raise ValueError(f"{name} is for a different task: it would {KIND[kind].lower()}" + (f" ({', '.join(known)})" if kind == "extraction" else "") + f", and this model was made to {KIND[w.kind].lower()}"
                             + (f" ({', '.join(old['known'])})" if w.kind == "extraction" else "") + ". Start a new session for it.")
    c.step("inspect_dataset", f"Looked at {name}", ("Rows", f"{len(rows):,}"), ("Input", ", ".join(f["input"])), ("Answer", ", ".join(f["output"])), ("How I chose the answer", f["why"] if not c.d.get("sample") else "Part of the sample"),
           ("Task", KIND[kind]), ("Categories" if kind == "classification" else "Values", ", ".join(f"{k} ({n})" for k, n in Counter(ys).most_common(12)) if kind == "classification" else ", ".join(known) if known else ""))
    if w is None:
        todo = {"extraction": f"Extract {', '.join(known)} from the text. Answer with JSON only.", "classification": "Sort the text into one of these categories: " + ", ".join(known) + ". Answer with the category only.",
                "generation": c.d["objective"][:300]}[kind]
        w = m.Workload(org_key=c.org, kind=kind, sealed=m.seal({"name": c.d["title"], "known": known, "system": todo}))
        c.db.add(w)
        c.db.flush()
        c.s.workload_id = w.id
    elif kind == "classification":
        d = m.unseal(w.sealed)
        w.sealed = m.seal({**d, "known": list(dict.fromkeys(d["known"] + known))})
    src = m.Source(org_key=c.org, sealed=m.seal({"name": name}), created_by=c.by)
    c.db.add(src)
    c.db.flush()
    n = runner.add_rows(c.db, c.org, [{**p, "task": f"chat {c.s.id}"} for p in ps], src.id, origin="chat")
    src.counts = json.dumps(n)
    for r in c.db.scalars(select(m.Example).where(m.Example.org_key == c.org, m.Example.source_id == src.id)):
        r.workload_id = w.id
    c.db.flush()
    al.audit(c.db, c.org, c.by, "me_upload", detail=f"source {src.id}: {n['kept']} of {n['rows']} rows kept")
    by = dict(c.db.execute(select(m.Example.split, func.count(m.Example.id)).where(m.Example.org_key == c.org, m.Example.workload_id == w.id, m.Example.status == "ok").group_by(m.Example.split)).all())
    c.step("check_data", "Checked and split the examples", ("Kept", f"{n['kept']:,} of {n['rows']:,}"), ("Set aside", ", ".join(f"{v} {k}" for k, v in n["set_aside"].items()) or "none"),
           ("Replaced before storing", ", ".join(f"{v} {k}" for k, v in n["redacted"].items()) or "nothing"), ("Training", by.get("train", 0)), ("Validation, to choose between models", by.get("val", 0)), ("Held back for the final test", by.get("test", 0)))
    if kind == "extraction" and n["redacted"].get("date") and any("[DATE" in p for p in list(_answers(c, src.id))):
        c.say("Some answers in this data are dates. Dates are replaced before training, so when a text has several dates the model can't reliably tell you which one it means.")
    c.blocks.append({"t": "data", "name": name, "input": f["input"], "output": f["output"], "rows": _preview(c, src.id)})


def _answers(c: Chat, src: int):
    return (m.unseal(r)["y"] for r in c.db.scalars(select(m.Example.sealed).where(m.Example.org_key == c.org, m.Example.source_id == src).limit(20)))


def _preview(c: Chat, src: int) -> list:
    d = [m.unseal(r) for r in c.db.scalars(select(m.Example.sealed).where(m.Example.org_key == c.org, m.Example.source_id == src, m.Example.status == "ok").order_by(m.Example.id).limit(4))]
    return [[x["i"][:400], x["y"][:300]] for x in d]


# ── training ────────────────────────────────────────────────────────────────────────────────────────────────────────

def begin(c: Chat, why: str, start: Optional[List[dict]] = None, note: str = "", **more) -> None:
    """Plan a build, say what the plan is, and queue it."""
    if runner.ready():
        raise ValueError(runner.ready())
    w, o = c.w, c.d["opts"]
    n = c.db.scalar(select(func.count(m.Example.id)).where(m.Example.org_key == c.org, m.Example.workload_id == w.id, m.Example.status == "ok"))
    if n < runner.MIN_EXAMPLES:
        raise ValueError(f"There are {n} usable examples so far, and training needs at least {runner.MIN_EXAMPLES}. Attach more and I'll start.")
    cfg = {**c.cfg, **{k: o[k] for k in ("target", "minutes") if k in o}}
    away = o["place"] == "cloud"
    if away and cloud.why_not(c.cfg):
        raise ValueError("I can't train on a GPU cloud yet: " + cloud.why_not(c.cfg) + " Choose \"This server\" to train here.")
    if start is None:
        start = catalog.plan(w.kind, 0, cfg["minutes"] * 60) if w.kind == "classification" else [catalog._c("lora", catalog.SMALL, epochs=3, lr=2e-4, key="r1c1")]
    run = m.Run(org_key=c.org, workload_id=w.id, created_by=c.by, config=json.dumps({
        "studio": c.s.id, "why": why, "start": start, "minutes": cfg["minutes"], "target": cfg["target"], "bench": [], "external_ok": False, "cloud_ok": away, "try_4bit": False, **more}))
    c.db.add(run)
    c.db.flush()
    al.audit(c.db, c.org, c.by, "me_build", detail=f"run {run.id}, workload {w.id}, chat {c.s.id}")
    reason = {"classification": "Sorting text into categories needs only a small classifier. It trains in seconds and answers in milliseconds. A language model is tried only if these fall short.",
              "extraction": "Copying values out of text needs a language model, so I start with the smallest one and move up only if it falls short.", "generation": "Writing text needs a language model, so I start with the smallest one."}[w.kind]
    goal = more.get("goal") or cfg["target"]
    c.step("plan_training", "Made a training plan", ("Task", KIND[w.kind]), ("First to train", "; ".join(runner.label(x) for x in start)), ("Why", reason if not note else note),
           ("If it falls short", f"Work out why from its validation mistakes and try again, up to {cfg['max_rounds']} rounds"), ("Stops at", f"{goal:.1%} on validation, {cfg['minutes']:g} minutes, or {cfg['patience']} rounds without a gain"),
           ("Then", f"One final test on the held-back examples. It must get {cfg['target']:.0%} right to be deployed"), ("Where", "GPU cloud for language models, this server for classifiers" if away else "This server. Nothing is sent outside"))
    ahead = c.db.scalar(select(func.count(m.Run.id)).where(m.Run.org_key == c.org, m.Run.status.in_(("queued", "running")), m.Run.id < run.id))
    c.step("start_training", "Started the build", ("Build", run.id), ("Ahead of it", f"{ahead} other builds" if ahead else ""))
    c.say(note or f"I'll train {'a model' if len(start) == 1 else f'{len(start)} models'} to {KIND[w.kind][0].lower() + KIND[w.kind][1:]}, then test the best one on examples it never saw.")
    c.blocks.append({"t": "run", "id": run.id})
    if w.kind == "generation":
        c.say("These answers are free text. I can measure how closely the model's words match yours, but not whether they're right, so a person has to judge it and it can't be deployed automatically.")
    c.db.commit()
    runner.wake()


def _a(x: m.Model) -> str:
    n = _name(x)
    return ("an " if n[0] in "aeiou" else "a ") + n


def _name(x: m.Model) -> str:
    return runner.label({"kind": x.kind, "base": x.base})


def accurate(c: Chat, text: str) -> None:
    x = c.versions()[0]
    s = json.loads(x.metrics)
    if s["accuracy"] >= .995:
        c.say(f"Version {x.version} got all {s['n']} test examples right, so there's no room left to measure an improvement. To find its limits, add harder examples from real use.")
        return None
    goal = c.d["opts"].get("target") if options(text).get("target") else None
    goal = max(goal or 0, min(.995, s["accuracy"] + .02))
    return begin(c, "Asked for a more accurate version", catalog.stronger(c.w.kind, {"kind": x.kind, "base": x.base}), goal=goal,
                 note=f"Version {x.version} got {s['accuracy']:.1%} right. I'll start from stronger models with more tuning, and keep improving until {goal:.1%} on validation or the limits.")


def finetune(c: Chat) -> None:
    """A language model on this session's examples, also where a small classifier would do."""
    return begin(c, "Asked to fine-tune a language model", [catalog._c("lora", catalog.SMALL, epochs=3, lr=2e-4, key="r1c1")],
                 note="I'll fine-tune a small open language model on your examples, a few at a time. Open \"See each step\" on the build to watch its weights and answers change. "
                      + ("It answers more slowly than the classifier, so it only replaces the model in use if it's at least as accurate." if c.w.kind == "classification" and c.w.active_model_id else ""))


def smaller(c: Chat, text: str) -> None:
    x = c.versions()[0]
    now = {"kind": x.kind, "base": x.base}
    start = catalog.smaller(c.w.kind, now)
    if not start:
        c.say(f"Version {x.version} is {_a(x)}, already the smallest kind I can build for this task ({_mb(x)}).")
        return None
    return begin(c, "Asked for a smaller version", start, smaller_than=catalog.footprint(now),
                 note=f"Version {x.version} is {_a(x)} ({_mb(x)} on disk" + (", plus its base model" if x.base else "") + "). I'll train only models that take less memory than that. It may be a little less accurate.")


def _mb(x: m.Model) -> str:
    n = json.loads(x.metrics).get("size_mb") or 0
    return f"{n:g} MB" if n >= .1 else "under 0.1 MB"


def again(c: Chat) -> None:
    last = c.db.scalar(select(m.Dataset).where(m.Dataset.org_key == c.org, m.Dataset.workload_id == c.s.workload_id).order_by(m.Dataset.id.desc()).limit(1))
    same = last is not None and runner.dataset(c.db, c.org, c.w)["version"] == last.version
    return begin(c, "Asked to retrain", note="The examples haven't changed since the last build, so expect a similar result. New examples or corrections make the difference." if same else "I'll train again with everything added since the last build.")


def stop(c: Chat) -> None:
    r = c.running()
    if r is None:
        c.say("Nothing is running.")
        return
    r.status, r.finished_at = "cancelled", m.now()
    al.audit(c.db, c.org, c.by, "me_cancel", detail=f"run {r.id}")
    c.step("stop_training", "Stopped the build", ("Build", r.id))
    c.say("Stopped. Nothing from that build is kept" + (", and the model in use hasn't changed." if c.w.active_model_id else "."))


def finished(db, org: str, run: m.Run) -> None:
    """A build that began in the chat ended: say how it went, and deploy it if the person asked for that. Called by the worker."""
    s = db.scalar(select(m.Studio).where(m.Studio.org_key == org, m.Studio.id == json.loads(run.config)["studio"]))
    if s is None or s.hidden or run.status == "cancelled":
        return
    c = Chat(db, org, s, run.created_by, True)
    c.d["ended"] = run.id                                    # what the page's live connection waits for
    if run.status != "done":
        c.say("The build didn't finish: " + run.error, bad=True)
        c.offer("Retrain the model")
        c.save()
        return
    vs, rep = c.versions(), m.unseal(run.sealed)
    x = next(v for v in vs if v.run_id == run.id)
    before, q = next((v for v in vs if v.id < x.id), None), json.loads(x.metrics)
    n, free = q["n"], c.w.kind == "generation"
    c.step("evaluate", f"Tested version {x.version} on {n} held-back examples", ("Word overlap" if free else "Right", f"{q['accuracy']:.1%}"), ("Likely range on new examples", f"{q['ci95'][0]:.1%} to {q['ci95'][1]:.1%}" if q.get("ci95") and not free else ""),
           ("Typical speed", f"{q['p50_ms']} ms"), ("Rounds", len(rep["rounds"])), ("Why it stopped", rep.get("stopped")))
    line = f"Version {x.version} is {_a(x)}. " + (f"Its answers share {q['accuracy']:.0%} of their words with the right ones, on {n} examples it never saw." if free else f"It got {round(q['accuracy'] * n)} of {n} examples right ({q['accuracy']:.1%}) that it never saw in training.")
    if before is not None:
        b = json.loads(before.metrics)
        if m.unseal(before.params).get("dataset") == rep["dataset"]["version"]:
            diff = round(q["accuracy"] * n) - round(b["accuracy"] * b["n"])
            line += f" Version {before.version} got {round(b['accuracy'] * b['n'])} on the same examples" + (", so nothing was gained." if not diff else f", so this one is {'better' if diff > 0 else 'worse'} by {abs(diff)}.")
        else:
            line += f" Version {before.version} got {b['accuracy']:.1%}, on an earlier set of examples, so the two aren't directly comparable."
    c.say(line + (" The sample data is invented and tidy, so real text will be harder." if c.d.get("sample") and not free else ""))
    c.blocks.append({"t": "result", "model": x.id, "run": run.id})
    failed = [g for g in json.loads(x.gates) if not g["ok"]]
    if x.status != "qualified":
        c.step("check_requirements", "Checked it against your requirements", *[(g["name"], g["detail"]) for g in failed])
        c.say("I didn't deploy it, because it didn't pass every check: " + "; ".join(f"{g['name'].lower()} ({g['detail']})" for g in failed) + "." + (" You can still test it here." if x.folder else ""))
        few = [f for r in rep["rounds"] for f in (r.get("causes") or []) if f["cause"] == "data"]
        if few:
            c.say("The most useful thing you can add is more examples: " + few[-1]["why"] + ".")
    elif c.d["opts"]["deploy"]:
        try:
            put_live(c, x)
        except ValueError as e:
            c.say(f"It passed every check, but deploying it failed: {e}", bad=True)
    else:
        c.say("It passed every check and is ready to deploy.")
    c.offer(*(["Deploy this version"] if x.status == "qualified" and not c.d["opts"]["deploy"] else []), {"act": "mode", "label": "Test the model"}, "Show me where the model makes mistakes", "Make this model more accurate", "Train a smaller version", "Export the model")
    c.save()


# ── the model ───────────────────────────────────────────────────────────────────────────────────────────────────────

def put_live(c: Chat, x: m.Model) -> None:
    runner.deploy(c.db, c.org, x, c.by)
    c.step("deploy", f"Deployed version {x.version}", ("Name for the API", x.public_id), ("Checked first", "Files unchanged since the test, and it loads and answers"))
    if c.d.get("sample"):
        c.say(f"It's deployed. Programs can call it as {x.public_id}. It learned from sample data, so it only answers when called by that name.")
    else:
        try:
            runner.connect(c.db, c.org)
            c.db.commit()
            c.say(f"It's deployed. Programs can call it as {x.public_id}, and requests of this kind sent to \"auto\" go to it too.")
        except (RuntimeError, TimeoutError, OSError):
            c.db.rollback()
            c.say(f"It's deployed. Programs can call it as {x.public_id}.")
    c.blocks.append({"t": "api", "model": x.id})


def deploy(c: Chat, text: str) -> None:
    x = c.pick(text)
    if c.w.active_model_id == x.id:
        c.say(f"Version {x.version} is already in use.")
        c.blocks.append({"t": "api", "model": x.id})
        return
    failed = [g for g in json.loads(x.gates) if not g["ok"]]
    if x.status != "qualified":
        raise ValueError(f"Version {x.version} can't be deployed, because it didn't pass every check: " + "; ".join(f"{g['name'].lower()} ({g['detail']})" for g in failed) + ". The requirements are under Engine details, Security and Permissions.")
    put_live(c, x)


def undeploy(c: Chat) -> None:
    if not c.w.active_model_id:
        c.say("No version is in use.")
        return
    runner.switch(c.db, c.org, c.w, 0, "stop", c.by)
    c.step("undeploy", "Took the model out of use")
    c.say("Programs can no longer call it. Every version is still here, so you can deploy one again.")


def export(c: Chat, text: str) -> None:
    x = c.pick(text)
    c.say(f"Here is version {x.version}: the model's files, a small server that works with OpenAI-compatible programs, and instructions." + (f" The base model, {x.base.split('/')[-1]} ({x.license}), is downloaded from its publisher the first time it runs." if x.base else ""))
    c.blocks.append({"t": "export", "model": x.id})


def api(c: Chat, text: str) -> None:
    x = c.pick(text)
    if c.w.active_model_id != x.id:
        now = next((v for v in c.versions() if v.id == c.w.active_model_id), None)
        if now is None:
            c.say("Deploy a version first. Then programs can call it.")
            c.offer("Deploy this version")
            return
        x = now
    c.say(f"Version {x.version} answers at this address. It works with OpenAI-compatible programs.")
    c.blocks.append({"t": "api", "model": x.id})


def results(c: Chat) -> None:
    r, vs = c.running(), c.versions()
    if r:
        c.say("This is how the build is going:")
        c.blocks.append({"t": "run", "id": r.id})
    if vs:
        c.say(f"Version {vs[0].version} is the latest" + (f", and version {next(v.version for v in vs if v.id == c.w.active_model_id)} is in use." if any(v.id == c.w.active_model_id for v in vs) else ". None is in use."))
        c.blocks.append({"t": "versions", "models": [v.id for v in vs]})
    if not r and not vs:
        c.say("Nothing has been built yet.")


SETTINGS = {"algo": "method", "word_ngrams": "words read together", "chars": "parts of words", "C": "C", "alpha": "smoothing", "balanced": "favors rare categories"}


def _set(v) -> str:
    return {"nb": "counting words", "logreg": "weighing words"}.get(v) or ("yes" if v is True else "no" if v is False else f"{v:.3g}" if isinstance(v, float) else str(v))


def explain(c: Chat, text: str) -> None:
    """What happened in training, or at one step of it, from what the training recorded. It says what changed, and never guesses at a cause."""
    r = c.db.scalar(select(m.Run).where(m.Run.org_key == c.org, m.Run.workload_id == c.s.workload_id, m.Run.status != "queued").order_by(m.Run.id.desc()))
    rep = m.unseal(r.sealed) if r else {}
    runs = [{"what": t["what"], "tries": True, "p": [[f["step"], f["score"]] for f in t["frames"]], "f": {f["step"]: f for f in t["frames"]}, "val": t.get("val")} if t.get("kind") == "tries"
            else {"what": t["what"], "tries": False, "p": t["steps"], "f": {f["step"]: f for f in t["frames"]}, "val": t.get("val")} for t in (rep.get("trace") or {}).values()]
    runs = [x for x in runs or [{"what": v["what"], "tries": False, "p": v["points"], "f": {}, "val": None} for v in (rep.get("losses") or {}).values()] if x["p"]]
    if not runs:
        return c.say("No steps were recorded for this training yet." if r else "Nothing has been trained in this session yet.")
    ask = re.search(r"(?i)\b(?:step|try|trial)s?\s*#?(\d+)\b", text)
    n, right = int(ask.group(1)) if ask else None, {e.id: m.unseal(e.sealed) for e in c.db.scalars(select(m.Example).where(m.Example.org_key == c.org, m.Example.id.in_([x["val"] for x in runs if x["val"]])))}
    c.step("read_training", "Read the training record", ("Training", f"run_{r.id:04d}"), ("Steps recorded", sum(len(x["p"]) for x in runs)), ("Models trained", len(runs)))
    if n is not None and not any(n in dict(x["p"]) for x in runs):
        every = runs[0]["p"][1][0] - runs[0]["p"][0][0] if len(runs[0]["p"]) > 1 else 1
        return c.say(f"Step {n} wasn't recorded. This training has steps {runs[0]['p'][0][0]} to {max(x['p'][-1][0] for x in runs)}" + (f", kept every {every} steps." if every > 1 else "."))
    lines, table = [], []
    for x in runs:
        p, word = x["p"], "score" if x["tries"] else "loss"
        order = sorted(p, key=lambda q: -q[1] if x["tries"] else q[1])
        best, worst = order[0], order[-1]
        if n is None:
            lines.append(f"- The {x['what']} went from a {word} of **{p[0][1]:.3f}** at step {p[0][0]} to **{p[-1][1]:.3f}** at step {p[-1][0]}. Its best was **{best[1]:.3f}** at step {best[0]}, and its worst {worst[1]:.3f} at step {worst[0]}.")
            table += [[f"step {a}", x["what"], f"{b:.3f}", k] for (a, b), k in ((best, "best"), (worst, "worst"))]
            continue
        i = next((i for i, q in enumerate(p) if q[0] == n), None)
        if i is None:
            continue
        v, was, f = p[i][1], p[i - 1] if i else None, x["f"].get(n) or {}
        place = 1 + sum((q[1] > v) if x["tries"] else (q[1] < v) for q in p)
        lines.append(f"- The {x['what']} had a {word} of **{v:.3f}**, " + ("its best" if place == 1 else "its worst" if v == worst[1] else f"number {place}") + f" of {len(p)} steps" + (f". That is **{abs(v - was[1]):.3f} {'higher' if v > was[1] else 'lower'}** than step {was[0]}." if was and abs(v - was[1]) >= .0005 else f", the same as step {was[0]}." if was else "."))
        if x["tries"] and was:
            a, b = (x["f"].get(was[0]) or {}).get("params") or {}, f.get("params") or {}
            diff = [f"{SETTINGS[k]} from {_set(a[k]) if k in a else 'not used'} to {_set(b[k]) if k in b else 'not used'}" for k in SETTINGS if a.get(k) != b.get(k)]
            lines.append("- What changed from the step before: " + ("; ".join(diff) if diff else "none of its settings") + ".")
        y = (right.get(x["val"]) or {}).get("y")
        if f.get("probs") and y:
            k, s = f["probs"][0]
            lines.append(f"- On the example it is checked with, it answered \"{k}\" with **{s:.0%}** confidence, which is {'right' if k == y else f'wrong. The answer is {chr(34)}{y}{chr(34)}'}.")
        elif f.get("o") is not None and y:
            lines.append("- Its answer on the example it is checked with was " + ("right." if f["o"].strip() == y.strip() else "not right yet."))
        table += [[f"step {a}", x["what"], f"{b:.3f}", "this step" if a == n else ""] for a, b in p[max(0, i - 2):i + 3]]
    c.say((f"Here is what the record shows for step {n}." if n is not None else "Here is how the training went.") + "\n" + "\n".join(lines) + (f"\nTraining stopped after {rep['seconds']:.0f} seconds. {rep['stopped']}" if n is None and rep.get("stopped") and rep.get("seconds") else ""))
    if n is not None and any(x["tries"] for x in runs):
        c.say("Each step is one try with different settings, scored on training examples it hadn't seen in that try. One low try does no harm: the model is built from the best one.")
    c.blocks.append({"t": "table", "title": f"Steps around step {n}" if n is not None else "Best and worst steps", "cols": ["Step", "Model", "Loss" if not runs[0]["tries"] else "Score", ""], "rows": table, "run": r.id})


def mistakes(c: Chat, text: str) -> None:
    """From the validation rows: the test rows stay unseen, so fixing what this shows doesn't spoil the final test."""
    x, kind = c.pick(text), c.w.kind
    p, q = m.unseal(x.params), json.loads(x.metrics)
    rep = m.unseal(c.db.scalar(select(m.Run.sealed).where(m.Run.org_key == c.org, m.Run.id == x.run_id)))
    n = rep["dataset"]["val"]
    if "misses" not in p:
        c.say("That version was built before mistakes were kept. Retrain it to see them.")
        return
    if kind == "generation":
        c.say("These are free-text answers, so there's no right or wrong to count. These are the ones that differ from yours.")
    got = {r.id: m.unseal(r.sealed) for r in c.db.scalars(select(m.Example).where(m.Example.org_key == c.org, m.Example.id.in_([a for a, _, _ in p["misses"]])))}
    miss = [(got[i], o, conf) for i, o, conf in p["misses"] if i in got]
    c.step("find_mistakes", f"Compared version {x.version}'s answers with yours", ("Validation examples", n), ("Wrong", len(miss) if len(miss) < 100 else "100 or more"))
    if not miss:
        c.say(f"Version {x.version} got all {n} validation examples right" + (f", and {round(q['accuracy'] * q['n'])} of {q['n']} in the final test." if q["accuracy"] < 1 else " and every test example too. Try it on harder text of your own to find its limits."))
        return
    groups = Counter()
    for d, o, _ in miss:
        if kind == "classification":
            groups[f"\"{d['y']}\" answered as \"{o}\""] += 1
        elif kind == "extraction":
            a, b = scoring.obj(o), scoring.obj(d["y"]) or {}
            groups.update(["not valid JSON"] if a is None else [f"{k} wrong" for k in b if k not in a or not scoring.same(a[k], b[k])])
    if kind != "generation":
        c.say(f"Version {x.version} got {len(miss)} of {n} validation examples wrong." + (" Most often: " + "; ".join(f"{k} ({v})" for k, v in groups.most_common(4)) + "." if groups else ""))
    c.blocks.append({"t": "mistakes", "rows": [{"i": d["i"][:500], "want": d["y"][:300], "got": o[:300], "conf": conf} for d, o, conf in miss[:12]]})
    odd = (rep.get("suspect") or [])[:5]
    if odd:
        ex = {r.id: m.unseal(r.sealed) for r in c.db.scalars(select(m.Example).where(m.Example.org_key == c.org, m.Example.id.in_([z["id"] for z in odd])))}
        c.say(f"{len(rep['suspect'])} training answers also disagree with every similar example, so check them: " + "; ".join(f"\"{ex[z['id']]['i'][:80]}\" says {z['says']}, looks like {z['looks_like']}" for z in odd if z["id"] in ex) + ".")
    c.offer("Make this model more accurate")


def ask_model(db, org: str, w: m.Workload, x: m.Model, text: str) -> dict:
    """One model's own answer, deployed or not, through the process that serves it."""
    s = deid.scrubber(text)
    t = s.scrub(text)
    if not t:
        raise ValueError("Type some text for the model.")
    try:
        r = gateway.INFER.ask("predict", store.ensure(db, org, x.folder), x.sha, t)
    except (RuntimeError, OSError):
        raise ValueError("The model couldn't be loaded.")
    known = m.unseal(x.params)["known"]
    ok = r["o"] in known if w.kind == "classification" else set(scoring.obj(r["o"]) or {}) == set(known) if w.kind == "extraction" else bool(r["o"])
    return {"o": r["o"], "shown": s.restore(r["o"]), "conf": round(r["conf"], 4), "ms": round(r["ms"], 1), "valid": ok, "sure": ok and r["conf"] >= x.threshold}


def test(c: Chat, text: str) -> None:
    if not c.versions():
        raise ValueError("There's no model to test yet.")
    x = next((v for v in c.versions() if v.id == c.d.get("testing")), c.versions()[0])
    r = ask_model(c.db, c.org, c.w, x, text)
    c.live = r.pop("shown")                                  # with the names and numbers put back: shown once, never stored
    c.blocks.append({"t": "answer", "model": x.id, "version": x.version, "kind": c.w.kind, "i": deid.scrubber(text).scrub(text), **r})


def correct(db, org: str, s: m.Studio, by: str, turn: m.Turn, y: str) -> None:
    """The person gives the right answer to something they tested: it becomes an example for the next build."""
    d = m.unseal(turn.sealed)
    b = next((x for x in d["blocks"] if x["t"] == "answer"), None)
    y = y.strip()
    if b is None or not y:
        raise ValueError("Write the right answer first.")
    if b["kind"] == "extraction" and scoring.obj(y) is None:
        raise ValueError("Write the right answer as JSON, like the model's own.")
    rec = data.redact({"system": "", "task": f"chat {s.id}", "i": b["i"], "ai": "", "y": y, "failed": False, "cost": None, "ms": None, "model": ""})[0]
    q = select(m.Example).where(m.Example.org_key == org, m.Example.digest == data.digest(org, rec))
    ex = db.scalar(q)
    if ex is None:
        runner.add_rows(db, org, [rec], origin="correction", verified=True)
        ex = db.scalar(q)
        if ex is None:
            raise ValueError("That example couldn't be used.")
        ex.workload_id = s.workload_id
    else:
        ex.sealed, ex.verified, ex.status = m.seal({**m.unseal(ex.sealed), "y": rec["y"]}), True, "ok"
    b["corrected"] = rec["y"]
    turn.sealed = m.seal(d)
    al.audit(db, org, by, "me_corrected", detail=f"chat {s.id}, example {ex.id}")
    db.commit()


# ── what the page shows ─────────────────────────────────────────────────────────────────────────────────────────────

def turns(db, org: str, s: m.Studio, after: int = 0) -> List[dict]:
    return [{"id": t.id, "role": t.role, "at": t.created_at.isoformat() + "Z", **m.unseal(t.sealed)} for t in
            db.scalars(select(m.Turn).where(m.Turn.org_key == org, m.Turn.studio_id == s.id, m.Turn.id > after).order_by(m.Turn.id))]


def remove(db, org: str, s: m.Studio, by: str) -> None:
    """Delete a conversation: its messages and any file waiting in it go, and a build under way stops. Its models and examples stay."""
    c = Chat(db, org, s, by, True)
    r = c.running()
    if r:
        r.status, r.finished_at = "cancelled", m.now()
    db.query(m.Turn).filter(m.Turn.org_key == org, m.Turn.studio_id == s.id).delete()
    s.hidden, s.sealed = True, m.seal({"title": "", "objective": "", "opts": {}, **({"sample": c.d["sample"]} if c.d.get("sample") else {})})
    al.audit(db, org, by, "me_chat_deleted", detail=f"chat {s.id}")
    db.commit()
