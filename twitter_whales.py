"""
TWITTER WHALE MONITOR
=====================

Monitors high-profile accounts for crypto mentions.
No fear - tracks Trump, Musk, politicians, influencers.

When they tweet about crypto = massive pumps.
"""

import requests
import json
import time
from datetime import datetime
from typing import List, Dict, Optional
import re

class TwitterWhaleMonitor:
    """Monitor influential accounts for crypto mentions"""
    
    def __init__(self, use_real_api=False):
        self.use_real_api = use_real_api
        
        # High-impact accounts to monitor
        self.whale_accounts = {
            'realDonaldTrump': {'name': 'Donald Trump', 'impact': 'EXTREME'},
            'elonmusk': {'name': 'Elon Musk', 'impact': 'EXTREME'},
            'VitalikButerin': {'name': 'Vitalik Buterin', 'impact': 'HIGH'},
            'cz_binance': {'name': 'CZ Binance', 'impact': 'EXTREME'},
            'SBF_FTX': {'name': 'SBF', 'impact': 'HIGH'},
            'VentureCoinist': {'name': 'Venture Coinist', 'impact': 'MEDIUM'},
            'APompliano': {'name': 'Anthony Pompliano', 'impact': 'MEDIUM'},
            'DocumentingBTC': {'name': 'Documenting Bitcoin', 'impact': 'MEDIUM'},
            'whale_alert': {'name': 'Whale Alert', 'impact': 'HIGH'},
            'WatcherGuru': {'name': 'Watcher Guru', 'impact': 'MEDIUM'},
        }
        
        # Crypto keywords to detect
        self.crypto_keywords = [
            'bitcoin', 'btc', 'ethereum', 'eth', 'crypto', 'cryptocurrency',
            'blockchain', 'satoshi', 'hodl', 'defi', 'nft', 'web3',
            'memecoin', 'altcoin', 'pump', 'moon', 'lambo'
        ]
        
        # Token ticker patterns
        self.ticker_pattern = r'\$[A-Z]{2,10}'
    
    def scan_whale_tweets(self, tg=None) -> List[Dict]:
        """Scan all whale accounts for recent crypto mentions"""
        
        print("\n" + "="*60)
        print("SCANNING WHALE ACCOUNTS FOR CRYPTO MENTIONS")
        print("="*60 + "\n")
        
        alerts = []
        
        for username, info in self.whale_accounts.items():
            mentions = self._check_account(username, info)
            if mentions:
                alerts.extend(mentions)
        
        # Sort by impact and recency
        alerts.sort(key=lambda x: (
            3 if x['impact'] == 'EXTREME' else 2 if x['impact'] == 'HIGH' else 1,
            x['timestamp']
        ), reverse=True)
        
        # Telegram notifications (only EXTREME/HIGH, dedup handled inside notifier)
        if tg:
            for alert in alerts:
                tg.notify_whale_alert(alert)
        
        return alerts
    
    def _check_account(self, username: str, info: Dict) -> List[Dict]:
        """Check single account for crypto mentions"""
        
        if self.use_real_api:
            return self._check_real_twitter(username, info)
        else:
            return self._simulate_whale_activity(username, info)
    
    def _check_real_twitter(self, username: str, info: Dict) -> List[Dict]:
        """Check real Twitter API (requires bearer token)"""
        
        # This would use tweepy or Twitter API v2
        # For now, placeholder
        
        mentions = []
        
        # TODO: Implement real Twitter API calls
        # tweets = api.user_timeline(screen_name=username, count=20)
        # for tweet in tweets:
        #     if self._contains_crypto(tweet.text):
        #         mentions.append(self._create_alert(username, info, tweet))
        
        return mentions
    
    def _simulate_whale_activity(self, username: str, info: Dict) -> List[Dict]:
        """Simulate whale account activity for demo"""
        
        # Randomly generate some mentions
        if hash(username + str(time.time())) % 10 > 7:  # 30% chance
            
            # Random crypto mention
            sample_tweets = [
                "Bitcoin is looking interesting right now",
                "Just bought some ETH",
                "$PEPE community is strong",
                "Crypto is the future",
                "AI tokens are undervalued",
                "Meme coins will have their day",
                "$DOGE to the moon"
            ]
            
            tweet_text = sample_tweets[hash(username) % len(sample_tweets)]
            
            alert = {
                'username': username,
                'name': info['name'],
                'impact': info['impact'],
                'tweet': tweet_text,
                'tickers': self._extract_tickers(tweet_text),
                'keywords': self._extract_keywords(tweet_text),
                'timestamp': datetime.now().isoformat(),
                'url': f"https://twitter.com/{username}/status/123456789"
            }
            
            print(f"🚨 {info['impact']} IMPACT: @{username}")
            print(f"   \"{tweet_text}\"")
            if alert['tickers']:
                print(f"   Tickers mentioned: {', '.join(alert['tickers'])}")
            print()
            
            return [alert]
        
        return []
    
    def _contains_crypto(self, text: str) -> bool:
        """Check if tweet contains crypto keywords"""
        text_lower = text.lower()
        
        # Check keywords
        for keyword in self.crypto_keywords:
            if keyword in text_lower:
                return True
        
        # Check for ticker symbols
        if re.search(self.ticker_pattern, text):
            return True
        
        return False
    
    def _extract_tickers(self, text: str) -> List[str]:
        """Extract $TICKER mentions from tweet"""
        matches = re.findall(self.ticker_pattern, text)
        return [m.replace('$', '') for m in matches]
    
    def _extract_keywords(self, text: str) -> List[str]:
        """Extract crypto keywords from tweet"""
        text_lower = text.lower()
        found = []
        
        for keyword in self.crypto_keywords:
            if keyword in text_lower:
                found.append(keyword)
        
        return found
    
    def get_impact_score(self, alert: Dict) -> int:
        """Calculate impact score for an alert"""
        
        score = 0
        
        # Base impact
        if alert['impact'] == 'EXTREME':
            score += 50
        elif alert['impact'] == 'HIGH':
            score += 30
        else:
            score += 10
        
        # Specific ticker mentions
        if alert['tickers']:
            score += len(alert['tickers']) * 20
        
        # Bullish keywords
        bullish = ['buy', 'moon', 'bullish', 'lfg', 'pump']
        for word in bullish:
            if word in alert['tweet'].lower():
                score += 10
        
        return min(100, score)

