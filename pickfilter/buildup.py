"""Long buildup picks, and when to enter them.

Pick:  price, total open interest and turnover all rose. Take the day's 5 biggest
       OI increases. Days with a bonus, split or demerger don't count.
Dip:   within 5 days, a close at least 2% below the pick-day close, without
       breaking the pick-day low by more than 3%.
Enter: after the dip, still within 5 days of the pick, the first close above the
       previous day's high. Buy at the next open.
"""
import pandas as pd

TOP = 5
WINDOW = 5
DIP = 0.02
MAX_BREAK = 0.03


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
