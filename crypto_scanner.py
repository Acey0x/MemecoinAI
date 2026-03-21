"""
CRYPTO SCANNER
==============

Core data layer: token evaluation, DexScreener data fetching,
and decision enum used across all EDGE modules.

CryptoDataClient  - fetches trending tokens from DexScreener API
CryptoEvaluator   - wraps CryptoDataClient, runs token evaluation pipeline
EvaluationResult  - dataclass holding a full token evaluation
Decision          - enum: APPROVED / WATCHLIST / MEDIUM_RISK / HIGH_RISK / AUTO_REJECT
"""

import requests
import time
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any

# ============================================
# DECISION ENUM
# ============================================

class Decision(Enum):
    APPROVED    = "APPROVED"
    WATCHLIST   = "WATCHLIST"
    MEDIUM_RISK = "MEDIUM_RISK"
    HIGH_RISK   = "HIGH_RISK"
    AUTO_REJECT = "AUTO_REJECT"


# ============================================
# EVALUATION RESULT
# ============================================

@dataclass
class EvaluationResult:
    token_address:          str
    token_name:             str
    token_symbol:           str
    timestamp:              str

    # Score buckets (PASS / WARN / FAIL)
    token_distribution_score: str = "PASS"
    vamp_score:               str = "PASS"
    onchain_score:            str = "PASS"
    tokenomics_score:         str = "PASS"
    fundamentals_score:       str = "PASS"
    market_structure_score:   str = "PASS"

    # Failure lists
    critical_failures:      List[str] = field(default_factory=list)
    high_priority_failures: List[str] = field(default_factory=list)
    warnings:               List[str] = field(default_factory=list)

    # Final verdict
    final_decision:  Decision = Decision.APPROVED
    decision_reason: str      = ""
    raw_data:        Dict     = field(default_factory=dict)


# ============================================
# DEXSCREENER DATA CLIENT
# ============================================

DEXSCREENER_BASE = "https://api.dexscreener.com/latest/dex"


class CryptoDataClient:
    """
    Fetches live token data from DexScreener.
    Falls back to empty list on any network error so the scanner keeps running.
    """

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "EDGE/1.0"})

    # ------------------------------------------------------------------

    def get_trending_tokens(
        self,
        chain: str = "ethereum",
        min_volume_24h: float = 10_000,
        min_liquidity:  float = 50_000,
        limit: int = 20,
    ) -> List[Dict]:
        """
        Returns trending token pairs from DexScreener sorted by 5-min price change.
        Each item is a raw DexScreener pair object.
        """
        try:
            # DexScreener "boosted" / trending endpoint
            url = f"{DEXSCREENER_BASE}/search?q=trending"
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()

            pairs = data.get("pairs") or []

            # Filter to requested chain
            pairs = [p for p in pairs if p.get("chainId", "").lower() == chain.lower()]

            # Apply basic filters
            filtered = []
            for p in pairs:
                vol   = float(p.get("volume",    {}).get("h24", 0) or 0)
                liq   = float(p.get("liquidity", {}).get("usd", 0) or 0)
                if vol >= min_volume_24h and liq >= min_liquidity:
                    filtered.append(p)

            # Sort by 5-min spike descending
            filtered.sort(
                key=lambda p: abs(float(p.get("priceChange", {}).get("m5", 0) or 0)),
                reverse=True,
            )

            return filtered[:limit]

        except Exception as e:
            print(f"[CryptoDataClient] get_trending_tokens error: {e}")
            return []

    def get_token_pair(self, address: str, chain: str = "ethereum") -> Optional[Dict]:
        """Fetch a single pair by contract address."""
        try:
            url = f"{DEXSCREENER_BASE}/tokens/{address}"
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            pairs = data.get("pairs") or []
            # Return the pair on the correct chain with highest liquidity
            chain_pairs = [p for p in pairs if p.get("chainId", "").lower() == chain.lower()]
            if not chain_pairs:
                return None
            return max(chain_pairs, key=lambda p: float(p.get("liquidity", {}).get("usd", 0) or 0))
        except Exception as e:
            print(f"[CryptoDataClient] get_token_pair error: {e}")
            return None

    def get_price_history(self, pair_address: str, resolution: str = "1") -> List[Dict]:
        """
        Fetch OHLCV candles for a pair.
        resolution: "1" = 1-min, "5" = 5-min, "15" = 15-min, "60" = 1h
        """
        try:
            url = f"{DEXSCREENER_BASE}/pairs/ethereum/{pair_address}/chart?res={resolution}"
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            return resp.json().get("candles", [])
        except Exception as e:
            print(f"[CryptoDataClient] get_price_history error: {e}")
            return []


