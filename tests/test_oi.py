import pandas as pd
import pytest

from pickfilter import oi


def future(date, expiry, close, open_=None, oi_=100, change=0, symbol="X"):
    open_ = open_ or close
    return dict(kind="future", symbol=symbol, expiry=pd.Timestamp(expiry), open=open_,
                high=max(open_, close), low=min(open_, close), close=close, value=1e6,
                oi=oi_, oi_change=change, date=pd.Timestamp(date))


def test_file_address_for_both_formats():
    assert oi.day_url(pd.Timestamp("2024-01-04")).endswith(
        "historical/DERIVATIVES/2024/JAN/fo04JAN2024bhav.csv.zip")
    assert oi.day_url(pd.Timestamp("2024-07-08")).endswith(
        "fo/BhavCopy_NSE_FO_0_0_0_20240708_F_0000.csv.zip")


def test_both_formats_give_the_same_table():
    day = pd.Timestamp("2024-07-08")
    new = pd.DataFrame([
        ["STF", "X", "2024-07-25", None, None, 100, 101, 99, 100, 5e5, 10, 1],
        ["STO", "X", "2024-07-25", 105, "CE", 2, 3, 1, 2, 5e5, 10, 1],
        ["STO", "X", "2024-07-25", 120, "CE", 2, 3, 1, 2, 5e5, 10, 1],  # too far away
        ["STO", "X", "2024-07-25", 100, "PE", 2, 3, 1, 2, 5e5, 10, 1],
        ["IDF", "BANKNIFTY", "2024-07-25", None, None, 1, 1, 1, 1, 5e5, 10, 1],
    ], columns=list(oi.NEW))
    old = new.rename(columns={a: b for a, b in zip(oi.NEW, oi.OLD)})
    old["INSTRUMENT"] = old["INSTRUMENT"].map(dict(STF="FUTSTK", STO="OPTSTK", IDF="FUTIDX"))
    old["EXPIRY_DT"], old["VAL_INLAKH"] = "25-Jul-2024", 5.0
    a, b = oi.parse_day(new, day), oi.parse_day(old, day)
    assert a.kind.tolist() == ["future", "option"] and a.strike.tolist()[1] == 105
    pd.testing.assert_frame_equal(a, b, check_dtype=False)


def test_rolling_to_the_next_month_adds_no_jump_and_no_new_oi():
    rows = []
    for day, near, far in [("2024-01-19", 100, 110), ("2024-01-22", 101, 111.1),
                           ("2024-01-23", 101, 111.1)]:
        rows += [future(day, "2024-01-25", near, oi_=500, change=-300),
                 future(day, "2024-02-29", far, oi_=500, change=300)]
    d = oi.join_contracts(pd.DataFrame(rows)).loc["X"]
    assert d.expiry.dt.month.tolist() == [1, 2]
    assert d.day_move.tolist() == pytest.approx([0.01, 0])
    assert d.oi_pct.tolist() == [0, 0]


def test_unadjusted_split_is_flagged_and_removed():
    rows = [future("2024-01-01", "2024-01-25", 100), future("2024-01-02", "2024-01-25", 102),
            future("2024-01-03", "2024-01-25", 52, open_=51)]
    d = oi.join_contracts(pd.DataFrame(rows)).loc["X"]
    assert d.split.tolist() == [False, True]
    assert d.close.iloc[-1] / d.close.iloc[0] == pytest.approx(52 / 51)
