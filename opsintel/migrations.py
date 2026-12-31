"""Versioned migrations for the ops_* tables only.

The rest of the app changes its schema with create_all plus ALTER TABLE in try/except at import (auth.py). That works,
but it can't say which changes a database has had. This runner records each applied step in ops_schema_migrations, runs
each step once in order, and is safe to call at every startup. To change an ops table, append a step; never edit or
reorder one that has shipped.

    python -m opsintel.migrations          apply pending steps and print the applied versions
"""
from __future__ import annotations

from typing import Callable, List, Tuple

from sqlalchemy import inspect, text

from auth import Base, engine
from opsintel import models as m

Step = Tuple[int, str, Callable]


def _create_tables(conn) -> None:
    tables = [Base.metadata.tables[t] for t in m.TENANT_TABLES]
    Base.metadata.create_all(conn, tables=tables)


def _rls(conn) -> None:
    m.enable_rls(conn)            # no-op on SQLite


def _finding_score_index(conn) -> None:
    cols = {c["name"] for c in inspect(conn).get_columns("ops_findings")}
    if "score" in cols:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_ops_findings_org_score ON ops_findings (org_key, score)"))


def _chat_tables(conn) -> None:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_chat_messages"], Base.metadata.tables["ops_chat_reads"]])
    m.enable_rls(conn)            # idempotent; now covers the chat tables too


LIFECYCLE_TABLES = ("ops_policies", "ops_agents", "ops_cases", "ops_lifecycle_events", "ops_actions", "ops_jobs", "ops_models")


def _lifecycle_tables(conn) -> None:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables[t] for t in LIFECYCLE_TABLES])
    m.enable_rls(conn)


def _model_engineering(conn) -> None:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_training_runs"]])
    for table, col, ddl in (("ops_models", "run_id", "INTEGER DEFAULT 0"), ("ops_policies", "workspaces", "TEXT DEFAULT ''")):
        if col not in {c["name"] for c in inspect(conn).get_columns(table)}:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
    m.enable_rls(conn)


OBSERVATION_TABLES = ("ops_obs_policies", "ops_obs_invites", "ops_obs_enrollments", "ops_obs_events")


def _observation(conn) -> None:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables[t] for t in OBSERVATION_TABLES])
    if "ix_ops_obs_events_org_ts" not in {i["name"] for i in inspect(conn).get_indexes("ops_obs_events")}:
        conn.execute(text("CREATE INDEX ix_ops_obs_events_org_ts ON ops_obs_events (org_key, ts)"))
    m.enable_rls(conn)


TEAM_TABLES = ("ops_org_profiles", "ops_agent_runs", "ops_investigations", "ops_questions", "ops_knowledge", "ops_employees", "ops_skills")


def _team(conn) -> None:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables[t] for t in TEAM_TABLES])
    m.enable_rls(conn)            # ops_skills is shared on purpose (no org_key) and is not in TENANT_TABLES


def _knowledge_industry(conn) -> None:
    if "industry" not in {c["name"] for c in inspect(conn).get_columns("ops_knowledge")}:
        conn.execute(text("ALTER TABLE ops_knowledge ADD COLUMN industry VARCHAR(32) DEFAULT ''"))


def _sensor(conn) -> None:
    """Additive: two new tables, nothing existing is changed."""
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_sensor_tokens"], Base.metadata.tables["ops_sensor_items"]])
    m.enable_rls(conn)            # ops_sensor_tokens is looked up by hash before the org is known, so it isn't in TENANT_TABLES


def _sensor_rollups(conn) -> None:
    """Additive: one new table for the hourly ingest rollup."""
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_sensor_rollups"]])
    m.enable_rls(conn)


def _push(conn) -> None:
    """Additive: the push subscriptions table, and one nullable column on ops_sensor_tokens."""
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_push_subscriptions"]])
    if "offline_notified_at" not in {c["name"] for c in inspect(conn).get_columns("ops_sensor_tokens")}:
        conn.execute(text("ALTER TABLE ops_sensor_tokens ADD COLUMN offline_notified_at TIMESTAMP"))
    m.enable_rls(conn)


def _library(conn) -> None:
    """Additive: the Library page's saved prompts."""
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_library"]])
    m.enable_rls(conn)


STEPS: List[Step] = [
    (1, "create ops tables", _create_tables),
    (2, "row-level security on ops tables", _rls),
    (3, "index findings by org and score", _finding_score_index),
    (4, "agent chat tables", _chat_tables),
    (5, "autonomous lifecycle: policies, agents, cases, events, actions, jobs, models", _lifecycle_tables),
    (6, "model engineering runs; per-workspace policy", _model_engineering),
    (7, "observation: policies, invites, enrollments, events", _observation),
    (8, "operations team: onboarding profile, discovery agent, questions, knowledge, employees, skills", _team),
    (9, "knowledge belongs to a workspace", _knowledge_industry),
    (10, "Ops Agents sensor: tokens and ingested items", _sensor),
    (11, "Ops Agents sensor: hourly ingest rollup", _sensor_rollups),
    (12, "installable app: Web Push subscriptions; sensor offline notice", _push),
    (13, "library: saved prompts", _library),
]


def applied(conn) -> List[int]:
    Base.metadata.create_all(conn, tables=[Base.metadata.tables["ops_schema_migrations"]])
    return [r[0] for r in conn.execute(text("SELECT version FROM ops_schema_migrations ORDER BY version"))]


def migrate(bind=None) -> List[int]:
    """Apply every step not yet recorded. Each step and its record commit together. Returns the versions applied now."""
    bind = bind or engine
    done: List[int] = []
    with bind.begin() as conn:
        have = set(applied(conn))
    for version, name, fn in STEPS:
        if version in have:
            continue
        with bind.begin() as conn:
            fn(conn)
            conn.execute(text("INSERT INTO ops_schema_migrations (version, name, applied_at) VALUES (:v, :n, CURRENT_TIMESTAMP)"),
                         {"v": version, "n": name})
        done.append(version)
    return done


if __name__ == "__main__":
    print("applied now:", migrate())
    with engine.begin() as c:
        print("all applied:", applied(c))
