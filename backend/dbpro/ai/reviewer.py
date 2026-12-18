"""Hybrid AI quality filter (Phase 6).

Claude receives only the structured, factual context the engine computed and
returns a schema-constrained decision. The AI can APPROVE, REJECT or
REDUCE_RISK; its risk multiplier is clamped to [min_risk_multiplier, 1]. It
cannot move stops, targets, size up, or bypass any hard limit or data check:
those are enforced by the deterministic engine after this call.

If the AI is unavailable, times out, refuses, or returns anything invalid, the
configured fail-safe policy decides (reject / allow / allow with reduced risk).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from ..config import AIConfig
from ..models import AIDecision, Signal

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are the risk-review layer of a deterministic BTCUSDT perpetual-futures paper-trading system.
The engine has already detected a daily-level breakout, a pullback/retest and a confirmation candle, and has
computed a deterministic setup score. You are a QUALITY FILTER, not a trader.

Rules you must follow:
- Use ONLY the numbers in the provided JSON. Never invent prices, indicators, news, on-chain data or levels.
  If something you would need is missing or inconsistent, list it in data_issues and lean towards REJECT.
- You may APPROVE, REJECT, or REDUCE_RISK. You can never increase risk. risk_multiplier must be between 0 and 1
  (1 = full planned risk). Use REDUCE_RISK when the setup is acceptable but conditions are uncertain.
- You cannot change the entry, stop loss, targets, position size limits or any hard risk rule.
- Judge: market regime; breakout quality; fakeout / liquidity-sweep risk; pullback structure; alignment of
  5m/15m/1h/4h structure; room to the next opposing level; whether the plan's risk/reward is sensible.
- The score is a ranking heuristic, not a win probability. Do not state win probabilities.
- Be concise: each reason one short factual sentence referencing the provided fields."""

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["APPROVE", "REJECT", "REDUCE_RISK"]},
        "risk_multiplier": {"type": "number"},
        "regime": {"type": "string", "enum": ["TRENDING_UP", "TRENDING_DOWN", "RANGING", "VOLATILE", "UNCLEAR"]},
        "breakout_quality": {"type": "string", "enum": ["STRONG", "ADEQUATE", "WEAK"]},
        "fakeout_risk": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
        "pullback_assessment": {"type": "string", "enum": ["CLEAN", "ACCEPTABLE", "POOR"]},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "data_issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["decision", "risk_multiplier", "regime", "breakout_quality", "fakeout_risk",
                 "pullback_assessment", "reasons", "data_issues"],
    "additionalProperties": False,
}


def failsafe_decision(cfg: AIConfig, error: str) -> AIDecision:
    if cfg.failsafe == "reject":
        return AIDecision("REJECT", 0.0, "failsafe", reasons=["AI unavailable: fail-safe policy is reject"], error=error)
    if cfg.failsafe == "allow":
        return AIDecision("APPROVE", 1.0, "failsafe", reasons=["AI unavailable: fail-safe policy is allow"], error=error)
    m = max(0.0, min(1.0, cfg.failsafe_risk_multiplier))
    return AIDecision("REDUCE_RISK", m, "failsafe",
                      reasons=[f"AI unavailable: fail-safe allows with risk x{m}"], error=error)


def validate_decision(raw: dict, cfg: AIConfig) -> AIDecision:
    """Strictly validate the model output; anything off raises ValueError."""
    for k in DECISION_SCHEMA["required"]:
        if k not in raw:
            raise ValueError(f"missing field {k}")
    dec = raw["decision"]
    if dec not in ("APPROVE", "REJECT", "REDUCE_RISK"):
        raise ValueError(f"bad decision {dec}")
    mult = float(raw["risk_multiplier"])
    if not (0.0 <= mult <= 1.0):
        raise ValueError(f"risk_multiplier out of range: {mult}")
    if dec == "REJECT":
        mult = 0.0
    elif dec == "APPROVE":
        mult = 1.0 if mult == 0 else mult
    if dec != "REJECT" and mult < cfg.min_risk_multiplier:
        dec, mult = "REJECT", 0.0
    if raw.get("data_issues"):
        # The AI flagged missing/inconsistent data: never trade on it at full size.
        mult = min(mult, cfg.failsafe_risk_multiplier)
        if dec == "APPROVE":
            dec = "REDUCE_RISK"
    return AIDecision(decision=dec, risk_multiplier=mult, source="claude", regime=raw["regime"],
                      breakout_quality=raw["breakout_quality"], fakeout_risk=raw["fakeout_risk"],
                      pullback_assessment=raw["pullback_assessment"], reasons=list(raw["reasons"])[:8],
                      data_issues=list(raw["data_issues"])[:8])


class AIReviewer:
    def __init__(self, cfg: AIConfig):
        self.cfg = cfg
        self._client = None
        self.last_error: str = ""
        self.calls = 0
        self.failures = 0

    @property
    def enabled(self) -> bool:
        return self.cfg.mode != "off"

    def _get_client(self):
        if self._client is None:
            import anthropic  # imported lazily: optional dependency at runtime
            self._client = anthropic.AsyncAnthropic(timeout=self.cfg.timeout_seconds, max_retries=1)
        return self._client

    def available(self) -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    async def review(self, signal: Signal) -> AIDecision:
        if self.cfg.mode == "off":
            return AIDecision("APPROVE", 1.0, "disabled", reasons=["AI layer disabled"])
        t0 = time.time()
        self.calls += 1
        try:
            if not self.available():
                raise RuntimeError("no Anthropic credentials configured")
            dec = await asyncio.wait_for(self._call(signal), timeout=self.cfg.timeout_seconds + 5)
        except Exception as e:  # any failure -> fail-safe policy
            self.failures += 1
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("AI review failed (%s); applying fail-safe '%s'", self.last_error, self.cfg.failsafe)
            dec = failsafe_decision(self.cfg, self.last_error)
        dec.latency_ms = round((time.time() - t0) * 1000, 1)
        if self.cfg.mode == "advisory" and dec.source == "claude":
            # advisory mode: record the opinion but never block or resize
            dec.reasons.insert(0, f"[advisory] AI suggested {dec.decision} x{dec.risk_multiplier}")
            dec.decision, dec.risk_multiplier = "APPROVE", 1.0
        return dec

    async def _call(self, signal: Signal) -> AIDecision:
        client = self._get_client()
        payload = {"signal_id": signal.id, "strategy": signal.strategy, "direction": signal.direction.value,
                   "score": signal.score, "grade": signal.grade.value, **signal.context}
        resp = await client.beta.messages.create(
            model=self.cfg.model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            output_config={"effort": self.cfg.effort, "format": {"type": "json_schema", "schema": DECISION_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "Review this setup and return your decision as JSON.\n\n"
                                                  + json.dumps(payload, default=str)}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("model refused the request")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError("model output truncated")
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), None)
        if not text:
            raise ValueError("no text block in response")
        return validate_decision(json.loads(text), self.cfg)
