import datetime as dt
import json

import pytest
from conftest import DATA_DIR, MIN, T0, has_real_data
from fastapi.testclient import TestClient

from dbpro.config import RuntimeSettings, StrategyConfig
from dbpro.core.candles import Candle
from dbpro.persistence.db import Database, schema_sql
from dbpro.trading import TradingCore


# ----------------------------------------------------------------- config safety
def test_paper_only_enforced(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    with pytest.raises(ValueError):
        RuntimeSettings()
    monkeypatch.setenv("TRADING_MODE", "paper")
    assert RuntimeSettings()


def test_ai_off_by_default_and_overrides():
    c = StrategyConfig()
    assert c.ai.mode == "off"
    c2 = c.with_overrides({"breakout.buffer_atr": 0.2})
    assert c2.breakout.buffer_atr == 0.2 and c.breakout.buffer_atr == 0.1


def test_shipped_yaml_loads():
    from pathlib import Path

    from dbpro.config import load_strategy_config
    cfg = load_strategy_config(str(Path(__file__).resolve().parents[2] / "config" / "strategy.yaml"))
    assert cfg.risk.risk_per_trade == 0.005 and cfg.risk.leverage == 3
    assert cfg.risk.max_positions == 2 and cfg.risk.max_entries_per_day == 3
    assert cfg.risk.daily_loss_limit == 0.02 and cfg.risk.weekly_loss_limit == 0.05
    assert cfg.risk.max_drawdown == 0.10


# ----------------------------------------------------------------- database
def test_database_roundtrip(tmp_path):
    db = Database(f"sqlite:///{tmp_path / 't.sqlite'}")
    assert db.ping()
    db.kv_set("risk_state", {"a": 1})
    assert db.kv_get("risk_state") == {"a": 1}
    db.save_candles([{"ts": T0 + i * MIN, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 3}
                     for i in range(2500)])
    db.save_candles([{"ts": T0, "open": 9, "high": 9, "low": 9, "close": 9, "volume": 9}])   # closed bars are immutable
    rows = db.load_candles(T0, T0 + 3000 * MIN)
    assert len(rows) == 2500 and rows[0]["close"] == 1.5
    trade = {"id": "t1", "signal_id": "s1", "strategy": "breakout_retest", "direction": "LONG", "state": "OPEN",
             "entry_ts": T0, "entry_price": 100.0, "qty": 0.01}
    db.save_trade(trade)
    assert [t["id"] for t in db.open_trades()] == ["t1"]
    db.save_trade({**trade, "state": "CLOSED", "exit_ts": T0 + MIN, "net_pnl": 1.0, "r_multiple": 0.5})
    assert db.open_trades() == [] and db.closed_trades()[0]["net_pnl"] == 1.0
    db.save_equity(T0, 1000, 1001)
    assert db.equity_curve()[0]["equity"] == 1001
    assert "CREATE TABLE" in schema_sql()


# ----------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'api.sqlite'}")
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_TOKEN", "secret")
    from dbpro.api.server import create_app
    app = create_app(StrategyConfig(), RuntimeSettings(), start_bot=False)
    with TestClient(app) as c:
        yield c, tmp_path


def test_health_unhealthy_when_not_running(client):
    c, _ = client
    r = c.get("/health")
    assert r.status_code == 503 and r.json()["mode"] == "PAPER"


def test_state_before_start(client):
    c, _ = client
    assert c.get("/api/state").json()["ready"] is False


def test_backtest_endpoint(client):
    c, tmp = client
    assert c.get("/api/backtest").status_code == 404
    (tmp / "backtest_report.json").write_text(json.dumps({"full": {"trades": 1}}))
    (tmp / "backtest_trades.json").write_text(json.dumps({"equity": [[T0, 1000], [T0 + MIN, 1001]]}))
    r = c.get("/api/backtest").json()
    assert r["full"]["trades"] == 1 and r["equity_curve"][1]["value"] == 1001


def test_unlock_requires_admin_token(client):
    c, _ = client
    assert c.post("/api/risk/unlock/DAILY_LOSS").status_code == 403
    assert c.post("/api/risk/unlock/DAILY_LOSS", headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_trades_and_performance_empty(client):
    c, _ = client
    assert c.get("/api/trades").json() == []
    assert c.get("/api/performance").json()["metrics"]["trades"] == 0


# ----------------------------------------------------------------- engine integration on real data
def _feed(df, cutoff_ms=None):
    core = TradingCore(StrategyConfig())
    events = []
    core.listeners.append(lambda k, p: events.append((k, json.dumps(p, sort_keys=True, default=str))))
    for r in df.itertuples(index=False):
        if cutoff_ms is not None and r.ts >= cutoff_ms:
            break
        core.on_1m_bar(Candle(int(r.ts), r.open, r.high, r.low, r.close, r.volume))
    return core, events


@pytest.mark.skipif(not has_real_data(("2022-12", "2023-01", "2023-02")), reason="historical data not synced")
def test_no_lookahead_truncation_invariance():
    """Everything emitted before a cutoff must be identical whether or not later data exists."""
    from dbpro.data.archive import KlineStore
    df = KlineStore(str(DATA_DIR)).load(dt.datetime(2022, 12, 1, tzinfo=dt.timezone.utc),
                                         dt.datetime(2023, 2, 15, tzinfo=dt.timezone.utc))
    cutoff = int(dt.datetime(2023, 2, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    full_core, full_ev = _feed(df)
    cut_core, cut_ev = _feed(df, cutoff)
    assert len(cut_ev) > 20, "expected engine activity in the sample"
    assert full_ev[:len(cut_ev)] == cut_ev
    assert full_core.market.ready()


@pytest.mark.skipif(not has_real_data(("2022-12", "2023-01")), reason="historical data not synced")
def test_backtest_runs_and_accounts_costs():
    from dbpro.backtest.engine import run_backtest
    from dbpro.backtest.metrics import compute_metrics
    cfg = StrategyConfig()
    res = run_backtest(cfg, "2023-01-01", "2023-02-01", data_dir=str(DATA_DIR))
    assert res.data and res.equity
    for t in res.trades:
        assert t["fees"] > 0
        assert t["net_pnl"] <= t["gross_pnl"] + 1e-9 - t["fees"] + abs(t.get("funding", 0)) + 1e-9
    m = compute_metrics(res.trades, res.equity, cfg.risk.initial_equity)
    assert m["initial_equity"] == 1000
