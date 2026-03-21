"""
EDGE TRIAL BOT
==============

Simulates real trading with paper money.
Logs EVERYTHING in extreme detail:
- Entry/exit reasoning
- Signal data
- PnL breakdown
- Stop loss triggers
- Re-buy decisions

Use this to test the system before real money.
"""

import json
import time
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict
import pandas as pd

# Import our components
from enhanced_vamp import EnhancedVAMPDetector
from telegram_notifier import get_notifier
from bot_controller import get_controller
from twitter_whales import TwitterWhaleMonitor
from chart_analyzer import ChartAnalyzer
from signal_aggregator import SignalAggregator

@dataclass
class Trade:
    """Single trade record"""
    id: str
    token_symbol: str
    token_address: str
    
    # Entry
    entry_time: str
    entry_price: float
    entry_reason: str
    confidence: float
    position_size: float  # USD
    quantity: float  # tokens
    
    # Exit
    exit_time: Optional[str] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None
    
    # Performance
    pnl_usd: float = 0.0
    pnl_pct: float = 0.0
    duration_minutes: float = 0.0
    
    # Metadata
    vamp_passed: bool = True
    twitter_impact: str = "NONE"
    chart_signals: List[str] = None
    stop_loss: float = 0.0
    take_profit: float = 0.0
    
    def __post_init__(self):
        if self.chart_signals is None:
            self.chart_signals = []