# Integration function
def monitor_whales_for_signals() -> List[Dict]:
    """Main function to monitor whales and return actionable signals"""
    
    monitor = TwitterWhaleMonitor()
    alerts = monitor.scan_whale_tweets()
    
    # Convert to actionable signals
    signals = []
    for alert in alerts:
        impact_score = monitor.get_impact_score(alert)
        
        if impact_score >= 50:  # High impact threshold
            signal = {
                'type': 'WHALE_MENTION',
                'source': alert['name'],
                'impact': alert['impact'],
                'score': impact_score,
                'tweet': alert['tweet'],
                'tickers': alert['tickers'],
                'action': 'BUY' if impact_score >= 70 else 'WATCH',
                'timestamp': alert['timestamp']
            }
            signals.append(signal)
    
    return signals

# Test function
if __name__ == "__main__":
    monitor = TwitterWhaleMonitor()
    
    print("Testing whale monitor...")
    alerts = monitor.scan_whale_tweets()
    
    print(f"\n{'='*60}")
    print(f"FOUND {len(alerts)} WHALE ALERTS")
    print(f"{'='*60}\n")
    
    for alert in alerts:
        score = monitor.get_impact_score(alert)
        print(f"{alert['impact']} - {alert['name']}: Score {score}")
        print(f"  \"{alert['tweet']}\"")
        print()
