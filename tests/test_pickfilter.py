import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pickfilter import data
from pickfilter.__main__ import main
from pickfilter.backtest import longest_losing_streak, run, simulate, stats, verdict
from pickfilter.check import check, read_picks
from pickfilter.rules import RULES, Params, evaluate, signal, stop_price

FREE = Params(cost=0)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("prices")
    data.make_sample(folder, stocks=6, days=1200)
    return folder, *data.load(folder)


def candles(rows, atr=5.0, exit_low=0.0):
    """rows of (open, high, low, close); signal on the first day."""
    d = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
    d.index = pd.bdate_range("2024-01-01", periods=len(d))
    d["atr"], d["exit_low"] = atr, exit_low
    s = pd.Series(False, index=d.index)
    s.iloc[0] = True
    return d, s, pd.Series(100.0, index=d.index)


def rising(days=400, step=0.002, volume=1000.0):
    close = 100 * np.exp(step * np.arange(days))
    return pd.DataFrame(
        dict(open=close, high=close * 1.001, low=close * 0.999, close=close, volume=volume),
        index=pd.bdate_range("2022-01-03", periods=days),
    )


# --- rules ---

def test_signals_never_use_future_prices(sample):
    _, index, prices = sample
    df = prices["SAMPLE01"]
    full = evaluate(df, index)
    for n in (400, 777, 1100):
        cut = evaluate(df.iloc[:n], index.iloc[:n])
        pd.testing.assert_frame_equal(cut, full.iloc[:n])


def test_strong_stock_breaking_out_on_volume_passes_every_rule():
    stock, index = rising(step=0.003), rising(step=0.001)
    stock.iloc[-1, stock.columns.get_loc("volume")] = 1400
    d = evaluate(stock, index)
    assert signal(d, RULES).iloc[-1]
    assert not signal(d, RULES).iloc[-2]  # ordinary volume


def test_falling_market_and_weak_stock_fail():
    d = evaluate(rising(step=-0.002), rising(step=-0.001)).iloc[-1]
    assert not (d["market"] or d["trend"] or d["leader"] or d["breakout"])


def test_no_signal_without_a_year_of_prices():
    d = evaluate(rising(days=251, step=0.003, volume=1000), rising(days=251))
    assert not signal(d, []).any()


def test_stop_is_two_atr_but_at_most_8_percent():
    assert stop_price(100, 2) == 96
    assert stop_price(100, 10) == 92


# --- trades ---

def test_buys_at_next_open_and_stops_out():
    d, s, n = candles([(90, 91, 89, 90), (100, 102, 99, 101), (100, 101, 90, 95)])
    (t,) = simulate(d, s, n, p=FREE)
    assert (t["entry"], t["exit"], t["why"]) == (100, 92, "stop")
    assert t["gain"] == pytest.approx(-0.08) and t["r"] == pytest.approx(-1)


def test_gap_below_stop_fills_at_the_open():
    d, s, n = candles([(90, 91, 89, 90), (100, 102, 99, 101), (85, 86, 84, 85)])
    assert simulate(d, s, n, p=FREE)[0]["exit"] == 85


def test_stop_counts_first_when_a_day_touches_stop_and_target():
    d, s, n = candles([(90, 91, 89, 90), (100, 130, 90, 120)])
    assert simulate(d, s, n, "target", FREE)[0]["why"] == "stop"


def test_target_is_twice_the_risk():
    d, s, n = candles([(90, 91, 89, 90), (100, 101, 99, 100), (101, 120, 100, 118)])
    t = simulate(d, s, n, "target", FREE)[0]
    assert t["exit"] == pytest.approx(116) and t["r"] == pytest.approx(2)


def test_trailing_exit_sells_at_the_open_after_the_weak_close():
    d, s, n = candles(
        [(90, 91, 89, 90), (100, 101, 99, 100), (100, 101, 96, 97), (98, 99, 97, 98)], exit_low=98
    )
    t = simulate(d, s, n, p=FREE)[0]
    assert (t["exit"], t["why"], t["days"]) == (98, "rule", 2)


def test_hold3_sells_three_days_after_buying():
    d, s, n = candles([(100, 101, 99, 100)] * 6)
    assert simulate(d, s, n, "hold3", FREE)[0]["days"] == 3


def test_costs_are_taken_off():
    d, s, n = candles([(100, 101, 99, 100)] * 6)
    assert simulate(d, s, n, "hold3", Params(cost=0.003))[0]["gain"] == pytest.approx(-0.003)


def test_signal_on_the_last_day_is_not_traded():
    d, s, n = candles([(100, 101, 99, 100)])
    assert simulate(d, s, n) == []


def test_one_trade_at_a_time_per_stock(sample):
    _, index, prices = sample
    t = run(prices, index, rules=[])
    for _, g in t.groupby("symbol"):
        assert (g.entry_date.iloc[1:].to_numpy() > g.exit_date.iloc[:-1].to_numpy()).all()


# --- results ---

