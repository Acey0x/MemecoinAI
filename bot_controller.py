"""
BOT CONTROLLER
==============
Shared mutable state between the WebSocket server and the trading loop.
Dashboard sends commands → controller updates → scanner/trial_bot reads.
Thread-safe. Import via get_controller() everywhere.
"""

import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

@dataclass
class BotConfig:
    min_confidence:   float = 80.0   # min % to enter
    position_size:    float = 0.05   # fraction of balance per trade
    stop_loss_pct:    float = 0.15   # 15%
    take_profit_pct:  float = 0.30   # 30%
    max_open_trades:  int   = 3
    max_drawdown_pct: float = 0.20   # circuit breaker threshold

@dataclass
class BotState:
    paused:           bool  = False
    circuit_broken:   bool  = False   # auto-set when drawdown exceeded
    close_all:        bool  = False   # one-shot: cleared after scanner acts on it
    session_pnl:      float = 0.0
    peak_balance:     float = 0.0
    current_balance:  float = 0.0
    open_trade_count: int   = 0
    total_trades:     int   = 0
    wins:             int   = 0
    losses:           int   = 0
    uptime_start:     float = field(default_factory=time.time)
    last_updated:     float = field(default_factory=time.time)

    @property
    def drawdown_pct(self) -> float:
        if self.peak_balance <= 0:
            return 0.0
        return (self.peak_balance - self.current_balance) / self.peak_balance

    @property
    def win_rate(self) -> float:
        total = self.wins + self.losses
        return (self.wins / total * 100) if total > 0 else 0.0

    @property
    def uptime_seconds(self) -> int:
        return int(time.time() - self.uptime_start)


class BotController:
    """Thread-safe controller — single instance shared across all modules."""

    def __init__(self):
        self._lock  = threading.Lock()
        self.config = BotConfig()
        self.state  = BotState()

    # ------------------------------------------------------------------
    # Commands (called by WebSocket handler)
    # ------------------------------------------------------------------

    def pause(self):
        with self._lock:
            self.state.paused = True
            self.state.last_updated = time.time()
        print("[CTRL] ⏸  Bot paused — no new entries")

    def resume(self):
        with self._lock:
            self.state.paused       = False
            self.state.circuit_broken = False
            self.state.last_updated = time.time()
        print("[CTRL] ▶  Bot resumed")

    def trigger_close_all(self):
        with self._lock:
            self.state.close_all    = True
            self.state.last_updated = time.time()
        print("[CTRL] 🔴 Close-all triggered")

    def update_config(self, payload: dict):
        with self._lock:
            cfg = self.config
            if "min_confidence"   in payload: cfg.min_confidence   = float(payload["min_confidence"])
            if "position_size"    in payload: cfg.position_size    = float(payload["position_size"])
            if "stop_loss_pct"    in payload: cfg.stop_loss_pct    = float(payload["stop_loss_pct"])
            if "take_profit_pct"  in payload: cfg.take_profit_pct  = float(payload["take_profit_pct"])
            if "max_open_trades"  in payload: cfg.max_open_trades  = int(payload["max_open_trades"])
            if "max_drawdown_pct" in payload: cfg.max_drawdown_pct = float(payload["max_drawdown_pct"])
            self.state.last_updated = time.time()
        print(f"[CTRL] ⚙  Config updated: {payload}")

    # ------------------------------------------------------------------
    # State updates (called by trading loop)
    # ------------------------------------------------------------------

    def update_balance(self, balance: float):
        with self._lock:
            self.state.current_balance = balance
            if balance > self.state.peak_balance:
                self.state.peak_balance = balance
            # auto circuit-breaker
            if self.state.drawdown_pct >= self.config.max_drawdown_pct:
                if not self.state.circuit_broken:
                    self.state.circuit_broken = True
                    self.state.paused         = True
                    print(f"[CTRL] ⛔ Circuit breaker — drawdown {self.state.drawdown_pct*100:.1f}%")

    def record_trade_opened(self):
        with self._lock:
            self.state.open_trade_count += 1
            self.state.total_trades     += 1

    def record_trade_closed(self, pnl: float):
        with self._lock:
            self.state.open_trade_count = max(0, self.state.open_trade_count - 1)
            self.state.session_pnl     += pnl
            if pnl > 0:
                self.state.wins  += 1
            else:
                self.state.losses += 1

    def consume_close_all(self) -> bool:
        """Returns True once then resets the flag — call from trading loop."""
        with self._lock:
            if self.state.close_all:
                self.state.close_all = False
                return True
        return False

    # ------------------------------------------------------------------
    # Snapshot (for WS broadcast)
    # ------------------------------------------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            s = self.state
            c = self.config
            return {
                "paused":           s.paused,
                "circuit_broken":   s.circuit_broken,
                "session_pnl":      round(s.session_pnl, 2),
                "drawdown_pct":     round(s.drawdown_pct * 100, 2),
                "open_trade_count": s.open_trade_count,
                "total_trades":     s.total_trades,
                "wins":             s.wins,
                "losses":           s.losses,
                "win_rate":         round(s.win_rate, 1),
                "uptime_seconds":   s.uptime_seconds,
                "config": {
                    "min_confidence":   c.min_confidence,
                    "position_size":    round(c.position_size * 100, 1),
                    "stop_loss_pct":    round(c.stop_loss_pct * 100, 1),
                    "take_profit_pct":  round(c.take_profit_pct * 100, 1),
                    "max_open_trades":  c.max_open_trades,
                    "max_drawdown_pct": round(c.max_drawdown_pct * 100, 1),
                }
            }


# ============================================
# SINGLETON
# ============================================

_controller: Optional[BotController] = None

def get_controller() -> BotController:
    global _controller
    if _controller is None:
        _controller = BotController()
    return _controller
