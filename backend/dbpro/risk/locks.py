"""Hard risk limits and locks (Phase 10).

When a lock is active: no new entries; market data keeps flowing and open
positions keep being managed. Locks are persisted and logged. Risk per trade is
a fixed fraction of *current* equity: it is never increased after losses
(no martingale, no averaging, no revenge trading).

A trade counts as a loss when it closes below -0.1R and as a win above +0.1R;
scratch trades (e.g. break-even stops) leave the consecutive-loss counter unchanged.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..config import RiskConfig
from ..core.candles import bucket_start


@dataclass
class RiskState:
    balance: float
    peak_equity: float
    day_key: int = 0
    day_start_equity: float = 0.0
    week_key: int = 0
    week_start_equity: float = 0.0
    entries_today: int = 0
    consecutive_losses: int = 0
    locks: dict[str, dict] = field(default_factory=dict)
    seen_signals: deque = field(default_factory=lambda: deque(maxlen=5000))
    last_equity: float = 0.0
    max_drawdown_seen: float = 0.0


class RiskManager:
    def __init__(self, cfg: RiskConfig, state: RiskState | None = None):
        self.cfg = cfg
        self.s = state or RiskState(balance=cfg.initial_equity, peak_equity=cfg.initial_equity,
                                    day_start_equity=cfg.initial_equity, week_start_equity=cfg.initial_equity,
                                    last_equity=cfg.initial_equity)
        self.events: list[dict] = []    # lock/unlock log, drained by the caller

    # ------------------------------------------------------------------ locks
    def _lock(self, name: str, ts: int, reason: str, until: str) -> None:
        if name not in self.s.locks:
            self.s.locks[name] = {"since": ts, "reason": reason, "until": until}
            self.events.append({"type": "lock", "name": name, "ts": ts, "reason": reason, "until": until})

    def unlock(self, name: str, ts: int, why: str = "manual") -> bool:
        if self.s.locks.pop(name, None) is not None:
            self.events.append({"type": "unlock", "name": name, "ts": ts, "reason": why})
            return True
        return False

    @property
    def locked(self) -> bool:
        return bool(self.s.locks)

    def roll(self, ts: int, equity: float) -> None:
        d, w = bucket_start(ts, "1d"), bucket_start(ts, "1w")
        if d != self.s.day_key:
            self.s.day_key, self.s.day_start_equity, self.s.entries_today = d, equity, 0
            for name, lk in list(self.s.locks.items()):
                if lk["until"] == "next_day":
                    self.unlock(name, ts, "new UTC day")
        if w != self.s.week_key:
            self.s.week_key, self.s.week_start_equity = w, equity
            for name, lk in list(self.s.locks.items()):
                if lk["until"] == "next_week":
                    self.unlock(name, ts, "new UTC week")

    def mark_to_market(self, ts: int, equity: float) -> list[str]:
        """Check equity-based limits (includes unrealized PnL). Returns newly triggered lock names."""
        before = set(self.s.locks)
        self.s.last_equity = equity
        self.s.peak_equity = max(self.s.peak_equity, equity)
        dd = (self.s.peak_equity - equity) / self.s.peak_equity if self.s.peak_equity > 0 else 0.0
        self.s.max_drawdown_seen = max(self.s.max_drawdown_seen, dd)
        if dd >= self.cfg.max_drawdown:
            self._lock("MAX_DRAWDOWN", ts, f"drawdown {dd:.2%} >= {self.cfg.max_drawdown:.0%}", "manual")
        if self.s.day_start_equity > 0:
            dl = (self.s.day_start_equity - equity) / self.s.day_start_equity
            if dl >= self.cfg.daily_loss_limit:
                self._lock("DAILY_LOSS", ts, f"daily loss {dl:.2%} >= {self.cfg.daily_loss_limit:.0%}", "next_day")
        if self.s.week_start_equity > 0:
            wl = (self.s.week_start_equity - equity) / self.s.week_start_equity
            if wl >= self.cfg.weekly_loss_limit:
                self._lock("WEEKLY_LOSS", ts, f"weekly loss {wl:.2%} >= {self.cfg.weekly_loss_limit:.0%}", "next_week")
        return [n for n in self.s.locks if n not in before]

    # ------------------------------------------------------------------ entries
    def check_entry(self, signal_id: str, direction: str, open_positions: list, ts: int) -> list[str]:
        reasons = [f"LOCK:{n}" for n in self.s.locks]
        if signal_id in self.s.seen_signals:
            reasons.append("DUPLICATE_SIGNAL")
        if len(open_positions) >= self.cfg.max_positions:
            reasons.append("MAX_POSITIONS")
        if self.s.entries_today >= self.cfg.max_entries_per_day:
            reasons.append("MAX_ENTRIES_PER_DAY")
        if any(p.direction.value != direction for p in open_positions):
            reasons.append("OPPOSITE_POSITION_OPEN")
        return reasons

    def on_entry(self, signal_id: str, ts: int) -> None:
        self.s.entries_today += 1
        self.s.seen_signals.append(signal_id)

    def mark_seen(self, signal_id: str) -> None:
        if signal_id not in self.s.seen_signals:
            self.s.seen_signals.append(signal_id)

    def on_close(self, net_pnl: float, r_multiple: float, ts: int) -> None:
        self.s.balance += net_pnl
        if r_multiple < -0.1:
            self.s.consecutive_losses += 1
        elif r_multiple > 0.1:
            self.s.consecutive_losses = 0
        if self.s.consecutive_losses >= self.cfg.max_consecutive_losses:
            until = "next_day" if self.cfg.consecutive_loss_lock == "until_next_day" else "manual"
            self._lock("CONSECUTIVE_LOSSES", ts, f"{self.s.consecutive_losses} consecutive losses", until)
            if until == "next_day":
                self.s.consecutive_losses = 0   # counter restarts after the cool-down

    def data_failure(self, ts: int, reason: str) -> None:
        self._lock("DATA_FAILURE", ts, reason, "data_recovered")

    def data_recovered(self, ts: int) -> None:
        self.unlock("DATA_FAILURE", ts, "data recovered")

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        d = dict(self.s.__dict__)
        d["seen_signals"] = list(self.s.seen_signals)
        return d

    @classmethod
    def from_dict(cls, cfg: RiskConfig, d: dict) -> "RiskManager":
        d = dict(d)
        d["seen_signals"] = deque(d.get("seen_signals", []), maxlen=5000)
        return cls(cfg, RiskState(**d))

    def status(self) -> dict:
        s = self.s
        return {
            "balance": s.balance, "equity": s.last_equity, "peak_equity": s.peak_equity,
            "drawdown": (s.peak_equity - s.last_equity) / s.peak_equity if s.peak_equity else 0.0,
            "max_drawdown_seen": s.max_drawdown_seen,
            "day_pnl": s.last_equity - s.day_start_equity, "week_pnl": s.last_equity - s.week_start_equity,
            "day_pnl_pct": (s.last_equity - s.day_start_equity) / s.day_start_equity if s.day_start_equity else 0,
            "week_pnl_pct": (s.last_equity - s.week_start_equity) / s.week_start_equity if s.week_start_equity else 0,
            "entries_today": s.entries_today, "consecutive_losses": s.consecutive_losses,
            "locks": s.locks, "limits": self.cfg.model_dump(),
        }


