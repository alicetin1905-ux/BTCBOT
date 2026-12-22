"""Telegram alerts (optional). Messages are queued and sent by a background task so
a slow or failing Telegram API can never block trading logic."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)


def fmt_ts(ts_ms: int | None, tz: str) -> str:
    if not ts_ms:
        return "-"
    d = dt.datetime.fromtimestamp(ts_ms / 1000, tz=dt.timezone.utc)
    try:
        local = d.astimezone(ZoneInfo(tz))
    except Exception:
        local = d
    return f"{local:%Y-%m-%d %H:%M} {local.tzname()} ({d:%H:%M} UTC)"


class Telegram:
    def __init__(self, token: str | None, chat_id: str | None, display_tz: str = "UTC"):
        self.token, self.chat_id, self.tz = token, chat_id, display_tz
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self.sent = self.failed = 0

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(self, text: str) -> None:
        if not self.enabled:
            return
        try:
            self.queue.put_nowait(text[:4000])
        except asyncio.QueueFull:
            log.warning("telegram queue full; dropping message")

    async def run(self) -> None:
        if not self.enabled:
            return
        async with httpx.AsyncClient(timeout=10) as client:
            while True:
                text = await self.queue.get()
                for attempt in range(3):
                    try:
                        r = await client.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                                              json={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                                                    "disable_web_page_preview": True})
                        if r.status_code == 429:
                            await asyncio.sleep(float(r.json().get("parameters", {}).get("retry_after", 5)))
                            continue
                        r.raise_for_status()
                        self.sent += 1
                        break
                    except Exception as e:
                        log.warning("telegram send failed: %s", e)
                        await asyncio.sleep(2 ** attempt)
                else:
                    self.failed += 1
                await asyncio.sleep(1.1)   # stay well under Telegram rate limits

    # ------------------------------------------------------------------ formatting
    def on_event(self, kind: str, p: dict) -> None:
        if kind == "trade_open":
            t = p
            self.send(f"🟢 <b>PAPER {t['direction']}</b> BTCUSDT @ {t['entry_price']:.1f}\n"
                      f"SL {t['stop']:.1f} | TP {' / '.join(f'{x['price']:.1f}' for x in t['targets'])}\n"
                      f"Qty {t['qty']} | Risk ${t['risk_amount']:.2f} | Lev {t['leverage']}x | Score {t['score']}\n"
                      f"AI: {t['ai'].get('decision')} ({t['ai'].get('source')})\n{fmt_ts(t['entry_ts'], self.tz)}")
        elif kind == "trade_close":
            t = p
            icon = "✅" if t["net_pnl"] > 0 else "🔴"
            self.send(f"{icon} <b>CLOSED {t['direction']}</b> {t['exit_reason']}\n"
                      f"Net PnL ${t['net_pnl']:.2f} ({t['r_multiple']:+.2f}R) | fees ${t['fees']:.2f}\n"
                      f"{fmt_ts(t['exit_ts'], self.tz)}")
        elif kind == "lock":
            self.send(f"⛔ <b>RISK LOCK</b> {p['name']}: {p['reason']} (until {p['until']})\n"
                      f"New entries disabled; open positions still managed.\n{fmt_ts(p['ts'], self.tz)}")
        elif kind == "unlock":
            self.send(f"🔓 Lock {p['name']} released: {p['reason']}")
        elif kind == "fill" and str(p.get("kind", "")).startswith("TP"):
            self.send(f"🎯 {p['kind']} filled @ {p['price']:.1f} qty {p['qty']}")
        elif kind == "system":
            self.send(f"⚙️ {p.get('message')}")
