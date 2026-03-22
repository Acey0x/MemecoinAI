"""
DASHBOARD SERVER
===============

Simple server to serve the dashboard HTML and provide WebSocket updates.

Usage:
    python dashboard_server.py

Then open: http://localhost:3000
"""

import asyncio
import json
import time
from datetime import datetime
from http.server import HTTPServer, SimpleHTTPRequestHandler
import threading
import websockets

# Import our components
from signal_aggregator import SignalAggregator, AggregatedSignal
from telegram_notifier import get_notifier
from bot_controller import get_controller

# ============================================
# HTTP SERVER (serves dashboard.html)
# ============================================

class DashboardHTTPHandler(SimpleHTTPRequestHandler):
    """Serve dashboard files"""
    
    def end_headers(self):
        # Enable CORS
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        super().end_headers()
    
    def log_message(self, format, *args):
        # Suppress HTTP logs
        pass

def get_http_response(path):
    """Serve static files for HTTP requests on the WS port."""
    import os, mimetypes
    if path in ('/', ''):
        path = '/dashboard.html'
    # Strip leading slash, resolve to local file
    filename = path.lstrip('/')
    if os.path.isfile(filename):
        mime, _ = mimetypes.guess_type(filename)
        mime = mime or 'text/plain'
        with open(filename, 'rb') as f:
            body = f.read()
        return body, mime
    return None, None

# ============================================
# WEBSOCKET SERVER (real-time updates)
# ============================================

class WebSocketServer:
    """WebSocket server for dashboard updates"""
    
    def __init__(self, aggregator):
        self.aggregator = aggregator
        self.clients = set()
    
    async def register(self, websocket):
        """Register new client"""
        self.clients.add(websocket)
        print(f"✅ Client connected (total: {len(self.clients)})")
        
        # Send initial data
        await self.send_initial_data(websocket)
    
    async def unregister(self, websocket):
        """Unregister client"""
        self.clients.discard(websocket)
        print(f"❌ Client disconnected (total: {len(self.clients)})")
    
    async def send_initial_data(self, websocket):
        """Send initial state to new client"""
        
        # Send current niche
        if self.aggregator.current_niche:
            await websocket.send(json.dumps({
                'type': 'niche_update',
                'payload': self.aggregator.current_niche.niche
            }))
        
        # Send recent signals
        for signal in self.aggregator.signal_history[-10:]:
            await websocket.send(json.dumps({
                'type': 'signal',
                'payload': self._signal_to_dict(signal)
            }, default=str))
    
    async def broadcast(self, message_type, payload):
        """Broadcast message to all clients"""
        if self.clients:
            message = json.dumps({
                'type': message_type,
                'payload': payload
            }, default=str)
            
            await asyncio.gather(
                *[client.send(message) for client in self.clients],
                return_exceptions=True
            )
    
    async def handler(self, websocket, path):
        """Handle WebSocket connection"""
        await self.register(websocket)
        try:
            async for message in websocket:
                # Handle client messages if needed
                data = json.loads(message)
                msg_type = data.get('type')
                ctrl = get_controller()
                if msg_type == 'ping':
                    await websocket.send(json.dumps({'type': 'pong'}))
                elif msg_type == 'pause':
                    ctrl.pause()
                    await self.broadcast('bot_status', ctrl.snapshot())
                elif msg_type == 'resume':
                    ctrl.resume()
                    await self.broadcast('bot_status', ctrl.snapshot())
                elif msg_type == 'close_all':
                    ctrl.trigger_close_all()
                    await self.broadcast('bot_status', ctrl.snapshot())
                elif msg_type == 'update_config':
                    ctrl.update_config(data.get('payload', {}))
                    await self.broadcast('bot_status', ctrl.snapshot())
                elif msg_type == 'get_status':
                    await websocket.send(json.dumps({'type': 'bot_status', 'payload': ctrl.snapshot()}))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            await self.unregister(websocket)
    
    def _signal_to_dict(self, signal: AggregatedSignal) -> dict:
        """Convert signal to dict for JSON"""
        return {
            'symbol': signal.token_symbol,
            'address': signal.token_address,
            'confidence': signal.total_confidence,
            'decision': signal.decision,
            'reason': signal.reason,
            'spike': signal.spike_pct,
            'price': signal.price,
            'liquidity': signal.liquidity,
            'twitterMentions': signal.twitter_mentions,
            'niche': signal.niche,
            'scores': {
                'momentum': signal.momentum_score,
                'twitter': signal.twitter_score,
                'liquidity': signal.liquidity_score,
                'vamp': signal.vamp_score,
                'niche': signal.niche_score
            }
        }

# ============================================
# MAIN MONITORING LOOP
# ============================================

