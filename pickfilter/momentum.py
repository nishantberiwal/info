"""Monthly momentum list: the 20 strongest F&O stocks of the past 6 and 12 months.

Each return is divided by the stock's volatility, turned into a score against the
other stocks, and the two scores are added. This follows the idea of NSE's
momentum indices. The list is fixed on the last trading day of a month, bought
in equal amounts at the next open, and held until the next month's list.
"""
import numpy as np
import pandas as pd

TOP = 20
YEAR, HALF = 250, 126  # trading days
COST = 0.003  # round trip, charged on the part of the list that changes
NEAR = 0.03


def wide(d, column="close"):
    """One column per stock, one row per day, without NIFTY."""
    return d[column].unstack("symbol").sort_index().drop(columns="NIFTY", errors="ignore")


def scores(close):
    """Momentum score for every stock and day. Empty without a year of prices."""
    traded = close.notna()
    ready = traded & (traded.rolling(YEAR).sum() >= YEAR - 10)
    volatility = close.pct_change(fill_method=None).rolling(YEAR, min_periods=YEAR - 10).std()
    last = close.ffill()

    def score(days):
        x = ((last / last.shift(days) - 1) / volatility).where(ready)
        return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1), axis=0)

    return score(HALF) + score(YEAR)


def month_ends(dates):
    """Last trading day of each month. The latest day counts if the next weekday
    falls in a new month."""
    after = list(dates[1:]) + [dates[-1] + pd.offsets.BDay(1)]
    return [a for a, b in zip(dates, after) if a.month != b.month]


def lists(score):
    """{month end: the top 20, strongest first}"""
    out = {}
    for day in month_ends(score.index):
        ranked = score.loc[day].dropna()
        if len(ranked) > TOP:
            out[day] = list(ranked.nlargest(TOP).index)
    return out


def breakouts(d, symbols):
    """How close each stock is to closing above its 20-day high, nearest first.

    `level` is the price tomorrow's close must beat. `year_high` is true when that
    level is also the highest price of the past year.
    """
    last = d.index.get_level_values("date").max()
    rows = []
    for symbol in symbols:
        t = d.loc[symbol]
        if t.index[-1] != last or len(t) < 21:
            continue
        now, scale = t.iloc[-1], t.raw_close.iloc[-1] / t.close.iloc[-1]
        before = t.high.iloc[-21:-1].max()
        level = t.high.tail(20).max()
        gap = level / now.close - 1
        status = "BROKE OUT" if now.close > before else "NEAR" if gap <= NEAR else ""
        rows.append(dict(symbol=symbol, status=status, close=now.raw_close, level=level * scale,
                         gap=gap, year_high=level >= t.high.tail(YEAR).max()))
    return pd.DataFrame(rows).sort_values("gap", ignore_index=True)


def performance(d, start):
    """Monthly returns after costs for lists fixed on or after `start`, next to NIFTY.

    The latest month runs to the latest close.
    """
    close, open_ = wide(d), wide(d, "open")
    last_price = close.ffill()
    nifty = d.loc["NIFTY"]
    dates = close.index
    held, rows = pd.Series(dtype=float), []
    chosen = [(day, names) for day, names in lists(scores(close)).items() if day >= start]
    for n, (day, names) in enumerate(chosen):
        i = dates.get_loc(day) + 1
        if i >= len(dates):
            break  # bought tomorrow
        names = [s for s in names if pd.notna(open_.iloc[i][s])]
        weights = pd.Series(1 / len(names), index=names)
        changed = weights.sub(held, fill_value=0).abs().sum() / 2
        if n + 1 < len(chosen) and dates.get_loc(chosen[n + 1][0]) + 1 < len(dates):
            j = dates.get_loc(chosen[n + 1][0]) + 1
            end = open_.iloc[j].fillna(last_price.iloc[j])
            market = nifty.open.loc[dates[j]]
        else:
            end, market = last_price.iloc[-1], nifty.close.iloc[-1]
        gain = (end[names] / open_.iloc[i][names] - 1).mean() - changed * COST
        rows.append((dates[i], gain, market / nifty.open.loc[dates[i]] - 1))
        held = weights
    return pd.DataFrame(rows, columns=["start", "gain", "nifty"]).set_index("start")
