"""Training language models on a rented GPU (Modal or Runpod). Off until an admin authorizes it and adds the company's own key.

The GPU gets one folder: redacted training rows, validation rows, test questions without their answers, and mlcore.py. It gets no
other key and no way back into this server. It is given up when the build ends, fails or is cancelled, and stops by itself at a
deadline if this server goes away. What comes back is data only (JSON and safetensors): never a file that could run code here."""
from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import re
import secrets
import subprocess
import tarfile
import time
from typing import Callable, List, Optional

import httpx

from modelengine import runner

RUNPOD = "https://api.runpod.io/v2"
IMAGE = "pytorch/pytorch:2.16.0-cuda13.2-cudnn9-runtime"
# {provider: {gpu: (memory GB, $ an hour)}}: list prices read 2026-12-30. Runpod reports the real rate of the machine it gives, and that is used.
GPUS = {"modal": {"T4": (16, .54), "L4": (24, .74), "L40S": (48, 1.95)},
        "runpod": {"NVIDIA A40": (48, .59), "NVIDIA L4": (24, .69), "NVIDIA GeForce RTX 4090": (24, .89)}}
SAFE = re.compile(r"[\w.\-]+(/[\w.\-]+)*\.(json|safetensors|txt|model|jinja|md)")


def why_not(cfg: dict) -> str:
    """'' when language models may be trained on a rented GPU."""
    c = cfg.get("cloud") or {}
    if c.get("name") not in GPUS:
        return "No GPU cloud is chosen."
    if not cfg.get("cloud_ok"):
        return "Training on a GPU cloud isn't authorized (Security and Permissions)."
    if not c.get("key") or (c["name"] == "modal" and not c.get("key_id")):
        return f"{c['name'].title()} isn't connected (Security and Permissions)."
    if c.get("gpu") not in GPUS[c["name"]]:
        return "Choose a GPU."
    if os.environ.get("K_SERVICE") and os.environ.get("ALLOW_UNCOVERED_AI") != "1":
        return "This server holds real clinic data, so training stays on it: the GPU clouds aren't covered by a business associate agreement."
    return ""


def gpu(cfg: dict) -> Optional[tuple]:
    """(memory in GB, $ an hour) of the chosen GPU, when it may be used."""
    return None if why_not(cfg) else GPUS[cfg["cloud"]["name"]][cfg["cloud"]["gpu"]]


def _packages() -> List[str]:
    with open(os.path.join(os.path.dirname(runner.HERE), "requirements-ml.txt"), encoding="utf-8") as f:
        return [x.strip() for x in f if re.match(r"[a-z]", x) and not x.startswith("modal")]


class Runpod:
    """One pod, by Runpod's REST API v2."""

    def __init__(self, cfg: dict, token: str, seconds: int, transport=None):
        self.c = httpx.Client(base_url=RUNPOD, headers={"Authorization": "Bearer " + cfg["cloud"]["key"]}, timeout=60, transport=transport)
        with open(os.path.join(runner.HERE, "remote_agent.py"), "rb") as f:
            agent = base64.b64encode(f.read()).decode()
        stop = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds + 120)
        r = self.c.post("/pods", json={"name": "althais-model-engine", "image": IMAGE, "gpu": {"id": cfg["cloud"]["gpu"], "count": 1}, "disk": 60, "ports": ["8000/http"],
                                       "env": {"AGENT_TOKEN": token, "AGENT_SECONDS": str(seconds), "AGENT_B64": agent},
                                       "entrypoint": ["bash", "-c"], "cmd": ["echo \"$AGENT_B64\" | base64 -d > /agent.py && exec python /agent.py"],
                                       "stopAt": stop.isoformat(timespec="seconds"), "restarts": {"policy": "NEVER", "terminateOnExit": True}})
        if r.status_code != 201:
            self.c.close()
            raise RuntimeError(f"Runpod answered {r.status_code}")
        d = r.json()
        self.id, self.rate, self.url = d["id"], d.get("cost"), f"https://{d['id']}-8000.proxy.runpod.net"

    def close(self) -> None:
        try:
            for wait in (0, 2, 5, 10):                       # a pod that isn't deleted keeps costing money
                time.sleep(wait)
                try:
                    if self.c.delete("/pods/" + self.id).status_code in (204, 404):
                        return
                except httpx.HTTPError:
                    pass
            raise RuntimeError(f"Runpod pod {self.id} couldn't be deleted. Delete it in Runpod's console.")
        finally:
            self.c.close()


