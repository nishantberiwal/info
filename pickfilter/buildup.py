"""Long buildup picks, and when to enter them.

Pick:  price, total open interest and turnover all rose. Take the day's 5 biggest
       OI increases. Days with a bonus, split or demerger don't count.
Dip:   within 5 days, a close at least 2% below the pick-day close, without
       breaking the pick-day low by more than 3%.
Enter: after the dip, still within 5 days of the pick, the first close above the
       previous day's high. Buy at the next open, unless it opens more than half
       an average day's range (ATR) higher.
Exit:  stop at 1.5 ATR below the buy price (8% at most), target at 1.5x that risk,
       otherwise the close of day 3. The buying day is day 1.
"""
import pandas as pd

TOP = 5
WINDOW = 5
DIP = 0.02
MAX_BREAK = 0.03
STOP_ATR = 1.5
MAX_STOP = 0.08
TARGET_R = 1.5
MAX_GAP_ATR = 0.5
MAX_DAYS = 3
MIN_EXPIRY_DAYS = 10


def add_signals(d):
    """Add pick, dip and enter columns to the table from oi.join_contracts."""
    d = d.drop("NIFTY", level="symbol", errors="ignore").copy()
    by = d.groupby(level="symbol")
    seasoned = by.cumcount() >= 49
    buildup = (
        seasoned & (d.day_move > 0) & (d.oi_pct > 0) & (d.value > by.value.shift(1)) & ~d.split
    )
    rank = d.oi_pct.where(buildup).groupby(level="date").rank(ascending=False, method="first")
    d["pick"] = rank <= TOP

    def last_pick(column):
        return column.where(d.pick).groupby(level="symbol").ffill()

    before = by.close.shift(1)
    true_range = pd.concat(
        [d.high - d.low, (d.high - before).abs(), (d.low - before).abs()], axis=1
    ).max(axis=1)
    d["atr"] = true_range.groupby(level="symbol").rolling(14).mean().droplevel(0)

    day = by.cumcount().astype(float)
    d["age"] = day - last_pick(day)
    d["pick_close"], pick_low = last_pick(d.close), last_pick(d.low)
    live = d.age.between(1, WINDOW)
    d["dip"] = live & (d.close <= d.pick_close * (1 - DIP)) & (d.close > pick_low * (1 - MAX_BREAK))
    d["dipped_before"] = _recent(d.dip)
    recovered = live & d.dipped_before & (d.close > by.high.shift(1))
    d["entered_before"] = _recent(recovered)
    d["enter"] = recovered & ~d.entered_before & ~d.split
    return d


def _recent(flag):
    """True if the flag was set on any of the 5 previous days."""
    past = flag.astype(float).groupby(level="symbol").rolling(WINDOW).max().droplevel(0)
    return past.groupby(level="symbol").shift(1) > 0


def watchlist(d):
    """Every stock picked in the last 5 days, with what to do next. Prices are futures."""
    last = d.index.get_level_values("date").max()
    t = d.xs(last, level="date")
    t = t[t.pick | t.age.between(0, WINDOW) | t.enter].copy()
    scale = t.raw_close / t.close  # back from the joined series to real prices
    t["pick_price"] = t.pick_close * scale
    t["dip_price"] = t.pick_price * (1 - DIP)
    t["enter_above"] = t.high * scale
    t["status"] = "WAIT FOR DIP"
    t.loc[t.dip | t.dipped_before, "status"] = "DIPPED"
    t.loc[(t.status == "WAIT FOR DIP") & (t.raw_close <= t.dip_price), "status"] = "FELL TOO FAR"
    t.loc[t.entered_before, "status"] = "ENTERED"
    t.loc[t.age >= WINDOW, "status"] = "EXPIRED"
    t.loc[t.enter, "status"] = "ENTER"
    order = {"ENTER": 0, "DIPPED": 1, "WAIT FOR DIP": 2, "ENTERED": 3, "FELL TOO FAR": 4,
             "EXPIRED": 5}
    return last, t.sort_values("oi_pct", ascending=False).sort_values(
        "status", key=lambda s: s.map(order), kind="stable"
    )


def risk(price, atr):
    """Distance from the buy price to the stop."""
    return min(STOP_ATR * atr, MAX_STOP * price)


def follow(days, atr):
    """Follow one trade through its days so far (open, high, low, close per day).

    Returns the buy price, stop, target, status and sale price. If a day touches
    both the stop and the target, the stop counts.
    """
    buy = days[0][0]
    stop = buy - risk(buy, atr)
    target = buy + TARGET_R * (buy - stop)
    status, sold = "OPEN", None
    for n, (open_, high, low, close) in enumerate(days[:MAX_DAYS], start=1):
        if n > 1 and open_ <= stop:
            status, sold = "STOPPED", open_
        elif low <= stop:
            status, sold = "STOPPED", stop
        elif high >= target:
            status, sold = "TARGET HIT", max(open_, target)
        elif n == MAX_DAYS:
            status, sold = "DAY 3 CLOSE", close
        if sold is not None:
            break
    return dict(buy=buy, stop=stop, target=target, status=status, sold=sold, day=n)


def contract(futures, symbol, date):
    """The future to quote: the nearest one with at least 10 days left. (expiry, close)"""
    f = futures[(futures.symbol == symbol) & (futures.date == date) & (futures.close > 0)]
    f = f[(f.expiry - date).dt.days >= MIN_EXPIRY_DAYS].sort_values("expiry")
    return None if f.empty else (f.expiry.iloc[0], f.close.iloc[0])


def call_option(options, symbol, expiry, price):
    """The traded call nearest to the future's price, or None if none is within 3%."""
    o = options[(options.symbol == symbol) & (options.expiry == expiry)]
    if o.empty:
        return None
    best = o.loc[(o.strike - price).abs().idxmin()]
    return best if abs(best.strike / price - 1) <= 0.03 else None


def new_trades(d, futures, options):
    """Plans for the next trading day, from entry signals on the latest day."""
    last = d.index.get_level_values("date").max()
    plans = []
    for symbol, r in d.xs(last, level="date").query("enter").iterrows():
        quote = contract(futures, symbol, last)
        if quote is None:
            continue
        expiry, price = quote
        atr = r.atr * price / r.close
        gap = risk(price, atr)
        plans.append(dict(
            symbol=symbol, expiry=expiry, close=price, skip_above=price + MAX_GAP_ATR * atr,
            risk=gap, stop=price - gap, target=price + TARGET_R * gap,
            option=call_option(options, symbol, expiry, price),
        ))
    return plans


def running_trades(d, futures):
    """Trades signalled on the 3 days before the latest one, in today's prices."""
    dates = d.index.get_level_values("date").unique().sort_values()
    rows = []
    for symbol, signalled in d[d.enter & d.index.isin(dates[-MAX_DAYS - 1:-1], level="date")].index:
        t = d.loc[symbol]
        after = t[t.index > signalled]
        quote = contract(futures, symbol, dates[-1])
        if after.empty or quote is None or after.index[-1] != dates[-1]:
            continue
        s = t.loc[signalled]
        skipped = after.open.iloc[0] > s.close + MAX_GAP_ATR * s.atr
        trade = follow(after[["open", "high", "low", "close"]].to_numpy(), s.atr)
        if skipped:
            trade["status"] = "SKIPPED"
        scale = quote[1] / after.close.iloc[-1]
        for k in ("buy", "stop", "target", "sold"):
            trade[k] = None if trade[k] is None else trade[k] * scale
        rows.append(dict(symbol=symbol, expiry=quote[0], close=quote[1], **trade))
    return rows
