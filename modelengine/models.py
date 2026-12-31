"""Tables of the model engine. Every one carries org_key, so tenancy.enable gives it row-level security on Postgres.
Text that came from a clinic (requests, answers, label names, logs) is sealed with crypto_box before it is stored."""
from __future__ import annotations

import datetime as dt
import json
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, Integer, LargeBinary, String, Text, UniqueConstraint, inspect, text
from sqlalchemy.orm import Mapped, mapped_column

import crypto_box
from auth import Base, engine


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def seal(doc) -> str:
    return crypto_box.seal_text(json.dumps(doc, default=str), "model-engine", "PHI_ENC_KEY")


def unseal(token: Optional[str]):
    return json.loads(crypto_box.open_text(token, "model-engine", "PHI_ENC_KEY")) if token else {}


class Row:
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class Settings(Row, Base):
    __tablename__ = "me_settings"
    __table_args__ = (UniqueConstraint("org_key"),)
    sealed: Mapped[str] = mapped_column(Text, default="")


class Source(Row, Base):
    __tablename__ = "me_sources"
    sealed: Mapped[str] = mapped_column(Text, default="")            # file name, columns used
    counts: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(String(255), default="")


class Example(Row, Base):
    __tablename__ = "me_examples"
    __table_args__ = (UniqueConstraint("org_key", "digest"),)
    source_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    workload_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    digest: Mapped[str] = mapped_column(String(64))                  # keyed hash of the input, for deduplication
    split: Mapped[str] = mapped_column(String(8), default="train")   # fixed at arrival, so a test row can never become a training row
    status: Mapped[str] = mapped_column(String(24), default="ok")    # ok, or why it isn't used
    origin: Mapped[str] = mapped_column(String(16), default="upload")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)   # the answer was given or corrected by a person
    sealed: Mapped[str] = mapped_column(Text)                        # {system, task, i: input, y: reference answer, ai: the current AI's answer}
    ai_model: Mapped[str] = mapped_column(String(128), default="")
    ai_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ai_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class Workload(Row, Base):
    __tablename__ = "me_workloads"
    kind: Mapped[str] = mapped_column(String(24))                    # classification, extraction, generation
    sealed: Mapped[str] = mapped_column(Text, default="")            # name, labels or keys, system prompt
    active_model_id: Mapped[int] = mapped_column(Integer, default=0)


class Run(Row, Base):
    __tablename__ = "me_runs"
    workload_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued")   # queued, running, done, failed, cancelled
    stage: Mapped[str] = mapped_column(String(160), default="Waiting to start")
    config: Mapped[str] = mapped_column(Text, default="{}")
    sealed: Mapped[str] = mapped_column(Text, default="")            # dataset version, rounds, findings, baselines
    error: Mapped[str] = mapped_column(String(400), default="")
    outcome: Mapped[str] = mapped_column(String(400), default="")
    worker: Mapped[str] = mapped_column(String(40), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    beat_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(255), default="")


class Model(Row, Base):
    __tablename__ = "me_models"
    public_id: Mapped[str] = mapped_column(String(64), unique=True)
    workload_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="rejected")   # qualified, rejected
    chosen: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str] = mapped_column(String(16))
    base: Mapped[str] = mapped_column(String(128), default="")
    license: Mapped[str] = mapped_column(String(64), default="")
    folder: Mapped[str] = mapped_column(String(400), default="")
    sha: Mapped[str] = mapped_column(String(64), default="")
    threshold: Mapped[float] = mapped_column(Float, default=0.0)
    metrics: Mapped[str] = mapped_column(Text, default="{}")         # numbers only
    gates: Mapped[str] = mapped_column(Text, default="[]")
    params: Mapped[str] = mapped_column(Text, default="{}")


class Deployment(Row, Base):
    __tablename__ = "me_deployments"
    workload_id: Mapped[int] = mapped_column(Integer, index=True)
    model_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))                  # deploy, rollback, stop
    by: Mapped[str] = mapped_column(String(255), default="")


