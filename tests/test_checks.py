import numpy as np
import pandas as pd
import pytest

from pickfilter import buildup, checks


def prices(step):
    close = 100 + step * np.arange(60.0)
    t = pd.DataFrame(dict(high=close + 1, low=close - 1, close=close, value=1.0))
    t.index = pd.MultiIndex.from_product([["X"], pd.bdate_range("2026-01-01", periods=60)],
                                         names=["symbol", "date"])
    return t


def test_put_call_adds_strikes_in_both_file_formats():
    new = pd.DataFrame(dict(TckrSymb=["X"] * 4, OptnTp=["CE", "CE", "PE", None],
                            OpnIntrst=[60, 40, 80, 999]))
    old = new.rename(columns=dict(TckrSymb="SYMBOL", OptnTp="OPTION_TYP", OpnIntrst="OPEN_INT"))
    assert checks.put_call(new)["X"] == checks.put_call(old)["X"] == 0.8


def test_delivery_handles_spaces_and_missing_values():
    raw = pd.DataFrame({"SYMBOL": ["X", "Y", "Z"], " SERIES": [" EQ", " EQ", " BE"],
                        " TTL_TRD_QNTY": [200, 100, 100], " DELIV_QTY": [" 50", " -", " 10"]})
    assert checks.delivery(raw).to_dict() == {"X": 25}


def test_judge_uses_only_the_signal_day_and_earlier(monkeypatch):
    d = prices(1)
    dates = d.loc["X"].index
    asked = []

    def day(kind, date, folder):
        asked.append(date)
        return pd.Series({"X": 0.8 if kind == "putcall" else 60 if date == dates[40] else 50})

    monkeypatch.setattr(checks, "_day", day)
    assert all(checks.judge(d, "X", dates[40], "unused").values())
    assert max(asked) == dates[40]
    monkeypatch.setattr(checks, "_day", lambda *a: None)
    falling = list(checks.judge(prices(-1), "X", dates[40], "unused").values())
    assert falling == [None, False, None, False]


def test_score_splits_finished_trades(monkeypatch):
    trades = [("A", 1, 0.05), ("B", 1, -0.02), ("C", 1, None)]
    monkeypatch.setattr(buildup, "paper_trades", lambda d, plan: trades)
    monkeypatch.setattr(checks, "judge", lambda d, s, *a: dict.fromkeys(checks.NAMES, s == "A"))
    assert checks.score(None, "unused")[checks.NAMES[0]] == ([0.05], [-0.02])


def test_broken_file_counts_as_missing(monkeypatch, tmp_path):
    class Reply:
        content = b"PK\x03\x04\x90\x90 not a csv"
        raise_for_status = staticmethod(lambda: None)

    monkeypatch.setattr(checks.requests, "get", lambda *a, **k: Reply)
    monkeypatch.setattr(checks.time, "sleep", lambda s: None)
    assert checks._day("delivery", pd.Timestamp("2026-01-01"), tmp_path) is None
    assert checks._day("putcall", pd.Timestamp("2026-01-01"), tmp_path) is None
    assert not list(tmp_path.iterdir())