class Modal:
    """One sandbox, through a helper process that ends it when told, or when this process dies."""

    def __init__(self, cfg: dict, token: str, seconds: int, transport=None):
        c = cfg["cloud"]
        self.rate = None
        self.p = subprocess.Popen([runner.python(), os.path.join(runner.HERE, "modal_up.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, env={**runner.child_env(), "MODAL_TOKEN_ID": c["key_id"], "MODAL_TOKEN_SECRET": c["key"]})
        with open(os.path.join(runner.HERE, "remote_agent.py"), encoding="utf-8") as f:
            agent = f.read()
        self.p.stdin.write(json.dumps({"agent": agent, "packages": _packages(), "gpu": c["gpu"], "seconds": seconds + 120,
                                       "env": {"AGENT_TOKEN": token, "AGENT_SECONDS": str(seconds)}}) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            self.p.wait()
            raise RuntimeError("Modal didn't start a sandbox. Check its keys, and that the modal package is installed (requirements-ml.txt).")
        self.url = json.loads(line)["url"]

    def close(self) -> None:
        self.p.stdin.close()
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()


def _pack(folder: str, install: bool) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=1) as t:
        for n in os.listdir(folder):
            if n != "log.txt":
                t.add(os.path.join(folder, n), arcname=n)
        t.add(os.path.join(runner.HERE, "mlcore.py"), arcname="mlcore.py")
        if install:
            raw = "\n".join(p for p in _packages() if not p.startswith("torch=")).encode()
            i = tarfile.TarInfo("requirements.txt")
            i.size = len(raw)
            t.addfile(i, io.BytesIO(raw))
    return buf.getvalue()


def _unpack(raw: bytes, folder: str, keys: List[str]) -> None:
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
        for i in t:
            if i.isdir():
                continue
            if not i.isfile() or not SAFE.fullmatch(i.name) or ".." in i.name or i.name.split("/")[0].removesuffix(".json") not in keys or i.size > 4 << 30:
                raise RuntimeError("The GPU sent back a file that isn't allowed.")
            t.extract(i, folder, filter="data")


def train(cfg: dict, folder: str, seconds: float, tick: Optional[Callable] = None, start=None, install: bool = True) -> dict:
    """Run <folder>/job.json on a rented GPU and put the results in the same folder. Returns {seconds, cost, gpu}."""
    bad = why_not(cfg)
    if bad:
        raise RuntimeError(bad)
    with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
        keys = [c["key"] for c in json.load(f)["candidates"]]
    token, t0, rate = secrets.token_urlsafe(32), time.time(), gpu(cfg)[1]
    box = (start or {"runpod": Runpod, "modal": Modal}[cfg["cloud"]["name"]])(cfg, token, int(seconds))
    end = t0 + seconds
    try:
        rate = box.rate or rate
        with httpx.Client(base_url=box.url, headers={"X-Agent-Token": token}, timeout=300) as c:
            def ask(method, path, **k):
                r = c.request(method, path, **k)
                if r.status_code != 200:
                    raise RuntimeError(f"The GPU answered {r.status_code}")
                return r
            while True:                                      # the machine and its image take a while to come up
                try:
                    if c.get("/state", timeout=10).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.time() > end:
                    raise TimeoutError
                if tick:
                    tick(folder)
                time.sleep(2)
            ask("POST", "/job", content=_pack(folder, install))
            misses = 0
            while True:
                try:
                    d, misses = ask("GET", "/state", timeout=30).json(), 0
                except (httpx.HTTPError, RuntimeError):
                    misses += 1
                    if misses > 10:
                        raise RuntimeError("Lost contact with the GPU.")
                    d = {"state": "", "progress": {}}
                if d["progress"]:
                    with open(os.path.join(folder, "progress.json"), "w", encoding="utf-8") as f:
                        json.dump({k: v for k, v in d["progress"].items() if isinstance(v, (str, int, float))}, f)
                if d["state"] == "done":
                    break
                if d["state"].startswith("failed"):
                    raise RuntimeError("Training on the GPU failed.")
                if time.time() > end:
                    raise TimeoutError
                if tick:
                    tick(folder)
                time.sleep(2)
            _unpack(ask("GET", "/result").content, folder, keys)
    finally:
        try:                                                 # it ends itself; giving the machine back is the second lock on the same door
            httpx.post(box.url + "/leave", headers={"X-Agent-Token": token}, timeout=10)
        except httpx.HTTPError:
            pass
        box.close()
    s = time.time() - t0
    return {"seconds": round(s, 1), "cost": s / 3600 * rate, "gpu": cfg["cloud"]["gpu"]}
