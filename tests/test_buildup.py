import pandas as pd

from pickfilter.buildup import (
    PLANS, add_signals, follow, new_trades, paper_score, running_trades, watchlist,
)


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


# --- the 3-day trade ---

FLAT = (100, 101, 99, 100)


def test_trade_stop_target_and_time():
    # ATR 2 gives a stop at 97 and a target at 104.5
    assert follow([FLAT, (100, 101, 96, 98)], 2)["sold"] == 97
    assert follow([FLAT, (95, 96, 94, 95)], 2)["sold"] == 95  # opened below the stop
    assert follow([FLAT, (100, 105, 99, 104)], 2)["sold"] == 104.5
    assert follow([(100, 106, 96, 104)], 2)["status"] == "STOPPED"  # touched both
    assert follow([FLAT] * 3, 2)["status"] == "TIME UP"
    still = follow([FLAT] * 2, 2)
    assert still["status"] == "OPEN" and still["day"] == 2


def test_stop_is_never_more_than_8_percent_away():
    assert follow([FLAT], 20)["stop"] == 92


def futures_on(date, closes):
    return pd.DataFrame([dict(symbol="X", date=date, expiry=pd.Timestamp(e), close=c)
                         for e, c in closes.items()])


def test_new_trade_uses_a_contract_with_time_left_and_the_nearest_call():
    d = add_signals(table([(103, 100, 100.5), (104, 101, 103.5)]))
    last = d.index[-1][1]
    near, far = last + pd.Timedelta(days=5), last + pd.Timedelta(days=33)
    futures = futures_on(last, {near: 1035, far: 1040})
    options = pd.DataFrame(dict(symbol="X", expiry=[near, far, far], strike=[1035, 1040, 1080],
                                close=[1.0, 2.0, 3.0]))
    (p,) = new_trades(d, futures, options)
    assert (p["expiry"], p["close"], p["option"].close) == (far, 1040, 2.0)
    assert p["stop"] < p["close"] < p["skip_above"] and p["target"] > p["close"]


def test_running_trade_is_shown_in_todays_prices():
    d = table([(103, 100, 100.5), (104, 101, 103.5), (104.2, 103, 104)])
    d["open"] = d.close - 0.5
    d = add_signals(d)
    last = d.index[-1][1]
    futures = futures_on(last, {last + pd.Timedelta(days=30): 1040})
    for plan in PLANS:
        (t,) = running_trades(d, futures, plan)
        assert (t["status"], t["day"], t["buy"]) == ("OPEN", 1, 1035)


def test_20_day_version_has_no_target():
    big_move = [FLAT] + [(120, 121, 119, 120)] * 19
    assert follow(big_move[:19], 2, **PLANS["20-day"])["status"] == "OPEN"
    done = follow(big_move, 2, **PLANS["20-day"])
    assert (done["status"], done["sold"], done["day"]) == ("TIME UP", 120, 20)


def test_finished_trades_leave_the_list_but_stay_in_the_score(monkeypatch):
    # Enters at 103.5, then falls through the stop on the second day after buying.
    fall = [(104.2, 103, 104), (104, 90, 91), (92, 90, 91)]
    d = table([(103, 100, 100.5), (104, 101, 103.5), *fall])
    d["open"] = d.close
    monkeypatch.setattr("pickfilter.buildup.PAPER_START", d.index[0][1])
    d = add_signals(d)
    last = d.index[-1][1]
    futures = futures_on(last, {last + pd.Timedelta(days=30): 910})
    assert running_trades(d, futures, "20-day") == []
    gains, still_open = paper_score(d, "20-day")
    assert len(gains) == 1 and gains[0] < -0.02 and still_open == 0
