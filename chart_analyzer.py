"""
CHART ANALYZER — real price data from DexScreener
Calculates RSI, SMA, support/resistance from live pair data.
No simulation — all derived from actual on-chain price changes.
"""
import requests, time, math
from typing import Dict, List, Tuple, Optional

DEXSCREENER = "https://api.dexscreener.com"

class ChartAnalyzer:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; EDGE/1.0)"})
        self._cache = {}          # address -> (timestamp, result)
        self._cache_ttl = 60      # seconds

    def _get(self, url, params=None):
        try:
            r = self.session.get(url, params=params, timeout=10)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            print(f"[Chart] {url}: {e}")
            return None

    def analyze_chart(self, token_address: str) -> Dict:
        """
        Full chart analysis using live DexScreener pair data.
        Uses priceChange across m5/h1/h6/h24 + txn counts + liquidity
        to construct real indicators.
        """
        # Cache to avoid hammering API during position monitoring
        cached = self._cache.get(token_address)
        if cached and time.time() - cached[0] < self._cache_ttl:
            return cached[1]

        result = self._do_analysis(token_address)
        self._cache[token_address] = (time.time(), result)
        return result

    def _do_analysis(self, token_address: str) -> Dict:
        print(f"\n[Chart] Analyzing {token_address[:10]}...")

        # Fetch pair data
        data = self._get(f"{DEXSCREENER}/latest/dex/tokens/{token_address}")
        if not data:
            return self._empty("API error")

        pairs = data.get("pairs") or []
        if not pairs:
            return self._empty("No pairs found")

        # Pick highest liquidity pair
        pair = max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))

        price     = float(pair.get("priceUsd") or 0)
        if price == 0:
            return self._empty("No price data")

        pc        = pair.get("priceChange") or {}
        m5        = float(pc.get("m5")  or 0)
        h1        = float(pc.get("h1")  or 0)
        h6        = float(pc.get("h6")  or 0)
        h24       = float(pc.get("h24") or 0)

        liq       = float((pair.get("liquidity") or {}).get("usd") or 0)
        vol_h24   = float((pair.get("volume")    or {}).get("h24") or 0)
        vol_h6    = float((pair.get("volume")    or {}).get("h6")  or 0)
        vol_h1    = float((pair.get("volume")    or {}).get("h1")  or 0)

        txns      = pair.get("txns") or {}
        buys_h1   = int((txns.get("h1") or {}).get("buys",  0) or 0)
        sells_h1  = int((txns.get("h1") or {}).get("sells", 0) or 0)
        buys_h24  = int((txns.get("h24") or {}).get("buys",  0) or 0)
        sells_h24 = int((txns.get("h24") or {}).get("sells", 0) or 0)

        # ── Reconstruct approximate price levels ────────────────────
        # Work backwards from current price using % changes
        price_1h_ago  = price / (1 + h1/100)  if h1  != -100 else price
        price_6h_ago  = price / (1 + h6/100)  if h6  != -100 else price
        price_24h_ago = price / (1 + h24/100) if h24 != -100 else price

        prices = [price_24h_ago, price_6h_ago, price_1h_ago, price]
        support    = min(prices) * 0.98
        resistance = max(prices) * 1.02

        # ── RSI approximation from directional changes ───────────────
        # Use h1/h6/h24/m5 as surrogate gains/losses
        changes = [m5, h1 - m5, h6 - h1, h24 - h6]
        gains  = [c for c in changes if c > 0]
        losses = [abs(c) for c in changes if c < 0]
        avg_gain = sum(gains)  / len(gains)  if gains  else 0
        avg_loss = sum(losses) / len(losses) if losses else 1
        rs  = avg_gain / avg_loss if avg_loss else 999
        rsi = 100 - (100 / (1 + rs))

        # ── Volume trend ─────────────────────────────────────────────
        vol_avg_hourly = vol_h24 / 24 if vol_h24 > 0 else 1
        vol_spike = vol_h1 > vol_avg_hourly * 1.5 if vol_h1 > 0 else False

        # ── Buy/sell pressure ────────────────────────────────────────
        total_h1 = buys_h1 + sells_h1
        buy_ratio_h1 = buys_h1 / total_h1 if total_h1 > 0 else 0.5

        # ── Pattern detection ────────────────────────────────────────
        patterns = []
        if rsi < 35:                                   patterns.append("DIP_BUY")
        if rsi > 65:                                   patterns.append("OVERBOUGHT")
        if abs(m5) < 2 and abs(h1) < 5:               patterns.append("CONSOLIDATION")
        if h1 > 0 and h6 > 0 and m5 > 0:              patterns.append("UPTREND")
        if h24 < 0 and h1 > 0 and m5 > 0:             patterns.append("REVERSAL")
        if vol_spike and m5 > 5:                       patterns.append("BREAKOUT")
        if buy_ratio_h1 > 0.65:                        patterns.append("BUY_PRESSURE")
        if buy_ratio_h1 < 0.35:                        patterns.append("SELL_PRESSURE")
        if price < price_1h_ago * 1.02 and rsi < 45:  patterns.append("NEAR_SUPPORT")

        # ── Re-buy signal score ──────────────────────────────────────
        confidence = 0
        reasons    = []

        if "DIP_BUY"      in patterns: confidence += 25; reasons.append("Oversold dip")
        if "REVERSAL"     in patterns: confidence += 20; reasons.append("Reversal forming")
        if "CONSOLIDATION"in patterns: confidence += 15; reasons.append("Consolidation")
        if "BREAKOUT"     in patterns: confidence += 25; reasons.append("Volume breakout")
        if "UPTREND"      in patterns: confidence += 15; reasons.append("Uptrend")
        if "BUY_PRESSURE" in patterns: confidence += 10; reasons.append("Buy pressure")
        if "NEAR_SUPPORT" in patterns: confidence += 10; reasons.append("Near support")
        if "OVERBOUGHT"   in patterns: confidence -= 20; reasons.append("Overbought")
        if "SELL_PRESSURE"in patterns: confidence -= 15; reasons.append("Sell pressure")

        confidence = max(0, min(100, confidence))
        re_buy     = confidence >= 60

        # ── Entry / stop / target ────────────────────────────────────
        entry_low  = price * 0.99
        entry_high = price * 1.01
        stop_loss  = max(support * 0.96, price * 0.88)
        target     = min(resistance * 1.05, price * 1.30)

        result = {
            "re_buy_signal": re_buy,
            "confidence":    confidence,
            "reason":        " | ".join(reasons) or "No clear signal",
            "patterns":      patterns,
            "support":       support,
            "resistance":    resistance,
            "entry_zone":    {"low": entry_low, "high": entry_high},
            "stop_loss":     stop_loss,
            "target":        target,
            "current_price": price,
            "rsi":           round(rsi, 1),
            "volume_trend":  "SPIKE" if vol_spike else ("INCREASING" if vol_h1 > vol_avg_hourly else "NORMAL"),
            "buy_ratio_h1":  round(buy_ratio_h1 * 100, 1),
            "price_changes": {"m5": m5, "h1": h1, "h6": h6, "h24": h24},
            "liquidity":     liq,
            "volume_h24":    vol_h24,
            "pair_url":      pair.get("url", ""),
        }

        self._print_analysis(result)
        return result

    def _empty(self, reason: str) -> Dict:
        return {
            "re_buy_signal": False, "confidence": 0, "reason": reason,
            "patterns": [], "support": 0, "resistance": 0,
            "entry_zone": {"low": 0, "high": 0}, "stop_loss": 0, "target": 0,
            "current_price": 0, "rsi": 50, "volume_trend": "UNKNOWN",
            "buy_ratio_h1": 50, "price_changes": {}, "liquidity": 0, "volume_h24": 0, "pair_url": "",
        }

    def _print_analysis(self, r: Dict):
        print(f"  Price:   ${r['current_price']:.8f}")
        print(f"  RSI:     {r['rsi']}  |  Vol: {r['volume_trend']}")
        print(f"  Changes: m5={r['price_changes'].get('m5',0):+.1f}%  h1={r['price_changes'].get('h1',0):+.1f}%  h24={r['price_changes'].get('h24',0):+.1f}%")
        print(f"  Patterns:{r['patterns']}")
        status = "✅ RE-BUY" if r['re_buy_signal'] else "❌ NO SIGNAL"
        print(f"  Signal:  {status} ({r['confidence']}%) — {r['reason']}")
