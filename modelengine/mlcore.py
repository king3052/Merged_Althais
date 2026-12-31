"""The training and inference process. Runs on its own (`python mlcore.py <command>`), never inside the web server.

    discover <dir>   group examples into workloads and train the router
    train <dir>      train the candidates listed in <dir>/job.json; write artifacts and predictions
    analyze <dir>    learning curve and suspicious training answers, for working out why a model falls short
    synth <dir>      write new training requests with a small open model, keeping only those that still mean the same
    serve            answer predictions: one JSON request per line on stdin, one reply per line on stdout
    predict <dir>    a downloaded model, offline: text on stdin, prediction on stdout
    http <dir>       a downloaded model or bundle as an OpenAI-compatible server on your own machine (PORT, HOST, ALTHAIS_KEY)

It has no database access and imports nothing from the app, so the same file runs on a rented GPU or a customer's own
machine. It is given the test INPUTS only: expected test answers stay in the parent, which does all scoring.
"""
import gc
import json
import math
import os
import random
import re
import sys
import time

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

SEED = 13


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, path)


def device():
    import torch
    return "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"


def sync(dev):
    import torch
    if dev == "mps":
        torch.mps.synchronize()
    elif dev == "cuda":
        torch.cuda.synchronize()


# ── text features and classifiers ───────────────────────────────────────────────────────────────────────────────────

def tfidf(p):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion
    parts = [("w", TfidfVectorizer(ngram_range=(1, p.get("word_ngrams", 2)), sublinear_tf=True, min_df=1, token_pattern=r"(?u)\b\w+\b"))]
    if p.get("chars", True):
        parts.append(("c", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2, max_features=100000)))
    return FeatureUnion(parts)


def head(p):
    from sklearn.linear_model import LogisticRegression
    from sklearn.naive_bayes import ComplementNB
    if p.get("algo") == "nb":
        return ComplementNB(alpha=p.get("alpha", 0.3))
    return LogisticRegression(C=p.get("C", 10.0), max_iter=2000, class_weight="balanced" if p.get("balanced") else None)


def pinned(cls, repo, **k):
    """Load a base model from this machine's copy, and ask the model hub only when files are missing. Revisions are pinned, so the copy is
    the right one; otherwise every load would wait for the hub, and hang when it is slow."""
    try:
        return cls.from_pretrained(repo, local_files_only=True, **k)
    except (OSError, ValueError):
        return cls.from_pretrained(repo, **k)


class Embedder:
    """Mean-pooled sentence embeddings from a small open encoder."""

    def __init__(self, repo, revision=None):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.repo, self.revision = repo, revision
        self.tok = pinned(AutoTokenizer, repo, revision=revision)
        self.dev = "cpu"                                  # one short text at a time: the CPU is faster than a trip to the GPU
        self.m = pinned(AutoModel, repo, revision=revision, dtype=torch.float32).to(self.dev).eval()

    def encode(self, texts, batch=32):
        import numpy as np
        import torch
        out = []
        for i in range(0, len(texts), batch):
            e = self.tok(texts[i:i + batch], padding=True, truncation=True, max_length=256, return_tensors="pt").to(self.dev)
            with torch.no_grad():
                h = self.m(**e).last_hidden_state
            k = e["attention_mask"].unsqueeze(-1).float()
            v = (h * k).sum(1) / k.sum(1).clamp(min=1e-9)
            out.append(torch.nn.functional.normalize(v, dim=1).cpu().numpy())
        return np.concatenate(out)


class Tries:
    """A classifier's training for a person to step through: each setup tried, its score, and, with that setup trained on all the training
    rows, what it answers for one validation row and the words that count most for the right category. It only watches."""

    def __init__(self, job, X, y, make, see=lambda t: [t], words=False):
        self.job, self.X, self.y, self.make, self.words, self.off, self.spent = job, X, y, make, words, False, 0.0
        self.x = see(job["val"][0]["i"]) if job["val"] else None
        self.doc = {"kind": "tries", "steps": [], "frames": [], "of": 0, "val": 0 if job["val"] else None}

    def look(self, n, of, params, score):
        d, f, t = self.doc, {"step": n, "params": params, "score": round(score, 4), "read": []}, time.time()
        d["of"] = of
        try:
            if self.x is not None and not self.off and self.spent < 10:
                m = self.make(params).fit(self.X, self.y)
                cls, p = [str(c) for c in m.classes_], m.predict_proba(self.x)[0]
                f["probs"] = [[cls[i], round(float(p[i]), 4)] for i in p.argsort()[::-1][:5]]
                last, want = m.steps[-1][1] if self.words else None, self.job["val"][0]["o"]
                if self.words and hasattr(last, "coef_") and want in cls:
                    k = cls.index(want)
                    w = last.coef_[k] if len(cls) > 2 else last.coef_[0] * (1 if k else -1)
                    names = m.steps[0][1].transformer_list[0][1].get_feature_names_out()      # whole words come first; parts of words after them
                    f["words"] = [[str(names[i]), round(float(w[i]), 3)] for i in w[:len(names)].argsort()[::-1][:10] if w[i] > 0]
        except Exception as e:                                # noqa: BLE001
            print(f"tries: {type(e).__name__}: {e}", file=sys.stderr)
            self.off = True
        self.spent += time.time() - t
        d["frames"].append(f)


