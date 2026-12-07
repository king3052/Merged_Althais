"""Where an agent's changes go, and how they're undone.

Connectors read (ingest refuses any other access), so changing a system needs a separate write channel. Today there
is exactly one, and it is labelled everywhere it shows:

    sandbox    a simulated connector (a demo stand-in with no real system behind it). Its source tables live in the
               connector's own sealed config; a change edits those rows, keeps what it replaced (the before-image),
               bumps updated_at, and the next sync reads it back like any other change. Rollback restores the rows.

A real system (a customer's CSV export, REST API or database) has no write channel yet: the action is "blocked" with
that reason and listed for a person to make. Adding one means a connector class with a write method, its own
credentials and tests; the engine needs no change.

Simulation (validation): source_rows() returns a CSV connector's rows so validation can apply a plan to a copy, re-run
the rules in memory (graph.from_records) and see whether the problem goes away, before anything is touched.
"""
from __future__ import annotations

import csv
import io
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import connectors as cx
from opsintel import models as m


# Write channels an industry adapter adds for a connector kind (healthcare: a claim change goes to the agents' review
# queue, where a biller approves each claim before agent_loop sends it). A channel object has:
#     name, label
#     handles(connector_row, table) -> bool
#     authorize(db, org, action_type, policy) -> ("execute" | "approval" | "block", why)
#     execute(db, org, action_row, case, steps) -> {"applied": int, "where": str, "waiting": str, "result": dict}
CHANNELS: List = []


def channel_of(row: Optional[m.OpsConnector], table: str):
    if row is None:
        return None
    return next((c for c in CHANNELS if c.handles(row, table)), None)


def _tables(row: m.OpsConnector) -> Dict[str, str]:
    if row.kind != "csv":
        return {}
    return (m.unseal(row.config) or {}).get("tables") or {}


def channel_for(db: Session, org: str, industry: str, table: str) -> Tuple[Optional[m.OpsConnector], str]:
    """(connector, "") when a write channel exists for the table, else (connector or None, why not)."""
    rows = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.industry == industry)).all()
    holders = [r for r in rows if table in _tables(r)] or rows
    for r in holders:
        if r.simulated and table in _tables(r):
            return r, ""
    for r in holders:
        if channel_of(r, table) is not None:
            return r, ""
    if not holders:
        return None, f"No connected system holds {table}."
    r = holders[0]
    return r, f"{r.name} is connected read-only and has no write integration yet, so a person makes this change in that system."


def source_rows(db: Session, org: str, industry: str) -> Optional[List[dict]]:
    """Every source row of the industry's CSV connectors (None if any connector isn't CSV: then it can't be simulated)."""
    rows = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.industry == industry)).all()
    if not rows or any(r.kind != "csv" for r in rows):
        return None
    out: List[dict] = []
    for r in rows:
        cfg = m.unseal(r.config) or {}
        out.extend(cx.CsvConnector({"tables": cfg.get("tables") or {}}).fetch("").rows)
    return out


def apply_rows(rows: List[dict], steps: List[dict]) -> List[dict]:
    """A copy of rows with the steps applied (validation's dry run)."""
    idx = {}
    out = [dict(r) for r in rows]
    for r in out:
        idx.setdefault(r.get("_table"), {})
        for s in steps:
            if s.get("table") == r.get("_table") and str(r.get(s["key_field"], "")) == str(s["key"]):
                idx[r["_table"]][str(s["key"])] = r
    for s in steps:
        r = idx.get(s.get("table"), {}).get(str(s.get("key")))
        if r is not None:
            r.update({k: str(v) for k, v in s["set"].items()})
    return out


def _rewrite(row: m.OpsConnector, fn) -> list:
    cfg = m.unseal(row.config) or {}
    tables = dict(cfg.get("tables") or {})
    result = fn(tables)
    cfg["tables"] = tables
    row.config = m.seal(cfg)
    return result


def _edit_table(body: str, edits: List[Tuple[str, str, Dict[str, str]]], stamp: str) -> Tuple[str, List[Optional[dict]]]:
    reader = csv.DictReader(io.StringIO(body.lstrip("﻿")))
    fields = list(reader.fieldnames or [])
    rows = list(reader)
    befores: List[Optional[dict]] = []
    for key_field, key, changes in edits:
        hit = next((r for r in rows if str(r.get(key_field, "")).strip() == str(key)), None)
        if hit is None:
            befores.append(None)
            continue
        before = {k: hit.get(k, "") for k in changes}
        if "updated_at" in fields:
            before["updated_at"] = hit.get("updated_at", "")
        for k, v in changes.items():
            if k not in fields:
                fields.append(k)
            hit[k] = str(v)
        if "updated_at" in fields:
            hit["updated_at"] = stamp
        befores.append(before)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue(), befores


def _stamp() -> str:
    return m.now().strftime("%Y-%m-%dT%H:%M:%S.%f")      # strictly later than the last write: incremental sync picks it up


def apply_sandbox(row: m.OpsConnector, steps: List[dict]) -> List[Optional[dict]]:
    """Apply steps to a simulated connector's rows. Returns one before-image per step (None = row not found)."""
    if not row.simulated:
        raise PermissionError("Only a simulated connector can be written by the sandbox channel.")
    stamp = _stamp()

    def fn(tables):
        befores = []
        for s in steps:
            body, b = _edit_table(tables[s["table"]], [(s["key_field"], s["key"], s["set"])], stamp)
            tables[s["table"]] = body
            befores.extend(b)
        return befores
    return _rewrite(row, fn)


def rollback_sandbox(row: m.OpsConnector, steps: List[dict], befores: List[Optional[dict]]) -> int:
    if not row.simulated:
        raise PermissionError("Only a simulated connector can be written by the sandbox channel.")
    stamp = _stamp()

    def fn(tables):
        n = 0
        for s, b in zip(steps, befores):
            if not b:
                continue
            restore = {k: v for k, v in b.items() if k != "updated_at"}
            body, _ = _edit_table(tables[s["table"]], [(s["key_field"], s["key"], restore)], stamp)
            tables[s["table"]] = body
            n += 1
        return n
    return _rewrite(row, fn)
