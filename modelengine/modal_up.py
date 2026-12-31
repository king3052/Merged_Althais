"""Rents one GPU sandbox on Modal and prints its address. Runs in the training environment (modal is in requirements-ml.txt), with
nothing but Modal's own two keys and the sandbox settings. Closing its input ends the sandbox, so it can't outlive the build."""
import json
import os
import sys

import modal

c = json.loads(sys.stdin.readline())
app = modal.App.lookup("althais-model-engine", create_if_missing=True)
image = modal.Image.debian_slim(python_version="3.13").pip_install(*c["packages"])
sb = modal.Sandbox.create("python", "-c", c["agent"], app=app, image=image, gpu=c["gpu"], timeout=c["seconds"], env={**c["env"], "AGENT_PORT": "8000"}, encrypted_ports=[8000])
try:
    print(json.dumps({"id": sb.object_id, "url": sb.tunnels()[8000].url}), flush=True)
    sys.stdin.read()
finally:
    sb.terminate()
