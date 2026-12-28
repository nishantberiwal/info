"""NSE end-of-day futures and options files (the "F&O bhavcopy").

Each day is cut down to stock futures, NIFTY futures and near-the-money stock
calls, and kept as data/fo/<YYYY-MM-DD>.csv.gz.
"""
import io
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

URL = "https://nsearchives.nseindia.com/content/"
NEW_FORMAT = pd.Timestamp("2024-07-08")
OLD = dict(INSTRUMENT="kind", SYMBOL="symbol", EXPIRY_DT="expiry", STRIKE_PR="strike",
           OPTION_TYP="side", OPEN="open", HIGH="high", LOW="low", CLOSE="close",
           VAL_INLAKH="value", OPEN_INT="oi", CHG_IN_OI="oi_change")
NEW = dict(FinInstrmTp="kind", TckrSymb="symbol", XpryDt="expiry", StrkPric="strike",
           OptnTp="side", OpnPric="open", HghPric="high", LwPric="low", ClsPric="close",
           TtlTrfVal="value", OpnIntrst="oi", ChngInOpnIntrst="oi_change")
# Bonus issues, demergers and a special dividend too small for the automatic check.
KNOWN_BREAKS = {
    ("MOTHERSUMI", "2022-01-14"), ("RECLTD", "2022-08-17"), ("AARTIIND", "2022-10-19"),
    ("IDFC", "2023-02-13"), ("ASTRAL", "2023-03-14"), ("POWERGRID", "2023-09-12"),
    ("PFC", "2023-09-21"), ("BERGEPAINT", "2023-09-22"), ("CONCOR", "2025-07-04"),
}
KINDS = dict(FUTSTK="future", STF="future", FUTIDX="index", IDF="index", OPTSTK="option",
             STO="option")


def day_url(day):
    if day >= NEW_FORMAT:
        return f"{URL}fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    month = f"{day:%b}".upper()
    return f"{URL}historical/DERIVATIVES/{day:%Y}/{month}/fo{day:%d}{month}{day:%Y}bhav.csv.zip"


def parse_day(raw, day):
    """Read either file format into one small table. `value` is in rupees."""
    new = "FinInstrmTp" in raw.columns
    names = NEW if new else OLD
    df = raw[list(names)].rename(columns=names)
    df["kind"] = df["kind"].str.strip().map(KINDS)
    df["expiry"] = pd.to_datetime(df["expiry"], format="%Y-%m-%d" if new else "%d-%b-%Y")
    if not new:
        df["value"] *= 1e5
    futures = df[(df.kind == "future") | ((df.kind == "index") & (df.symbol == "NIFTY"))]
    near = futures[futures.close > 0].sort_values("expiry").groupby("symbol").close.first()
    calls = df[(df.kind == "option") & (df.side == "CE") & (df.value > 0)]
    calls = calls[(calls.expiry - day).dt.days <= 70]
    price = calls.symbol.map(near)
    calls = calls[(calls.strike / price - 1).abs() <= 0.08]
    return pd.concat([futures, calls]).drop(columns="side")


def fetch_day(day, folder, session=requests):
    """Download one day unless it is already saved. Returns False if NSE has no file."""
    path = Path(folder) / f"{day:%Y-%m-%d}.csv.gz"
    if path.exists():
        return True
    for wait in (2, 5, 0):
        try:
            reply = session.get(day_url(day), headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        except requests.RequestException:
            if not wait:
                raise
            time.sleep(wait)
            continue
        if reply.status_code < 500 and reply.status_code != 429 or not wait:
            break
        time.sleep(wait)
    if reply.status_code == 404:
        return False
    reply.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(reply.content)) as z, z.open(z.namelist()[0]) as f:
        table = parse_day(pd.read_csv(f, low_memory=False), day)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    table.to_csv(part, index=False, compression="gzip")
    part.rename(path)
    return True


def load_futures(folder, first, last):
    """Saved futures rows for the days from `first` to `last`."""
    files = [p for p in sorted(Path(folder).glob("*.csv.gz"))
             if f"{first:%Y-%m-%d}" <= p.name[:10] <= f"{last:%Y-%m-%d}"]
    if not files:
        raise FileNotFoundError(f"No F&O files in {folder}. Run 'plan' first.")
    parts = []
    for path in files:
        df = pd.read_csv(path, parse_dates=["expiry"])
        parts.append(df[df.kind != "option"].assign(date=pd.Timestamp(path.name[:10])))
    return pd.concat(parts, ignore_index=True)


def load_calls(folder, date):
    """Near-the-money stock calls that traded on one day."""
    df = pd.read_csv(Path(folder) / f"{date:%Y-%m-%d}.csv.gz", parse_dates=["expiry"])
    return df[df.kind == "option"]


def join_contracts(futures, break_limit=0.25):
    """One continuous price series per symbol, with OI and turnover for all expiries.

    Each day's move is measured within one contract, so rolling to the next month
    adds no false jump. OI is summed over expiries, so rollover doesn't look like
    new buying. `split` marks a bonus, split or demerger: the price jump is removed,
    but that day's OI change is not real and should be ignored.
    """
    f = futures.sort_values(["symbol", "expiry", "date"])
    # Some rows have a close but no open, high or low.
    for c in ("open", "high", "low"):
        f[c] = f[c].where(f[c] > 0, f["close"])
    f["previous"] = f.groupby(["symbol", "expiry"]).close.shift(1)
    totals = f.groupby(["symbol", "date"]).agg(
        oi=("oi", "sum"), oi_change=("oi_change", "sum"), value=("value", "sum")
    )
    usable = f[(f.value > 0) & (f.close > 0) & (f.previous > 0) & ((f.expiry - f.date).dt.days >= 3)]
    near = usable.sort_values("expiry").drop_duplicates(["symbol", "date"])
    d = near.set_index(["symbol", "date"])[
        ["expiry", "open", "high", "low", "close", "previous"]
    ].join(totals).sort_index()
    d["raw_close"] = d["close"]
    d["split"] = (d.open / d.previous - 1).abs() > break_limit
    known = pd.MultiIndex.from_tuples([(s, pd.Timestamp(x)) for s, x in KNOWN_BREAKS])
    d["split"] |= d.index.isin(known)
    base = d.previous.where(~d.split, d.open)
    moves = d[["open", "high", "low", "close"]].div(base, axis=0)
    adjusted = moves.close.groupby(level="symbol").cumprod()
    before = adjusted.groupby(level="symbol").shift(1).fillna(1.0)
    for c in ("open", "high", "low", "close"):
        d[c] = moves[c] * before
    d["day_move"] = moves.close - 1
    d["oi_pct"] = d.oi_change / (d.oi - d.oi_change).where(lambda x: x > 0)
    return d.drop(columns="previous")
