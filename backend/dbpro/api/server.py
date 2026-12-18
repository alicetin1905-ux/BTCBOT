"""FastAPI application: dashboard REST API, WebSocket push, health endpoint, static frontend."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..backtest.metrics import compute_metrics
from ..config import RuntimeSettings, StrategyConfig, load_strategy_config
from ..core.candles import TF_MS
from ..live.bot import LiveBot
from ..persistence import db as dbm

log = logging.getLogger(__name__)
TFS = ("1m", "5m", "15m", "1h", "4h")


def _clean(x):
    """JSON-safe copy (NaN/inf -> None)."""
    return json.loads(json.dumps(x, default=str).replace("NaN", "null").replace("Infinity", "null"))


def create_app(cfg: StrategyConfig | None = None, settings: RuntimeSettings | None = None,
               start_bot: bool = True) -> FastAPI:
    cfg = cfg or load_strategy_config()
    settings = settings or RuntimeSettings()
    bot = LiveBot(cfg, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_bot:
            task = asyncio.create_task(bot.start())
            app.state.start_task = task
        yield
        if start_bot:
            await bot.stop()

    app = FastAPI(title="Daily Breakout PRO", version="1.0.0", lifespan=lifespan)
    app.state.bot = bot
    app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
                       allow_methods=["GET", "POST"], allow_headers=["*"])

    # ------------------------------------------------------------------ health
    @app.get("/health")
    def health():
        h = bot.health()
        return JSONResponse(h, status_code=200 if h["ok"] else 503)

    # ------------------------------------------------------------------ state
    @app.get("/api/state")
    def state():
        core = bot.core
        if core is None:
            return {"phase": bot.phase, "ready": False}
        m = core.market
        micro = m.micro
        price = micro.last_price or core.last_price
        positions = [p.to_dict(price) for p in core.open_positions()]
        setups = [s.to_dict(cfg.pullback.zone_inner_atr, cfg.pullback.zone_outer_atr)
                  for s in core.strategy.active_setups()]
        last_signal = next((s for s in reversed(core.signal_log)), None)
        return _clean({
            "phase": bot.phase, "ready": m.ready(), "mode": "PAPER", "symbol": cfg.instrument.symbol,
            "server_time": int(time.time() * 1000),
            "connection": {"ws": bot.ws.connected, "reconnects": bot.ws.reconnects,
                           "ticker_age_s": round(time.time() - bot.ticker_local_ts, 1) if bot.ticker_local_ts else None,
                           "last_bar_ts": core.last_bar_ts, "critical": bot.critical, "warnings": bot.warnings[-5:]},
            "ticker": {"last": micro.last_price, "mark": micro.mark_price, "bid": micro.bid, "ask": micro.ask,
                       "spread_bps": micro.spread_bps, "funding_rate": micro.funding_rate,
                       "ob_imbalance": micro.ob_imbalance},
            "market": m.state(),
            "setups": setups,
            "recent_breakouts": [e.to_dict() for e in list(core.strategy.recent_events)[-20:]][::-1],
            "recent_signals": list(core.signal_log)[-20:][::-1],
            "last_signal": last_signal,
            "positions": positions,
            "risk": core.risk.status(),
            "account": {"balance": core.risk.s.balance, "equity": core.equity(price),
                        "used_margin": core.used_margin(), "free_margin": core.free_margin(price),
                        "unrealized": sum(p.unrealized_gross(price) for p in core.open_positions()) if price else 0.0,
                        "leverage": cfg.risk.leverage, "risk_per_trade": cfg.risk.risk_per_trade},
            "ai": {"mode": cfg.ai.mode, "model": cfg.ai.model, "failsafe": cfg.ai.failsafe,
                   "recent": bot.db.ai_log(10)},
            "config": {"score": cfg.score.model_dump(), "pullback": cfg.pullback.model_dump(),
                       "breakout": cfg.breakout.model_dump(), "stops": cfg.stops.model_dump()},
        })

    @app.get("/api/candles")
    def candles(tf: str = Query("5m"), limit: int = Query(500, le=2000)):
        core = bot.core
        if core is None or tf not in TFS:
            raise HTTPException(404 if core is None else 400, "not ready" if core is None else "bad timeframe")
        m = core.market
        if tf == "1m":
            bars = [(c, {}) for c in list(m.recent_1m)[-limit:]]
        else:
            s = m.series[tf]
            bars = list(zip(list(s.bars)[-limit:], list(s.ind)[-limit:]))
        out = [{"time": c.ts // 1000, "open": c.open, "high": c.high, "low": c.low, "close": c.close,
                "volume": c.volume, "ema20": i.get("ema20"), "ema50": i.get("ema50"), "ema200": i.get("ema200"),
                "vwap": i.get("vwap")} for c, i in bars]
        partial = m.aggs[tf].partial() if tf != "1m" else None
        if bot.partial and tf == "1m":
            p = bot.partial
            partial_d = {"time": int(p["start"]) // 1000, "open": float(p["open"]), "high": float(p["high"]),
                         "low": float(p["low"]), "close": float(p["close"]), "volume": float(p["volume"])}
        elif partial is not None:
            partial_d = {"time": partial.ts // 1000, "open": partial.open, "high": partial.high, "low": partial.low,
                         "close": partial.close, "volume": partial.volume}
        else:
            partial_d = None
        return _clean({"tf": tf, "bars": out, "partial": partial_d, "tf_seconds": TF_MS[tf] // 1000})

    @app.get("/api/trades")
    def trades(limit: int = Query(200, le=2000)):
        return _clean(bot.db.closed_trades(limit))

    @app.get("/api/performance")
    def performance():
        closed = bot.db.closed_trades(5000)
        recs = [{"net_pnl": t["net_pnl"], "r": t["r_multiple"], "gross_pnl": t["realized_gross"],
                 "gross_r": t["realized_gross"] / t["risk_amount"] if t["risk_amount"] else 0, "fees": t["fees"],
                 "funding": t["funding"], "direction": t["direction"], "strategy": t["strategy"],
                 "exit_ts": t["exit_ts"], "entry_ts": t["entry_ts"], "exit_reason": t["exit_reason"],
                 "score": t["score"], "grade": t["grade"], "regime_trend": t.get("regime", {}).get("trend", "UNKNOWN"),
                 "regime_vol": t.get("regime", {}).get("volatility", "UNKNOWN"), "mfe_r": t["mfe_r"],
                 "mae_r": t["mae_r"], "holding_min": (t["exit_ts"] - t["entry_ts"]) / 60000} for t in closed]
        eq = [(r["ts"], r["equity"]) for r in bot.db.equity_curve()]
        return _clean({"metrics": compute_metrics(recs, eq, cfg.risk.initial_equity),
                       "equity": [{"time": t // 1000, "value": v} for t, v in eq]})

    @app.get("/api/events")
    def events(limit: int = 100):
        return _clean(list(bot.events)[-limit:][::-1])

    @app.get("/api/risk/log")
    def risk_log():
        return _clean(bot.db.risk_log(100))

    @app.post("/api/risk/unlock/{name}")
    def unlock(name: str, x_admin_token: str | None = Header(default=None)):
        token = os.environ.get("ADMIN_TOKEN")
        if not token or x_admin_token != token:
            raise HTTPException(403, "ADMIN_TOKEN required (set it in the environment and send X-Admin-Token)")
        if bot.core is None or not bot.core.risk.unlock(name.upper(), int(time.time() * 1000), "manual reset"):
            raise HTTPException(404, f"no active lock {name}")
        bot.core._drain_risk_events()
        return {"unlocked": name.upper()}

    @app.get("/api/backtest")
    def backtest():
        path = Path(settings.reports_dir) / "backtest_report.json"
        if not path.exists():
            raise HTTPException(404, "no backtest report yet: run `python -m dbpro.backtest.cli report`")
        rep = json.loads(path.read_text())
        tpath = Path(settings.reports_dir) / "backtest_trades.json"
        if tpath.exists():
            t = json.loads(tpath.read_text())
            eq = t.get("equity", [])
            step = max(1, len(eq) // 3000)
            rep["equity_curve"] = [{"time": int(x[0]) // 1000, "value": x[1]} for x in eq[::step]]
        return _clean(rep)

    @app.get("/api/schema", include_in_schema=False)
    def schema():
        return {"sql": dbm.schema_sql()}

    # ------------------------------------------------------------------ websocket push
    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        q: asyncio.Queue = asyncio.Queue()
        bot.subscribers.add(q)
        try:
            while True:
                msg = await q.get()
                await websocket.send_text(json.dumps(msg, default=str))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            bot.subscribers.discard(q)

    # ------------------------------------------------------------------ static frontend
    static = settings.static_dir
    if static and Path(static).exists():
        app.mount("/assets", StaticFiles(directory=Path(static) / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = Path(static) / path
            if path and f.is_file():
                return FileResponse(f)
            return FileResponse(Path(static) / "index.html")

    return app
