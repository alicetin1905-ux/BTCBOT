from conftest import MIN, T0, bar

from dbpro.config import StrategyConfig
from dbpro.engine.levels import LevelEngine, session_of


def _feed(le, candles):
    snaps = []
    for c in candles:
        le.begin_bar(c)
        snaps.append(le.snapshot())
        le.end_bar(c)
    return snaps


def _le():
    return LevelEngine(priority=StrategyConfig().levels.priority)


def test_sessions():
    assert session_of(T0 + 3 * 60 * MIN)[0] == "ASIA"
    assert session_of(T0 + 9 * 60 * MIN)[0] == "LONDON"
    assert session_of(T0 + 14 * 60 * MIN)[0] == "NEWYORK"
    assert session_of(T0 + 22 * 60 * MIN)[0] == "LATE"


def test_previous_day_levels_roll_at_utc_midnight():
    le = _le()
    day1 = [bar(T0 + i * 5 * MIN, 100, 100 + (i == 50) * 10, 100 - (i == 70) * 5, 100, tf="5m") for i in range(288)]
    snaps = _feed(le, day1)
    assert "PDH" not in snaps[-1]
    assert snaps[-1]["CDH"].price == 110 and snaps[-1]["CDL"].price == 95
    s = _feed(le, [bar(T0 + 1440 * MIN, 100, 101, 99, 100, tf="5m")])[0]
    assert s["PDH"].price == 110 and s["PDL"].price == 95
    # the first bar of the new day is NOT part of the current-day range when it is evaluated
    assert "CDH" not in s


def test_snapshot_excludes_current_bar_no_lookahead():
    le = _le()
    _feed(le, [bar(T0 + i * 5 * MIN, 100, 101, 99, 100, tf="5m") for i in range(10)])
    spike = bar(T0 + 10 * 5 * MIN, 100, 150, 99, 140, tf="5m")
    snap = _feed(le, [spike])[0]
    assert snap["CDH"].price == 101         # the breakout bar cannot move the level it breaks
    assert le.snapshot()["CDH"].price == 150


def test_previous_week_levels():
    le = _le()
    week = [bar(T0 + i * 60 * MIN, 100, 100 + (i == 30), 100 - 2 * (i == 100), 100, tf="1h") for i in range(7 * 24)]
    _feed(le, week)
    s = _feed(le, [bar(T0 + 7 * 1440 * MIN, 100, 100, 100, 100, tf="1h")])[0]
    assert s["PWH"].price == 101 and s["PWL"].price == 98
