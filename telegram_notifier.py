"""
EDGE TELEGRAM NOTIFIER
======================

Sends signals and PnL updates to Telegram channels.

Channels:
  - Signal channel (thread 3): BUY signals, scan summaries, whale alerts
  - PnL channel (thread 6):    Trade entries, exits, session reports

Anti-spam rules:
  - Same token can't re-alert within COOLDOWN_SECONDS (300s = 5min)
  - Max MAX_SIGNALS_PER_HOUR signals per hour across all tokens
  - Only BUY decisions get full signal alerts (WATCHLIST/PASS are silent)
  - Whale alerts only fire for EXTREME/HIGH impact (not MEDIUM/NONE)
  - PnL messages only on actual entry/exit (not monitoring ticks)
  - Hourly summary instead of per-scan noise
"""

import requests
import time
import json
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Optional, Dict, List
import threading

# ============================================
# CONFIG
# ============================================

BOT_TOKEN      = "8737080386:AAGmo6evhO--uv8jMByPzeq62r3iN2we18w"
CHAT_ID        = "-1003568405556"       # supergroup chat ID (strip /c/ prefix, add -100)
SIGNAL_THREAD  = 3                      # https://t.me/c/3568405556/3
PNL_THREAD     = 6                      # https://t.me/c/3568405556/6

COOLDOWN_SECONDS    = 300   # 5 min between alerts for same token
MAX_SIGNALS_PER_HOUR = 10   # hard cap on outbound signal messages/hour
SUMMARY_INTERVAL_MIN = 60   # send scan summary every N minutes

BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

# ============================================
# NOTIFIER
# ============================================

