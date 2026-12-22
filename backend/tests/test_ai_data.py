import asyncio
import gzip

import pytest

from dbpro.ai.reviewer import AIReviewer, failsafe_decision, validate_decision
from dbpro.config import AIConfig
from dbpro.data.archive import aggregate_trades_csv, parse_mt4
from dbpro.data.bybit_ws import OrderBook

RAW = {"decision": "APPROVE", "risk_multiplier": 1.0, "regime": "TREND_UP", "breakout_quality": "HIGH",
       "fakeout_risk": "LOW", "pullback_assessment": "clean retest", "reasons": ["ok"], "data_issues": []}


def test_validate_decision_ok():
    d = validate_decision(RAW, AIConfig())
    assert d.approved and d.risk_multiplier == 1.0 and d.source == "claude"


@pytest.mark.parametrize("patch", [{"decision": "BUY_MORE"}, {"risk_multiplier": 2.0}, {"risk_multiplier": -0.1}])
def test_validate_decision_rejects_invalid(patch):
    with pytest.raises(ValueError):
        validate_decision({**RAW, **patch}, AIConfig())


def test_validate_decision_missing_field():
    raw = dict(RAW)
    raw.pop("regime")
    with pytest.raises(ValueError):
        validate_decision(raw, AIConfig())


def test_ai_can_only_reduce_risk():
    d = validate_decision({**RAW, "decision": "REDUCE_RISK", "risk_multiplier": 0.6}, AIConfig())
    assert d.risk_multiplier == 0.6
    tiny = validate_decision({**RAW, "decision": "REDUCE_RISK", "risk_multiplier": 0.05}, AIConfig())
    assert tiny.decision == "REJECT" and not tiny.approved
    rej = validate_decision({**RAW, "decision": "REJECT", "risk_multiplier": 1.0}, AIConfig())
    assert rej.risk_multiplier == 0.0


def test_data_issues_force_reduced_risk():
    d = validate_decision({**RAW, "data_issues": ["volume missing"]}, AIConfig())
    assert d.decision == "REDUCE_RISK" and d.risk_multiplier <= AIConfig().failsafe_risk_multiplier


def test_failsafe_policies():
    assert failsafe_decision(AIConfig(failsafe="reject"), "x").approved is False
    assert failsafe_decision(AIConfig(failsafe="allow"), "x").risk_multiplier == 1.0
    fs = failsafe_decision(AIConfig(failsafe="allow_reduced", failsafe_risk_multiplier=0.5), "x")
    assert fs.decision == "REDUCE_RISK" and fs.risk_multiplier == 0.5


def test_reviewer_without_credentials_uses_failsafe(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    r = AIReviewer(AIConfig(mode="filter", failsafe="reject"))
    dec = asyncio.run(r.review(object()))
    assert dec.source == "failsafe" and not dec.approved and r.failures == 1


def test_reviewer_off_is_passthrough():
    dec = asyncio.run(AIReviewer(AIConfig(mode="off")).review(object()))
    assert dec.source == "disabled" and dec.risk_multiplier == 1.0


# ----------------------------------------------------------------- data parsing
def test_mt4_archive_shifted_to_utc():
    raw = gzip.compress(b"2024.01.01 03:00,42000,42100,41900,42050,12.5\n2024.01.01 03:01,42050,42060,42000,42010,3\n")
    df = parse_mt4(raw)
    assert int(df.ts.iloc[0]) == 1704067200000          # 03:00 UTC+3 -> 00:00 UTC
    assert list(df.close) == [42050, 42010]


def test_trade_tape_aggregation(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("timestamp,symbol,side,size,price\n"
                 "1704067200.1,BTCUSDT,Buy,0.5,100\n1704067230.0,BTCUSDT,Sell,1.0,105\n"
                 "1704067259.9,BTCUSDT,Buy,0.5,98\n1704067260.0,BTCUSDT,Buy,2.0,99\n")
    df = aggregate_trades_csv(str(p))
    first = df.iloc[0]
    assert int(first.ts) == 1704067200000
    assert (first.open, first.high, first.low, first.close, first.volume) == (100, 105, 98, 98, 2.0)
    assert int(df.iloc[1].ts) == 1704067260000


def test_orderbook_snapshot_delta():
    ob = OrderBook()
    ob.apply("snapshot", {"b": [["100", "2"], ["99.9", "1"]], "a": [["100.1", "1"]], "u": 1})
    assert ob.imbalance() == pytest.approx((3 - 1) / 4)
    ob.apply("delta", {"b": [["100", "0"]], "a": [["100.2", "3"]], "u": 2})
    assert 100.0 not in ob.bids and ob.asks[100.2] == 3 and ob.u == 2
