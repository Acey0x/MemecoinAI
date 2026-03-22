"""
SIGNAL AGGREGATOR
Real multi-signal scoring from DexScreener data only.
No Twitter simulation. No fake trends. No hash() randomness.
"""
import time
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass
from crypto_scanner import CryptoDataClient, CryptoEvaluator, Decision

@dataclass
class AggregatedSignal:
    token_symbol:    str
    token_address:   str
    momentum_score:  float   # 0-30
    activity_score:  float   # 0-25  (buy/sell txns, buy pressure)
    liquidity_score: float   # 0-20
    vamp_score:      float   # 0-15
    niche_score:     float   # 0-10
    total_confidence:float   # 0-100
    decision:        str     # BUY / WATCHLIST / PASS
    reason:          str
    timestamp:       datetime
    spike_pct:       float
    h1_pct:          float
    h24_pct:         float
    price:           float
    liquidity:       float
    vol_h24:         float
    buys_h1:         int
    sells_h1:        int
    buy_ratio:       float
    pair_url:        str
    niche:           str


# Niche detection from token name/symbol keywords
NICHES = {
    "AI":      ["ai", "gpt", "neural", "llm", "bot", "agent", "agi", "ml"],
    "Meme":    ["pepe", "doge", "shib", "wojak", "meme", "bonk", "floki", "cat", "dog", "inu"],
    "Gaming":  ["game", "play", "meta", "pixel", "quest", "rpg", "nft"],
    "DeFi":    ["swap", "yield", "lend", "stake", "farm", "vault", "dao", "defi"],
    "RWA":     ["rwa", "real", "estate", "gold", "silver", "asset", "bond"],
    "Layer2":  ["zk", "roll", "arb", "op", "layer2", "l2", "bridge", "chain"],
}

def detect_niche(symbol: str, name: str = "") -> str:
    text = (symbol + " " + name).lower()
    for niche, keywords in NICHES.items():
        if any(kw in text for kw in keywords):
            return niche
    return "Other"