class TelegramNotifier:
    """
    Thread-safe Telegram sender with rate limiting and dedup.
    """

    def __init__(self):
        self._lock              = threading.Lock()
        self._token_last_alert  : Dict[str, float] = {}   # token -> timestamp
        self._signals_this_hour : List[float]       = []  # timestamps of sent signals
        self._last_summary_time : float             = 0
        self._scan_stats = {
            "scanned": 0,
            "passed_vamp": 0,
            "buy_signals": 0,
            "rejected": 0,
        }

    # ------------------------------------------------------------------
    # PUBLIC API
    # ------------------------------------------------------------------

    def notify_buy_signal(self, signal, vamp_data: Dict = None, chart_data: Dict = None):
        """
        Fire a BUY alert to the signal channel.
        Silently drops if:
          - signal.decision != 'BUY'
          - token was alerted within COOLDOWN_SECONDS
          - hourly cap exceeded
        """
        if signal.decision != "BUY":
            return

        token = signal.token_symbol
        now   = time.time()

        with self._lock:
            # --- cooldown check ---
            last = self._token_last_alert.get(token, 0)
            if now - last < COOLDOWN_SECONDS:
                secs_left = int(COOLDOWN_SECONDS - (now - last))
                print(f"[TG] {token} cooldown active ({secs_left}s remaining) — skipped")
                return

            # --- hourly cap ---
            self._signals_this_hour = [t for t in self._signals_this_hour if now - t < 3600]
            if len(self._signals_this_hour) >= MAX_SIGNALS_PER_HOUR:
                print(f"[TG] Hourly signal cap ({MAX_SIGNALS_PER_HOUR}) reached — skipped")
                return

            # record
            self._token_last_alert[token] = now
            self._signals_this_hour.append(now)
            self._scan_stats["buy_signals"] += 1

        msg = self._format_buy_signal(signal, vamp_data, chart_data)
        self._send(msg, thread_id=SIGNAL_THREAD)

    def notify_whale_alert(self, whale_alert: Dict):
        """
        Fire a whale tweet alert to the signal channel.
        Only EXTREME or HIGH impact get sent.
        """
        impact = whale_alert.get("impact", "NONE")
        if impact not in ("EXTREME", "HIGH"):
            return

        token   = f"whale_{whale_alert.get('name','')}"
        now     = time.time()

        with self._lock:
            last = self._token_last_alert.get(token, 0)
            # whales: 15-min cooldown per account
            if now - last < 900:
                return
            self._token_last_alert[token] = now

        msg = self._format_whale_alert(whale_alert)
        self._send(msg, thread_id=SIGNAL_THREAD)

    def notify_trade_entry(self, trade):
        """Send trade entry to PnL channel."""
        msg = self._format_trade_entry(trade)
        self._send(msg, thread_id=PNL_THREAD)

    def notify_trade_exit(self, trade):
        """Send trade exit with PnL to PnL channel."""
        msg = self._format_trade_exit(trade)
        self._send(msg, thread_id=PNL_THREAD)

    def notify_session_report(self, report: Dict):
        """Send session performance summary to PnL channel."""
        msg = self._format_session_report(report)
        self._send(msg, thread_id=PNL_THREAD)

    def tick_scan(self, token_scanned: str, passed_vamp: bool, decision: str):
        """
        Called every time a token is processed.
        Does NOT send anything — just accumulates stats for hourly summary.
        """
        with self._lock:
            self._scan_stats["scanned"] += 1
            if passed_vamp:
                self._scan_stats["passed_vamp"] += 1
            if decision in ("REJECT", "AUTO_REJECT", "HIGH_RISK"):
                self._scan_stats["rejected"] += 1

    def maybe_send_summary(self):
        """
        Call this from your main loop every cycle.
        Sends a summary to the signal channel if SUMMARY_INTERVAL_MIN has passed.
        """
        now = time.time()
        with self._lock:
            if now - self._last_summary_time < SUMMARY_INTERVAL_MIN * 60:
                return
            self._last_summary_time = now
            stats = dict(self._scan_stats)
            # reset counters
            self._scan_stats = {k: 0 for k in self._scan_stats}

        msg = self._format_scan_summary(stats)
        self._send(msg, thread_id=SIGNAL_THREAD)

    # ------------------------------------------------------------------
    # FORMATTERS
    # ------------------------------------------------------------------

    def _format_buy_signal(self, signal, vamp_data: Dict, chart_data: Dict) -> str:
        conf = signal.total_confidence

        # confidence bar (10 blocks)
        filled = int(conf / 10)
        bar = "🟩" * filled + "⬜" * (10 - filled)

        # score breakdown
        scores = (
            f"  Momentum  {signal.momentum_score}/30\n"
            f"  Twitter   {signal.twitter_score}/25\n"
            f"  Liquidity {signal.liquidity_score}/20\n"
            f"  VAMP      {signal.vamp_score}/15\n"
            f"  Niche     {signal.niche_score}/10"
        )

        # chart extras
        chart_section = ""
        if chart_data:
            patterns = ", ".join(chart_data.get("patterns", [])) or "none"
            rebuy    = chart_data.get("confidence", 0)
            entry_z  = chart_data.get("entry_zone", {})
            sl       = chart_data.get("stop_loss", 0)
            tp       = chart_data.get("target", 0)
            chart_section = (
                f"\n📈 <b>Chart</b>\n"
                f"  Patterns: {patterns}\n"
                f"  Re-buy conf: {rebuy}%\n"
            )
            if entry_z:
                chart_section += f"  Entry zone: ${entry_z.get('low', 0):.8f} – ${entry_z.get('high', 0):.8f}\n"
            if sl:
                chart_section += f"  Stop loss:  ${sl:.8f}\n"
            if tp:
                chart_section += f"  Target:     ${tp:.8f}\n"

        vamp_line = ""
        if vamp_data:
            tax_b = vamp_data.get("buy_tax", "?")
            tax_s = vamp_data.get("sell_tax", "?")
            vamp_line = f"\n🔒 <b>VAMP</b>  Buy tax {tax_b}%  Sell tax {tax_s}%\n"

        addr = signal.token_address
        short_addr = f"{addr[:6]}...{addr[-4:]}" if len(addr) > 10 else addr
        dex_link = f"https://dexscreener.com/ethereum/{addr}"

        ts = datetime.now().strftime("%H:%M:%S UTC")

        msg = (
            f"🚀 <b>BUY SIGNAL — {signal.token_symbol}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"{bar}  <b>{conf:.0f}%</b>\n\n"
            f"💲 Price:      ${signal.price:.8f}\n"
            f"💧 Liquidity:  ${signal.liquidity:,.0f}\n"
            f"📊 Spike:      +{signal.spike_pct:.1f}%\n"
            f"🏷 Niche:      {signal.niche}\n\n"
            f"<b>Score breakdown</b>\n{scores}\n"
            f"{vamp_line}"
            f"{chart_section}"
            f"\n📋 Reason: {signal.reason}\n"
            f"🔗 <a href='{dex_link}'>{short_addr}</a>\n"
            f"🕐 {ts}"
        )
        return msg

    def _format_whale_alert(self, alert: Dict) -> str:
        impact  = alert.get("impact", "HIGH")
        name    = alert.get("name", "Unknown")
        handle  = alert.get("username", "")
        tweet   = alert.get("text", "")
        tickers = ", ".join(alert.get("tickers", [])) or "—"
        score   = alert.get("impact_score", 0)
        ts      = datetime.now().strftime("%H:%M:%S UTC")

        emoji = "🚨" if impact == "EXTREME" else "⚠️"

        # Truncate tweet to avoid walls of text
        if len(tweet) > 200:
            tweet = tweet[:197] + "..."

        msg = (
            f"{emoji} <b>WHALE ALERT — {impact} IMPACT</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 {name}"
            + (f" (@{handle})" if handle else "") + "\n"
            f"💬 \"{tweet}\"\n\n"
            f"🎯 Tickers mentioned: {tickers}\n"
            f"📊 Impact score: {score}/100\n"
            f"🕐 {ts}"
        )
        return msg

    def _format_trade_entry(self, trade) -> str:
        ts = datetime.now().strftime("%H:%M:%S UTC")
        msg = (
            f"📥 <b>ENTRY — {trade.token_symbol}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💲 Price:       ${trade.entry_price:.8f}\n"
            f"💰 Size:        ${trade.position_size:,.2f}\n"
            f"🔒 Stop loss:   ${trade.stop_loss:.8f}\n"
            f"🎯 Take profit: ${trade.take_profit:.8f}\n"
            f"📊 Confidence:  {trade.confidence:.0f}%\n"
            f"📋 Reason:      {trade.entry_reason}\n"
            f"🐦 Twitter:     {trade.twitter_impact}\n"
            f"🕐 {ts}"
        )
        return msg

    def _format_trade_exit(self, trade) -> str:
        pnl     = trade.pnl_usd
        pnl_pct = trade.pnl_pct
        win     = pnl > 0

        emoji   = "✅" if win else "❌"
        sign    = "+" if pnl >= 0 else ""
        ts      = datetime.now().strftime("%H:%M:%S UTC")

        msg = (
            f"{emoji} <b>EXIT — {trade.token_symbol}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💲 Entry:   ${trade.entry_price:.8f}\n"
            f"💲 Exit:    ${trade.exit_price:.8f}\n"
            f"📊 PnL:     <b>{sign}${pnl:.2f}  ({sign}{pnl_pct:.1f}%)</b>\n"
            f"⏱ Duration: {trade.duration_minutes:.0f} min\n"
            f"📋 Reason:  {trade.exit_reason}\n"
            f"🕐 {ts}"
        )
        return msg

    def _format_scan_summary(self, stats: Dict) -> str:
        scanned     = stats["scanned"]
        passed_vamp = stats["passed_vamp"]
        rejected    = stats["rejected"]
        buy_signals = stats["buy_signals"]
        ts          = datetime.now().strftime("%H:%M UTC")

        reject_rate = f"{rejected/scanned*100:.0f}%" if scanned else "—"
        pass_rate   = f"{passed_vamp/scanned*100:.0f}%" if scanned else "—"

        msg = (
            f"📊 <b>Hourly Scan Summary</b>  {ts}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔍 Tokens scanned:  {scanned}\n"
            f"✅ Passed VAMP:     {passed_vamp}  ({pass_rate})\n"
            f"❌ Rejected:        {rejected}  ({reject_rate})\n"
            f"🚀 BUY signals:     {buy_signals}\n"
        )
        return msg

    def _format_session_report(self, report: Dict) -> str:
        perf = report.get("performance", {})
        ts   = datetime.now().strftime("%H:%M UTC")

        start_bal  = perf.get("starting_balance", 0)
        end_bal    = perf.get("ending_balance", 0)
        total_pnl  = perf.get("total_pnl", 0)
        pnl_pct    = perf.get("total_pnl_pct", 0)
        total_tr   = perf.get("total_trades", 0)
        wins       = perf.get("wins", 0)
        losses     = perf.get("losses", 0)
        win_rate   = perf.get("win_rate", 0)
        avg_win    = perf.get("avg_win", 0)
        avg_loss   = perf.get("avg_loss", 0)
        best       = perf.get("best_trade", 0)
        worst      = perf.get("worst_trade", 0)

        sign     = "+" if total_pnl >= 0 else ""
        emoji    = "📈" if total_pnl >= 0 else "📉"
        duration = report.get("session", {}).get("duration_minutes", 0)

        msg = (
            f"{emoji} <b>Session Report</b>  {ts}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⏱ Duration:    {duration:.0f} min\n"
            f"💰 Start bal:   ${start_bal:,.2f}\n"
            f"💰 End bal:     ${end_bal:,.2f}\n"
            f"📊 PnL:         <b>{sign}${total_pnl:.2f}  ({sign}{pnl_pct:.1f}%)</b>\n\n"
            f"🎯 Trades:      {total_tr}  ({wins}W / {losses}L)\n"
            f"📈 Win rate:    {win_rate:.1f}%\n"
            f"✅ Avg win:     ${avg_win:+.2f}\n"
            f"❌ Avg loss:    ${avg_loss:+.2f}\n"
            f"🏆 Best trade:  ${best:+.2f}\n"
            f"💀 Worst trade: ${worst:+.2f}\n"
        )
        return msg

    # ------------------------------------------------------------------
    # SENDER
    # ------------------------------------------------------------------

    def _send(self, text: str, thread_id: int, retries: int = 3):
        """Send a message with retry on transient errors."""
        payload = {
            "chat_id"              : CHAT_ID,
            "message_thread_id"    : thread_id,
            "text"                 : text,
            "parse_mode"           : "HTML",
            "disable_web_page_preview": True,
        }

        for attempt in range(1, retries + 1):
            try:
                resp = requests.post(
                    f"{BASE_URL}/sendMessage",
                    json=payload,
                    timeout=10
                )
                data = resp.json()

                if data.get("ok"):
                    print(f"[TG] ✅ Sent to thread {thread_id}")
                    return True

                # Telegram returned an error
                err = data.get("description", "unknown error")

                # Rate-limited — wait and retry
                if "Too Many Requests" in err:
                    retry_after = data.get("parameters", {}).get("retry_after", 5)
                    print(f"[TG] Rate limited — waiting {retry_after}s")
                    time.sleep(retry_after)
                    continue

                # Non-retryable errors
                print(f"[TG] ❌ Telegram error: {err}")
                return False

            except requests.exceptions.RequestException as e:
                print(f"[TG] Network error (attempt {attempt}/{retries}): {e}")
                if attempt < retries:
                    time.sleep(2 ** attempt)

        print(f"[TG] ❌ Failed after {retries} attempts")
        return False

    def send_startup(self):
        """Send a startup ping to both channels."""
        ts  = datetime.now().strftime("%Y-%m-%d %H:%M UTC")
        sig = f"⚡ <b>EDGE online</b>  {ts}\nScanning for signals..."
        pnl = f"⚡ <b>EDGE online</b>  {ts}\nPnL tracking active."
        self._send(sig, thread_id=SIGNAL_THREAD)
        self._send(pnl, thread_id=PNL_THREAD)


# ============================================
# SINGLETON
# ============================================

_notifier: Optional[TelegramNotifier] = None

def get_notifier() -> TelegramNotifier:
    global _notifier
    if _notifier is None:
        _notifier = TelegramNotifier()
    return _notifier


# ============================================
# QUICK TEST
# ============================================

if __name__ == "__main__":
    n = TelegramNotifier()
    print("Sending startup ping to both channels...")
    n.send_startup()
    print("Done. Check your Telegram channels.")
