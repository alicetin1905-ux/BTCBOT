"""A local mock of the Bybit V5 public REST + WebSocket API for integration testing.

It replays real historical 1m candles from the parquet store, shifted so that the
most recent replayed candle closes at the current wall-clock minute, and streams
ticker / partial kline / confirmed kline / orderbook / liquidation messages in
the exact V5 message shapes. Used because the real API is geo-blocked from the
CI/build environment.

  python tests/mock_bybit.py --data-dir ../data --port 8765
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dbpro.data.archive import KlineStore  # noqa: E402

MIN = 60_000


def build_app(data_dir: str, source_end: str = "2024-11-20", drop_ws_after: float | None = None) -> FastAPI:
    store = KlineStore(data_dir)
    end = dt.datetime.fromisoformat(source_end).replace(tzinfo=dt.timezone.utc)
    df = store.load(end - dt.timedelta(days=60), end)
    rows = df[["ts", "open", "high", "low", "close", "volume"]].to_numpy().tolist()
    now_min = (int(time.time() * 1000) // MIN) * MIN
    shift = now_min - int(rows[-1][0]) - MIN          # last historical bar ends at the current minute
    hist = {int(r[0]) + shift: r[1:] for r in rows}
    # future bars to stream live: reuse the tail of history (continuing price path)
    app = FastAPI()
    state = {"start": time.time(), "drops": 0}

    def bar_at(ts: int):
        if ts in hist:
            return hist[ts]
        # beyond history: replay the earliest bars again, scaled to continue from the last close
        keys = sorted(hist)
        base = hist[keys[(ts - keys[0]) // MIN % len(keys)]]
        last_close = hist[keys[-1]][3]
        f = last_close / hist[keys[0]][0]
        return [base[0] * f, base[1] * f, base[2] * f, base[3] * f, base[4]]

    def ok(result):
        return {"retCode": 0, "retMsg": "OK", "result": result, "time": int(time.time() * 1000)}

    @app.get("/v5/market/time")
    def mtime():
        return ok({"timeSecond": str(int(time.time())), "timeNano": str(time.time_ns())})

    @app.get("/v5/market/instruments-info")
    def instruments(category: str, symbol: str):
        return ok({"category": category, "list": [{
            "symbol": symbol, "contractType": "LinearPerpetual", "status": "Trading", "settleCoin": "USDT",
            "priceFilter": {"tickSize": "0.10"}, "leverageFilter": {"maxLeverage": "100.00"},
            "lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001", "minNotionalValue": "5"}}]})

    @app.get("/v5/market/kline")
    def kline(category: str, symbol: str, interval: str, start: int, end: int, limit: int = 200):
        now_open = (int(time.time() * 1000) // MIN) * MIN
        out = []
        t = (min(end, now_open) // MIN) * MIN
        while t >= start and len(out) < limit:
            b = bar_at(t)
            out.append([str(t), *(f"{x:.1f}" for x in b[:4]), f"{b[4]:.3f}", "0"])
            t -= MIN
        return ok({"category": category, "symbol": symbol, "list": out})

    @app.get("/v5/market/tickers")
    def tickers(category: str, symbol: str):
        b = bar_at((int(time.time() * 1000) // MIN) * MIN - MIN)
        return ok({"list": [{"symbol": symbol, "lastPrice": str(b[3]), "bid1Price": str(b[3] - 0.1),
                             "ask1Price": str(b[3]), "markPrice": str(b[3]), "fundingRate": "0.0001"}]})

    @app.websocket("/v5/public/linear")
    async def ws(sock: WebSocket):
        await sock.accept()
        sub = json.loads(await sock.receive_text())
        await sock.send_text(json.dumps({"success": True, "ret_msg": "", "op": "subscribe", "conn_id": "mock"}))
        sym = sub["args"][0].split(".")[-1]
        sent_ticker = False
        last_confirmed = (int(time.time() * 1000) // MIN) * MIN - MIN
        t_conn = time.time()

        async def reader():
            while True:
                m = json.loads(await sock.receive_text())
                if m.get("op") == "ping":
                    await sock.send_text(json.dumps({"success": True, "ret_msg": "pong", "op": "ping"}))
        rt = asyncio.create_task(reader())
        try:
            while True:
                if drop_ws_after and time.time() - t_conn > drop_ws_after and state["drops"] == 0:
                    state["drops"] += 1
                    await sock.close()
                    return
                now = int(time.time() * 1000)
                cur = (now // MIN) * MIN
                frac = (now - cur) / MIN
                b = bar_at(cur)
                price = b[0] + (b[3] - b[0]) * frac
                # confirm every finished minute
                while last_confirmed + MIN < cur:
                    last_confirmed += MIN
                    cb = bar_at(last_confirmed)
                    await sock.send_text(json.dumps({"topic": f"kline.1.{sym}", "type": "snapshot", "ts": now, "data": [{
                        "start": last_confirmed, "end": last_confirmed + MIN - 1, "interval": "1",
                        "open": f"{cb[0]:.1f}", "high": f"{cb[1]:.1f}", "low": f"{cb[2]:.1f}", "close": f"{cb[3]:.1f}",
                        "volume": f"{cb[4]:.3f}", "turnover": "0", "confirm": True, "timestamp": now}]}))
                await sock.send_text(json.dumps({"topic": f"kline.1.{sym}", "type": "snapshot", "ts": now, "data": [{
                    "start": cur, "end": cur + MIN - 1, "interval": "1", "open": f"{b[0]:.1f}",
                    "high": f"{max(b[0], price):.1f}", "low": f"{min(b[0], price):.1f}", "close": f"{price:.1f}",
                    "volume": f"{b[4] * frac:.3f}", "turnover": "0", "confirm": False, "timestamp": now}]}))
                tick = {"symbol": sym, "lastPrice": f"{price:.1f}", "bid1Price": f"{price - 0.1:.1f}",
                        "ask1Price": f"{price:.1f}", "markPrice": f"{price:.1f}", "fundingRate": "0.0001"}
                await sock.send_text(json.dumps({"topic": f"tickers.{sym}", "type": "delta" if sent_ticker else "snapshot",
                                                 "ts": now, "data": tick}))
                sent_ticker = True
                await sock.send_text(json.dumps({"topic": f"orderbook.50.{sym}", "type": "snapshot", "ts": now, "data": {
                    "s": sym, "b": [[f"{price - 0.1 * i:.1f}", "1.5"] for i in range(1, 6)],
                    "a": [[f"{price + 0.1 * i:.1f}", "1.0"] for i in range(5)], "u": now, "seq": now}}))
                await asyncio.sleep(1.0)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            rt.cancel()

    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--drop-ws-after", type=float, default=None, help="close the first WS connection after N s")
    a = ap.parse_args()
    uvicorn.run(build_app(a.data_dir, drop_ws_after=a.drop_ws_after), host="127.0.0.1", port=a.port,
                log_level="warning")
