import numpy as np
import pandas as pd
import pytest

from pickfilter import momentum


def table(days=330, stocks=30, seed=0):
    """Random prices in which a higher stock number means a stronger trend."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=days, name="date")
    parts = {}
    for n in range(stocks + 1):
        name = "NIFTY" if n == stocks else f"S{n:02d}"
        drift = 0 if name == "NIFTY" else 0.0002 * n
        close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.004, days)))
        parts[name] = pd.DataFrame(
            dict(open=close, high=close, low=close, close=close, raw_close=close * 2, value=1.0),
            index=dates)
    return pd.concat(parts, names=["symbol"])


def test_list_picks_the_strongest_and_needs_a_year():
    chosen = momentum.lists(momentum.scores(momentum.wide(table())))
    first = min(chosen)
    assert first >= pd.bdate_range("2024-01-01", periods=251)[-1]
    names = chosen[max(chosen)]
    assert len(names) == 20 and "NIFTY" not in names
    assert {"S29", "S28", "S27"} <= set(names) and not {"S00", "S01", "S02"} & set(names)


def test_scores_never_use_future_prices():
    close = momentum.wide(table())
    pd.testing.assert_frame_equal(momentum.scores(close.iloc[:300]), momentum.scores(close).iloc[:300])


def test_month_ends_include_the_latest_day_only_when_the_month_is_over():
    days = pd.DatetimeIndex(["2026-11-27", "2026-11-30", "2026-12-01", "2026-12-30"])
    assert momentum.month_ends(days) == [pd.Timestamp("2026-11-30")]
    assert momentum.month_ends(days.append(pd.DatetimeIndex(["2026-12-31"])))[-1] == pd.Timestamp("2026-12-31")


def test_breakout_status_and_level():
    d = table(stocks=3)
    def set_end(symbol, closes):
        for column in ("open", "high", "low", "close"):
            values = np.full(330, 100.0)
            values[-len(closes):] = closes
            d.loc[symbol, column] = values
        d.loc[symbol, "raw_close"] = d.loc[symbol, "close"].to_numpy() * 2
    set_end("S00", [105, 103])
    set_end("S01", [104, 106])
    set_end("S02", [110, 100])
    b = momentum.breakouts(d, ["S00", "S01", "S02"]).set_index("symbol")
    assert b.status.to_dict() == {"S00": "NEAR", "S01": "BROKE OUT", "S02": ""}
    assert b.level["S00"] == 210 and b.gap["S00"] == pytest.approx(105 / 103 - 1)


def test_performance_buys_the_next_open_and_charges_for_changes():
    d = table()
    chosen = momentum.lists(momentum.scores(momentum.wide(d)))
    start = max(chosen)
    p = momentum.performance(d, start)
    close = momentum.wide(d)
    i = close.index.get_loc(start) + 1
    names = chosen[start]
    expected = (close.iloc[-1][names] / close.iloc[i][names] - 1).mean() - momentum.COST / 2
    assert p.index.tolist() == [close.index[i]] and p.gain.iloc[0] == pytest.approx(expected)
    assert momentum.performance(d, d.index.get_level_values("date").max()).empty
