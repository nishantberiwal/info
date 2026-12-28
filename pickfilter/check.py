"""Judge individual picks against the filter."""
import pandas as pd

from .rules import SETUP, Params, column, evaluate, stop_price

AHEAD = (1, 3, 5, 10)


def check(symbol, prices, index, date=None, p=Params()):
    """Judge one pick at the close of `date` (default: the latest day)."""
    d = evaluate(prices, index, p)
    n = len(d) - 1 if date is None else d.index.searchsorted(pd.Timestamp(date), side="right") - 1
    if n < 0:
        raise ValueError(f"{symbol}: no prices on or before {date}")
    row = d.iloc[n]
    if not row["ready"]:
        raise ValueError(f"{symbol}: needs a year of prices before {d.index[n].date()}")
    passed = {r: bool(row[column(r)]) for r in [*SETUP, "breakout", "volume"]}

    if not all(passed[r] for r in SETUP):
        status = "SKIP"
    elif passed["breakout"] and passed["volume"]:
        status = "ENTER"
    else:
        status = "WAIT"

    # While waiting, the level to beat is the 20-day high including today.
    if status == "ENTER":
        level = row["close"]
    else:
        level = d["high"].iloc[max(0, n - p.breakout_days + 1): n + 1].max()
    result = dict(
        symbol=symbol, date=d.index[n], status=status, passed=passed, close=row["close"],
        volume_ratio=row["volume_ratio"], level=level, stop=stop_price(level, row["atr"], p),
        after={},
    )
    # What happened next, if the pick is old enough: bought at the next open.
    nifty = index.reindex(d.index).ffill()
    for days in AHEAD:
        if n + days < len(d):
            stock = d["close"].iloc[n + days] / d["open"].iloc[n + 1] - 1
            market = nifty["close"].iloc[n + days] / nifty["open"].iloc[n + 1] - 1
            result["after"][days] = (stock, market)
    return result


def read_picks(path):
    """Read a CSV of picks with a symbol column and an optional date column."""
    df = pd.read_csv(path, dtype=str).rename(columns=lambda c: c.strip().lower())
    if "symbol" not in df.columns:
        raise ValueError(f"{path}: needs a 'symbol' column")
    dates = df["date"] if "date" in df.columns else [None] * len(df)
    return [
        (s.strip().upper(), None if pd.isna(when) else pd.Timestamp(when))
        for s, when in zip(df["symbol"], dates) if not pd.isna(s)
    ]