class Key(Row, Base):
    __tablename__ = "me_keys"
    name: Mapped[str] = mapped_column(String(80))
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    last_used_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class Call(Row, Base):
    """One request through the gateway."""
    __tablename__ = "me_calls"
    workload_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    model_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    key_id: Mapped[int] = mapped_column(Integer, default=0)
    route: Mapped[str] = mapped_column(String(16))                   # specialized, fallback, frontier (the model the program asked for), review, error
    reason: Mapped[str] = mapped_column(String(160), default="")
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ms: Mapped[float] = mapped_column(Float, default=0.0)
    cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    review: Mapped[str] = mapped_column(String(12), default="")      # open, right, corrected
    sealed: Mapped[str] = mapped_column(Text, default="")            # {system, i, o}: redacted text
    provider: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)      # who answered, when it was an outside model
    ai_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    tokens_in: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    base_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)        # what the outside model has cost, on average, for this workload


class Dataset(Row, Base):
    """One exact training set: which rows, in which split, and what the quality checks found. Rows are referred to, not copied."""
    __tablename__ = "me_datasets"
    workload_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[str] = mapped_column(String(16), index=True)
    counts: Mapped[str] = mapped_column(Text, default="{}")
    sealed: Mapped[str] = mapped_column(Text, default="")            # {rows: [[example id, split, used]], quality}


class Benchmark(Row, Base):
    """One model measured on one set of held-out rows. Every number is from calls that were really made."""
    __tablename__ = "me_benchmarks"
    workload_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    provider: Mapped[str] = mapped_column(String(24))
    ai_model: Mapped[str] = mapped_column(String(128))
    dataset: Mapped[str] = mapped_column(String(16), default="")
    rows_sha: Mapped[str] = mapped_column(String(64), default="")    # hash of the exact test questions, so two results can be shown to match
    n: Mapped[int] = mapped_column(Integer, default=0)
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)             # total
    metrics: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(String(200), default="")
    sealed: Mapped[str] = mapped_column(Text, default="")            # {instructions, outputs}


class Blob(Row, Base):
    """A model's files, encrypted, in pieces: they survive a server whose disk is wiped at each deploy (store.py)."""
    __tablename__ = "me_blobs"
    name: Mapped[str] = mapped_column(String(80), index=True)
    part: Mapped[int] = mapped_column(Integer, default=0)
    body: Mapped[bytes] = mapped_column(LargeBinary)


class Doc(Row, Base):
    __tablename__ = "me_docs"
    sealed: Mapped[str] = mapped_column(Text, default="")            # name
    who: Mapped[str] = mapped_column(String(16), default="biller")   # the lowest role that may get answers from it
    created_by: Mapped[str] = mapped_column(String(255), default="")


class Passage(Row, Base):
    __tablename__ = "me_passages"
    doc_id: Mapped[int] = mapped_column(Integer, index=True)
    sealed: Mapped[str] = mapped_column(Text)


class Chat(Row, Base):
    __tablename__ = "me_chats"
    user: Mapped[str] = mapped_column(String(255), index=True)
    sealed: Mapped[str] = mapped_column(Text)                        # {q, a, steps, sources}


class Studio(Row, Base):
    """One conversation in the Models chat (studio.py), about one workload."""
    __tablename__ = "me_studio"
    user: Mapped[str] = mapped_column(String(255), index=True)
    workload_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)     # deleted by the person: its messages are gone, its models and data stay
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    sealed: Mapped[str] = mapped_column(Text, default="")            # title, objective, sample, options, a file waiting for a question to be answered


class Turn(Row, Base):
    __tablename__ = "me_turns"
    studio_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(12))                    # user, assistant
    sealed: Mapped[str] = mapped_column(Text)                        # {blocks: [{t: text, steps, data, run, result, ...}]}


ALL = (Studio, Turn, Settings, Source, Example, Workload, Run, Model, Deployment, Key, Call, Dataset, Benchmark, Blob, Doc, Passage, Chat)
Base.metadata.create_all(engine, tables=[c.__table__ for c in ALL])


def add_columns(eng) -> None:
    """create_all doesn't add columns to a table that is already there."""
    have = {c["name"] for c in inspect(eng).get_columns("me_calls")}
    for c in Call.__table__.columns:
        if c.name not in have:
            try:
                with eng.begin() as conn:
                    conn.execute(text(f"ALTER TABLE me_calls ADD COLUMN {c.name} {c.type.compile(eng.dialect)}"))
            except Exception as e:                           # noqa: BLE001  another copy of the app got there first
                if c.name not in {x["name"] for x in inspect(eng).get_columns("me_calls")}:
                    raise e


add_columns(engine)
