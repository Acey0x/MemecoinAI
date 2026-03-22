"""
CHART ANALYZER
Real indicators from live DexScreener pair data. No simulation.
"""
import time
from typing import Dict
from crypto_scanner import CryptoDataClient

class ChartAnalyzer:
    def __init__(self):
        self.client = CryptoDataClient()
        self._cache: Dict[str, tuple] = {}
        self._ttl = 60  # seconds

    def analyze_chart(self, token_address: str) -> Dict:
        now = time.time()
        if token_address in self._cache:
            ts, result = self._cache[token_address]
            if now - ts < self._ttl:
                return result
        result = self._analyze(token_address)
        self._cache[token_address] = (now, result)
        return result

    def _analyze(self, address: str) -> Dict:
        pair = self.client.get_token_pair(address)
        if not pair:
            return self._empty("No pair data")

        from crypto_scanner import CryptoDataClient as CDC
        sd = CDC.pair_to_signal_data(pair)

        price  = sd["price"]
        m5     = sd["spike_pct"]
        h1     = sd["h1_pct"]
        h6     = sd["h6_pct"]
        h24    = sd["h24_pct"]
        vol_h1 = sd["vol_h1"]
        vol_h24= sd["vol_h24"]
        buys   = sd["buys_h1"]
        sells  = sd["sells_h1"]

        if price == 0:
            return self._empty("Zero price")

        # Reconstruct price levels
        p_1h  = price / (1 + h1/100)  if h1  > -100 else price
        p_6h  = price / (1 + h6/100)  if h6  > -100 else price
        p_24h = price / (1 + h24/100) if h24 > -100 else price

        support    = min(price, p_1h, p_6h, p_24h) * 0.97
        resistance = max(price, p_1h, p_6h, p_24h) * 1.03

        # RSI proxy from directional changes
        changes = [m5, h1 - m5, h6 - h1, h24 - h6]
        gains  = [c for c in changes if c > 0] or [0]
        losses = [abs(c) for c in changes if c < 0] or [0.001]
        rs  = (sum(gains)/len(gains)) / (sum(losses)/len(losses))
        rsi = round(100 - (100 / (1 + rs)), 1)

        # Buy pressure
        total_h1  = buys + sells
        buy_ratio = buys / total_h1 if total_h1 > 0 else 0.5

        # Volume spike
        avg_hourly = (vol_h24 / 24) if vol_h24 > 0 else 1
        vol_spike  = vol_h1 > avg_hourly * 1.5

        # Patterns from real data
        patterns = []
        if rsi < 35:                               patterns.append("DIP_BUY")
        if rsi > 70:                               patterns.append("OVERBOUGHT")
        if abs(m5) < 2 and abs(h1) < 5:           patterns.append("CONSOLIDATION")
        if m5 > 0 and h1 > 0 and h6 > 0:          patterns.append("UPTREND")
        if h24 < -10 and h1 > 2 and m5 > 1:       patterns.append("REVERSAL")
        if vol_spike and m5 > 5:                   patterns.append("BREAKOUT")
        if buy_ratio > 0.65:                       patterns.append("BUY_PRESSURE")
        if buy_ratio < 0.35:                       patterns.append("SELL_PRESSURE")
        if price <= p_1h * 1.03 and rsi < 50:     patterns.append("NEAR_SUPPORT")

        # Score
        conf, reasons = 0, []
        scoring = [
            ("DIP_BUY",       25, "Oversold dip"),
            ("REVERSAL",      20, "Reversal forming"),
            ("BREAKOUT",      25, "Volume breakout"),
            ("CONSOLIDATION", 15, "Consolidation"),
            ("UPTREND",       15, "Uptrend intact"),
            ("BUY_PRESSURE",  10, "Buy pressure"),
            ("NEAR_SUPPORT",  10, "Near support"),
            ("OVERBOUGHT",   -20, "Overbought"),
            ("SELL_PRESSURE",-15, "Sell pressure"),
        ]
        for pat, pts, label in scoring:
            if pat in patterns:
                conf += pts
                reasons.append(label)

        conf = max(0, min(100, conf))

        return {
            "re_buy_signal": conf >= 60,
            "confidence":    conf,
            "reason":        " | ".join(reasons) or "No clear signal",
            "patterns":      patterns,
            "support":       support,
            "resistance":    resistance,
            "entry_zone":    {"low": price * 0.99, "high": price * 1.01},
            "stop_loss":     max(support * 0.96, price * 0.88),
            "target":        min(resistance * 1.05, price * 1.30),
            "current_price": price,
            "rsi":           rsi,
            "buy_ratio":     round(buy_ratio * 100, 1),
            "volume_trend":  "SPIKE" if vol_spike else "NORMAL",
            "price_changes": {"m5": m5, "h1": h1, "h6": h6, "h24": h24},
            "pair_url":      sd["pair_url"],
        }

    @staticmethod
    def _empty(reason: str) -> Dict:
        return {
            "re_buy_signal": False, "confidence": 0, "reason": reason,
            "patterns": [], "support": 0, "resistance": 0,
            "entry_zone": {"low": 0, "high": 0}, "stop_loss": 0, "target": 0,
            "current_price": 0, "rsi": 50, "buy_ratio": 50,
            "volume_trend": "UNKNOWN", "price_changes": {}, "pair_url": "",
        }
