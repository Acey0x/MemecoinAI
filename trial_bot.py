"""
EDGE TRIAL BOT — paper trading with real DexScreener data.
No simulation. No random prices. Every entry/exit uses live data.
"""
import json, time
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict, field

from enhanced_vamp import EnhancedVAMPDetector
from twitter_whales import OnChainActivityMonitor
from chart_analyzer import ChartAnalyzer
from signal_aggregator import SignalAggregator
from telegram_notifier import get_notifier
from bot_controller import get_controller
from crypto_scanner import CryptoDataClient

@dataclass
class Trade:
    id:            str
    token_symbol:  str
    token_address: str
    entry_time:    str
    entry_price:   float
    entry_reason:  str
    confidence:    float
    position_size: float
    quantity:      float
    exit_time:     Optional[str]   = None
    exit_price:    Optional[float] = None
    exit_reason:   Optional[str]   = None
    pnl_usd:       float           = 0.0
    pnl_pct:       float           = 0.0
    duration_min:  float           = 0.0
    stop_loss:     float           = 0.0
    take_profit:   float           = 0.0
    pair_url:      str             = ""
    chart_signals: List[str]       = field(default_factory=list)


class TrialBot:
    def __init__(self, starting_balance: float = 10_000.0):
        self.balance          = starting_balance
        self.starting_balance = starting_balance
        self.open_trades:     Dict[str, Trade] = {}
        self.closed_trades:   List[Trade]      = []

        self.vamp     = EnhancedVAMPDetector()
        self.activity = OnChainActivityMonitor()
        self.chart    = ChartAnalyzer()
        self.agg      = SignalAggregator()
        self.dex      = CryptoDataClient()
        self.tg       = get_notifier()
        self.ctrl     = get_controller()

        self.ctrl.state.current_balance = starting_balance
        self.ctrl.state.peak_balance    = starting_balance

        self.session_start = datetime.now()
        self.log_file      = f"trial_bot_{self.session_start.strftime('%Y%m%d_%H%M%S')}.json"
        self.detailed_log: List[dict] = []

        self._log("SYSTEM", f"Trial bot started — balance ${starting_balance:,.2f}")
        self.tg.send_startup()

    # ─────────────────────────────────────────────────────────────────

    def run_trial(self, duration_minutes: int = 60):
        print(f"\n{'='*60}\nTRIAL BOT LIVE — {duration_minutes}min  ${self.starting_balance:,.2f}\n{'='*60}\n")
        end = time.time() + duration_minutes * 60
        cycle = 0

        while time.time() < end:
            cycle += 1
            self._log("CYCLE", f"Cycle {cycle}")

            if self.ctrl.consume_close_all():
                self._close_all("CLOSE ALL from dashboard")
                self._log("CONTROL", "Close-all executed")

            if not (self.ctrl.state.paused or self.ctrl.state.circuit_broken):
                self._scan()

            self._monitor()
            time.sleep(60)

        self._close_all("Trial ended")
        self._report()

    # ─────────────────────────────────────────────────────────────────
    # Scanning
    # ─────────────────────────────────────────────────────────────────

    def _scan(self):
        self._log("SCAN", "Fetching trending tokens from DexScreener...")
        try:
            pairs = self.dex.get_trending_tokens(
                min_liq=20_000, min_vol=5_000, min_m5_change=8.0, limit=20
            )
            self._log("SCAN", f"Got {len(pairs)} pairs from DexScreener")
        except Exception as e:
            self._log("ERROR", f"DexScreener fetch failed: {e}")
            return

        for pair in pairs[:8]:
            try:
                self._evaluate(pair)
            except Exception as e:
                sym = ((pair.get("baseToken") or {}).get("symbol") or "???")
                self._log("ERROR", f"{sym}: {e}")

    def _evaluate(self, pair: Dict):
        from crypto_scanner import CryptoDataClient as CDC
        sd      = CDC.pair_to_signal_data(pair)
        address = sd["address"]
        symbol  = sd["symbol"]

        if address in self.open_trades:
            return
        if len(self.open_trades) >= self.ctrl.config.max_open_trades:
            self._log("SKIP", f"{symbol} — max positions")
            return

        self._log("EVAL", f"{symbol} spike={sd['spike_pct']:+.1f}% liq=${sd['liquidity']:,.0f}")

        # VAMP check
        vamp_pass, vamp_fails, _ = self.vamp.check_token(address)
        self.tg.tick_scan(symbol, vamp_pass, "PASS" if vamp_pass else "REJECT")
        if not vamp_pass:
            self._log("REJECT", f"{symbol} VAMP failed: {', '.join(vamp_fails[:2])}")
            return

        # Signal scoring
        signal = self.agg.process_pair(pair)
        if not signal:
            return

        if signal.total_confidence >= self.ctrl.config.min_confidence and signal.decision in ("BUY", "WATCHLIST"):
            self._enter(sd, signal)
        else:
            self._log("SKIP", f"{symbol} conf={signal.total_confidence:.0f}% — {signal.reason}")

    # ─────────────────────────────────────────────────────────────────
    # Position management
    # ─────────────────────────────────────────────────────────────────

    def _enter(self, sd: Dict, signal):
        address  = sd["address"]
        symbol   = sd["symbol"]
        price    = sd["price"]
        if price == 0:
            return

        size     = self.balance * self.ctrl.config.position_size
        qty      = size / price
        sl       = price * (1 - self.ctrl.config.stop_loss_pct)
        tp       = price * (1 + self.ctrl.config.take_profit_pct)

        chart    = self.chart.analyze_chart(address)

        trade = Trade(
            id            = f"T{len(self.closed_trades)+len(self.open_trades)+1}",
            token_symbol  = symbol,
            token_address = address,
            entry_time    = datetime.now().isoformat(),
            entry_price   = price,
            entry_reason  = signal.reason,
            confidence    = signal.total_confidence,
            position_size = size,
            quantity      = qty,
            stop_loss     = sl,
            take_profit   = tp,
            pair_url      = sd["pair_url"],
            chart_signals = chart.get("patterns", []),
        )
        self.open_trades[address] = trade
        self.ctrl.record_trade_opened()

        self._log("ENTRY", f"{symbol} @${price:.8f}  size=${size:,.2f}  SL=${sl:.8f}  TP=${tp:.8f}  conf={signal.total_confidence:.0f}%")
        self.tg.notify_trade_entry(trade)

    def _monitor(self):
        if not self.open_trades:
            return
        for address, trade in list(self.open_trades.items()):
            live = self.dex.get_live_price(address)
            if not live or live["price"] == 0:
                self._log("WARN", f"{trade.token_symbol} — could not fetch live price")
                continue

            cur = live["price"]
            pnl_pct = (cur - trade.entry_price) / trade.entry_price * 100
            self._log("POS", f"{trade.token_symbol} ${cur:.8f} ({pnl_pct:+.1f}%)")

            if cur <= trade.stop_loss:
                self._exit(address, cur, "STOP LOSS")
            elif cur >= trade.take_profit:
                self._exit(address, cur, "TAKE PROFIT")

    def _exit(self, address: str, exit_price: float, reason: str):
        trade              = self.open_trades[address]
        trade.exit_time    = datetime.now().isoformat()
        trade.exit_price   = exit_price
        trade.exit_reason  = reason
        trade.pnl_usd      = (exit_price - trade.entry_price) * trade.quantity
        trade.pnl_pct      = (exit_price - trade.entry_price) / trade.entry_price * 100
        entry_dt           = datetime.fromisoformat(trade.entry_time)
        exit_dt            = datetime.fromisoformat(trade.exit_time)
        trade.duration_min = (exit_dt - entry_dt).total_seconds() / 60

        self.balance      += trade.pnl_usd
        self.ctrl.record_trade_closed(trade.pnl_usd)
        self.ctrl.update_balance(self.balance)

        self.closed_trades.append(trade)
        del self.open_trades[address]

        self._log("EXIT", f"{trade.token_symbol} ${exit_price:.8f}  pnl=${trade.pnl_usd:+,.2f} ({trade.pnl_pct:+.1f}%)  {reason}")
        self.tg.notify_trade_exit(trade)

    def _close_all(self, reason: str):
        for address in list(self.open_trades.keys()):
            trade = self.open_trades[address]
            live  = self.dex.get_live_price(address)
            cur   = live["price"] if live and live["price"] > 0 else trade.entry_price
            self._exit(address, cur, reason)

    # ─────────────────────────────────────────────────────────────────
    # Logging + report
    # ─────────────────────────────────────────────────────────────────

    def _log(self, cat: str, msg: str):
        entry = {"timestamp": datetime.now().isoformat(), "category": cat, "message": msg.strip()}
        self.detailed_log.append(entry)
        print(f"[{cat}] {msg.strip()}")

    def _report(self):
        wins   = [t for t in self.closed_trades if t.pnl_usd > 0]
        losses = [t for t in self.closed_trades if t.pnl_usd <= 0]
        total  = len(self.closed_trades)
        pnl    = sum(t.pnl_usd for t in self.closed_trades)
        wr     = len(wins) / total * 100 if total else 0

        report = {
            "session":     {"start": self.session_start.isoformat(), "end": datetime.now().isoformat()},
            "performance": {
                "starting_balance": self.starting_balance,
                "ending_balance":   self.balance,
                "total_pnl":        pnl,
                "total_pnl_pct":    pnl / self.starting_balance * 100,
                "total_trades":     total,
                "wins":  len(wins),
                "losses":len(losses),
                "win_rate":  wr,
                "avg_win":   sum(t.pnl_usd for t in wins)   / len(wins)   if wins   else 0,
                "avg_loss":  sum(t.pnl_usd for t in losses) / len(losses) if losses else 0,
                "best_trade":  max((t.pnl_usd for t in self.closed_trades), default=0),
                "worst_trade": min((t.pnl_usd for t in self.closed_trades), default=0),
            },
            "trades": [asdict(t) for t in self.closed_trades],
            "logs":   self.detailed_log,
        }
        with open(self.log_file, "w") as f:
            json.dump(report, f, indent=2)

        self.tg.notify_session_report(report)
        print(f"\n{'='*60}\nTRIAL COMPLETE\nPnL: ${pnl:+,.2f}  WR: {wr:.1f}%  Trades: {total}\nReport: {self.log_file}\n{'='*60}\n")

if __name__ == "__main__":
    TrialBot(10_000).run_trial(60)
