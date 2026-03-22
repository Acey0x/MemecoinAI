"""
CRYPTO SCANNER
Real DexScreener data only. No simulation.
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
    token_address: str
    token_name: str
    token_symbol: str
    timestamp: str
    token_distribution_score: str = "PASS"
    vamp_score: str = "PASS"
    onchain_score: str = "PASS"
    tokenomics_score: str = "PASS"
    fundamentals_score: str = "PASS"
    market_structure_score: str = "PASS"
    critical_failures: List[str] = field(default_factory=list)
    high_priority_failures: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    final_decision: Decision = Decision.APPROVED
    decision_reason: str = ""
    raw_data: Dict = field(default_factory=dict)


class CryptoDataClient:
    """Fetches real data from DexScreener public API. No key needed."""

    BASE = "https://api.dexscreener.com"

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; EDGE/1.0)",
            "Accept": "application/json",
        })
        self._last_req = 0.0
        self._rate_delay = 0.25

    def _get(self, path: str, params: dict = None) -> Optional[dict]:
        gap = time.time() - self._last_req
        if gap < self._rate_delay:
            time.sleep(self._rate_delay - gap)
        self._last_req = time.time()
        for attempt in range(3):
            try:
                r = self.session.get(f"{self.BASE}{path}", params=params, timeout=15)
                if r.status_code == 429:
                    time.sleep(2 ** attempt)
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as e:
                if attempt == 2:
                    print(f"[DEX] {path} error: {e}")
                else:
                    time.sleep(1)
        return None

    # ─────────────────────────────────────────────────────────────────
    # Trending / discovery
    # ─────────────────────────────────────────────────────────────────

    def get_trending_tokens(self, chain="ethereum", min_liq=20_000, min_vol=5_000,
                             min_m5_change=5.0, limit=25) -> List[Dict]:
        """
        Returns real trending pairs from DexScreener.
        Strategy: token-boosts (trending list) → enrich with live pair data → filter.
        """
        pairs = []

        # Primary: boosted/trending list
        data = self._get("/token-boosts/top/v1")
        if isinstance(data, list):
            chain_addrs = [
                b["tokenAddress"] for b in data
                if b.get("chainId", "").lower() == chain.lower()
                and b.get("tokenAddress")
            ][:40]
            if chain_addrs:
                pairs = self._pairs_for_addresses(chain_addrs, chain)

        # Fallback: latest movers by chain
        if not pairs:
            raw = self._get("/latest/dex/search", {"q": chain})
            if raw:
                pairs = [p for p in (raw.get("pairs") or [])
                         if p.get("chainId", "").lower() == chain.lower()]

        out = []
        for p in pairs:
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            vol = float((p.get("volume") or {}).get("h24") or 0)
            m5  = float((p.get("priceChange") or {}).get("m5") or 0)
            if liq < min_liq or vol < min_vol or m5 < min_m5_change:
                continue
            out.append(p)

        out.sort(key=lambda p: float((p.get("priceChange") or {}).get("m5") or 0), reverse=True)
        return out[:limit]

    def _pairs_for_addresses(self, addresses: List[str], chain: str) -> List[Dict]:
        pairs = []
        for i in range(0, len(addresses), 30):
            batch = ",".join(addresses[i:i+30])
            data = self._get(f"/latest/dex/tokens/{batch}")
            if not data:
                continue
            seen = set()
            for p in (data.get("pairs") or []):
                if p.get("chainId", "").lower() != chain.lower():
                    continue
                addr = ((p.get("baseToken") or {}).get("address") or "").lower()
                if addr and addr not in seen:
                    seen.add(addr)
                    pairs.append(p)
        return pairs

    def get_token_pair(self, address: str, chain="ethereum") -> Optional[Dict]:
        """Get best pair for a token address."""
        data = self._get(f"/latest/dex/tokens/{address}")
        if not data:
            return None
        pairs = [p for p in (data.get("pairs") or [])
                 if p.get("chainId", "").lower() == chain.lower()]
        if not pairs:
            return None
        return max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))

    def get_live_price(self, address: str, chain="ethereum") -> Optional[Dict]:
        """Current price + change data for position monitoring."""
        pair = self.get_token_pair(address, chain)
        if not pair:
            return None
        pc = pair.get("priceChange") or {}
        return {
            "price":    float(pair.get("priceUsd") or 0),
            "m5":       float(pc.get("m5")  or 0),
            "h1":       float(pc.get("h1")  or 0),
            "h24":      float(pc.get("h24") or 0),
            "liq":      float((pair.get("liquidity") or {}).get("usd") or 0),
            "vol_h24":  float((pair.get("volume") or {}).get("h24") or 0),
            "pair_url": pair.get("url", ""),
        }

    # ─────────────────────────────────────────────────────────────────
    # Pair info helpers
    # ─────────────────────────────────────────────────────────────────

    @staticmethod
    def pair_to_signal_data(pair: Dict) -> Dict:
        """Normalise a raw DexScreener pair into the shape the pipeline expects."""
        bt  = pair.get("baseToken")  or {}
        pc  = pair.get("priceChange") or {}
        liq = pair.get("liquidity")   or {}
        vol = pair.get("volume")      or {}
        txn = pair.get("txns")        or {}
        t1h = txn.get("h1")           or {}
        t24 = txn.get("h24")          or {}
        return {
            "symbol":    bt.get("symbol", "???"),
            "name":      bt.get("name",   "Unknown"),
            "address":   bt.get("address", ""),
            "price":     float(pair.get("priceUsd") or 0),
            "spike_pct": float(pc.get("m5")  or 0),
            "h1_pct":    float(pc.get("h1")  or 0),
            "h6_pct":    float(pc.get("h6")  or 0),
            "h24_pct":   float(pc.get("h24") or 0),
            "liquidity": float(liq.get("usd") or 0),
            "vol_h24":   float(vol.get("h24") or 0),
            "vol_h1":    float(vol.get("h1")  or 0),
            "buys_h1":   int(t1h.get("buys",  0) or 0),
            "sells_h1":  int(t1h.get("sells", 0) or 0),
            "buys_h24":  int(t24.get("buys",  0) or 0),
            "sells_h24": int(t24.get("sells", 0) or 0),
            "pair_url":  pair.get("url", ""),
            "pair_addr": pair.get("pairAddress", ""),
            "chain":     pair.get("chainId", "ethereum"),
            "age_hrs":   CryptoDataClient._age_hrs(pair),
            "raw":       pair,
        }

    @staticmethod
    def _age_hrs(pair: Dict) -> Optional[float]:
        try:
            c = pair.get("pairCreatedAt")
            if c:
                return (time.time() * 1000 - float(c)) / 3_600_000
        except Exception:
            pass
        return None


class CryptoEvaluator:
    def __init__(self):
        self.client = CryptoDataClient()

    def evaluate_token(self, token_address: str, chain="ethereum") -> EvaluationResult:
        from datetime import datetime
        base = EvaluationResult(
            token_address=token_address, token_name="Unknown",
            token_symbol="Unknown", timestamp=datetime.now().isoformat()
        )
        try:
            pair = self.client.get_token_pair(token_address, chain)
            if not pair:
                base.final_decision = Decision.HIGH_RISK
                base.decision_reason = "No pair found on DexScreener"
                return base

            sd = CryptoDataClient.pair_to_signal_data(pair)
            base.token_name   = sd["name"]
            base.token_symbol = sd["symbol"]
            base.raw_data     = pair

            fails = []
            if sd["liquidity"] < 10_000:
                fails.append(f"Low liquidity ${sd['liquidity']:,.0f}")
                base.market_structure_score = "FAIL"
            if sd["vol_h24"] < 1_000:
                fails.append(f"Low volume ${sd['vol_h24']:,.0f}")
                base.fundamentals_score = "WARN"
            total_h1 = sd["buys_h1"] + sd["sells_h1"]
            if total_h1 > 0 and sd["sells_h1"] / total_h1 > 0.75:
                fails.append("High sell pressure")
                base.market_structure_score = "WARN"

            if fails:
                base.warnings = fails
                is_fail = any(getattr(base, f) == "FAIL"
                              for f in ["market_structure_score", "vamp_score", "onchain_score"])
                base.final_decision  = Decision.MEDIUM_RISK if is_fail else Decision.WATCHLIST
                base.decision_reason = "; ".join(fails)
            else:
                base.final_decision  = Decision.APPROVED
                base.decision_reason = f"Liq ${sd['liquidity']:,.0f} Vol ${sd['vol_h24']:,.0f}"
        except Exception as e:
            print(f"[Evaluator] {e}")
            base.final_decision  = Decision.MEDIUM_RISK
            base.decision_reason = str(e)
        return base
