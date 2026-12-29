"""Build the Althais Workflow Observer for one clinic.

    python observer/build.py observer/policies/demo.json out/observer-demo [--dev]

The clinic's policy decides the only sites the extension can ever run on: they become the manifest's host_permissions and
content-script matches, and nothing else does (no <all_urls>, no optional permissions, no tabs, no scripting, no history,
no screenshots). Each clinic gets its own build, installed on consenting staff's browsers by the clinic's IT (Chrome policy
force-install) or by hand. Chrome's managed storage can narrow the sites, dates and switch further, never widen them.

Policy (JSON):
    clinic_id      a-z, 0-9, dashes            the clinic's id in Althais
    clinic_name    shown in the popup
    server         https://app.althais.com     where steps are sent
    domains        [{"host": "ehr.example.com", "app": "ehr" | "clearinghouse" | "payer_portal" | "other"}]
    route_words, screens, labels               extra vocabulary for this clinic's systems (sanitize.js)
    window_start, window_end                   YYYY-MM-DD observation dates (optional)
    screen_frame   "top" | "any"               which frames say which screen is open: "any" for EHRs built from frames

--dev allows http and *.test / localhost hosts, for the synthetic test sites only.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:                # run as a script: the shared rule is one folder up
    sys.path.insert(0, str(HERE.parent))
import vendor_blocks  # noqa: E402

SRC = HERE / "src"
APPS = ("ehr", "clearinghouse", "payer_portal", "other")
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
WORD = re.compile(r"^[a-z][a-z0-9 .'-]{0,39}$")


class PolicyError(ValueError):
    pass


def _dev_host(h: str) -> bool:
    return h == "localhost" or h == "127.0.0.1" or h.endswith(".test")


def check(policy: dict, dev: bool = False) -> dict:
    """The policy, cleaned, or PolicyError saying what's wrong. Words that look like identifiers are refused, so a policy
    can't put a patient's name or number into the vocabulary."""
    p = dict(policy or {})
    cid = str(p.get("clinic_id") or "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", cid):
        raise PolicyError("clinic_id: lower-case letters, digits and dashes")
    server = str(p.get("server") or "")
    m = re.fullmatch(r"(https?)://([a-z0-9.-]+)(:\d+)?/?", server)
    if not m or (m.group(1) != "https" and not (dev and _dev_host(m.group(2)))):
        raise PolicyError("server: an https:// origin")
    doms = p.get("domains")
    if not isinstance(doms, list) or not doms:
        raise PolicyError("domains: at least one {host, app}")
    clean = []
    for d in doms:
        host = str((d or {}).get("host") or "").lower()
        app = str((d or {}).get("app") or "")
        if not HOST.fullmatch(host) or "*" in host:
            raise PolicyError(f"domains: '{host}' isn't a single host name (no wildcards)")
        if vendor_blocks.blocked(host):
            raise PolicyError(f"domains: '{host}': " + vendor_blocks.why(vendor_blocks.blocked(host)))
        if _dev_host(host) and not dev:
            raise PolicyError(f"domains: '{host}' is a test host; build with --dev")
        if app not in APPS:
            raise PolicyError(f"domains: app must be one of {', '.join(APPS)}")
        clean.append({"host": host, "app": app})
    if len({d["host"] for d in clean}) != len(clean):
        raise PolicyError("domains: a host is listed twice")
    for k in ("route_words", "screens", "labels"):
        words = p.get(k) or []
        if not isinstance(words, list):
            raise PolicyError(f"{k}: a list of words")
        bad = [w for w in words if not WORD.fullmatch(str(w).lower().strip()) or re.search(r"\d{3,}", str(w))]
        if bad:
            raise PolicyError(f"{k}: not a plain word: {bad[0]!r}")
        p[k] = [str(w).lower().strip() for w in words][:500]
    for k in ("window_start", "window_end"):
        if p.get(k) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(p[k])):
            raise PolicyError(f"{k}: YYYY-MM-DD")
    if p.get("screen_frame", "top") not in ("top", "any"):
        raise PolicyError('screen_frame: "top" (default) or "any" (for EHRs built from frames)')
    p["screen_frame"] = p.get("screen_frame", "top")
    p["domains"] = clean
    p["server"] = server.rstrip("/")
    p["clinic_name"] = str(p.get("clinic_name") or cid)[:60]
    return p


def manifest(p: dict, version: str) -> dict:
    scheme = lambda h: "http" if _dev_host(h) else "https"   # noqa: E731  (dev hosts only; check() refuses them otherwise)
    sites = [f"{scheme(d['host'])}://{d['host']}/*" for d in p["domains"]]
    server = re.sub(r":\d+$", "", p["server"]) + "/*"
    return {
        "manifest_version": 3,
        "name": "Althais Workflow Observer",
        "short_name": "Althais Observer",
        "version": version,
        "description": f"With {p['clinic_name']}'s consent, records which screens and buttons are used on its billing sites, never what is typed or shown.",
        "permissions": ["storage", "alarms"],
        "host_permissions": sorted(set(sites + [server])),
        "background": {"service_worker": "background.js"},
        "content_scripts": [{"matches": sites, "js": ["sanitize.js", "content.js"], "all_frames": True, "run_at": "document_idle"}],
        "action": {"default_title": "Althais Workflow Observer", "default_popup": "popup.html",
                   "default_icon": {"16": "icon16.png", "32": "icon32.png"}},
        "icons": {"16": "icon16.png", "32": "icon32.png", "48": "icon48.png", "128": "icon128.png"},
        "storage": {"managed_schema": "managed_schema.json"},
        "incognito": "not_allowed",
    }


def build(policy: dict, out: Path, dev: bool = False) -> Path:
    p = check(policy, dev)
    version = (HERE / "VERSION").read_text().strip()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SRC, out)
    (out / "manifest.json").write_text(json.dumps(manifest(p, version), indent=2))
    (out / "policy.json").write_text(json.dumps(p, indent=2))
    return out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        print(__doc__)
        sys.exit(2)
    try:
        print(build(json.loads(Path(args[0]).read_text()), Path(args[1]), dev="--dev" in sys.argv))
    except PolicyError as e:
        print(f"Policy problem: {e}")
        sys.exit(1)
