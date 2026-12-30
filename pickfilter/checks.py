"""Four extra checks shown next to each new trade. They are notes, not filters.

Each did slightly better than no filter in 2020-22, 2023-24 and 2025-26, but so many
were tried that luck could explain it. The paper score compares ticks with crosses.
"""
import io
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

from . import buildup, oi

NAMES = ("Put-call ratio above 0.7", "MACD above zero", "Delivery above its 20-day average",
         "Money Flow Index above 50")
DELIVERY_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"


def macd(close):
    fast, slow = (close.ewm(span=n, min_periods=n).mean() for n in (12, 26))
    return fast - slow


def money_flow(t):
    """Share of the last 14 days' turnover, in percent, on days the typical price rose."""
    typical = (t.high + t.low + t.close) / 3
    rose = t.value.where(typical > typical.shift(1), 0)
    return 100 * rose.rolling(14).sum() / t.value.rolling(14).sum()


def put_call(raw):
    """Put open interest divided by call open interest per stock, all strikes and expiries."""
    new = "TckrSymb" in raw.columns
    symbol, side, count = (("TckrSymb", "OptnTp", "OpnIntrst") if new
                           else ("SYMBOL", "OPTION_TYP", "OPEN_INT"))
    total = raw[raw[side].isin(["CE", "PE"])].groupby([symbol, side])[count].sum().unstack()
    return (total.PE / total.CE.where(total.CE > 0)).dropna()


def delivery(raw):
    """Percent of each stock's traded shares that were delivered."""
    raw = raw.rename(columns=str.strip)
    raw = raw[raw.SERIES.str.strip() == "EQ"].drop_duplicates("SYMBOL")
    quantity, traded = (pd.to_numeric(raw[c], errors="coerce") for c in ("DELIV_QTY", "TTL_TRD_QNTY"))
    return (100 * quantity / traded).set_axis(raw.SYMBOL.str.strip()).dropna()


def _day(kind, day, folder):
    """One saved or downloaded day, or None if NSE has no usable file for it."""
    path = Path(folder) / kind / f"{day:%Y-%m-%d}.csv"
    if path.exists():
        return pd.read_csv(path, index_col=0).iloc[:, 0]
    url = oi.day_url(day) if kind == "putcall" else DELIVERY_URL.format(day)
    for wait in (2, 0):
        try:
            reply = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            reply.raise_for_status()
            body = reply.content
            if kind == "putcall":
                with zipfile.ZipFile(io.BytesIO(body)) as z:
                    body = z.read(z.namelist()[0])
            raw = pd.read_csv(io.BytesIO(body), low_memory=False)
            result = (put_call if kind == "putcall" else delivery)(raw)
            break
        except (requests.RequestException, zipfile.BadZipFile, ValueError, KeyError, AttributeError):
            time.sleep(wait)
    else:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    result.rename(kind).to_csv(path)
    return result


def judge(d, symbol, date, folder):
    """{check: True, False, or None when the data is missing}, as of the signal day."""
    t = d.loc[symbol].loc[:date]
    ratio = _day("putcall", date, folder)
    ratio = None if ratio is None else ratio.get(symbol)
    # 20 earlier days for the average, then the signal day itself
    days = d.index.get_level_values("date").unique().sort_values()
    days = days[days <= date][-21:]
    shares = [_day("delivery", x, folder) for x in days]
    *earlier, today = [None if s is None else s.get(symbol) for s in shares]
    earlier = [x for x in earlier if x is not None]
    normal = sum(earlier) / len(earlier) if len(earlier) >= 16 else None

    def above(value, level):
        return None if value is None or level is None or pd.isna(value) else bool(value > level)

    return dict(zip(NAMES, (above(ratio, 0.7), above(macd(t.close).iloc[-1], 0),
                            above(today, normal), above(money_flow(t).iloc[-1], 50))))


def score(d, folder, plan="20-day"):
    """{check: (gains of ticked trades, gains of crossed trades)} for finished paper trades."""
    out = {name: ([], []) for name in NAMES}
    for symbol, date, gain in buildup.paper_trades(d, plan):
        if gain is not None:
            for name, passed in judge(d, symbol, date, folder).items():
                if passed is not None:
                    out[name][0 if passed else 1].append(gain)
    return out
