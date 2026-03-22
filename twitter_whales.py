"""
ON-CHAIN ACTIVITY MONITOR
Replaces the fake Twitter whale simulation.
Watches DexScreener for large wallet activity signals derived from
unusual buy/sell txn spikes and volume anomalies on trending pairs.
No Twitter API. No simulation. All real on-chain derived data.
"""
import time
from typing import List, Dict
from crypto_scanner import CryptoDataClient

class OnChainActivityMonitor:
    """
    Detects unusual on-chain activity that signals whale accumulation
    or distribution — derived from DexScreener txn/volume data.
    """
    def __init__(self):
        self.client   = CryptoDataClient()
        self._seen:   Dict[str, float] = {}   # addr -> last alert time
        self._cooldown = 600                   # 10 min per token

    def scan_for_alerts(self, pairs: List[Dict]) -> List[Dict]:
        """
        Given a list of raw DexScreener pairs, return activity alerts
        for tokens showing unusual buy-side accumulation.
        """
        alerts = []
        now    = time.time()

        for pair in pairs:
            addr = ((pair.get("baseToken") or {}).get("address") or "").lower()
            if not addr:
                continue
            if now - self._seen.get(addr, 0) < self._cooldown:
                continue

            from crypto_scanner import CryptoDataClient as CDC
            sd = CDC.pair_to_signal_data(pair)

            alert = self._evaluate(sd)
            if alert:
                self._seen[addr] = now
                alerts.append(alert)

        return alerts

    def _evaluate(self, sd: Dict) -> Dict:
        buys   = sd["buys_h1"]
        sells  = sd["sells_h1"]
        total  = buys + sells
        vol_h1 = sd["vol_h1"]
        vol_h24= sd["vol_h24"]
        m5     = sd["spike_pct"]
        h1     = sd["h1_pct"]

        if total < 20:
            return None

        avg_hourly = (vol_h24 / 24) if vol_h24 > 0 else 1
        vol_spike  = vol_h1 > avg_hourly * 2
        buy_ratio  = buys / total
        price      = sd["price"]

        # Only alert on meaningful activity
        if not (vol_spike or buy_ratio > 0.70 or (m5 > 15 and h1 > 5)):
            return None

        if buy_ratio >= 0.80 and vol_spike:
            impact = "EXTREME"
            label  = "Heavy accumulation"
        elif buy_ratio >= 0.70 or (vol_spike and m5 > 10):
            impact = "HIGH"
            label  = "Strong buy pressure"
        else:
            impact = "MEDIUM"
            label  = "Elevated activity"

        return {
            "symbol":     sd["symbol"],
            "address":    sd["address"],
            "impact":     impact,
            "label":      label,
            "buys_h1":    buys,
            "sells_h1":   sells,
            "buy_ratio":  round(buy_ratio * 100, 1),
            "vol_spike":  vol_spike,
            "m5":         m5,
            "h1":         h1,
            "price":      price,
            "pair_url":   sd["pair_url"],
            "timestamp":  time.time(),
        }

    # Keep old method name so dashboard_server.py doesn't break
    def scan_whale_tweets(self, tg=None) -> List[Dict]:
        """Compatibility shim — fetches fresh pairs and scans them."""
        try:
            pairs = self.client.get_trending_tokens(min_m5_change=0, limit=30)
            alerts = self.scan_for_alerts(pairs)
            if tg:
                for a in alerts:
                    tg.notify_whale_alert(a)
            return alerts
        except Exception as e:
            print(f"[ActivityMonitor] {e}")
            return []

# Keep old class name as alias so imports don't break
TwitterWhaleMonitor = OnChainActivityMonitor