class SignalAggregator:
    def __init__(self):
        self.evaluator       = CryptoEvaluator()
        self.signal_history: List[AggregatedSignal] = []

    # ─────────────────────────────────────────────────────────────────
    # Main entry point
    # ─────────────────────────────────────────────────────────────────

    def process_pair(self, pair: Dict) -> Optional[AggregatedSignal]:
        """
        Process a raw DexScreener pair dict through the full scoring pipeline.
        Returns AggregatedSignal or None if token should be skipped.
        """
        sd = CryptoDataClient.pair_to_signal_data(pair)
        address = sd["address"]
        symbol  = sd["symbol"]

        if not address:
            return None

        print(f"\n[AGG] Processing {symbol} ({address[:8]}...)")

        # Run full VAMP evaluation (real market-data check)
        evaluation = self.evaluator.evaluate_token(address)

        signal = self._score(sd, evaluation)
        self.signal_history.append(signal)
        self.signal_history = self.signal_history[-200:]

        print(f"[AGG] {symbol}: conf={signal.total_confidence:.0f}% decision={signal.decision}")
        return signal

    # ─────────────────────────────────────────────────────────────────
    # Scoring
    # ─────────────────────────────────────────────────────────────────

    def _score(self, sd: Dict, evaluation) -> AggregatedSignal:
        # ── 1. Momentum (0-30) ──────────────────────────────────────
        m5   = sd["spike_pct"]
        h1   = sd["h1_pct"]
        h24  = sd["h24_pct"]
        if   m5 >= 50:                          mom = 30
        elif m5 >= 25:                          mom = 24
        elif m5 >= 10:                          mom = 16
        else:                                   mom = 0
        # Bonus if h1 also positive
        if h1 > 5:   mom = min(30, mom + 4)
        # Penalty if h24 is massively negative (already dumped)
        if h24 < -50: mom = max(0, mom - 10)

        # ── 2. Activity / buy pressure (0-25) ───────────────────────
        buys  = sd["buys_h1"]
        sells = sd["sells_h1"]
        total = buys + sells
        buy_ratio = buys / total if total > 0 else 0.5

        if   total >= 300: act = 20
        elif total >= 100: act = 14
        elif total >= 30:  act = 8
        else:              act = 0

        if   buy_ratio >= 0.70: act = min(25, act + 5)
        elif buy_ratio <= 0.30: act = max(0, act - 8)

        # ── 3. Liquidity (0-20) ──────────────────────────────────────
        liq = sd["liquidity"]
        if   liq >= 500_000: liq_s = 20
        elif liq >= 200_000: liq_s = 16
        elif liq >= 80_000:  liq_s = 10
        elif liq >= 20_000:  liq_s = 5
        else:                liq_s = 0

        # ── 4. VAMP / safety (0-15) ──────────────────────────────────
        if   evaluation.final_decision == Decision.APPROVED:    vamp_s = 15
        elif evaluation.final_decision == Decision.WATCHLIST:   vamp_s = 8
        elif evaluation.final_decision == Decision.MEDIUM_RISK: vamp_s = 3
        else:                                                    vamp_s = 0

        # ── 5. Niche (0-10) ──────────────────────────────────────────
        niche   = detect_niche(sd["symbol"], sd["name"])
        niche_s = 7 if niche != "Other" else 3   # any recognised niche gets partial credit

        # ── Total ────────────────────────────────────────────────────
        total_conf = mom + act + liq_s + vamp_s + niche_s

        if   total_conf >= 85: decision = "BUY";       reason = "Ultra-high confidence — all signals aligned"
        elif total_conf >= 70: decision = "BUY";       reason = "High confidence — strong multi-signal"
        elif total_conf >= 55: decision = "WATCHLIST"; reason = "Medium confidence — monitoring"
        else:                  decision = "PASS";      reason = "Below threshold"

        # Append failure reasons
        fails = []
        if mom    < 10: fails.append("weak momentum")
        if liq_s  < 5:  fails.append("low liquidity")
        if vamp_s < 8:  fails.append("safety concern")
        if act    < 8:  fails.append("low activity")
        if fails and decision == "PASS":
            reason += f" ({', '.join(fails)})"

        return AggregatedSignal(
            token_symbol    = sd["symbol"],
            token_address   = sd["address"],
            momentum_score  = mom,
            activity_score  = act,
            liquidity_score = liq_s,
            vamp_score      = vamp_s,
            niche_score     = niche_s,
            total_confidence= round(total_conf, 1),
            decision        = decision,
            reason          = reason,
            timestamp       = datetime.now(),
            spike_pct       = sd["spike_pct"],
            h1_pct          = sd["h1_pct"],
            h24_pct         = sd["h24_pct"],
            price           = sd["price"],
            liquidity       = sd["liquidity"],
            vol_h24         = sd["vol_h24"],
            buys_h1         = sd["buys_h1"],
            sells_h1        = sd["sells_h1"],
            buy_ratio       = round(buy_ratio * 100, 1),
            pair_url        = sd["pair_url"],
            niche           = niche,
        )

    def signal_to_dict(self, s: AggregatedSignal) -> dict:
        return {
            "symbol":          s.token_symbol,
            "address":         s.token_address,
            "confidence":      s.total_confidence,
            "decision":        s.decision,
            "reason":          s.reason,
            "spike":           s.spike_pct,
            "h1":              s.h1_pct,
            "h24":             s.h24_pct,
            "price":           s.price,
            "liquidity":       s.liquidity,
            "vol_h24":         s.vol_h24,
            "buys_h1":         s.buys_h1,
            "sells_h1":        s.sells_h1,
            "buy_ratio":       s.buy_ratio,
            "pair_url":        s.pair_url,
            "niche":           s.niche,
            "timestamp":       s.timestamp.isoformat(),
            "scores": {
                "momentum":  s.momentum_score,
                "activity":  s.activity_score,
                "liquidity": s.liquidity_score,
                "vamp":      s.vamp_score,
                "niche":     s.niche_score,
            },
        }
