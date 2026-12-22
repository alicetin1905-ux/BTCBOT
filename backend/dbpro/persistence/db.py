"""Persistence (SQLite by default, PostgreSQL via DATABASE_URL) using SQLAlchemy Core.

Every table keeps the full JSON payload plus indexed columns for querying.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from sqlalchemy import (JSON, BigInteger, Boolean, Column, Float, Integer, MetaData, String, Table, Text,
                        create_engine, delete, event, insert, select, update)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.schema import CreateIndex, CreateTable

metadata = MetaData()

candles_1m = Table("candles_1m", metadata,
                   Column("ts", BigInteger, primary_key=True), Column("open", Float), Column("high", Float),
                   Column("low", Float), Column("close", Float), Column("volume", Float))

breakouts = Table("breakouts", metadata,
                  Column("id", String(40), primary_key=True), Column("ts", BigInteger, index=True),
                  Column("direction", String(5)), Column("level_name", String(8)), Column("level_price", Float),
                  Column("accepted", Boolean), Column("quality", Float), Column("outcome", String(24)),
                  Column("payload", JSON))

setups = Table("setups", metadata,
               Column("id", String(40), primary_key=True), Column("breakout_id", String(40), index=True),
               Column("state", String(24), index=True), Column("created_ts", BigInteger), Column("updated_ts", BigInteger),
               Column("payload", JSON))

sweeps = Table("sweeps", metadata,
               Column("id", String(40), primary_key=True), Column("ts", BigInteger, index=True), Column("payload", JSON))

signals = Table("signals", metadata,
                Column("id", String(40), primary_key=True), Column("ts", BigInteger, index=True),
                Column("strategy", String(24)), Column("direction", String(5)), Column("score", Float),
                Column("grade", String(16)), Column("status", String(24)), Column("payload", JSON))

ai_reviews = Table("ai_reviews", metadata,
                   Column("id", Integer, primary_key=True, autoincrement=True),
                   Column("signal_id", String(40), index=True), Column("ts", BigInteger),
                   Column("decision", String(16)), Column("risk_multiplier", Float), Column("source", String(16)),
                   Column("latency_ms", Float), Column("payload", JSON))

trades = Table("trades", metadata,
               Column("id", String(40), primary_key=True), Column("signal_id", String(40), unique=True),
               Column("strategy", String(24)), Column("direction", String(5)), Column("state", String(8), index=True),
               Column("entry_ts", BigInteger, index=True), Column("exit_ts", BigInteger), Column("entry_price", Float),
               Column("qty", Float), Column("net_pnl", Float), Column("r_multiple", Float),
               Column("exit_reason", String(32)), Column("payload", JSON))

fills = Table("fills", metadata,
              Column("id", Integer, primary_key=True, autoincrement=True), Column("trade_id", String(40), index=True),
              Column("ts", BigInteger), Column("kind", String(32)), Column("price", Float), Column("qty", Float),
              Column("fee", Float), Column("payload", JSON))

risk_events = Table("risk_events", metadata,
                    Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", BigInteger, index=True),
                    Column("type", String(16)), Column("name", String(32)), Column("reason", Text))

equity = Table("equity", metadata,
               Column("ts", BigInteger, primary_key=True), Column("balance", Float), Column("equity", Float))

kv = Table("kv", metadata, Column("key", String(64), primary_key=True), Column("value", JSON),
           Column("updated", Float))


def schema_sql(dialect_url: str = "sqlite://") -> str:
    eng = create_engine(dialect_url)
    parts = []
    for t in metadata.sorted_tables:
        parts.append(str(CreateTable(t).compile(eng)).strip() + ";")
        for ix in t.indexes:
            parts.append(str(CreateIndex(ix).compile(eng)).strip() + ";")
    return "\n\n".join(parts) + "\n"


class Database:
    def __init__(self, url: str):
        if url.startswith("sqlite:///"):
            path = url.replace("sqlite:///", "", 1)
            if path and os.path.dirname(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
        self.url = url
        self.engine = create_engine(url, future=True, pool_pre_ping=True)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragma(conn, _):  # durability + concurrency for a single-writer bot
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.close()
        metadata.create_all(self.engine)
        self._ins = sqlite_insert if url.startswith("sqlite") else pg_insert

    def ping(self) -> bool:
        try:
            with self.engine.connect() as c:
                c.execute(select(1))
            return True
        except Exception:
            return False

    def _upsert(self, table: Table, row: dict, keys: list[str]) -> None:
        stmt = self._ins(table).values(**row)
        stmt = stmt.on_conflict_do_update(index_elements=keys, set_={k: v for k, v in row.items() if k not in keys})
        with self.engine.begin() as c:
            c.execute(stmt)

    # ------------------------------------------------------------------ kv
    def kv_set(self, key: str, value: Any) -> None:
        self._upsert(kv, {"key": key, "value": value, "updated": time.time()}, ["key"])

    def kv_get(self, key: str, default: Any = None) -> Any:
        with self.engine.connect() as c:
            row = c.execute(select(kv.c.value).where(kv.c.key == key)).first()
        return row[0] if row else default

    # ------------------------------------------------------------------ candles
    def save_candles(self, rows: list[dict]) -> None:
        if not rows:
            return
        with self.engine.begin() as c:
            for i in range(0, len(rows), 1000):   # stay under SQLite's bound-variable limit
                stmt = self._ins(candles_1m).values(rows[i:i + 1000]).on_conflict_do_nothing(index_elements=["ts"])
                c.execute(stmt)

    def load_candles(self, start_ms: int, end_ms: int | None = None) -> list[dict]:
        q = select(candles_1m).where(candles_1m.c.ts >= start_ms)
        if end_ms is not None:
            q = q.where(candles_1m.c.ts < end_ms)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q.order_by(candles_1m.c.ts))]

    def prune_candles(self, before_ms: int) -> None:
        with self.engine.begin() as c:
            c.execute(delete(candles_1m).where(candles_1m.c.ts < before_ms))

    # ------------------------------------------------------------------ events
    def save_breakout(self, p: dict) -> None:
        self._upsert(breakouts, {"id": p["id"], "ts": p["ts"], "direction": p["direction"],
                                 "level_name": p["level"]["name"], "level_price": p["level"]["price"],
                                 "accepted": p["accepted"], "quality": p["quality"], "outcome": p["outcome"],
                                 "payload": p}, ["id"])

    def save_setup(self, p: dict) -> None:
        self._upsert(setups, {"id": p["id"], "breakout_id": p["breakout_id"], "state": p["state"],
                              "created_ts": p["created_ts"], "updated_ts": p["updated_ts"], "payload": p}, ["id"])
        if p.get("state") not in ("WAITING_FOR_PULLBACK", "RETESTING"):
            with self.engine.begin() as c:   # propagate the breakout's final outcome
                row = c.execute(select(breakouts.c.payload).where(breakouts.c.id == p["breakout_id"])).first()
                if row:
                    outcome = {"CONFIRMED": "VALID_RETEST", "CONTINUED_NO_RETEST": "CONTINUATION",
                               "INVALIDATED": "FAILED", "EXPIRED": "EXPIRED"}.get(p["state"], "PENDING")
                    c.execute(update(breakouts).where(breakouts.c.id == p["breakout_id"]).values(outcome=outcome))

    def save_sweep(self, p: dict) -> None:
        self._upsert(sweeps, {"id": p["id"], "ts": p["ts"], "payload": p}, ["id"])

    def save_signal(self, rec: dict) -> None:
        s = rec["signal"]
        self._upsert(signals, {"id": s["id"], "ts": s["ts"], "strategy": s["strategy"], "direction": s["direction"],
                               "score": s["score"], "grade": s["grade"], "status": rec["status"], "payload": rec},
                     ["id"])

    def save_ai_review(self, signal_id: str, ts: int, d: dict) -> None:
        with self.engine.begin() as c:
            c.execute(insert(ai_reviews).values(signal_id=signal_id, ts=ts, decision=d["decision"],
                                                risk_multiplier=d["risk_multiplier"], source=d["source"],
                                                latency_ms=d.get("latency_ms", 0.0), payload=d))

    def save_trade(self, p: dict) -> None:
        self._upsert(trades, {"id": p["id"], "signal_id": p["signal_id"], "strategy": p["strategy"],
                              "direction": p["direction"], "state": p["state"], "entry_ts": p["entry_ts"],
                              "exit_ts": p.get("exit_ts"), "entry_price": p["entry_price"], "qty": p["qty"],
                              "net_pnl": p.get("net_pnl"), "r_multiple": p.get("r_multiple"),
                              "exit_reason": p.get("exit_reason"), "payload": json.loads(json.dumps(p, default=str))},
                     ["id"])

    def save_fill(self, p: dict) -> None:
        with self.engine.begin() as c:
            c.execute(insert(fills).values(trade_id=p["position_id"], ts=p["ts"], kind=p["kind"], price=p["price"],
                                           qty=p.get("qty", 0.0), fee=p.get("fee", 0.0), payload=p))

    def save_risk_event(self, p: dict) -> None:
        with self.engine.begin() as c:
            c.execute(insert(risk_events).values(ts=p["ts"], type=p["type"], name=p["name"], reason=p.get("reason")))

    def save_equity(self, ts: int, balance: float, eq: float) -> None:
        self._upsert(equity, {"ts": ts, "balance": balance, "equity": eq}, ["ts"])

    # ------------------------------------------------------------------ queries
    def open_trades(self) -> list[dict]:
        with self.engine.connect() as c:
            return [r[0] for r in c.execute(select(trades.c.payload).where(trades.c.state == "OPEN"))]

    def recent(self, table: Table, limit: int = 100, ts_col: str = "ts") -> list[dict]:
        col = table.c[ts_col]
        with self.engine.connect() as c:
            return [r[0] for r in c.execute(select(table.c.payload).order_by(col.desc()).limit(limit))]

    def closed_trades(self, limit: int = 500) -> list[dict]:
        with self.engine.connect() as c:
            q = select(trades.c.payload).where(trades.c.state == "CLOSED").order_by(trades.c.exit_ts.desc()).limit(limit)
            return [r[0] for r in c.execute(q)]

    def equity_curve(self, since_ms: int = 0) -> list[dict]:
        with self.engine.connect() as c:
            q = select(equity).where(equity.c.ts >= since_ms).order_by(equity.c.ts)
            return [dict(r._mapping) for r in c.execute(q)]

    def risk_log(self, limit: int = 50) -> list[dict]:
        with self.engine.connect() as c:
            q = select(risk_events).order_by(risk_events.c.ts.desc()).limit(limit)
            return [dict(r._mapping) for r in c.execute(q)]

    def ai_log(self, limit: int = 50) -> list[dict]:
        with self.engine.connect() as c:
            q = select(ai_reviews).order_by(ai_reviews.c.id.desc()).limit(limit)
            return [dict(r._mapping) for r in c.execute(q)]