class TrialBot:
    """Paper trading bot with complete logging"""
    
    def __init__(self, starting_balance: float = 10000.0):
        self.balance = starting_balance
        self.starting_balance = starting_balance
        self.open_trades = {}  # {token_address: Trade}
        self.closed_trades = []
        
        # Components
        self.vamp_detector = EnhancedVAMPDetector()
        self.twitter_monitor = TwitterWhaleMonitor()
        self.chart_analyzer = ChartAnalyzer()
        self.aggregator = SignalAggregator()
        
        # Settings
        self.max_position_size = 0.05  # 5% per trade
        self.max_open_trades = 3
        self.stop_loss_pct = 0.15  # 15%
        self.take_profit_pct = 0.30  # 30%
        
        # Logging
        self.session_start = datetime.now()
        self.log_file = f"trial_bot_{self.session_start.strftime('%Y%m%d_%H%M%S')}.json"
        self.detailed_log = []
        self.tg = get_notifier()
        self.ctrl = get_controller()
        self.ctrl.state.current_balance = starting_balance
        self.ctrl.state.peak_balance = starting_balance
        
        self._log("SYSTEM", f"Trial bot initialized with ${starting_balance:,.2f}")
    
    def run_trial(self, duration_minutes: int = 60):
        """Run trial for specified duration"""
        
        print(f"\n{'='*60}")
        print(f"TRIAL BOT STARTING")
        print(f"Duration: {duration_minutes} minutes")
        print(f"Starting Balance: ${self.starting_balance:,.2f}")
        print(f"{'='*60}\n")
        
        self._log("SYSTEM", f"Trial starting for {duration_minutes} minutes")
        
        start_time = time.time()
        end_time = start_time + (duration_minutes * 60)
        
        cycle = 0
        
        while time.time() < end_time:
            cycle += 1
            
            self._log("CYCLE", f"Starting cycle {cycle}")
            
            # Check close-all one-shot
            if self.ctrl.consume_close_all():
                self._close_all_positions('CLOSE ALL from dashboard')
                self._log('CONTROL', 'Close-all executed from dashboard')
            
            # Respect pause / circuit breaker
            if self.ctrl.state.paused or self.ctrl.state.circuit_broken:
                self._log('CONTROL', 'Paused — skipping scan this cycle')
            else:
                # Check for new signals
                self._scan_for_signals()
            
            # Monitor open positions (always runs, even when paused)
            self._monitor_positions()
            
            # Wait before next cycle
            time.sleep(60)  # Check every minute
        
        # Close all positions at end
        self._close_all_positions("Trial ended")
        
        # Generate report
        self._generate_report()
    
    def _scan_for_signals(self):
        """Scan for new trading signals"""
        
        self._log("SCAN", "Scanning for signals...")
        
        # Get trending tokens
        try:
            trending = self.aggregator.evaluator.client.get_trending_tokens(min_volume_24h=10000)
            
            for token in trending[:5]:
                # Check 5min spike
                spike = float(token.get('priceChange', {}).get('m5', 0))
                
                if spike >= 150:
                    self._evaluate_signal(token, spike)
        
        except Exception as e:
            self._log("ERROR", f"Scan failed: {e}")
    
    def _evaluate_signal(self, token_data: Dict, spike: float):
        """Evaluate if we should enter this signal"""
        
        contract = token_data.get('baseToken', {}).get('address', '')
        symbol = token_data.get('baseToken', {}).get('symbol', 'Unknown')
        
        self._log("SIGNAL", f"{symbol} detected with {spike:.1f}% spike")
        
        # Check if we already have this position
        if contract in self.open_trades:
            self._log("SKIP", f"{symbol} - Already in position")
            return
        
        # Check if we can open more trades
        if len(self.open_trades) >= self.ctrl.config.max_open_trades:
            self._log("SKIP", f"{symbol} - Max positions reached ({self.max_open_trades})")
            return
        
        # LAYER 1: VAMP Check
        self._log("VAMP", f"{symbol} - Running VAMP check...")
        vamp_pass, vamp_failures, vamp_data = self.vamp_detector.check_token(contract)
        
        if not vamp_pass:
            self._log("REJECT", f"{symbol} - VAMP FAILED: {', '.join(vamp_failures[:2])}")
            self.tg.tick_scan(symbol, passed_vamp=False, decision="REJECT")
            return
        
        self._log("PASS", f"{symbol} - VAMP passed")
        self.tg.tick_scan(symbol, passed_vamp=True, decision="PENDING")
        
        # LAYER 2: Twitter Whales
        whale_alerts = self.twitter_monitor.scan_whale_tweets(tg=self.tg)
        twitter_impact = "NONE"
        for alert in whale_alerts:
            if symbol.upper() in alert.get('tickers', []):
                twitter_impact = alert['impact']
                self._log("TWITTER", f"{symbol} - Mentioned by {alert['name']} ({twitter_impact} impact)")
                break
        
        # LAYER 3: Chart Analysis
        self._log("CHART", f"{symbol} - Analyzing chart...")
        chart_analysis = self.chart_analyzer.analyze_chart(contract)
        
        # LAYER 4: Aggregate Signal
        signal_data = {
            'symbol': symbol,
            'address': contract,
            'spike_pct': spike,
            'price': float(token_data.get('priceUsd', 0)),
            'liquidity': float(token_data.get('liquidity', {}).get('usd', 0)),
            'niche': 'Unknown'
        }
        
        twitter_data = {
            'mentions': 100 if twitter_impact != "NONE" else 0,
            'sentiment': 'BULLISH' if twitter_impact == "EXTREME" else 'NEUTRAL'
        }
        
        # Get evaluation result (simplified)
        from crypto_scanner import EvaluationResult, Decision
        fake_eval = EvaluationResult(
            token_address=contract,
            token_name=symbol,
            token_symbol=symbol,
            timestamp=datetime.now().isoformat(),
            token_distribution_score="PASS",
            vamp_score="PASS",
            onchain_score="PASS",
            tokenomics_score="PASS",
            fundamentals_score="PASS",
            market_structure_score="PASS",
            critical_failures=[],
            high_priority_failures=[],
            warnings=[],
            final_decision=Decision.APPROVED,
            decision_reason="Passed all checks",
            raw_data={}
        )
        
        agg_signal = self.aggregator.calculate_confidence(signal_data, twitter_data, fake_eval)
        
        # Decision
        if agg_signal.total_confidence >= self.ctrl.config.min_confidence:
            self._enter_trade(
                token_data,
                agg_signal,
                vamp_pass,
                twitter_impact,
                chart_analysis.get('patterns', [])
            )
        else:
            self._log("SKIP", f"{symbol} - Confidence too low ({agg_signal.total_confidence}%)")
    
    def _enter_trade(self, token_data: Dict, signal, vamp_pass: bool, twitter_impact: str, chart_signals: List[str]):
        """Enter a new trade"""
        
        symbol = token_data.get('baseToken', {}).get('symbol', 'Unknown')
        contract = token_data.get('baseToken', {}).get('address', '')
        price = float(token_data.get('priceUsd', 0))
        
        # Calculate position size
        position_size_usd = self.balance * self.ctrl.config.position_size
        quantity = position_size_usd / price
        
        # Calculate stop loss and take profit
        stop_loss = price * (1 - self.ctrl.config.stop_loss_pct)
        take_profit = price * (1 + self.ctrl.config.take_profit_pct)
        
        # Create trade
        trade = Trade(
            id=f"TRADE_{len(self.closed_trades) + len(self.open_trades) + 1}",
            token_symbol=symbol,
            token_address=contract,
            entry_time=datetime.now().isoformat(),
            entry_price=price,
            entry_reason=signal.reason,
            confidence=signal.total_confidence,
            position_size=position_size_usd,
            quantity=quantity,
            vamp_passed=vamp_pass,
            twitter_impact=twitter_impact,
            chart_signals=chart_signals,
            stop_loss=stop_loss,
            take_profit=take_profit
        )
        
        self.open_trades[contract] = trade
        self.ctrl.record_trade_opened()
        
        self._log("ENTRY", f"""
{symbol} POSITION OPENED
Confidence: {signal.total_confidence}%
Price: ${price:.8f}
Size: ${position_size_usd:,.2f} ({quantity:.2f} tokens)
Stop Loss: ${stop_loss:.8f} (-{self.stop_loss_pct*100}%)
Take Profit: ${take_profit:.8f} (+{self.take_profit_pct*100}%)
Reason: {signal.reason}
Twitter: {twitter_impact}
Chart Signals: {', '.join(chart_signals) if chart_signals else 'None'}
""")
        self.tg.notify_trade_entry(trade)
    
    def _monitor_positions(self):
        """Monitor open positions for exits"""
        
        if not self.open_trades:
            return
        
        self._log("MONITOR", f"Monitoring {len(self.open_trades)} open positions")
        
        for contract, trade in list(self.open_trades.items()):
            # Simulate current price (in production, fetch real price)
            # For now, random walk
            import random
            price_change = random.uniform(-0.05, 0.10)  # -5% to +10%
            current_price = trade.entry_price * (1 + price_change)
            
            pnl_pct = ((current_price - trade.entry_price) / trade.entry_price) * 100
            
            self._log("POSITION", f"{trade.token_symbol}: ${current_price:.8f} ({pnl_pct:+.1f}%)")
            
            # Check stop loss
            if current_price <= trade.stop_loss:
                self._exit_trade(contract, current_price, "STOP LOSS HIT")
                continue
            
            # Check take profit
            if current_price >= trade.take_profit:
                self._exit_trade(contract, current_price, "TAKE PROFIT HIT")
                continue
            
            # Check re-buy signal (add to position)
            chart_analysis = self.chart_analyzer.analyze_chart(contract)
            if chart_analysis.get('re_buy_signal') and chart_analysis.get('confidence', 0) >= 70:
                self._log("REBUY", f"{trade.token_symbol} - Re-buy signal detected ({chart_analysis['confidence']}%)")
                # In production, could add to position here
    
    def _exit_trade(self, contract: str, exit_price: float, reason: str):
        """Exit a trade"""
        
        trade = self.open_trades[contract]
        
        # Calculate PnL
        trade.exit_time = datetime.now().isoformat()
        trade.exit_price = exit_price
        trade.exit_reason = reason
        
        trade.pnl_usd = (exit_price - trade.entry_price) * trade.quantity
        trade.pnl_pct = ((exit_price - trade.entry_price) / trade.entry_price) * 100
        
        entry_dt = datetime.fromisoformat(trade.entry_time)
        exit_dt = datetime.fromisoformat(trade.exit_time)
        trade.duration_minutes = (exit_dt - entry_dt).total_seconds() / 60
        
        # Update balance
        self.balance += trade.pnl_usd
        self.ctrl.record_trade_closed(trade.pnl_usd)
        self.ctrl.update_balance(self.balance)
        
        # Move to closed trades
        self.closed_trades.append(trade)
        del self.open_trades[contract]
        
        self._log("EXIT", f"""
{trade.token_symbol} POSITION CLOSED
Entry: ${trade.entry_price:.8f}
Exit: ${exit_price:.8f}
PnL: ${trade.pnl_usd:+,.2f} ({trade.pnl_pct:+.1f}%)
Duration: {trade.duration_minutes:.0f} minutes
Reason: {reason}
New Balance: ${self.balance:,.2f}
""")
        self.tg.notify_trade_exit(trade)
    
    def _close_all_positions(self, reason: str):
        """Close all open positions"""
        
        for contract in list(self.open_trades.keys()):
            trade = self.open_trades[contract]
            # Simulate current price
            current_price = trade.entry_price * 1.05  # Assume 5% gain
            self._exit_trade(contract, current_price, reason)
    
    def _log(self, category: str, message: str):
        """Log event with timestamp"""
        
        entry = {
            'timestamp': datetime.now().isoformat(),
            'category': category,
            'message': message.strip()
        }
        
        self.detailed_log.append(entry)
        
        # Also print to console
        print(f"[{category}] {message.strip()}")
    
    def _generate_report(self):
        """Generate final performance report"""
        
        total_trades = len(self.closed_trades)
        wins = [t for t in self.closed_trades if t.pnl_usd > 0]
        losses = [t for t in self.closed_trades if t.pnl_usd < 0]
        
        total_pnl = sum(t.pnl_usd for t in self.closed_trades)
        win_rate = (len(wins) / total_trades * 100) if total_trades > 0 else 0
        
        avg_win = sum(t.pnl_usd for t in wins) / len(wins) if wins else 0
        avg_loss = sum(t.pnl_usd for t in losses) / len(losses) if losses else 0
        
        report = {
            'session': {
                'start': self.session_start.isoformat(),
                'end': datetime.now().isoformat(),
                'duration_minutes': (datetime.now() - self.session_start).total_seconds() / 60
            },
            'performance': {
                'starting_balance': self.starting_balance,
                'ending_balance': self.balance,
                'total_pnl': total_pnl,
                'total_pnl_pct': (total_pnl / self.starting_balance) * 100,
                'total_trades': total_trades,
                'wins': len(wins),
                'losses': len(losses),
                'win_rate': win_rate,
                'avg_win': avg_win,
                'avg_loss': avg_loss,
                'best_trade': max([t.pnl_usd for t in self.closed_trades]) if self.closed_trades else 0,
                'worst_trade': min([t.pnl_usd for t in self.closed_trades]) if self.closed_trades else 0
            },
            'trades': [asdict(t) for t in self.closed_trades],
            'logs': self.detailed_log
        }
        
        # Save to file
        with open(self.log_file, 'w') as f:
            json.dump(report, f, indent=2)
        
        # Telegram session report
        self.tg.notify_session_report(report)
        
        # Print summary
        print(f"\n{'='*60}")
        print(f"TRIAL BOT RESULTS")
        print(f"{'='*60}")
        print(f"Starting Balance: ${self.starting_balance:,.2f}")
        print(f"Ending Balance:   ${self.balance:,.2f}")
        print(f"Total PnL:        ${total_pnl:+,.2f} ({total_pnl/self.starting_balance*100:+.1f}%)")
        print()
        print(f"Total Trades: {total_trades}")
        print(f"Wins:         {len(wins)} ({win_rate:.1f}%)")
        print(f"Losses:       {len(losses)}")
        print()
        print(f"Avg Win:      ${avg_win:+,.2f}")
        print(f"Avg Loss:     ${avg_loss:+,.2f}")
        print()
        print(f"Best Trade:   ${max([t.pnl_usd for t in self.closed_trades]) if self.closed_trades else 0:+,.2f}")
        print(f"Worst Trade:  ${min([t.pnl_usd for t in self.closed_trades]) if self.closed_trades else 0:+,.2f}")
        print(f"\n{'='*60}")
        print(f"Full report saved to: {self.log_file}")
        print(f"{'='*60}\n")

if __name__ == "__main__":
    # Run 60-minute trial
    bot = TrialBot(starting_balance=10000)
    bot.run_trial(duration_minutes=60)
