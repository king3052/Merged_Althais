"""Runs on the rented GPU: takes one training job over HTTPS, runs mlcore.py on it, hands the result back, and leaves.
Standard library only. Everything needs the one-time token it was started with. It stops by itself at its deadline."""
import hmac
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN, HOME = os.environ["AGENT_TOKEN"], os.environ.get("AGENT_HOME") or "/tmp/job"
END = time.time() + float(os.environ["AGENT_SECONDS"])
S = {"state": "ready", "p": None}
MOST = 512 << 20


def work():
    try:
        log = open(os.path.join(HOME, "log.txt"), "ab")
        reqs = os.path.join(HOME, "requirements.txt")
        if os.path.exists(reqs):
            S["state"] = "installing"
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", reqs], stdout=log, stderr=log, check=True)
        S["state"] = "training"
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
        S["p"] = subprocess.Popen([sys.executable, os.path.join(HOME, "mlcore.py"), "train", HOME], stdout=log, stderr=log, env=env, cwd=HOME)
        S["state"] = "done" if S["p"].wait() == 0 else "failed"
    except Exception as e:                                   # noqa: BLE001
        S["state"] = "failed: " + type(e).__name__


class H(BaseHTTPRequestHandler):
    def send(self, code, body, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def ok(self):
        if hmac.compare_digest(self.headers.get("X-Agent-Token") or "", TOKEN):
            return True
        self.send(401, b"{}")
        return False

    def do_GET(self):
        if not self.ok():
            return
        if self.path == "/state":
            try:
                with open(os.path.join(HOME, "progress.json"), encoding="utf-8") as f:
                    p = json.load(f)
            except (OSError, ValueError):
                p = {}
            return self.send(200, json.dumps({"state": S["state"], "progress": p}).encode())
        if self.path == "/result" and S["state"] == "done":
            with open(os.path.join(HOME, "job.json"), encoding="utf-8") as f:
                keys = [c["key"] for c in json.load(f)["candidates"]]
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=1) as t:
                for k in keys:
                    for n in (k + ".json", k):
                        if os.path.exists(os.path.join(HOME, n)):
                            t.add(os.path.join(HOME, n), arcname=n, filter=lambda i: None if "/tmp" in i.name else i)
            return self.send(200, buf.getvalue(), "application/gzip")
        self.send(404, b"{}")

    def do_POST(self):
        if not self.ok():
            return
        if self.path == "/leave":
            self.send(200, b"{}")
            threading.Timer(.5, os._exit, [0]).start()
            return
        n = int(self.headers.get("Content-Length") or 0)
        if self.path != "/job" or S["state"] != "ready" or not 0 < n <= MOST:
            return self.send(409, b"{}")
        S["state"] = "unpacking"
        os.makedirs(HOME, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(self.rfile.read(n)), mode="r:gz") as t:
            t.extractall(HOME, filter="data")
        threading.Thread(target=work, daemon=True).start()
        self.send(200, b"{}")

    def log_message(self, *a):
        pass


def deadline():
    while time.time() < END:
        time.sleep(1)
    if S["p"] and S["p"].poll() is None:
        S["p"].kill()
    os._exit(0)


threading.Thread(target=deadline, daemon=True).start()
ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("AGENT_PORT") or 8000)), H).serve_forever()
