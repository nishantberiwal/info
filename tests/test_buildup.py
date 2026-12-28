import pandas as pd

from pickfilter.buildup import add_signals, watchlist


def table(after, split_on_pick=False):
    """50 quiet days, a pick day (close 103, low 99), then rows of (high, low, close)."""
    rows = [(100.5, 99.5, 100, 0.0, 1.0)] * 50 + [(104, 99, 103, 0.1, 2.0)]
    rows += [(h, l, c, -0.01, 1.0) for h, l, c in after]
    d = pd.DataFrame(rows, columns=["high", "low", "close", "oi_pct", "value"])
    d["day_move"] = d.close.pct_change().fillna(0)
    d["split"] = False
    d.loc[50, "split"] = split_on_pick
    d["raw_close"] = d.close * 10
    d.index = pd.MultiIndex.from_product(
        [["X"], pd.bdate_range("2024-01-01", periods=len(d))], names=["symbol", "date"]
    )
    return d


def test_pick_then_dip_then_recovery():
    d = add_signals(table([(103, 100, 100.5), (102, 100, 101), (104, 101, 103)]))
    assert d.pick.sum() == 1 and d.pick.iloc[50]
    assert d.dip.iloc[51] and not d.enter.iloc[52]  # 101 is not above 103
    assert d.enter.iloc[53]


def test_no_entry_without_a_dip_or_after_five_days():
    assert not add_signals(table([(105, 102, 104), (107, 104, 106)])).enter.any()
    slow = [(103, 100, 100.5)] + [(101, 100, 100.5)] * 4 + [(104, 100, 103)]
    assert not add_signals(table(slow)).enter.any()


def test_deep_fall_is_not_a_dip():
    assert not add_signals(table([(100, 94, 95), (102, 96, 101)])).enter.any()


def test_bonus_or_split_day_is_never_a_pick():
    assert not add_signals(table([(103, 100, 100.5)], split_on_pick=True)).pick.any()


def test_watchlist_status_uses_real_prices():
    status = lambda rows: watchlist(add_signals(table(rows)))[1].loc["X"]
    fresh = status([])
    assert fresh.status == "WAIT FOR DIP" and round(fresh.dip_price, 2) == 1009.4
    dipped = status([(103, 100, 100.5)])
    assert dipped.status == "DIPPED" and dipped.enter_above == 1030
    assert status([(103, 100, 100.5), (104, 101, 103.5)]).status == "ENTER"
    assert status([(103, 100, 100.5), (104, 101, 103.5), (105, 103, 104)]).status == "ENTERED"
    assert status([(100, 94, 95)]).status == "FELL TOO FAR"