async def monitoring_loop(aggregator, ws_server, tg=None, ctrl=None):
    """Main loop that generates signals and broadcasts updates"""
    
    print("\n🚀 Starting monitoring loop...")
    
    while True:
        try:
            # Update hot niche every 30 minutes
            if not aggregator.current_niche or time.time() % 1800 < 60:
                aggregator.update_niche()
                await ws_server.broadcast('niche_update', aggregator.current_niche.niche)
            
            # Fetch real trending tokens from DexScreener
            from crypto_scanner import CryptoDataClient
            client = CryptoDataClient()
            trending = client.get_trending_tokens(
                min_volume_24h=5000,
                min_liquidity=20000,
                min_spike_5m=5.0,   # only tokens moving 5%+ in 5 min
                limit=20,
            )
            
            # Respect pause/circuit-breaker
            if ctrl and (ctrl.state.paused or ctrl.state.circuit_broken):
                print('[CTRL] Paused — skipping scan')
                await asyncio.sleep(60)
                continue
            
            for token_data in trending[:5]:  # Check top 5 trending
                # Check 5min price change for spikes
                spike_pct = float(token_data.get('priceChange', {}).get('m5', 0))
                
                if spike_pct >= 10:  # 10%+ in 5 min = significant move
                    # Process this token
                    contract = token_data.get('baseToken', {}).get('address', '')
                    symbol = token_data.get('baseToken', {}).get('symbol', 'Unknown')
                    
                    # Broadcast spike detection
                    await ws_server.broadcast('spike', {
                        'symbol': symbol,
                        'spike': spike_pct,
                        'timestamp': datetime.now().isoformat()
                    })
                    
                    # Process through aggregator
                    spike_data = {
                        'symbol': symbol,
                        'address': contract,
                        'spike_pct': spike_pct,
                        'price': float(token_data.get('priceUsd', 0)),
                        'liquidity': float(token_data.get('liquidity', {}).get('usd', 0)),
                        'niche': aggregator.twitter_analyzer.detect_niche(symbol) or 'Unknown'
                    }
                    
                    # Generate aggregated signal
                    signal = aggregator.process_token(contract, spike_data)
                    
                    # Broadcast signal to dashboard
                    if signal:
                        await ws_server.broadcast('signal', ws_server._signal_to_dict(signal))
                        # Telegram — notify_buy_signal handles dedup/cooldown internally
                        if tg:
                            tg.notify_buy_signal(signal)
                        
                        # Broadcast evaluation result
                        await ws_server.broadcast('evaluation', {
                            'symbol': signal.token_symbol,
                            'decision': signal.decision,
                            'confidence': signal.total_confidence
                        })
                    
                    # Broadcast performance update
                    stats = aggregator.get_win_rate_stats()
                    await ws_server.broadcast('performance', stats)
            
            # Get Twitter trends and broadcast
            trends = aggregator.twitter_analyzer.get_trending_hashtags(10)
            await ws_server.broadcast('twitter_trend', [
                {
                    'hashtag': t.hashtag,
                    'mentions': t.mentions,
                    'sentiment': t.sentiment
                } for t in trends
            ])
            
            # Broadcast bot status
            if ctrl:
                await ws_server.broadcast('bot_status', ctrl.snapshot())
            # Hourly summary + wait
            if tg:
                tg.maybe_send_summary()
            await asyncio.sleep(60)  # Scan every 60 seconds
            
        except Exception as e:
            print(f"Error in monitoring loop: {e}")
            await asyncio.sleep(10)

# ============================================
# MAIN
# ============================================

async def main():
    """Start all servers"""
    
    print("="*60)
    print("CRYPTO SCANNER DASHBOARD SERVER")
    print("="*60)
    print()
    
    # HTTP is served on the same port via process_request (no separate thread needed)
    
    # Create signal aggregator
    aggregator = SignalAggregator()
    aggregator.update_niche()
    
    # Telegram
    tg = get_notifier()
    tg.send_startup()
    
    # Bot controller
    ctrl = get_controller()
    
    # Create WebSocket server
    ws_server = WebSocketServer(aggregator)
    
    
    print()
    print("✅ System ready!")
    
    print()
    print("Press Ctrl+C to stop")
    print("="*60)
    print()
    
    # Start WebSocket server and monitoring loop
    import os
    port = int(os.environ.get('PORT', 8000))
    host = '0.0.0.0'

    async def process_request(connection, request):
        """Handle HTTP requests on the WS port. websockets 12+ API.
        request.path -> str, request.headers -> Headers
        Return None to let websockets handle the WS upgrade.
        """
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        if request.headers.get('Upgrade', '').lower() == 'websocket':
            return None

        body, mime = get_http_response(request.path)
        if body is not None:
            headers = Headers([
                ('Content-Type', mime),
                ('Content-Length', str(len(body))),
                ('Cache-Control', 'no-cache'),
                ('Access-Control-Allow-Origin', '*'),
            ])
            return Response(200, 'OK', headers, body)

        headers = Headers([('Content-Type', 'text/plain'), ('Content-Length', '9')])
        return Response(404, 'Not Found', headers, b'Not found')

    print(f"🚀 EDGE running on port {port}")
    print(f"📊 Dashboard: https://your-service.railway.app/dashboard.html")
    print(f"🔌 WebSocket: wss://your-service.railway.app/")
    async with websockets.serve(ws_server.handler, host, port, process_request=process_request):
        await monitoring_loop(aggregator, ws_server, tg, ctrl)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n👋 Shutting down...")
