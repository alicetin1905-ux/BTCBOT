import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from dbpro.config import StrategyConfig  # noqa: E402
from dbpro.core.candles import Candle  # noqa: E402

# 2024-01-01 00:00 UTC, a Monday
T0 = 1704067200000
MIN = 60_000
DATA_DIR = Path(os.environ.get("DBP_DATA_DIR", BACKEND.parent / "data"))


@pytest.fixture
def cfg() -> StrategyConfig:
    return StrategyConfig()


def bar(ts, o, h, l, c, v=1.0, tf="1m"):
    return Candle(ts, o, h, l, c, v, tf)


def flat_bars(start, n, price=100.0, v=1.0):
    return [bar(start + i * MIN, price, price, price, price, v) for i in range(n)]


def has_real_data(months=("2023-01", "2023-02", "2023-03")) -> bool:
    d = DATA_DIR / "klines_1m" / "BTCUSDT"
    return all((d / f"{m}.parquet").exists() for m in months)
