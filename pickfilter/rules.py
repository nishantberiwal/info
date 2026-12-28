"""The filter. Each rule uses only prices known at that day's close."""
from dataclasses import dataclass

import pandas as pd

RULES = {
    "market": "NIFTY is above its rising 50-day average",
    "trend": "Price > 50 > 150 > 200-day average, and the 200-day is rising",
    "leader": "Beat NIFTY over 6 months, and within 25% of the 52-week high",
    "breakout": "Closed above the highest high of the previous 20 days",
    "volume": "Volume at least 1.4x its 50-day average",
}
SETUP = ["market", "trend", "leader"]  # must be true before the breakout matters
WARMUP = 252  # trading days needed before the rules can be judged


@dataclass(frozen=True)
class Params:
    breakout_days: int = 20
    volume_ratio: float = 1.4
    exit_days: int = 10
    atr_multiple: float = 2.0
    max_stop: float = 0.08
    target_r: float = 2.0
    cost: float = 0.003  # round trip: taxes, charges and slippage


def evaluate(prices, index, p=Params()):
    """Return prices joined with one true/false column per rule, plus price levels."""
    d = prices.copy()
    close = d["close"]
    nifty = index["close"].reindex(d.index).ffill()
    nifty50 = index["close"].rolling(50).mean().reindex(d.index).ffill()
    ma50, ma150, ma200 = (close.rolling(n).mean() for n in (50, 150, 200))

    d["trigger"] = d["high"].rolling(p.breakout_days).max().shift(1)
    d["exit_low"] = d["low"].rolling(p.exit_days).min().shift(1)
    previous = close.shift(1)
    true_range = pd.concat(
        [d["high"] - d["low"], (d["high"] - previous).abs(), (d["low"] - previous).abs()], axis=1
    ).max(axis=1)
    d["atr"] = true_range.rolling(14).mean()

    d["market"] = (nifty > nifty50) & (nifty50 > nifty50.shift(20))
    d["trend"] = (close > ma50) & (ma50 > ma150) & (ma150 > ma200) & (ma200 > ma200.shift(20))
    beat = close / close.shift(126) > nifty / nifty.shift(126)
    d["leader"] = beat & (close >= 0.75 * d["high"].rolling(WARMUP).max())
    d["breakout"] = close > d["trigger"]
    d["volume_ratio"] = d["volume"] / d["volume"].rolling(50).mean().shift(1)
    d["volume_ok"] = d["volume_ratio"] >= p.volume_ratio
    d["ready"] = d["close"].rolling(WARMUP).count() == WARMUP
    return d


def column(rule):
    return "volume_ok" if rule == "volume" else rule


def signal(d, rules):
    """True on days when every named rule passes."""
    out = d["ready"].copy()
    for rule in rules:
        out &= d[column(rule)]
    return out


def stop_price(entry, atr, p=Params()):
    """2x the average daily range below entry, but never more than 8% away."""
    return max(entry - p.atr_multiple * atr, entry * (1 - p.max_stop))