def tune(make, X, y, space, trials, seconds, say=lambda d: None, tries=None):
    """Optuna over `space`, scored by cross-validated macro F1 on the TRAINING rows only."""
    import optuna
    from collections import Counter
    from sklearn.model_selection import StratifiedKFold, cross_val_score
    optuna.logging.set_verbosity(optuna.logging.ERROR)
    folds = min(3, min(Counter(y).values()))
    if folds < 2:                                         # a class with one example can't be cross-validated
        return {}, []
    cv = StratifiedKFold(folds, shuffle=True, random_state=SEED)

    def objective(t):
        return float(cross_val_score(make(space(t)), X, y, cv=cv, scoring="f1_macro", error_score="raise").mean())

    def after(s, t):
        if tries is not None and t.value is not None:
            tries.look(t.number + 1, trials, t.params, t.value)
        say({"stage": "tuning", "step": len(s.trials), "steps": trials, "score": round(s.best_value, 4), **({"trace": tries.doc} if tries is not None else {})})
    st = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=SEED))
    st.optimize(objective, n_trials=trials, timeout=seconds, callbacks=[after])
    return st.best_params, [{"params": t.params, "cv_f1": round(t.value, 4)} for t in st.trials if t.value is not None]


def train_linear(spec, job, out, say):
    import joblib
    from sklearn.pipeline import make_pipeline
    X, y = [r["i"] for r in rows_for(spec, job)], [r["o"] for r in rows_for(spec, job)]

    def space(t):
        algo = t.suggest_categorical("algo", ["logreg", "nb"])
        p = {"algo": algo, "word_ngrams": t.suggest_int("word_ngrams", 1, 2), "chars": t.suggest_categorical("chars", [True, False])}
        if algo == "nb":
            p["alpha"] = t.suggest_float("alpha", 0.05, 2.0, log=True)
        else:
            p["C"] = t.suggest_float("C", 0.3, 100.0, log=True)
            p["balanced"] = t.suggest_categorical("balanced", [True, False])
        return p
    make = lambda p: make_pipeline(tfidf(p), head(p))      # noqa: E731
    tries = Tries(job, X, y, make, words=True)
    best, trials = tune(make, X, y, space, spec.get("trials", 12), spec.get("seconds", 60), say, tries)
    m = make_pipeline(tfidf(best), head(best)).fit(X, y)
    joblib.dump(m, os.path.join(out, "model.joblib"), compress=3)
    return {"params": best, "trials": trials, "trace": tries.doc}


def train_embed(spec, job, out, say):
    import joblib
    e = Embedder(spec["base"], spec.get("revision"))
    X, y = e.encode([r["i"] for r in rows_for(spec, job)]), [r["o"] for r in rows_for(spec, job)]

    def space(t):
        return {"C": t.suggest_float("C", 0.3, 300.0, log=True), "balanced": t.suggest_categorical("balanced", [True, False])}
    tries = Tries(job, X, y, head, see=lambda t: e.encode([t]))
    best, trials = tune(head, X, y, space, spec.get("trials", 12), spec.get("seconds", 60), say, tries)
    joblib.dump(head(best).fit(X, y), os.path.join(out, "model.joblib"), compress=3)
    return {"params": best, "trials": trials, "trace": tries.doc}


# ── small language models ───────────────────────────────────────────────────────────────────────────────────────────

def chat(system, text):
    return ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": text}]


def four_bit():
    """4-bit weights (NF4), as in the QLoRA paper and TRL's guide; bitsandbytes runs it on NVIDIA, Apple silicon and CPUs."""
    import torch
    from transformers import BitsAndBytesConfig
    fast = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    return BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16 if fast else torch.float16)


