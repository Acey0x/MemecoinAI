"""
AI CHART ANALYZER
=================

Analyzes candlestick charts to detect:
- Re-buy signals (dips, consolidation, breakouts)
- Pattern recognition (flags, triangles, support/resistance)
- Momentum shifts
- Risk/reward zones

Uses price action + volume + indicators
"""

import requests
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional

class ChartAnalyzer:
    """AI-powered chart analysis for re-buy signals"""
    
    def __init__(self):
        self.dexscreener_base = "https://api.dexscreener.com/latest/dex"
    
    def analyze_chart(self, token_address: str) -> Dict:
        """
        Complete chart analysis returning actionable signals
        
        Returns:
            {
                're_buy_signal': bool,
                'confidence': 0-100,
                'reason': str,
                'patterns': List[str],
                'support': float,
                'resistance': float,
                'entry_zone': (float, float),
                'stop_loss': float,
                'target': float
            }
        """
        
        print(f"\n{'='*60}")
        print(f"AI CHART ANALYSIS: {token_address[:10]}...")
        print(f"{'='*60}\n")
        
        # Get price data
        price_data = self._fetch_price_history(token_address)
        
        if not price_data or len(price_data) < 20:
            return {'re_buy_signal': False, 'reason': 'Insufficient data'}
        
        # Convert to DataFrame
        df = pd.DataFrame(price_data)
        
        # Calculate indicators
        df = self._add_indicators(df)
        
        # Detect patterns
        patterns = self._detect_patterns(df)
        
        # Find support/resistance
        support, resistance = self._find_support_resistance(df)
        
        # Check for re-buy signals
        re_buy, confidence, reason = self._check_rebuy_signal(df, patterns, support, resistance)
        
        # Calculate entry/stop/target
        entry_zone, stop_loss, target = self._calculate_levels(df, support, resistance, re_buy)
        
        result = {
            're_buy_signal': re_buy,
            'confidence': confidence,
            'reason': reason,
            'patterns': patterns,
            'support': support,
            'resistance': resistance,
            'entry_zone': entry_zone,
            'stop_loss': stop_loss,
            'target': target,
            'current_price': df.iloc[-1]['price'],
            'volume_trend': 'INCREASING' if df.iloc[-1]['volume'] > df['volume'].mean() else 'DECREASING'
        }
        
        self._print_analysis(result)
        
        return result
    
    def _fetch_price_history(self, token_address: str, periods: int = 100) -> List[Dict]:
        """Fetch historical price data"""
        
        # Simulate price history for now
        # In production, fetch from DexScreener or on-chain
        
        current_price = 0.000123
        data = []
        
        for i in range(periods):
            volatility = 0.03
            change = np.random.randn() * volatility
            price = current_price * (1 + change)
            volume = np.random.randint(10000, 100000)
            
            data.append({
                'timestamp': datetime.now() - timedelta(minutes=(periods - i) * 5),
                'price': price,
                'volume': volume
            })
            
            current_price = price
        
        return data
    
    def _add_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Add technical indicators"""
        
        # Simple Moving Averages
        df['sma_9'] = df['price'].rolling(window=9).mean()
        df['sma_21'] = df['price'].rolling(window=21).mean()
        
        # RSI
        delta = df['price'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        df['rsi'] = 100 - (100 / (1 + rs))
        
        # Volume MA
        df['volume_ma'] = df['volume'].rolling(window=20).mean()
        
        return df
    
    def _detect_patterns(self, df: pd.DataFrame) -> List[str]:
        """Detect chart patterns"""
        
        patterns = []
        
        if len(df) < 20:
            return patterns
        
        recent = df.tail(20)
        
        # Dip Buy
        if df.iloc[-1]['rsi'] < 35:
            patterns.append('DIP_BUY')
        
        # Consolidation
        range_pct = (recent['price'].max() - recent['price'].min()) / recent['price'].mean()
        if range_pct < 0.1:
            patterns.append('CONSOLIDATION')
        
        # Golden Cross
        if df.iloc[-2]['sma_9'] < df.iloc[-2]['sma_21'] and df.iloc[-1]['sma_9'] > df.iloc[-1]['sma_21']:
            patterns.append('GOLDEN_CROSS')
        
        return patterns
    
    def _find_support_resistance(self, df: pd.DataFrame) -> Tuple[float, float]:
        """Find key support and resistance levels"""
        
        recent = df.tail(50)
        support = recent['price'].min()
        resistance = recent['price'].max()
        
        return support, resistance
    
    def _check_rebuy_signal(self, df: pd.DataFrame, patterns: List[str], 
                           support: float, resistance: float) -> Tuple[bool, int, str]:
        """Check if current situation is good for re-buy"""
        
        current = df.iloc[-1]
        confidence = 0
        reasons = []
        
        # Pattern-based signals
        if 'DIP_BUY' in patterns:
            confidence += 30
            reasons.append("Oversold dip")
        
        if 'CONSOLIDATION' in patterns:
            confidence += 20
            reasons.append("Consolidation")
        
        if 'GOLDEN_CROSS' in patterns:
            confidence += 25
            reasons.append("Golden cross")
        
        # Price near support
        if current['price'] < support * 1.05:
            confidence += 15
            reasons.append("Near support")
        
        # RSI oversold
        if current['rsi'] < 40:
            confidence += 15
            reasons.append("RSI oversold")
        
        # Volume spike
        if current['volume'] > current['volume_ma'] * 1.5:
            confidence += 10
            reasons.append("Volume spike")
        
        confidence = max(0, min(100, confidence))
        re_buy = confidence >= 60
        reason = " | ".join(reasons) if reasons else "No clear signal"
        
        return re_buy, confidence, reason
    
    def _calculate_levels(self, df: pd.DataFrame, support: float, resistance: float, 
                         re_buy: bool) -> Tuple[Tuple[float, float], float, float]:
        """Calculate entry zone, stop loss, and target"""
        
        current_price = df.iloc[-1]['price']
        
        if re_buy:
            entry_low = current_price * 0.98
            entry_high = current_price * 1.02
            stop_loss = min(support * 0.95, current_price * 0.90)
            target = max(resistance, current_price * 1.20)
        else:
            entry_low = entry_high = current_price
            stop_loss = current_price * 0.90
            target = current_price * 1.10
        
        return (entry_low, entry_high), stop_loss, target
    
    def _print_analysis(self, result: Dict):
        """Print analysis results"""
        
        print(f"📊 PRICE: ${result['current_price']:.8f}")
        print(f"📈 SUPPORT: ${result['support']:.8f}")
        print(f"📉 RESISTANCE: ${result['resistance']:.8f}")
        
        if result['patterns']:
            print(f"\n🔍 PATTERNS: {', '.join(result['patterns'])}")
        
        print(f"\n{'─'*60}")
        
        if result['re_buy_signal']:
            print(f"✅ RE-BUY: {result['confidence']}%")
            print(f"   {result['reason']}")
            print(f"\n📍 ENTRY: ${result['entry_zone'][0]:.8f} - ${result['entry_zone'][1]:.8f}")
            print(f"🛑 STOP: ${result['stop_loss']:.8f}")
            print(f"🎯 TARGET: ${result['target']:.8f}")
        else:
            print(f"❌ NO SIGNAL ({result['confidence']}%)")
        
        print(f"{'='*60}\n")

if __name__ == "__main__":
    analyzer = ChartAnalyzer()
    result = analyzer.analyze_chart("0x1234567890abcdef")
