"""
EDGE DASHBOARD SERVER
Single-port HTTP + WebSocket on $PORT (Railway).
Serves dashboard.html and streams real signals over WebSocket.
No simulation anywhere.
"""
import asyncio, json, os, time, threading, mimetypes
from datetime import datetime
import websockets
from signal_aggregator import SignalAggregator
from telegram_notifier import get_notifier
from bot_controller import get_controller
from crypto_scanner import CryptoDataClient

# ─────────────────────────────────────────────────────────────────────
# HTTP file serving
# ─────────────────────────────────────────────────────────────────────

def serve_file(path: str):
    if path in ("/", ""):
        path = "/dashboard.html"
    fname = path.lstrip("/")
    if os.path.isfile(fname):
        mime, _ = mimetypes.guess_type(fname)
        with open(fname, "rb") as f:
            return f.read(), mime or "text/plain"
    return None, None

# ─────────────────────────────────────────────────────────────────────
# WebSocket server
# ─────────────────────────────────────────────────────────────────────

class WSServer:
    def __init__(self, agg: SignalAggregator, ctrl, tg):
        self.agg     = agg
        self.ctrl    = ctrl
        self.tg      = tg
        self.clients = set()

    async def handler(self, ws):
        self.clients.add(ws)
        print(f"[WS] Client connected ({len(self.clients)} total)")
        # Send current bot status immediately
        await self._send(ws, "bot_status", self.ctrl.snapshot())
        try:
            async for raw in ws:
                await self._handle_msg(ws, raw)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.discard(ws)
            print(f"[WS] Client disconnected ({len(self.clients)} total)")

    async def _handle_msg(self, ws, raw: str):
        try:
            msg = json.loads(raw)
        except Exception:
            return
        t = msg.get("type")
        p = msg.get("payload", {})

        if   t == "ping":          await self._send(ws, "pong", {})
        elif t == "get_status":    await self._send(ws, "bot_status", self.ctrl.snapshot())
        elif t == "pause":         self.ctrl.pause();                 await self.broadcast("bot_status", self.ctrl.snapshot())
        elif t == "resume":        self.ctrl.resume();                await self.broadcast("bot_status", self.ctrl.snapshot())
        elif t == "close_all":     self.ctrl.trigger_close_all();     await self.broadcast("bot_status", self.ctrl.snapshot())
        elif t == "update_config": self.ctrl.update_config(p);        await self.broadcast("bot_status", self.ctrl.snapshot())

    async def broadcast(self, msg_type: str, payload):
        if not self.clients:
            return
        data = json.dumps({"type": msg_type, "payload": payload}, default=str)
        dead = set()
        for ws in self.clients:
            try:
                await ws.send(data)
            except Exception:
                dead.add(ws)
        self.clients -= dead

    async def _send(self, ws, msg_type: str, payload):
        try:
            await ws.send(json.dumps({"type": msg_type, "payload": payload}, default=str))
        except Exception:
            pass

# ─────────────────────────────────────────────────────────────────────
# Monitoring loop — real DexScreener scanning
# ─────────────────────────────────────────────────────────────────────

async def monitoring_loop(agg: SignalAggregator, srv: WSServer, tg, ctrl):
    dex          = CryptoDataClient()
    seen:  dict  = {}          # address -> last processed time
    cooldown     = 300         # don't re-process same token within 5 min
    scan_interval= 60          # seconds between scans
    summary_due  = time.time() + 3600

    print("\n[EDGE] Monitoring loop started — scanning DexScreener every 60s")

    while True:
        try:
            if ctrl.state.paused or ctrl.state.circuit_broken:
                print("[EDGE] Paused — skipping scan")
                await asyncio.sleep(scan_interval)
                continue

            print(f"\n[SCAN] {datetime.now().strftime('%H:%M:%S')} — fetching trending tokens...")
            pairs = dex.get_trending_tokens(
                min_liq=20_000, min_vol=5_000, min_m5_change=8.0, limit=20
            )
            print(f"[SCAN] Got {len(pairs)} pairs above threshold")

            now = time.time()
            for pair in pairs:
                addr = ((pair.get("baseToken") or {}).get("address") or "").lower()
                if not addr:
                    continue
                if now - seen.get(addr, 0) < cooldown:
                    continue
                seen[addr] = now

                # Broadcast spike detected
                sym   = (pair.get("baseToken") or {}).get("symbol", "???")
                m5    = float((pair.get("priceChange") or {}).get("m5") or 0)
                await srv.broadcast("spike", {"symbol": sym, "spike": m5, "ts": datetime.now().isoformat()})

                # Full signal processing
                signal = agg.process_pair(pair)
                if signal:
                    sd = agg.signal_to_dict(signal)
                    await srv.broadcast("signal", sd)

                    if signal.decision in ("BUY", "WATCHLIST"):
                        tg.notify_buy_signal(signal)

                    # Update bot status
                    await srv.broadcast("bot_status", ctrl.snapshot())

                # Small delay between tokens to respect DexScreener rate limits
                await asyncio.sleep(0.5)

            # Hourly scan summary
            if time.time() >= summary_due:
                tg.maybe_send_summary()
                summary_due = time.time() + 3600

            await asyncio.sleep(scan_interval)

        except Exception as e:
            print(f"[EDGE] Loop error: {e}")
            await asyncio.sleep(15)

# ─────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────

async def main():
    print("=" * 60)
    print("EDGE — Enhanced Detection & Grading Engine")
    print("=" * 60)

    agg  = SignalAggregator()
    ctrl = get_controller()
    tg   = get_notifier()
    srv  = WSServer(agg, ctrl, tg)

    tg.send_startup()

    port = int(os.environ.get("PORT", 8000))
    host = "0.0.0.0"

    async def process_request(connection, request):
        from websockets.datastructures import Headers
        from websockets.http11 import Response
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return None
        body, mime = serve_file(request.path)
        if body:
            headers = Headers([
                ("Content-Type",   mime),
                ("Content-Length", str(len(body))),
                ("Cache-Control",  "no-cache"),
                ("Access-Control-Allow-Origin", "*"),
            ])
            return Response(200, "OK", headers, body)
        headers = Headers([("Content-Type", "text/plain"), ("Content-Length", "9")])
        return Response(404, "Not Found", headers, b"Not found")

    print(f"[EDGE] Running on port {port}")
    print(f"[EDGE] Dashboard: https://your-service.railway.app/dashboard.html")

    async with websockets.serve(srv.handler, host, port, process_request=process_request):
        await monitoring_loop(agg, srv, tg, ctrl)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nShutting down...")
