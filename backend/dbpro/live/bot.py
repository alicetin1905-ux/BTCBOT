"""24/7 live-data paper-trading bot (Phase 13).

Startup sequence
  1. open DB, restore risk state + open paper positions + last processed bar
  2. fetch instrument metadata (tick size, qty step, min qty/notional, max leverage)
  3. warm up: cached candles + REST backfill for `warmup_days`; replay history to rebuild
     indicators, levels and pending setups (no trading, no re-management of known bars)
  4. replay bars missed while offline with position management ON (stops/targets that
     would have triggered while down are applied conservatively), trading OFF
  5. go live: WebSocket stream, watchdog, AI reviews, persistence, dashboard push, Telegram

Critical data failures (stale ticker, missing candles that cannot be backfilled,
websocket down) lock new entries immediately, raise alerts and flip /health to 503.
The bot never silently continues trading on bad data.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque

from ..ai.reviewer import AIReviewer
from ..config import InstrumentConfig, RuntimeSettings, StrategyConfig
from ..core.candles import MINUTE, Candle, validate_candle
from ..data.bybit_rest import BybitREST
from ..data.bybit_ws import BybitWS
from ..execution.position import Position
from ..models import Signal
from ..notify.telegram import Telegram
from ..persistence.db import Database
from ..trading import TradingCore

log = logging.getLogger(__name__)


def now_ms() -> int:
    return int(time.time() * 1000)


class LiveBot:
    def __init__(self, cfg: StrategyConfig, settings: RuntimeSettings):
        self.cfg, self.settings = cfg, settings
        self.symbol = cfg.instrument.symbol
        self.db = Database(settings.database_url)
        self.rest = BybitREST(settings.bybit_rest_url, cfg.instrument.category)
        self.ws = BybitWS(settings.bybit_ws_url, self.symbol, self._on_ws)
        self.ai = AIReviewer(cfg.ai)
        self.tg = Telegram(settings.telegram_token, settings.telegram_chat_id, settings.display_tz)
        self.core: TradingCore | None = None
        self.phase = "STARTING"
        self.critical: str | None = None
        self.warnings: list[str] = []
        self.bar_queue: asyncio.Queue[Candle] = asyncio.Queue()
        self.partial: dict | None = None
        self.ticker_local_ts = 0.0
        self.last_tick_processed = 0.0
        self.started_at = time.time()
        self.subscribers: set[asyncio.Queue] = set()
        self.events: deque[dict] = deque(maxlen=300)
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self._backfilling = asyncio.Lock()
        self._need_backfill = False

    # ================================================================== lifecycle
    async def start(self) -> None:
        log.info("starting Daily Breakout PRO (PAPER mode)")
        await self._load_instrument()
        risk_state = self.db.kv_get("risk_state")
        positions = [Position.from_dict(p) for p in self.db.open_trades()]
        self.core = TradingCore(self.cfg, live=True, risk_state=risk_state, positions=positions, keep_closed=200)
        last_processed = self.db.kv_get("last_processed_ts")
        self.core.manage_after_ts = int(last_processed) if last_processed else now_ms()
        self._tasks.append(asyncio.create_task(self.tg.run(), name="telegram"))
        await self._warmup(last_processed)
        self.core.listeners.append(self._on_core_event)
        self.core.trading_enabled = True
        self.phase = "RUNNING" if not self.critical else "DEGRADED"
        self._tasks += [asyncio.create_task(self.ws.run(), name="ws"),
                        asyncio.create_task(self._processor(), name="processor"),
                        asyncio.create_task(self._watchdog(), name="watchdog"),
                        asyncio.create_task(self._heartbeat_push(), name="push")]
        self._system(f"Bot started (paper). {len(positions)} open paper position(s) restored.")

    async def stop(self) -> None:
        log.info("graceful shutdown")
        self.phase = "STOPPING"
        self._stop.set()
        self.ws.stop()
        self._persist_state()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        await self.rest.close()
        self.phase = "STOPPED"

    async def _load_instrument(self) -> None:
        try:
            meta = await self.rest.instrument(self.symbol)
            self.cfg.instrument = InstrumentConfig(symbol=meta["symbol"], category=self.cfg.instrument.category,
                                                   tick_size=meta["tick_size"], qty_step=meta["qty_step"],
                                                   min_qty=meta["min_qty"], min_notional=meta["min_notional"],
                                                   max_leverage=meta["max_leverage"])
            self.db.kv_set("instrument", meta)
            log.info("instrument metadata: %s", meta)
        except Exception as e:
            cached = self.db.kv_get("instrument")
            if cached:
                self.cfg.instrument = InstrumentConfig(**{k: cached[k] for k in ("symbol", "tick_size", "qty_step",
                                                                                 "min_qty", "min_notional",
                                                                                 "max_leverage")})
            self.warnings.append(f"instrument metadata from {'cache' if cached else 'config defaults'}: {e}")
            log.warning(self.warnings[-1])

    async def _warmup(self, last_processed: int | None) -> None:
        self.phase = "WARMUP"
        end = (now_ms() // MINUTE) * MINUTE            # current minute is still open
        start = end - self.cfg.data.warmup_days * 1440 * MINUTE
        cached = {r["ts"]: r for r in self.db.load_candles(start, end)}
        missing = [t for t in range(start, end, MINUTE) if t not in cached]
        if missing:
            log.info("warm-up: %d cached, fetching %d missing 1m candles via REST", len(cached), len(missing))
            try:
                for a, b in _ranges(missing):
                    bars = await self.rest.klines(self.symbol, a, b)
                    self.db.save_candles([{k: v for k, v in c.to_dict().items() if k != "tf"} for c in bars])
                    for c in bars:
                        cached[c.ts] = {"ts": c.ts, "open": c.open, "high": c.high, "low": c.low,
                                        "close": c.close, "volume": c.volume}
            except Exception as e:
                self._set_critical(f"warm-up backfill failed: {e}")
        assert self.core is not None
        self.core.trading_enabled = False
        bars = [cached[t] for t in sorted(cached)]
        for r in bars:
            self.core.on_1m_bar(Candle(r["ts"], r["open"], r["high"], r["low"], r["close"], r["volume"]))
        self.db.prune_candles(start - 7 * 1440 * MINUTE)
        log.info("warm-up complete: %d bars replayed, market ready=%s", len(bars), self.core.market.ready())
        if not self.core.market.ready():
            self.warnings.append("indicators not fully warmed up (insufficient history)")
        self.db.kv_set("last_processed_ts", self.core.last_bar_ts)

    # ================================================================== websocket
    async def _on_ws(self, kind: str, d: dict) -> None:
        core = self.core
        if core is None:
            return
        m = core.market.micro
        if kind == "kline_closed":
            c = Candle(int(d["start"]), float(d["open"]), float(d["high"]), float(d["low"]), float(d["close"]),
                       float(d["volume"]))
            await self.bar_queue.put(c)
        elif kind == "kline_partial":
            self.partial = d
        elif kind == "ticker":
            self.ticker_local_ts = time.time()
            for key, attr in (("bid1Price", "bid"), ("ask1Price", "ask"), ("lastPrice", "last_price"),
                              ("markPrice", "mark_price"), ("fundingRate", "funding_rate")):
                if d.get(key) not in (None, ""):
                    setattr(m, attr, float(d[key]))
            m.ticker_ts = self.ticker_local_ts
            if m.last_price and time.time() - self.last_tick_processed >= 0.25:
                self.last_tick_processed = time.time()
                core.on_tick(m.last_price, now_ms())
        elif kind == "orderbook":
            m.ob_imbalance, m.ob_ts = d.get("imbalance"), time.time()
        elif kind == "liquidation":
            try:
                m.liquidations.append((int(d["T"]), d["S"], float(d["v"]) * float(d["p"])))
            except (KeyError, ValueError):
                pass
        elif kind == "ws_connected":
            self._need_backfill = True
            self._push("connection", {"ws": True, "reconnects": d.get("reconnects", 0)})
        elif kind == "ws_disconnected":
            self._push("connection", {"ws": False, "reconnects": d.get("reconnects", 0)})

    # ================================================================== bar processing
    async def _processor(self) -> None:
        assert self.core is not None
        while not self._stop.is_set():
            c = await self.bar_queue.get()
            last = self.core.last_bar_ts
            if last is not None and c.ts <= last:
                continue
            if validate_candle(c):
                log.error("invalid candle from websocket: %s", c)
                continue
            if last is not None and c.ts > last + MINUTE:
                await self._backfill(last + MINUTE, c.ts)
            await self._process(c)

    async def _process(self, c: Candle) -> None:
        assert self.core is not None
        review = self.core.on_1m_bar(c)
        self.db.save_candles([{"ts": c.ts, "open": c.open, "high": c.high, "low": c.low, "close": c.close,
                               "volume": c.volume}])
        self.db.kv_set("last_processed_ts", c.ts)
        if (c.ts + MINUTE) % (5 * MINUTE) == 0:
            self.db.save_equity(c.ts + MINUTE, self.core.risk.s.balance, self.core.equity(c.close))
            self._persist_state()
        for sig in review:
            asyncio.create_task(self._decide(sig))
        self._push("bar", c.to_dict())

    async def _backfill(self, start: int, end: int) -> bool:
        """Fetch [start, end) via REST and process in order. Returns success."""
        async with self._backfilling:
            try:
                bars = await self.rest.klines(self.symbol, start, end)
            except Exception as e:
                self._set_critical(f"candle backfill failed ({(end - start) // MINUTE} min): {e}")
                return False
            for c in bars:
                if self.core and (self.core.last_bar_ts is None or c.ts > self.core.last_bar_ts):
                    await self._process(c)
            got = len(bars)
            want = (end - start) // MINUTE
            if got < want:
                log.warning("backfill returned %d/%d candles", got, want)
            return got >= want

    async def _decide(self, sig: Signal) -> None:
        assert self.core is not None
        dec = await self.ai.review(sig)
        self.db.save_ai_review(sig.id, now_ms(), dec.to_dict())
        self._push("ai_review", {"signal_id": sig.id, **dec.to_dict()})
        m = self.core.market.micro
        fresh = m.last_price and (time.time() - (m.ticker_ts or 0)) < self.cfg.data.max_ticker_staleness_s
        if not fresh or not self.core.data_ok:
            self.core._log_signal(sig, "ENTRY_REJECTED", ["NO_FRESH_PRICE_OR_DATA_NOT_OK"], dec)
            return
        self.core.enter(sig, dec, m.last_price, now_ms())

    # ================================================================== watchdog
    async def _watchdog(self) -> None:
        assert self.core is not None
        dc = self.cfg.data
        while not self._stop.is_set():
            await asyncio.sleep(5)
            problems = []
            if not self.ws.connected and time.time() - self.ws.disconnected_at > 10:
                problems.append(f"websocket disconnected for {time.time() - self.ws.disconnected_at:.0f}s")
            if self.ticker_local_ts and time.time() - self.ticker_local_ts > dc.max_ticker_staleness_s:
                problems.append(f"ticker stale {time.time() - self.ticker_local_ts:.0f}s")
            expected_last = (now_ms() // MINUTE) * MINUTE - MINUTE   # newest bar that should be closed
            last = self.core.last_bar_ts or 0
            late = (now_ms() - (expected_last + MINUTE)) / 1000 > dc.kline_close_grace_s
            if last < expected_last and late or self._need_backfill:
                self._need_backfill = False
                ok = await self._backfill(last + MINUTE, expected_last + MINUTE)
                if not ok and (self.core.last_bar_ts or 0) < expected_last:
                    problems.append("1m candles missing and REST backfill failed")
            if problems:
                if self.core.data_ok:
                    self._set_critical("; ".join(problems))
            elif self.critical:
                self._clear_critical()

    def _set_critical(self, reason: str) -> None:
        if self.critical == reason:
            return
        self.critical = reason
        self.phase = "DEGRADED"
        log.error("CRITICAL DATA FAILURE: %s — new entries disabled", reason)
        if self.core:
            self.core.set_data_ok(False, now_ms(), reason)
        self._system(f"CRITICAL: {reason}. New entries disabled; open positions still managed.")

    def _clear_critical(self) -> None:
        log.info("data recovered (was: %s)", self.critical)
        self.critical = None
        self.phase = "RUNNING"
        if self.core:
            self.core.set_data_ok(True, now_ms())
        self._system("Market data recovered; entries re-enabled (subject to risk locks).")

    # ================================================================== events / persistence
    def _persist_state(self) -> None:
        if self.core:
            self.db.kv_set("risk_state", self.core.risk.to_dict())

    def _on_core_event(self, kind: str, p: dict) -> None:
        try:
            if kind == "breakout":
                self.db.save_breakout(p)
            elif kind == "setup":
                self.db.save_setup(p)
            elif kind == "sweep":
                self.db.save_sweep(p)
            elif kind == "signal":
                self.db.save_signal(p)
            elif kind in ("trade_open", "trade_update", "trade_close"):
                self.db.save_trade(p)
                self._persist_state()
            elif kind == "fill":
                self.db.save_fill(p)
            elif kind in ("lock", "unlock"):
                self.db.save_risk_event(p)
                self._persist_state()
        except Exception:
            log.exception("persistence failed for %s", kind)
        self.tg.on_event(kind, p)
        self._push(kind, p)

    def _system(self, message: str) -> None:
        self.tg.on_event("system", {"message": message})
        self._push("system", {"message": message, "ts": now_ms()})

    def _push(self, kind: str, payload: dict) -> None:
        msg = {"type": kind, "payload": payload, "ts": now_ms()}
        if kind not in ("bar", "tick"):
            self.events.append(msg)
        for q in list(self.subscribers):
            if q.qsize() < 500:
                q.put_nowait(msg)

    async def _heartbeat_push(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(1.0)
            if self.core:
                m = self.core.market.micro
                self._push("tick", {"price": m.last_price, "mark": m.mark_price, "bid": m.bid, "ask": m.ask,
                                    "equity": self.core.equity(m.last_price), "partial": self.partial,
                                    "phase": self.phase, "ws": self.ws.connected})

    # ================================================================== status
    def health(self) -> dict:
        checks = {
            "websocket": self.ws.connected,
            "ticker_fresh": bool(self.ticker_local_ts) and time.time() - self.ticker_local_ts
            < self.cfg.data.max_ticker_staleness_s,
            "candles_current": bool(self.core and self.core.last_bar_ts
                                    and now_ms() - self.core.last_bar_ts < 3 * MINUTE + 30_000),
            "database": self.db.ping(),
            "no_critical_failure": self.critical is None,
        }
        return {"ok": all(checks.values()) and self.phase == "RUNNING", "phase": self.phase, "checks": checks,
                "critical": self.critical, "warnings": self.warnings[-10:],
                "uptime_s": round(time.time() - self.started_at), "ws_reconnects": self.ws.reconnects,
                "mode": "PAPER", "ai": {"mode": self.cfg.ai.mode, "calls": self.ai.calls,
                                         "failures": self.ai.failures, "last_error": self.ai.last_error},
                "telegram": {"enabled": self.tg.enabled, "sent": self.tg.sent, "failed": self.tg.failed}}


def _ranges(ts_list: list[int]) -> list[tuple[int, int]]:
    """Group sorted minute timestamps into contiguous [start, end) ranges."""
    out: list[tuple[int, int]] = []
    for t in ts_list:
        if out and out[-1][1] == t:
            out[-1] = (out[-1][0], t + MINUTE)
        else:
            out.append((t, t + MINUTE))
    return out
