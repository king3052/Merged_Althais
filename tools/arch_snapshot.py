"""Write static/ops/arch-snapshot.json: the Intelligence Architecture exactly as one organization's workspaces serve it
now (view + every panel), so any deployment can show a filled-in version under "Snapshot".

    ./venv/bin/python tools/arch_snapshot.py [org_key]

Refuses unless every connector it reads is synthetic demo data: a snapshot is committed to the repo and served to anyone
signed in, so it must never hold a real organization's records. Finding decisions (accept/dismiss) are stripped."""
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
from sqlalchemy import select  # noqa: E402

from auth import get_db  # noqa: E402
from opsintel import discovery, registry  # noqa: E402
from opsintel import models as m  # noqa: E402
from opsintel import views as vw  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "ops", "arch-snapshot.json")


def main():
    db = next(get_db())
    orgs = sorted({c.org_key for c in db.scalars(select(m.OpsConnector))})
    org = sys.argv[1] if len(sys.argv) > 1 else (orgs[0] if len(orgs) == 1 else None)
    if not org:
        sys.exit(f"Name the org: one of {orgs}")
    conns = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    if not conns or not all(c.synthetic for c in conns):
        sys.exit("Refusing: this organization has connectors that aren't synthetic demo data.")
    out = {"captured_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "industries": {}, "data": {}}
    for ind in discovery.industries(db, org):
        c = vw.Ctx(db, org, ind)
        view = vw.VIEWS["architecture"](c)
        ids = [n["id"] for n in view["nodes"]]
        stages = [f"stage:{s.key}" for s in c.ad.process_stages()]
        details = {}
        for i in ids + stages + [f"agent:{k}" for k in c.templates] + [f"type:{t}" for t in c.ad.entity_types]:
            d = vw.detail(c, i)
            if d.get("kind") == "unknown":
                continue
            d.pop("finding_id", None)          # no Accept / Dismiss on a snapshot
            d.pop("evidence", None)            # individual records stay out of the repo
            d.pop("evidence_total", None)
            details[i] = d
        out["industries"][ind] = registry.get(ind).label
        out["data"][ind] = {"view": view, "details": details}
    text = json.dumps(out, separators=(",", ":"), default=str)
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        sys.exit("Refusing: the snapshot contains an email address.")
    with open(OUT, "w") as f:
        f.write(text)
    print(f"wrote {OUT}: {len(text):,} bytes, industries {list(out['industries'])}")


if __name__ == "__main__":
    main()
