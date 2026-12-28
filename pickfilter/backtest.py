"""Replay the rules on past prices.

A signal at one day's close is bought at the next day's open. A stock is held
once at a time. If a day touches both the stop and the target, the stop counts.
"""
import numpy as np
import pandas as pd

from .rules import RULES, Params, evaluate, signal, stop_price

EXITS = {
    "trail": "sell after a close below the 10-day low",
    "target": "sell at a gain of 2x the risk",
    "hold3": "sell after 3 days",
    "hold10": "sell after 10 days",
}
MIN_TRADES = 100


def simulate(d, signals, index_open, exit_rule="trail", p=Params()):
    """Trades for one stock. All exit rules also keep the starting stop."""
    o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close"))
    atr, exit_low = d["atr"].to_numpy(), d["exit_low"].to_numpy()
    nifty = index_open.reindex(d.index).ffill().to_numpy()
    hold = {"hold3": 3, "hold10": 10}.get(exit_rule)
    trades, free_from = [], 0
    for s in np.flatnonzero(signals.to_numpy()):
        i = s + 1  # entry day
        if s < free_from or i >= len(d):
            continue
        entry = o[i]
        stop = stop_price(entry, atr[s], p)
        target = entry + p.target_r * (entry - stop)
        for j in range(i, len(d)):
            # An exit decided at the previous close is filled at this open.
            if j > i and (
                (exit_rule == "trail" and c[j - 1] < exit_low[j - 1]) or (hold and j - i >= hold)
            ):
                out, why = o[j], "rule"
                break
            if l[j] <= stop:
                out, why = min(o[j], stop), "stop"
                break
            if exit_rule == "target" and h[j] >= target:
                out, why = max(o[j], target), "target"
                break
        else:
            out, why = c[j], "still open"
        gain = out / entry - 1 - p.cost
        trades.append(
            dict(
                signal_date=d.index[s], entry_date=d.index[i], exit_date=d.index[j],
                entry=entry, stop=stop, exit=out, why=why, days=j - i,
                gain=gain, r=gain / (1 - stop / entry), nifty=nifty[j] / nifty[i] - 1,
            )
        )
        # Sold at the open: today's close may signal again. Otherwise wait a day.
        free_from = j if why == "rule" else j + 1
    return trades


def run(prices, index, rules=tuple(RULES), exit_rule="trail", p=Params(), evaluated=None):
    """Trades for every stock, oldest first."""
    rows = []
    for symbol, df in prices.items():
        d = evaluated[symbol] if evaluated else evaluate(df, index, p)
        for t in simulate(d, signal(d, rules), index["open"], exit_rule, p):
            rows.append({"symbol": symbol, **t})
    if not rows:
        return pd.DataFrame(columns=["symbol", "entry_date", "gain", "r", "nifty", "days", "why"])
    return pd.DataFrame(rows).sort_values(["entry_date", "symbol"], ignore_index=True)


def stats(t):
    if t.empty:
        return dict(trades=0)
    wins, losses = t.loc[t.gain > 0, "gain"], t.loc[t.gain <= 0, "gain"]
    return dict(
        trades=len(t),
        win_rate=len(wins) / len(t),
        avg_gain=t.gain.mean(),
        avg_win=wins.mean(),
        avg_loss=losses.mean(),
        avg_r=t.r.mean(),
        vs_nifty=(t.gain - t.nifty).mean(),
        days=t.days.mean(),
        losing_streak=longest_losing_streak(t),
    )


def longest_losing_streak(t):
    longest = current = 0
    for gain in t.sort_values("exit_date").gain:
        current = current + 1 if gain <= 0 else 0
        longest = max(longest, current)
    return longest


def likely_range(t, rounds=2000, seed=1):
    """95% range for the average R. Resamples whole months, because trades
    opened in the same month tend to win or lose together."""
    months = [g.to_numpy() for _, g in t.groupby(t.entry_date.dt.to_period("M")).r]
    if len(months) < 6:
        return None
    rng = np.random.default_rng(seed)
    sums, counts = np.array([m.sum() for m in months]), np.array([len(m) for m in months])
    pick = rng.integers(0, len(months), (rounds, len(months)))
    return tuple(np.percentile(sums[pick].sum(1) / counts[pick].sum(1), [2.5, 97.5]))


def split_date(index, test_share=0.3):
    """Dates from here on are the unseen test period."""
    days = index.index[252:]
    if len(days) < 250:
        raise ValueError("Need at least 2 years of prices to run the test")
    return days[int(len(days) * (1 - test_share))]


def verdict(test):
    """Judge the unseen period only."""
    if len(test) < MIN_TRADES:
        return f"NOT ENOUGH DATA: {len(test)} trades in the unseen period, need {MIN_TRADES}."
    low_high = likely_range(test)
    if low_high is None:
        return "NOT ENOUGH DATA: the trades fall in fewer than 6 months."
    s = stats(test)
    if s["avg_r"] <= 0:
        return "FAILED: it lost money on data it had not seen."
    if low_high[0] <= 0:
        return "UNPROVEN: it made money, but luck could explain it."
    if s["vs_nifty"] <= 0:
        return "WEAK: it made money, but NIFTY did better over the same days."
    return "PROMISING: it made money on unseen data and beat NIFTY. Paper trade it next."
