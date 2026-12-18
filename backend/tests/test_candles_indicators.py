import math

import pytest
from conftest import MIN, T0, bar

from dbpro.core.candles import Aggregator, Candle, bucket_start, validate_candle
from dbpro.core.indicators import ATR, EMA, RSI, SMA, AnchoredVWAP


def test_bucket_start_utc_alignment():
    ts = T0 + 7 * 60 * MIN + 13 * MIN          # 07:13 UTC Monday
    assert bucket_start(ts, "5m") == T0 + 7 * 60 * MIN + 10 * MIN
    assert bucket_start(ts, "1h") == T0 + 7 * 60 * MIN
    assert bucket_start(ts, "4h") == T0 + 4 * 60 * MIN
    assert bucket_start(ts, "1d") == T0
    # weeks start on Monday 00:00 UTC
    wed = T0 + 2 * 1440 * MIN + 5 * MIN
    assert bucket_start(wed, "1w") == T0
    sun = T0 + 6 * 1440 * MIN + 23 * 60 * MIN
    assert bucket_start(sun, "1w") == T0
    assert bucket_start(T0 + 7 * 1440 * MIN, "1w") == T0 + 7 * 1440 * MIN


def test_aggregator_builds_5m_only_after_last_minute():
    agg = Aggregator("5m")
    out = []
    prices = [(10, 12, 9, 11), (11, 15, 10, 14), (14, 14, 8, 9), (9, 10, 9, 10), (10, 11, 10, 10.5)]
    for i, (o, h, l, c) in enumerate(prices):
        res = agg.add(bar(T0 + i * MIN, o, h, l, c, v=2))
        if i < 4:
            assert res == []           # no repainting: nothing emitted before the bucket closes
        out += res
    assert len(out) == 1
    c = out[0]
    assert (c.ts, c.open, c.high, c.low, c.close, c.volume, c.complete, c.n) == (T0, 10, 15, 8, 10.5, 10, True, 5)
    assert c.close_ts == T0 + 5 * MIN


def test_aggregator_gap_emits_incomplete_bucket():
    agg = Aggregator("5m")
    agg.add(bar(T0, 1, 1, 1, 1))
    agg.add(bar(T0 + MIN, 1, 2, 1, 2))
    out = agg.add(bar(T0 + 7 * MIN, 3, 3, 3, 3))   # minutes 2-4 and 5-6 missing
    assert len(out) == 1 and out[0].complete is False and out[0].n == 2


def test_validate_candle():
    assert validate_candle(Candle(T0, 10, 12, 9, 11, 1)) is None
    assert validate_candle(Candle(T0, 10, 9, 11, 10, 1)) is not None      # high < low
    assert validate_candle(Candle(T0, 10, 12, 9, 13, 1)) is not None      # close above high
    assert validate_candle(Candle(T0, 10, 12, 9, 11, -1)) is not None     # negative volume


def test_candle_shape_metrics():
    c = Candle(T0, 100, 110, 90, 108, 1)
    assert c.body_ratio == pytest.approx(8 / 20)
    assert c.close_location() == pytest.approx(18 / 20)
    assert c.bullish and not c.bearish


def test_ema_seeded_with_sma():
    e = EMA(3)
    assert e.update(1) is None and e.update(2) is None
    assert e.update(3) == pytest.approx(2.0)
    assert e.update(4) == pytest.approx(2.0 + 0.5 * (4 - 2.0))


def test_sma_and_rsi_bounds():
    s = SMA(3)
    for x in (1, 2, 3):
        v = s.update(x)
    assert v == pytest.approx(2)
    r = RSI(14)
    vals = [r.update(100 + i) for i in range(30)]
    assert vals[-1] == pytest.approx(100.0)
    r2 = RSI(14)
    vals = [r2.update(100 - i) for i in range(30)]
    assert vals[-1] == pytest.approx(0.0)


def test_atr_wilder_constant_range():
    a = ATR(14)
    v = None
    for i in range(40):
        v = a.update(101, 99, 100)
    assert v == pytest.approx(2.0)


def test_vwap_resets_each_utc_day():
    w = AnchoredVWAP()
    assert w.update(T0, 10, 10, 10, 1) == pytest.approx(10)
    assert w.update(T0, 20, 20, 20, 1) == pytest.approx(15)
    assert w.update(T0 + 1440 * MIN, 30, 30, 30, 1) == pytest.approx(30)
    assert not math.isnan(w.update(T0 + 1440 * MIN, 30, 30, 30, 0))
