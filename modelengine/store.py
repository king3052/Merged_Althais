"""Where a model's files live: encrypted in the database, so they outlast a server whose disk is wiped at each deploy, with a plain
copy on disk to run from. The disk copy is rebuilt when it is missing, and is only used if its hash is the one that was tested."""
from __future__ import annotations

import io
import os
import shutil
import tarfile
import tempfile

from sqlalchemy import select

import crypto_box
from modelengine import models as m

PIECE = 4 << 20
MOST = int(os.environ.get("MODEL_ENGINE_STORE_MB") or 200) << 20


def _name(folder: str) -> str:
    return os.path.basename(folder.rstrip("/"))


def save(db, org: str, folder: str) -> bool:
    """False when it is too big for the database: then it exists on this server's disk only."""
    size = sum(os.path.getsize(os.path.join(b, f)) for b, _, fs in os.walk(folder) for f in fs)
    if size > MOST:
        return False
    drop(db, org, folder)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=3) as t:
        t.add(folder, arcname=".")
    raw = buf.getvalue()
    for n in range(0, len(raw), PIECE):
        db.add(m.Blob(org_key=org, name=_name(folder), part=n // PIECE, body=crypto_box.seal_bytes(raw[n:n + PIECE], "model-engine", "PHI_ENC_KEY")))
        db.flush()
    return True


def saved(db, org: str, folder: str) -> bool:
    return bool(db.scalar(select(m.Blob.id).where(m.Blob.org_key == org, m.Blob.name == _name(folder)).limit(1)))


def drop(db, org: str, folder: str) -> None:
    db.query(m.Blob).filter(m.Blob.org_key == org, m.Blob.name == _name(folder)).delete()


def ensure(db, org: str, folder: str) -> str:
    """The folder to run from, rebuilt from the database if this server doesn't have it. The caller still checks the hash."""
    from modelengine import runner
    if os.path.isdir(folder):
        return folder
    here = os.path.join(runner.org_dir(org), _name(folder))      # this server may keep its files somewhere else
    if os.path.isdir(here):
        return here
    parts = db.scalars(select(m.Blob).where(m.Blob.org_key == org, m.Blob.name == _name(folder)).order_by(m.Blob.part)).all()
    if not parts:
        raise RuntimeError("The model's files are missing.")
    raw = b"".join(crypto_box.open_bytes(p.body, "model-engine", "PHI_ENC_KEY") for p in parts)
    tmp = tempfile.mkdtemp(prefix="tmp-", dir=runner.org_dir(org))
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
            t.extractall(tmp, filter="data")
        os.replace(tmp, here)
    except OSError:                                          # another request rebuilt it first
        shutil.rmtree(tmp, ignore_errors=True)
        if not os.path.isdir(here):
            raise
    return here