def trades(r, months=24, per_month=6, nifty=0.0):
    rng = np.random.default_rng(0)
    dates = [m for m in pd.date_range("2022-01-01", periods=months, freq="MS")] * per_month
    values = rng.normal(r, 1, len(dates))
    return pd.DataFrame(dict(entry_date=dates, exit_date=dates, r=values, gain=values * 0.05,
                             nifty=nifty, days=5))


def test_verdicts():
    assert verdict(trades(1.0, per_month=1)).startswith("NOT ENOUGH")
    assert verdict(trades(-1.0)).startswith("FAILED")
    assert verdict(trades(0.05) .assign(r=lambda t: t.r - t.r.mean() + 0.02)).startswith("UNPROVEN")
    assert verdict(trades(1.0)).startswith("PROMISING")
    assert verdict(trades(1.0, nifty=0.2)).startswith("WEAK")


def test_losing_streak_and_empty_stats():
    t = pd.DataFrame(dict(gain=[1, -1, -1, 1, -1], exit_date=range(5)))
    assert longest_losing_streak(t) == 2
    assert stats(t.iloc[:0]) == {"trades": 0}


# --- checking picks ---

def test_check_status_and_levels():
    stock, index = rising(step=0.003), rising(step=0.001)
    waiting = check("X", stock, index)
    assert waiting["status"] == "WAIT"
    assert waiting["level"] == pytest.approx(stock["high"].iloc[-1])
    stock.iloc[-1, stock.columns.get_loc("volume")] = 1400
    assert check("X", stock, index)["status"] == "ENTER"
    assert check("X", rising(step=-0.001), index)["status"] == "SKIP"


def test_check_on_a_past_date_shows_what_happened_next():
    stock, index = rising(step=0.003), rising(step=0.001)
    r = check("X", stock, index, date=stock.index[-6])
    assert list(r["after"]) == [1, 3, 5]
    assert r["after"][5][0] == pytest.approx(np.exp(0.003 * 4) - 1)


def test_read_picks(tmp_path):
    f = tmp_path / "picks.csv"
    f.write_text("Symbol,Date\nreliance,2024-05-01\nTCS,\n")
    assert read_picks(f) == [("RELIANCE", pd.Timestamp("2024-05-01")), ("TCS", None)]


# --- data ---

def test_clean_rejects_bad_tables():
    with pytest.raises(ValueError, match="volume"):
        data.clean(rising().drop(columns="volume"))
    with pytest.raises(ValueError, match="above zero"):
        data.clean(rising() * 0)


def test_unadjusted_split_is_noticed():
    df = rising()
    assert data.price_breaks(df) == []
    df.iloc[300:, :4] /= 2
    assert data.price_breaks(df) == [df.index[300]]


def test_unfinished_day_is_dropped():
    df = rising(days=3)
    day = df.index[-1].date()
    at = lambda h: dt.datetime.combine(day, dt.time(h), data.IST)
    assert len(data.drop_unfinished_day(df, at(11))) == 2
    assert len(data.drop_unfinished_day(df, at(16))) == 3


def test_yahoo_reply_is_adjusted_and_dated_in_indian_time():
    # 2024-06-03 and 2024-06-04, 9:15 am in India
    df = data.parse_yahoo({
        "timestamp": [1717386300, 1717472700],
        "indicators": {
            "quote": [dict(open=[100, 50], high=[110, 55], low=[90, 45], close=[100, 50],
                           volume=[10, 20])],
            "adjclose": [{"adjclose": [50, 50]}],
        },
    })
    assert [str(d.date()) for d in df.index] == ["2024-06-03", "2024-06-04"]
    assert df["high"].tolist() == [55, 55] and df["close"].tolist() == [50, 50]
    with pytest.raises(ValueError):
        data.parse_yahoo({"indicators": {}})


def test_kite_download_is_split_into_allowed_parts():
    calls = []

    class FakeKite:
        def instruments(self, exchange):
            return [dict(tradingsymbol="NIFTY 50", instrument_token=256265)]

        def historical_data(self, token, start, end, interval):
            calls.append((start, end))
            when = dt.datetime.combine(start, dt.time(), data.IST)
            return [dict(date=when, open=1, high=1, low=1, close=1, volume=0)]

    kite = FakeKite()
    today = dt.date(2025, 6, 2)
    df = data.fetch_kite(kite, data.kite_tokens(kite), "NIFTY", 10, today)
    assert all((e - s).days < 2000 for s, e in calls)
    assert calls[-1][1] == today and len(df) == len(calls) == 2
    with pytest.raises(ValueError, match="not an NSE symbol"):
        data.fetch_kite(kite, data.kite_tokens(kite), "NOPE", 1, today)


def test_commands_run(sample, capsys, tmp_path):
    folder = str(sample[0])
    assert main(["backtest", "--data", folder, "--save", str(tmp_path / "t.csv")]) == 0
    assert main(["check", "sample01", "--data", folder, "--date", "2024-06-03"]) == 0
    assert main(["check", "MISSING", "--data", folder]) == 1
    assert main(["backtest", "--data", str(tmp_path / "none")]) == 2
    assert "WHICH RULES HELP" in capsys.readouterr().out
