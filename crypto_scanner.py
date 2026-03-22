"""
CRYPTO SCANNER — real DexScreener data, no simulation
"""
import requests, time
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional

class Decision(Enum):
    APPROVED    = "APPROVED"
    WATCHLIST   = "WATCHLIST"
    MEDIUM_RISK = "MEDIUM_RISK"
    HIGH_RISK   = "HIGH_RISK"
    AUTO_REJECT = "AUTO_REJECT"

@dataclass
class EvaluationResult:
    token_address: str; token_name: str; token_symbol: str; timestamp: str
    token_distribution_score: str = "PASS"; vamp_score: str = "PASS"
    onchain_score: str = "PASS"; tokenomics_score: str = "PASS"
    fundamentals_score: str = "PASS"; market_structure_score: str = "PASS"
    critical_failures: List[str] = field(default_factory=list)
    high_priority_failures: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    final_decision: Decision = Decision.APPROVED
    decision_reason: str = ""; raw_data: Dict = field(default_factory=dict)

DEXSCREENER   = "https://api.dexscreener.com"
REQUEST_DELAY = 0.3

class CryptoDataClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; EDGE/1.0)", "Accept": "application/json"})
        self._last = 0.0

    def _get(self, url, params=None):
        gap = time.time() - self._last
        if gap < REQUEST_DELAY: time.sleep(REQUEST_DELAY - gap)
        self._last = time.time()
        for attempt in range(3):
            try:
                r = self.session.get(url, params=params, timeout=12)
                if r.status_code == 429: time.sleep(2**attempt); continue
                r.raise_for_status()
                return r.json()
            except Exception as e:
                if attempt == 2: print(f"[DEX] {url}: {e}")
                else: time.sleep(1)
        return None

    def get_trending_tokens(self, chain="ethereum", min_volume_24h=5000, min_liquidity=20000, min_spike_5m=0.0, limit=30):
        """Trending tokens via DexScreener token-boosts endpoint, enriched with live pair data."""
        pairs = []

        # Primary: boosted/trending list
        data = self._get(f"{DEXSCREENER}/token-boosts/top/v1")
        if data and isinstance(data, list):
            chain_boosts = [b for b in data if b.get("chainId","").lower() == chain.lower()]
            addresses = [b["tokenAddress"] for b in chain_boosts[:40] if b.get("tokenAddress")]
            if addresses:
                pairs = self._fetch_pairs_for_addresses(addresses, chain)

        # Fallback: search-by-chain
        if not pairs:
            result = self._get(f"{DEXSCREENER}/latest/dex/search", params={"q": chain})
            if result:
                pairs = [p for p in (result.get("pairs") or []) if p.get("chainId","").lower() == chain.lower()]

        filtered = []
        for p in pairs:
            vol = float((p.get("volume") or {}).get("h24") or 0)
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            m5  = float((p.get("priceChange") or {}).get("m5") or 0)
            if vol < min_volume_24h or liq < min_liquidity or m5 < min_spike_5m: continue
            filtered.append(p)

        filtered.sort(key=lambda p: float((p.get("priceChange") or {}).get("m5") or 0), reverse=True)
        return filtered[:limit]

    def _fetch_pairs_for_addresses(self, addresses, chain):
        pairs = []
        for i in range(0, len(addresses), 30):
            batch = ",".join(addresses[i:i+30])
            data = self._get(f"{DEXSCREENER}/latest/dex/tokens/{batch}")
            if not data: continue
            seen = set()
            for p in (data.get("pairs") or []):
                if p.get("chainId","").lower() != chain.lower(): continue
                addr = ((p.get("baseToken") or {}).get("address") or "").lower()
                if addr and addr not in seen:
                    seen.add(addr); pairs.append(p)
        return pairs

    def get_token_pair(self, address, chain="ethereum"):
        data = self._get(f"{DEXSCREENER}/latest/dex/tokens/{address}")
        if not data: return None
        pairs = [p for p in (data.get("pairs") or []) if p.get("chainId","").lower() == chain.lower()]
        if not pairs: return None
        return max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))

    def get_live_price(self, token_address, chain="ethereum"):
        """Fetch current price for a token we're monitoring."""
        pair = self.get_token_pair(token_address, chain)
        if not pair: return None
        return {
            "price":      float(pair.get("priceUsd") or 0),
            "price_change_m5":  float((pair.get("priceChange") or {}).get("m5")  or 0),
            "price_change_h1":  float((pair.get("priceChange") or {}).get("h1")  or 0),
            "liquidity":  float((pair.get("liquidity") or {}).get("usd") or 0),
            "volume_h24": float((pair.get("volume") or {}).get("h24") or 0),
        }

class CryptoEvaluator:
    def __init__(self):
        self.client = CryptoDataClient()

    def evaluate_token(self, token_address, chain="ethereum"):
        from datetime import datetime
        base = EvaluationResult(token_address=token_address, token_name="Unknown",
                                token_symbol="Unknown", timestamp=datetime.now().isoformat())
        try:
            pair = self.client.get_token_pair(token_address, chain)
            if not pair:
                base.final_decision = Decision.HIGH_RISK
                base.decision_reason = "No pair data on DexScreener"
                base.high_priority_failures.append("No DexScreener pair")
                return base
            bt = pair.get("baseToken") or {}
            base.token_name = bt.get("name","Unknown"); base.token_symbol = bt.get("symbol","Unknown")
            base.raw_data = pair
            liq  = float((pair.get("liquidity") or {}).get("usd") or 0)
            vol  = float((pair.get("volume") or {}).get("h24") or 0)
            txns = (pair.get("txns") or {}).get("h1") or {}
            buys = int(txns.get("buys", 0) or 0); sells = int(txns.get("sells", 0) or 0)
            failures = []
            if liq < 10000: failures.append(f"Low liq ${liq:,.0f}"); base.market_structure_score = "FAIL"
            if vol < 1000:  failures.append(f"Low vol ${vol:,.0f}"); base.fundamentals_score = "WARN"
            if buys+sells > 0 and sells/(buys+sells) > 0.75:
                failures.append(f"High sell pressure"); base.market_structure_score = "WARN"
            if failures:
                base.warnings = failures
                critical = any(getattr(base,f)=="FAIL" for f in ["market_structure_score","vamp_score","onchain_score"])
                base.final_decision = Decision.MEDIUM_RISK if critical else Decision.WATCHLIST
                base.decision_reason = "; ".join(failures)
            else:
                base.final_decision = Decision.APPROVED
                base.decision_reason = f"Liq ${liq:,.0f} | Vol ${vol:,.0f}"
        except Exception as e:
            print(f"[Evaluator] {e}"); base.final_decision = Decision.MEDIUM_RISK; base.decision_reason = str(e)
        return base

    def _pair_age_hours(self, pair):
        try:
            c = pair.get("pairCreatedAt")
            if c: return (time.time()*1000 - float(c)) / 3_600_000
        except: pass
        return None
