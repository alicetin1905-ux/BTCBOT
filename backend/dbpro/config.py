"""Configuration: strategy/risk parameters (YAML) + runtime settings (environment).

Every threshold used by the strategy lives here so it is configurable and so a
backtest report can record exactly which parameters produced it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


class LevelsConfig(BaseModel):
    tradable: list[str] = ["CDH", "CDL", "PDH", "PDL", "PWH", "PWL"]
    # developing daily levels are only tradable once "established"
    developing_min_age_bars: int = 12          # 5m bars since the level was set (1h)
    developing_min_minutes_into_day: int = 120
    zone_merge_atr: float = 0.5                # levels closer than this (5m ATR) form one liquidity zone
    priority: dict[str, int] = {"PWH": 5, "PWL": 5, "PDH": 4, "PDL": 4, "CDH": 3, "CDL": 3,
                                "SESH": 2, "SESL": 2, "SWH": 1, "SWL": 1}
    max_breakouts_per_level_per_day: int = 2


class BreakoutConfig(BaseModel):
    atr_period: int = 14
    atr_timeframe: Literal["5m", "15m", "1h"] = "15m"  # ATR used for every ATR-based threshold
    buffer_atr: float = 0.10
    min_body_ratio: float = 0.50
    min_close_location: float = 0.60           # close in top 40% of range for longs
    min_rel_volume: float = 1.20
    rel_volume_period: int = 20
    allow_momentum_substitute: bool = True     # strong momentum may substitute for volume...
    momentum_min_range_atr: float = 1.0
    rel_volume_floor: float = 0.90             # ...but never below this
    max_extension_atr: float = 1.5             # close beyond level by more than this = chasing
    max_ema20_distance_atr: float = 3.0
    min_room_atr: float = 1.0                  # distance to next opposing level
    require_15m_confirmation: bool = False
    max_spread_bps: float = 5.0
    data_gap_lookback_minutes: int = 120


class PullbackConfig(BaseModel):
    zone_inner_atr: float = 0.15               # zone extends this far back through the level
    zone_outer_atr: float = 0.35               # ...and this far beyond it
    max_penetration_atr: float = 0.50          # deeper retest = level failed
    max_wait_bars: int = 12                    # completed 5m candles
    min_extension_atr: float = 0.25            # must move away before a retest counts
    continuation_cancel_atr: float = 3.0       # ran this far without retest -> no chase
    max_entry_extension_atr: float = 0.50      # fill vs confirmation close
    max_entry_distance_atr: float = 1.0        # fill vs breakout level
    min_optional_confirmations: int = 2
    confirm_window_bars: int = 3               # bars after first touch allowed to confirm


class ScoreConfig(BaseModel):
    reject_below: float = 65
    monitor_below: float = 75                  # 65-74 monitor only
    high_quality_from: float = 85
    min_score_to_trade: float = 75
    risk_multiplier_eligible: float = 1.0
    risk_multiplier_high_quality: float = 1.0


class SweepConfig(BaseModel):
    enabled: bool = True                       # detect & log
    trade_enabled: bool = False                # separate strategy; off by default
    min_wick_atr: float = 0.10
    max_wait_bars: int = 3
    levels: list[str] = ["PDH", "PDL", "PWH", "PWL", "CDH", "CDL", "EQH", "EQL"]


class StopConfig(BaseModel):
    sl_buffer_atr: float = 0.10
    min_stop_atr: float = 0.30
    min_stop_pct: float = 0.0                  # cost-aware floor on stop distance (fraction of price)
    max_stop_atr: float = 2.0
    tp_r: list[float] = [1.0, 2.0, 3.0]
    tp_fractions: list[float] = [0.5, 0.3, 0.2]
    breakeven_after_tp1: bool = True
    breakeven_include_costs: bool = True
    trailing_mode: Literal["none", "atr", "swing"] = "atr"
    trailing_atr_mult: float = 1.5
    trailing_after_tp1_only: bool = True
    invalidation_close_atr: float = 0.25       # 5m close this far back through level pre-TP1 => exit
    max_holding_minutes: int = 720

    @model_validator(mode="after")
    def _check(self):
        if len(self.tp_r) != len(self.tp_fractions):
            raise ValueError("tp_r and tp_fractions must have equal length")
        if abs(sum(self.tp_fractions) - 1.0) > 1e-9:
            raise ValueError("tp_fractions must sum to 1")
        return self


class RiskConfig(BaseModel):
    initial_equity: float = 1000.0
    risk_per_trade: float = 0.005
    max_risk_per_trade: float = 0.01
    leverage: float = 3.0
    max_positions: int = 2
    max_entries_per_day: int = 3
    max_consecutive_losses: int = 2
    consecutive_loss_lock: Literal["until_next_day", "manual"] = "until_next_day"
    daily_loss_limit: float = 0.02
    weekly_loss_limit: float = 0.05
    max_drawdown: float = 0.10
    min_net_rr: float = 1.0                    # TP-weighted net R:R after costs
    flatten_on_max_drawdown: bool = True       # risk emergency: close positions on max-DD breach
    allow_opposite_positions: bool = False

    @field_validator("risk_per_trade")
    @classmethod
    def _risk(cls, v):
        if not 0 < v <= 0.01:
            raise ValueError("risk_per_trade must be in (0, 1%]")
        return v

    @model_validator(mode="after")
    def _cap(self):
        if self.risk_per_trade > self.max_risk_per_trade:
            raise ValueError("risk_per_trade exceeds max_risk_per_trade")
        if self.max_risk_per_trade > 0.01:
            raise ValueError("max_risk_per_trade is hard-capped at 1%")
        return self


class CostConfig(BaseModel):
    taker_fee: float = 0.00055
    maker_fee: float = 0.00020
    market_slippage_bps: float = 1.0
    stop_slippage_bps: float = 2.0
    half_spread_bps: float = 0.1
    funding_rate_8h: float = 0.0001            # used when no funding history is available
    tp_as_maker: bool = True


class InstrumentConfig(BaseModel):
    symbol: str = "BTCUSDT"
    category: str = "linear"
    tick_size: float = 0.1
    qty_step: float = 0.001
    min_qty: float = 0.001
    min_notional: float = 5.0
    max_leverage: float = 100.0


class AIConfig(BaseModel):
    mode: Literal["off", "advisory", "filter"] = "off"
    model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    timeout_seconds: float = 90.0
    # what to do when the AI is unavailable / errors / returns invalid output
    failsafe: Literal["reject", "allow", "allow_reduced"] = "allow_reduced"
    failsafe_risk_multiplier: float = 0.5
    min_risk_multiplier: float = 0.25


class DataConfig(BaseModel):
    max_ticker_staleness_s: float = 15.0
    kline_close_grace_s: float = 20.0
    warmup_days: int = 45


class StrategyConfig(BaseModel):
    levels: LevelsConfig = LevelsConfig()
    breakout: BreakoutConfig = BreakoutConfig()
    pullback: PullbackConfig = PullbackConfig()
    score: ScoreConfig = ScoreConfig()
    sweep: SweepConfig = SweepConfig()
    stops: StopConfig = StopConfig()
    risk: RiskConfig = RiskConfig()
    costs: CostConfig = CostConfig()
    instrument: InstrumentConfig = InstrumentConfig()
    ai: AIConfig = AIConfig()
    data: DataConfig = DataConfig()
    swing_left: int = 3
    swing_right: int = 3
    equal_level_tolerance_atr: float = 0.10

    def with_overrides(self, overrides: dict) -> "StrategyConfig":
        """Return a copy with dotted-key overrides, e.g. {"breakout.buffer_atr": 0.2}."""
        data = self.model_dump()
        for key, val in overrides.items():
            node = data
            parts = key.split(".")
            for p in parts[:-1]:
                node = node[p]
            if parts[-1] not in node:
                raise KeyError(f"unknown config key {key}")
            node[parts[-1]] = val
        return StrategyConfig.model_validate(data)


def load_strategy_config(path: str | Path | None = None) -> StrategyConfig:
    path = path or os.environ.get("DBP_CONFIG")
    if path and Path(path).exists():
        with open(path) as f:
            return StrategyConfig.model_validate(yaml.safe_load(f) or {})
    return StrategyConfig()


class RuntimeSettings(BaseModel):
    """Process/runtime settings from environment variables (secrets never in YAML)."""
    mode: Literal["paper"] = "paper"           # live trading is not implemented by design
    database_url: str = Field(default_factory=lambda: os.environ.get("DATABASE_URL", "sqlite:///data/dbpro.sqlite"))
    bybit_rest_url: str = Field(default_factory=lambda: os.environ.get("BYBIT_REST_URL", "https://api.bybit.com"))
    bybit_ws_url: str = Field(default_factory=lambda: os.environ.get("BYBIT_WS_URL", "wss://stream.bybit.com/v5/public/linear"))
    telegram_token: str | None = Field(default_factory=lambda: os.environ.get("TELEGRAM_BOT_TOKEN") or None)
    telegram_chat_id: str | None = Field(default_factory=lambda: os.environ.get("TELEGRAM_CHAT_ID") or None)
    display_tz: str = Field(default_factory=lambda: os.environ.get("DISPLAY_TZ", "UTC"))
    api_host: str = Field(default_factory=lambda: os.environ.get("API_HOST", "0.0.0.0"))
    api_port: int = Field(default_factory=lambda: int(os.environ.get("API_PORT", "8000")))
    log_level: str = Field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO"))
    reports_dir: str = Field(default_factory=lambda: os.environ.get("REPORTS_DIR", "reports"))
    static_dir: str | None = Field(default_factory=lambda: os.environ.get("STATIC_DIR") or None)

    @model_validator(mode="after")
    def _paper_only(self):
        if os.environ.get("TRADING_MODE", "paper").lower() != "paper":
            raise ValueError("Only paper trading is implemented. Live execution requires explicit "
                             "authorization and a separate implementation.")
        return self