class Trace:
    """What a fine-tune looked like from the inside, for a person to step through: every step's loss, and at a few steps the examples just
    read, how far each layer's weights have moved, 48 of the weights in every layer, and the model's answer to one validation row.
    Rows are kept as numbers into the job, never as text. It only watches: if any of it fails, training goes on without it."""
    AT = (0, 1, 2, 3, 5, 8, 12, 18, 27, 40, 60, 90, 130, 180, 250, 350, 500, 700, 1000, 1500, 2000, 3000)

    def __init__(self, tok, job, rows, kind):
        self.tok, self.job, self.kind, self.off = tok, job, kind, False
        self.known, self.rows = {r["i"]: n for n, r in enumerate(job["train"])}, sorted({r["i"].strip() for r in rows}, key=len, reverse=True)
        self.batch, self.spent, self.began, self.base = None, 0.0, time.time(), {}
        self.doc = {"steps": [], "frames": [], "of": 0, "val": 0 if job["val"] else None, "trained": 0, "weights": 0, "layers": 0, "grid": [0, 48]}

    def loras(self, model):
        return [(n, x) for n, x in model.named_modules() if getattr(x, "lora_A", None) and "default" in x.lora_A]

    def moved(self, model):
        """Per layer, the size of the change training has made next to the size of the original weights, in percent."""
        import torch
        got = {}
        for name, x in self.loras(model):
            a, b = x.lora_A["default"].weight.detach().float(), x.lora_B["default"].weight.detach().float()
            if name not in self.base:
                self.base[name] = x.get_base_layer().weight.detach().float().norm() ** 2
            layer = next((int(p) for p in name.split(".") if p.isdigit()), None)
            if layer is None:
                continue
            d = ((b.T @ b) * (a @ a.T)).sum().clamp(min=0) * x.scaling["default"] ** 2      # |BA|² without building BA
            g = got.setdefault(layer, [0, 0])
            g[0], g[1] = g[0] + d, g[1] + self.base[name]
        return [round(100 * float(torch.sqrt(d / w)), 4) for _, (d, w) in sorted(got.items())]

    def grid(self, model):
        """48 evenly spaced trained weights from each layer, as 16-bit whole numbers of 1/100,000. The added weights of a LoRA start at zero;
        when every weight is trained, it's how far each has moved from where it began."""
        import base64
        import torch
        seen, out = set(), []
        mods = [(n, x.lora_B["default"].weight) for n, x in self.loras(model)] if self.kind != "sft" else [(n, p) for n, p in model.named_parameters() if p.dim() == 2 and ".layers." in n]
        for name, w in mods:
            layer = next((int(p) for p in name.split(".") if p.isdigit()), None)
            if layer is None or layer in seen:
                continue
            seen.add(layer)
            v = w.detach().flatten()
            v = v[torch.linspace(0, v.numel() - 1, 48, dtype=torch.float64).long().to(v.device)].float().cpu()
            if self.kind == "sft":
                v = v - self.base.setdefault("at " + name, v.clone())
            out.append((v * 1e5).round().clamp(-32767, 32767).to(torch.int16))
        self.doc["grid"] = [len(out), 48]
        return base64.b64encode(torch.stack(out).numpy().tobytes()).decode() if out else ""

    def frame(self, model, step, loss):
        import torch
        t = time.time()
        f = {"step": step, "loss": loss, "read": [], "moved": [], "grid": ""}
        if self.batch is not None:
            for text in self.tok.batch_decode(self.batch, skip_special_tokens=True):
                hit = next((r for r in self.rows if r in text), None)
                f["read"].append(self.known.get(hit, -1) if hit else -1)
        if self.kind == "lora":
            f["moved"] = self.moved(model)
        f["grid"] = self.grid(model)
        if self.job["val"]:
            ids = self.tok.apply_chat_template(chat(self.job.get("system"), self.job["val"][0]["i"]), add_generation_prompt=True, return_tensors="pt", return_dict=True).to(model.device)
            was = model.training
            model.eval()
            try:
                with torch.no_grad():
                    o = model.generate(**ids, max_new_tokens=min(200, self.job.get("max_new", 128)), do_sample=False, temperature=None, top_p=None, top_k=None, pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
                f["o"] = self.tok.decode(o[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()[:1500]
            finally:
                model.train(was)
        self.doc["frames"].append(f)
        self.spent += time.time() - t

    def look(self, model, step, of, loss=None):
        if self.off:
            return
        try:
            d = self.doc
            if loss is not None:
                d["steps"].append([step, loss])
            if not d["weights"]:
                d.update(trained=sum(p.numel() for p in model.parameters() if p.requires_grad), weights=sum(p.numel() for p in model.parameters()), of=of, layers=getattr(model.config, "num_hidden_layers", 0))
            # a big model answers slowly: then look less often, so watching never takes much of the time meant for training
            if step in self.AT and self.spent <= 10 + .1 * (time.time() - self.began) or step == of:
                self.frame(model, step, loss)
        except Exception as e:                                # noqa: BLE001
            print(f"trace: {type(e).__name__}: {e}", file=sys.stderr)
            self.off = True


def train_lm(spec, job, out, say):
    """kind lora: small added layers on a full-precision model. qlora: the same on a 4-bit model, for a quarter of the memory. sft: every weight."""
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainerCallback
    from trl import SFTConfig, SFTTrainer
    dev, kind = device(), spec.get("method") or spec["kind"]
    big = dev == "cuda" and torch.cuda.is_bf16_supported()
    tok = pinned(AutoTokenizer, spec["base"], revision=spec.get("revision"))
    how = {"quantization_config": four_bit(), "device_map": {"": dev}} if kind == "qlora" else {"dtype": torch.bfloat16 if big and kind == "lora" else torch.float32}
    model = pinned(AutoModelForCausalLM, spec["base"], revision=spec.get("revision"), **how)
    rows = [{"prompt": chat(job.get("system"), r["i"]), "completion": [{"role": "assistant", "content": r["o"]}]} for r in rows_for(spec, job)]
    deadline, hist, near = time.time() + spec.get("seconds", 600), [], []
    trace = Trace(tok, job, rows_for(spec, job), kind)

    class Trainer(SFTTrainer):
        def training_step(self, model, inputs, *a, **k):
            trace.batch = inputs.get("input_ids")
            return super().training_step(model, inputs, *a, **k)

    class Watch(TrainerCallback):
        cut = False

        def on_train_begin(self, args, state, control, model=None, **k):
            trace.look(model, 0, state.max_steps)
            say({"stage": "training", "trace": trace.doc})

        def on_step_end(self, args, state, control, **k):
            if time.time() > deadline:
                self.cut = control.should_training_stop = True

        def on_log(self, args, state, control, logs=None, model=None, **k):
            if logs and "loss" in logs:
                n, loss = state.global_step, round(float(logs["loss"]), 4)
                near.append(loss)
                if n % 5 == 0:                                # what decides about settings reads the mean of five steps: one step is noise
                    hist.append({"step": n, "loss": round(sum(near) / len(near), 4)})
                    near.clear()
                trace.look(model, n, state.max_steps, loss)
                say({"step": n, "steps": state.max_steps, "loss": loss, "trace": trace.doc})
    w = Watch()
    p = {"epochs": spec.get("epochs", 3), "learning_rate": spec.get("lr", 3e-5 if kind == "sft" else 2e-4), "batch_size": spec.get("batch", 4)}
    peft = None
    if kind != "sft":
        p["lora_r"] = spec.get("r", 16)
        peft = LoraConfig(r=p["lora_r"], lora_alpha=2 * p["lora_r"], lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
    tr = Trainer(
        model=model, processing_class=tok, train_dataset=Dataset.from_list(rows), callbacks=[w], peft_config=peft,
        args=SFTConfig(output_dir=os.path.join(out, "tmp"), num_train_epochs=p["epochs"], learning_rate=p["learning_rate"],
                       per_device_train_batch_size=p["batch_size"], max_length=spec.get("max_length", 768), logging_steps=1,
                       save_strategy="no", report_to="none", seed=SEED, dataloader_pin_memory=False, bf16=big, fp16=False,
                       gradient_checkpointing=False, use_cpu=dev == "cpu"))
    tr.train()
    if kind == "sft":
        tr.model.to(torch.float16).save_pretrained(os.path.join(out, "weights"))
    else:
        tr.model.save_pretrained(os.path.join(out, "adapter"))
    steps = tr.state.global_step
    del tr, model
    gc.collect()
    return {"params": {**p, "rows": len(rows)}, "loss": hist, "steps": steps, "trace": trace.doc, "stopped_at_time_limit": w.cut, "device": dev, "quant": 4 if kind == "qlora" else None}


def rows_for(spec, job):
    """The dataset configuration this candidate trains on: all rows, without the suspicious ones, or with synthetic ones added."""
    return (job.get("sets") or {}).get(spec.get("data") or "") or job["train"]


def train_distill(spec, job, out, say):
    """A larger model already trained on this task teaches a smaller, faster one: it also answers requests that have no answer yet."""
    teacher, rows, pool = load(source(spec, job)), rows_for(spec, job), job.get("pool") or []
    say({"stage": "asking the teacher model"})
    if spec.get("student") == "linear":
        import joblib
        import numpy as np
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        X = [r["i"] for r in rows] + pool
        P, cls = teacher.proba(X), [str(c) for c in teacher.m.classes_]
        at = {c: n for n, c in enumerate(cls)}
        for n, r in enumerate(rows):                          # half the checked answer, half what the teacher thinks: its doubts carry information
            P[n] *= .5
            if r["o"] in at:
                P[n][at[r["o"]]] += .5
        n, c = np.nonzero(P > 0.02)
        p = {"word_ngrams": 2, "chars": True}
        f = tfidf(p).fit(X)
        clf = LogisticRegression(C=spec.get("C", 30.0), max_iter=2000).fit(f.transform(X)[n], [cls[k] for k in c], sample_weight=P[n, c])
        joblib.dump(make_pipeline(f, clf), os.path.join(out, "model.joblib"), compress=3)
        return {"params": {"teacher": spec["teacher"], "rows": len(rows), "answered_by_teacher": len(pool)}, "stores": "linear"}
    extra = []
    for t in pool[:spec.get("pool", 200)]:
        o, conf, *_ = teacher.predict(t)
        if conf >= .9 and o:
            extra.append({"i": t, "o": o})
    del teacher
    gc.collect()
    info = train_lm({**spec, "method": "lora"}, {**job, "sets": {}, "train": rows + extra}, out, say)
    info["params"].update(teacher=spec["teacher"], answered_by_teacher=len(extra))
    return {**info, "stores": "lora"}


def source(spec, job):
    """The folder of an earlier candidate that this one starts from."""
    return os.path.join(job["here"], spec["src"])


def shrink(spec, job, out, say):
    """The same trained model with its weights in 4 bits: about a quarter of the memory, tested again as a candidate of its own."""
    import shutil
    src = source(spec, job)
    shutil.copytree(src, out, dirs_exist_ok=True)
    meta = read(os.path.join(src, "meta.json"))
    return {"params": {"from": spec["teacher"], "bits": 4}, "stores": meta["kind"], "quant": 4}


class Generator:
    def __init__(self, meta, folder):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.dev, self.system, self.max_new = device(), meta.get("system") or "", meta.get("max_new", 128)
        self.tok = pinned(AutoTokenizer, meta["base"], revision=meta.get("revision"))
        full = os.path.join(folder, "weights")
        where = (full, {}) if os.path.isdir(full) else (meta["base"], {"revision": meta.get("revision")})
        how = {"quantization_config": four_bit(), "device_map": {"": self.dev}} if meta.get("quant") else {"dtype": torch.float32 if self.dev == "cpu" else torch.float16}
        m = pinned(AutoModelForCausalLM, where[0], **where[1], **how)
        if os.path.isdir(os.path.join(folder, "adapter")):
            from peft import PeftModel
            m = PeftModel.from_pretrained(m, os.path.join(folder, "adapter"))
            m = m if meta.get("quant") else m.merge_and_unload()
        self.m = (m if meta.get("quant") else m.to(self.dev)).eval()
        self.bytes = sum(x.numel() * x.element_size() for x in self.m.parameters())

    def predict(self, text, sample=False):
        import torch
        ids = self.tok.apply_chat_template(chat(self.system, text), add_generation_prompt=True, return_tensors="pt", return_dict=True).to(self.dev)
        n = ids["input_ids"].shape[1]
        how = {"do_sample": True, "temperature": 0.8, "top_p": 0.95, "top_k": None} if sample else {"do_sample": False, "temperature": None, "top_p": None, "top_k": None}
        with torch.no_grad():
            o = self.m.generate(**ids, max_new_tokens=self.max_new, **how,
                                return_dict_in_generate=True, output_scores=True, pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
        new = o.sequences[0][n:]
        lp = [torch.log_softmax(s[0].float(), -1)[t].item() for s, t in zip(o.scores, new)]
        return self.tok.decode(new, skip_special_tokens=True).strip(), math.exp(sum(lp) / len(lp)) if lp else 0.0, n, len(new)


class Classifier:
    def __init__(self, meta, folder):
        import joblib
        self.m = joblib.load(os.path.join(folder, "model.joblib"))
        self.e = Embedder(meta["base"], meta.get("revision")) if meta["kind"] == "embed" else None

    def proba(self, texts):
        return self.m.predict_proba(self.e.encode(texts) if self.e else texts)

    def predict(self, text):
        p = self.proba([text])[0]
        i = int(p.argmax())
        return str(self.m.classes_[i]), float(p[i]), len(text.split()), 1


def load(folder):
    meta = read(os.path.join(folder, "meta.json"))
    return (Classifier if meta["kind"] in ("linear", "embed") else Generator)(meta, folder)


def timed(m, text):
    t = time.perf_counter()
    out, conf, a, b = m.predict(text)
    return {"o": out, "conf": round(conf, 5), "ms": round((time.perf_counter() - t) * 1000, 3), "in": a, "out": b}


TRAINERS = {"linear": train_linear, "embed": train_embed, "lora": train_lm, "qlora": train_lm, "sft": train_lm, "distill": train_distill, "quant": shrink,
            "base": lambda *a: {"params": {}}}


def train(folder):
    job = {**read(os.path.join(folder, "job.json")), "here": folder}
    random.seed(SEED)
    for spec in job["candidates"]:
        out = os.path.join(folder, spec["key"])
        os.makedirs(out, exist_ok=True)

        def say(d):
            write(os.path.join(folder, "progress.json"), {"key": spec["key"], **d})
        say({"stage": "training"})
        t0 = time.time()
        try:
            info = TRAINERS[spec["kind"]](spec, job, out, say)
            secs = time.time() - t0
            meta = {"kind": info.pop("stores", spec["kind"]), "quant": info.pop("quant", None), "base": spec.get("base"), "revision": spec.get("revision"), "system": job.get("system", ""),
                    "max_new": job.get("max_new", 128), "type": job.get("type")}
            write(os.path.join(out, "meta.json"), meta)
            say({"stage": "evaluating"})
            m = load(out)
            if job["val"]:
                m.predict(job["val"][0]["i"])             # warm up, so the first timed request isn't the one that compiles kernels
            res = {"ok": True, "train_seconds": round(secs, 2), **info, "val": [timed(m, r["i"]) for r in job["val"]],
                   "fit": [{**timed(m, r["i"]), "want": r["o"]} for r in random.Random(SEED).sample(job["train"], min(len(job["train"]), 100 if hasattr(m, "proba") else 20))],
                   "memory_mb": round(m.bytes / 1e6) if hasattr(m, "bytes") else None,
                   "test": [timed(m, t) for t in job["test_inputs"]]}
            del m
        except Exception as e:                            # noqa: BLE001  one candidate failing doesn't stop the others
            import traceback
            traceback.print_exc()
            res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "train_seconds": round(time.time() - t0, 2)}
        write(os.path.join(folder, spec["key"] + ".json"), res)
        gc.collect()
        if "torch" in sys.modules and sys.modules["torch"].backends.mps.is_available():
            sys.modules["torch"].mps.empty_cache()


# ── why a model falls short ─────────────────────────────────────────────────────────────────────────────────────────

def analyze(folder):
    """For classification: does accuracy still rise with more rows, and which training answers disagree with every similar row?
    Uses the training and validation rows only."""
    import numpy as np
    from collections import Counter
    from sklearn.model_selection import StratifiedKFold, cross_val_predict
    job = read(os.path.join(folder, "job.json"))
    tr, va = job["train"], job["val"]
    if job.get("base"):
        e = Embedder(job["base"], job.get("revision"))
        X, V = e.encode([r["i"] for r in tr]), e.encode([r["i"] for r in va])
    else:
        f = tfidf({}).fit([r["i"] for r in tr])
        X, V = f.transform([r["i"] for r in tr]), f.transform([r["i"] for r in va])
    y, want = np.array([r["o"] for r in tr]), np.array([r["o"] for r in va])
    rnd, curve = np.random.default_rng(SEED), []
    for share, times in ((.25, 3), (.5, 3), (1, 1)):
        got = []
        for _ in range(times):
            pick = np.concatenate([rnd.permutation(np.where(y == c)[0])[:max(1, int(round(share * (y == c).sum())))] for c in set(y)])
            got.append(float((head({}).fit(X[pick], y[pick]).predict(V) == want).mean()))
        curve.append({"rows": int(share * len(y)), "accuracy": round(sum(got) / len(got), 4)})
    suspect, n = [], Counter(y.tolist())
    ok = np.array([n[c] >= 3 for c in y])
    if ok.sum() > 10 and len(set(y[ok])) > 1:
        idx = np.where(ok)[0]
        P = cross_val_predict(head({}), X[idx], y[idx], cv=StratifiedKFold(3, shuffle=True, random_state=SEED), method="predict_proba")
        cls = np.array(sorted(set(y[idx])))
        for k, i in enumerate(idx):
            best = int(P[k].argmax())
            own = float(P[k][np.where(cls == y[i])[0][0]])
            if cls[best] != y[i] and P[k][best] >= .6 and own <= .15:
                suspect.append({"n": int(i), "says": str(y[i]), "looks_like": str(cls[best]), "p": round(float(P[k][best]), 3)})
    write(os.path.join(folder, "analysis.json"), {"curve": curve, "suspect": suspect})


def synth(folder):
    """New wordings of training requests. A rewrite is kept only if the task's best model still gives the original answer (classification),
    or every value of the answer is still in the text (extraction)."""
    job = {**read(os.path.join(folder, "job.json")), "here": folder}
    w = Generator({"base": job["base"], "revision": job.get("revision"), "max_new": 120,
                   "system": "Rewrite the message in different words. Keep the meaning, every name, number and code. Answer with the rewritten message only."}, folder)
    texts, end = [], time.time() + job["seconds"]
    for n in range(job["n"]):
        if time.time() > end:
            break
        r = job["rows"][n % len(job["rows"])]
        texts.append((r, w.predict(r["i"], sample=True)[0]))
    del w
    gc.collect()
    write(os.path.join(folder, "synth.json"), {"written": len(texts), "rows": keep_true(texts, job)})


def keep_true(texts, job):
    judge = load(source(job, job)) if job.get("src") else None
    out, seen = [], {r["i"].strip().lower() for r in job["rows"]}
    for r, t in texts:
        k = t.strip().lower()
        if not 3 <= len(t) <= 3 * len(r["i"]) + 40 or k in seen:
            continue
        if judge is not None:
            o, conf, *_ = judge.predict(t)
            good = o == r["o"] and conf >= .5
        else:
            try:
                good = all(str(v).lower() in k for v in json.loads(r["o"]).values() if v not in (None, "") and not isinstance(v, (bool, dict, list)))
            except (ValueError, AttributeError):
                good = False
        if good:
            seen.add(k)
            out.append({"i": t.strip(), "o": r["o"]})
    return out


def judge(folder):
    """The same check for rewrites written elsewhere."""
    job = {**read(os.path.join(folder, "job.json")), "here": folder}
    write(os.path.join(folder, "synth.json"), {"written": len(job["texts"]), "rows": keep_true([(job["rows"][n], t) for n, t in job["texts"]], job)})


# ── discovery and routing ───────────────────────────────────────────────────────────────────────────────────────────

def shape_of(o):
    """What an output looks like: a JSON object with these keys, a short label, or free text."""
    try:
        d = json.loads(o)
        if isinstance(d, dict) and d:
            return "json:" + ",".join(sorted(d))
    except Exception:
        pass
    return "short" if len(o) <= 60 and len(o.split()) <= 6 and "\n" not in o else "text"


def split_by_topic(X, k_max=8, floor=0.12):
    """KMeans over reduced TF-IDF, k chosen by silhouette; one group when nothing separates clearly."""
    import numpy as np
    from sklearn.cluster import KMeans
    from sklearn.decomposition import TruncatedSVD
    from sklearn.metrics import silhouette_score
    from sklearn.preprocessing import normalize
    n = X.shape[0]
    if n < 20:
        return np.zeros(n, int)
    Z = normalize(TruncatedSVD(min(50, X.shape[1] - 1, n - 1), random_state=SEED).fit_transform(X))
    best, lab = floor, np.zeros(n, int)
    for k in range(2, min(k_max, n // 10) + 1):
        c = KMeans(k, n_init=5, random_state=SEED).fit_predict(Z)
        s = silhouette_score(Z, c, sample_size=min(n, 2000), random_state=SEED)
        if s > best:
            best, lab = s, c
    return lab


def discover(folder):
    from collections import Counter, defaultdict
    import joblib
    import numpy as np
    rows = read(os.path.join(folder, "job.json"))["rows"]
    group = {}
    shaped = defaultdict(list)
    for n, r in enumerate(rows):
        if r.get("task"):
            group[n] = "task:" + r["task"].strip().lower()
        else:
            sysk = re.sub(r"\s+", " ", re.sub(r"\d+", "#", r.get("system") or "")).strip().lower()[:400]
            shaped[(shape_of(r["o"]), sysk)].append(n)
    for (shape, sysk), idx in shaped.items():
        if shape.startswith("json:") or sysk:
            for n in idx:
                group[n] = f"{shape}|{sysk}"
            continue
        X = tfidf({"chars": False, "word_ngrams": 1}).fit_transform([rows[n]["i"] for n in idx]) if len(idx) >= 20 else np.zeros((len(idx), 2))
        lab = split_by_topic(X)
        if shape == "short":
            # topics that answer with the same labels are one task: keep merging clusters whose label sets overlap
            sets = {c: {rows[idx[j]]["o"].strip().lower() for j in np.where(lab == c)[0]} for c in set(lab.tolist())}
            parent = {c: c for c in sets}

            def find(c):
                while parent[c] != c:
                    c = parent[c]
                return c
            for a in sets:
                for b in sets:
                    if a < b and len(sets[a] & sets[b]) >= 0.3 * min(len(sets[a]), len(sets[b])):
                        parent[find(b)] = find(a)
            lab = np.array([find(c) for c in lab.tolist()])
        for j, n in enumerate(idx):
            group[n] = f"{shape}|topic{lab[j]}"
    out = {}
    for g in sorted(set(group.values())):
        idx = [n for n in group if group[n] == g]
        words = Counter(w for n in idx for w in set(re.findall(r"[a-z]{4,}", rows[n]["i"].lower())))
        rest = Counter(w for n in group if group[n] != g for w in set(re.findall(r"[a-z]{4,}", rows[n]["i"].lower())))
        other = max(1, len(rows) - len(idx))
        plain = {"what", "when", "with", "have", "this", "that", "from", "does", "been", "will", "would", "there", "still", "your", "they", "were"}
        score = {w: c / len(idx) - rest[w] / other for w, c in words.items() if c > 1 and w not in plain}
        out[g] = {"ids": [rows[n]["id"] for n in idx], "terms": sorted(score, key=score.get, reverse=True)[:4]}
    write(os.path.join(folder, "groups.json"), out)


def train_router(folder):
    """Which workload is this request? A classifier over workloads, plus a similarity floor so unfamiliar text is refused.
    The floor comes from held-out rows, so it reflects new text, not text the router has memorized."""
    import joblib
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    rows = read(os.path.join(folder, "job.json"))["rows"]
    rnd = random.Random(SEED)
    rnd.shuffle(rows)
    cut = max(1, len(rows) // 5)
    held, fit = rows[:cut], rows[cut:]
    v = tfidf({"word_ngrams": 1, "chars": True})
    F = v.fit_transform([r["t"] for r in fit])
    y = [r["w"] for r in fit]
    clf = LogisticRegression(C=10, max_iter=2000, class_weight="balanced").fit(F, y) if len(set(y)) > 1 else None
    H = v.transform([r["t"] for r in held])
    sim = np.asarray((H @ F.T).max(axis=1).todense()).ravel() / 2          # the union of two unit vectors: norm² is 2
    acc = float(np.mean([a == r["w"] for a, r in zip(clf.predict(H), held)])) if clf else 1.0
    joblib.dump({"v": v, "F": F, "clf": clf, "only": y[0], "floor": float(np.quantile(sim, 0.05))}, os.path.join(folder, "router.joblib"), compress=3)
    write(os.path.join(folder, "router.json"), {"accuracy": acc, "held_out": len(held), "floor": float(np.quantile(sim, 0.05))})


class Router:
    def __init__(self, folder):
        import joblib
        self.d = joblib.load(os.path.join(folder, "router.joblib"))

    def route(self, text):
        d = self.d
        f = d["v"].transform([text])
        sim = float((f @ d["F"].T).max()) / 2
        if d["clf"] is None:
            w, p = d["only"], 1.0
        else:
            pr = d["clf"].predict_proba(f)[0]
            w, p = d["clf"].classes_[int(pr.argmax())], float(pr.max())
        return {"workload": int(w), "p": round(p, 4), "similarity": round(sim, 4), "known": sim >= d["floor"]}


# ── serving ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def serve():
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)                                         # library chatter goes to stderr: stdout carries replies only
    cache, keep = {}, int(os.environ.get("MODEL_ENGINE_LOADED", "3"))
    for line in sys.stdin:
        q = {}
        try:
            q = json.loads(line)
            key = (q["op"], q["dir"], q.get("sha"))
            if key not in cache:
                while len(cache) >= keep:
                    cache.pop(next(iter(cache)))
                    gc.collect()
                cache[key] = (Router if q["op"] == "route" else load)(q["dir"])
            m = cache[key] = cache.pop(key)               # most recently used last
            r = m.route(q["text"]) if q["op"] == "route" else timed(m, q["text"])
            r["ok"] = True
        except Exception as e:                            # noqa: BLE001
            r = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        r["id"] = q.get("id")
        out.write(json.dumps(r) + "\n")
        out.flush()


def http(folder):
    """What a customer runs on their own machine: the same models, router and confidence rules, no connection to Althais."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    path = os.path.join(folder, "bundle.json")
    b = read(path) if os.path.exists(path) else {"router": None, "models": {"0": read(os.path.join(folder, "card.json"))}}
    names = {v["id"]: k for k, v in b["models"].items()}
    route, loaded, lock = Router(os.path.join(folder, b["router"])) if b.get("router") else None, {}, threading.Lock()
    key = os.environ.get("ALTHAIS_KEY") or ""

    def answer(model, msgs):
        system = "\n".join(str(x.get("content") or "") for x in msgs if x.get("role") in ("system", "developer"))
        turns = [x for x in msgs if x.get("role") in ("user", "assistant")]
        text = str(turns[0].get("content") or "") if len(turns) == 1 else "\n".join(f"{x['role']}: {x.get('content')}" for x in turns)
        if model in names:
            w = names[model]
        elif route is None:
            w = next(iter(b["models"]))
        else:
            r = route.route(system + "\n" + text)
            w = str(r["workload"]) if r["known"] and r["p"] >= .5 else ""
        if w not in b["models"]:
            return None, "This doesn't look like a task any of the models was trained for."
        c = b["models"][w]
        if w not in loaded:
            loaded[w] = load(os.path.join(folder, c["dir"]))
        r = timed(loaded[w], text)
        return ({**r, "model": c["id"]}, "") if r["conf"] >= c["threshold"] else (None, "The model wasn't confident enough.")

    class H(BaseHTTPRequestHandler):
        def reply(self, code, doc):
            body = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            import hmac
            if key and not hmac.compare_digest(self.headers.get("Authorization") or "", "Bearer " + key):
                self.reply(401, {"error": {"message": "Invalid API key.", "type": "invalid_request_error"}})
                return False
            return True

        def do_GET(self):
            if self.path == "/health":
                return self.reply(200, {"ok": True})
            if self.allowed():
                self.reply(200, {"object": "list", "data": [{"id": n, "object": "model", "owned_by": "you"} for n in ["auto", *names]]})

        def do_POST(self):
            if not self.allowed():
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                q = json.loads(self.rfile.read(n)) if n <= 1 << 20 else None
                with lock:
                    r, why = answer(q.get("model") or "auto", [x for x in q["messages"] if isinstance(x, dict)])
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, {"error": {"message": "Send {\"messages\": [...]}.", "type": "invalid_request_error"}})
            if r is None:
                return self.reply(422, {"error": {"message": why, "type": "needs_human_review"}})
            self.reply(200, {"id": f"chatcmpl-{time.time_ns()}", "object": "chat.completion", "created": int(time.time()), "model": r["model"],
                             "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": r["o"]}}],
                             "usage": {"prompt_tokens": r["in"], "completion_tokens": r["out"], "total_tokens": r["in"] + r["out"]}, "althais": {"confidence": r["conf"], "ms": r["ms"]}})

        def log_message(self, *a):
            pass                                          # requests can hold private text: nothing is logged
    at = (os.environ.get("HOST") or "127.0.0.1", int(os.environ.get("PORT") or 8080))
    print(f"Listening on http://{at[0]}:{at[1]}/v1", flush=True)
    ThreadingHTTPServer(at, H).serve_forever()


def leave_with_parent():
    """The app started this process: if the app goes away, stop too, rather than train on unattended."""
    import threading
    parent = os.getppid()

    def watch():
        while os.getppid() == parent:
            time.sleep(2)
        os._exit(3)
    threading.Thread(target=watch, daemon=True).start()


if __name__ == "__main__":
    if os.environ.get("MODEL_ENGINE_CHILD"):
        leave_with_parent()
    cmd, arg = sys.argv[1], (sys.argv[2:] or [""])[0]
    if cmd == "serve":
        serve()
    elif cmd == "predict":
        print(json.dumps(timed(load(arg), sys.stdin.read())))
    else:
        {"train": train, "discover": discover, "router": train_router, "analyze": analyze, "synth": synth, "judge": judge, "http": http}[cmd](arg)