# ============================================
# CRYPTO EVALUATOR
# ============================================

class CryptoEvaluator:
    """
    Runs the full evaluation pipeline on a token address.
    Uses CryptoDataClient for market data, returns an EvaluationResult.
    The heavier security checks (VAMP layers) live in enhanced_vamp.py
    and are called separately by the trial bot / signal aggregator.
    """

    def __init__(self):
        self.client = CryptoDataClient()

    def evaluate_token(self, token_address: str, chain: str = "ethereum") -> EvaluationResult:
        """
        Quick evaluation from market data alone.
        Returns APPROVED / MEDIUM_RISK / HIGH_RISK based on liquidity and volume.
        Full VAMP security check is done separately by EnhancedVAMPDetector.
        """
        from datetime import datetime

        base = EvaluationResult(
            token_address=token_address,
            token_name="Unknown",
            token_symbol="Unknown",
            timestamp=datetime.now().isoformat(),
        )

        try:
            pair = self.client.get_token_pair(token_address, chain)
            if not pair:
                base.final_decision  = Decision.HIGH_RISK
                base.decision_reason = "No pair data found on DexScreener"
                base.high_priority_failures.append("No DexScreener pair")
                return base

            # Populate names
            base_token = pair.get("baseToken", {})
            base.token_name   = base_token.get("name",   "Unknown")
            base.token_symbol = base_token.get("symbol", "Unknown")
            base.raw_data     = pair

            liquidity = float(pair.get("liquidity", {}).get("usd", 0) or 0)
            volume_24h = float(pair.get("volume", {}).get("h24", 0) or 0)
            age_hours  = self._pair_age_hours(pair)

            # ── Scoring ──────────────────────────────────────────────
            failures = []

            if liquidity < 10_000:
                failures.append(f"Very low liquidity: ${liquidity:,.0f}")
                base.market_structure_score = "FAIL"

            if volume_24h < 5_000:
                failures.append(f"Very low volume: ${volume_24h:,.0f}")
                base.fundamentals_score = "WARN"

            if age_hours is not None and age_hours < 1:
                failures.append(f"Token very new: {age_hours:.1f}h old")
                base.onchain_score = "WARN"

            if failures:
                base.warnings = failures
                if any("FAIL" in [
                    base.market_structure_score,
                    base.onchain_score,
                    base.vamp_score,
                ]):
                    base.final_decision  = Decision.MEDIUM_RISK
                    base.decision_reason = "; ".join(failures)
                else:
                    base.final_decision  = Decision.WATCHLIST
                    base.decision_reason = "; ".join(failures)
            else:
                base.final_decision  = Decision.APPROVED
                base.decision_reason = f"Liq ${liquidity:,.0f} | Vol ${volume_24h:,.0f}"

        except Exception as e:
            print(f"[CryptoEvaluator] evaluate_token error: {e}")
            base.final_decision  = Decision.MEDIUM_RISK
            base.decision_reason = f"Evaluation error: {e}"
            base.warnings.append(str(e))

        return base

    def _pair_age_hours(self, pair: Dict) -> Optional[float]:
        """Return pair age in hours, or None if not available."""
        try:
            created_at = pair.get("pairCreatedAt")
            if created_at:
                age_ms = time.time() * 1000 - float(created_at)
                return age_ms / (1000 * 3600)
        except Exception:
            pass
        return None
