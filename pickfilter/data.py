"""Daily price data: load from CSV, download from Yahoo or Kite, or make samples.

Every stock is one file, data/<SYMBOL>.csv, with the columns
date,open,high,low,close,volume. The index is data/NIFTY.csv.
"""
import datetime as dt
import os
import time
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import requests

INDEX = "NIFTY"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
COLUMNS = ["open", "high", "low", "close", "volume"]
TOKEN_FILE = Path(".kite_token")


def clean(df):
    """Check and tidy a price table. Raises ValueError if it can't be used."""
    df = df.rename(columns=lambda c: str(c).strip().lower())
    if "date" in df.columns:
        df = df.set_index("date")
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"missing columns: {', '.join(missing)}")
    idx = pd.DatetimeIndex(pd.to_datetime(df.index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    df.index.name = "date"
    df = df[COLUMNS].astype(float).dropna(subset=["open", "high", "low", "close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise ValueError("no price rows")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("prices must be above zero")
    return df


def load(folder, symbols=None):
    """Return (index prices, {symbol: prices})."""
    folder = Path(folder)
    if not (folder / f"{INDEX}.csv").exists():
        raise FileNotFoundError(
            f"{folder}/{INDEX}.csv not found. Run the 'fetch' or 'sample' command first."
        )
    if symbols is None:
        symbols = sorted(p.stem for p in folder.glob("*.csv") if p.stem != INDEX)
    prices = {}
    for name in [INDEX, *symbols]:
        path = folder / f"{name}.csv"
        if not path.exists():
            raise FileNotFoundError(f"No prices for {name}. Run: fetch {name}")
        try:
            prices[name] = clean(pd.read_csv(path))
        except ValueError as e:
            raise ValueError(f"{path}: {e}") from e
    return prices.pop(INDEX), prices


def price_breaks(df, limit=0.25):
    """Days that opened more than 25% away from the last close. In large stocks
    this nearly always means a demerger or split that was not adjusted."""
    gap = df["open"] / df["close"].shift(1) - 1
    return list(df.index[gap.abs() > limit])


def drop_unfinished_day(df, now=None):
    """Remove today's candle until the market has closed. A half-finished day
    has too little volume and a close that can still change."""
    now = now or dt.datetime.now(IST)
    if now.time() < dt.time(15, 45):
        df = df[df.index < pd.Timestamp(now.date())]
    return df


def save(df, folder, symbol):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    clean(df).to_csv(folder / f"{symbol}.csv")


def fetch_yahoo(symbol, years):
    ticker = "^NSEI" if symbol == INDEX else f"{symbol}.NS"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe='')}"
    for wait in (2, 5, 0):
        reply = requests.get(url, params={"range": f"{years}y", "interval": "1d"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        if reply.status_code not in (429, 500, 502, 503) or not wait:
            break
        time.sleep(wait)
    if reply.status_code == 404:
        raise ValueError(f"Yahoo has no prices for {ticker}")
    reply.raise_for_status()
    return parse_yahoo(reply.json()["chart"]["result"][0])


def parse_yahoo(result):
    """Turn Yahoo's reply into prices adjusted for splits and dividends."""
    if not result.get("timestamp"):
        raise ValueError("Yahoo returned no prices")
    days = pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_convert(IST)
    df = pd.DataFrame(result["indicators"]["quote"][0], index=days)
    adjusted = result["indicators"].get("adjclose")
    if adjusted:
        factor = pd.Series(adjusted[0]["adjclose"], index=days, dtype=float) / df["close"]
        for c in ("open", "high", "low", "close"):
            df[c] = df[c] * factor
    return clean(df)


def kite_client():
    from kiteconnect import KiteConnect

    key = os.environ.get("KITE_API_KEY")
    if not key:
        raise ValueError("Set KITE_API_KEY first")
    kite = KiteConnect(api_key=key)
    if TOKEN_FILE.exists():
        kite.set_access_token(TOKEN_FILE.read_text().strip())
    return kite


def kite_login(request_token=None):
    """Without a token, return the login URL. With one, save the day's access token."""
    kite = kite_client()
    if not request_token:
        return kite.login_url()
    secret = os.environ.get("KITE_API_SECRET")
    if not secret:
        raise ValueError("Set KITE_API_SECRET first")
    session = kite.generate_session(request_token, api_secret=secret)
    TOKEN_FILE.touch(mode=0o600)
    TOKEN_FILE.chmod(0o600)
    TOKEN_FILE.write_text(session["access_token"])
    return None


def kite_tokens(kite):
    """Kite's id for each NSE symbol."""
    return {i["tradingsymbol"]: i["instrument_token"] for i in kite.instruments("NSE")}


def fetch_kite(kite, tokens, symbol, years, today=None):
    """Kite limits each request for daily prices to 2000 days, so ask in parts."""
    name = "NIFTY 50" if symbol == INDEX else symbol
    if name not in tokens:
        raise ValueError(f"{name} is not an NSE symbol on Kite")
    today = today or dt.datetime.now(IST).date()
    rows, start = [], today - dt.timedelta(days=365 * years)
    while start <= today:
        end = min(start + dt.timedelta(days=1999), today)
        rows += kite.historical_data(tokens[name], start, end, "day")
        start = end + dt.timedelta(days=1)
    return clean(pd.DataFrame(rows, columns=["date", *COLUMNS]))


def make_sample(folder, stocks=30, days=2000, seed=7):
    """Random prices, for checking that the tool runs. They hold no real edge."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2025-12-31", periods=days)
    # Slow market swings, so that the rules see up, down and sideways periods.
    market = 0.0004 + 0.0008 * np.sin(np.arange(days) / 120) + rng.normal(0, 0.009, days)

    def table(returns, start):
        close = start * np.exp(np.cumsum(returns))
        open_ = np.r_[start, close[:-1]] * np.exp(rng.normal(0, 0.004, days))
        spread = np.abs(rng.normal(0, 0.007, (2, days)))
        high = np.maximum(open_, close) * (1 + spread[0])
        low = np.minimum(open_, close) * (1 - spread[1])
        volume = 1e6 * np.exp(rng.normal(0, 0.35, days) + 12 * np.abs(returns))
        return pd.DataFrame(
            dict(open=open_, high=high, low=low, close=close, volume=volume.round()),
            index=pd.DatetimeIndex(dates, name="date"),
        )

    save(table(market, 10000), folder, INDEX)
    for n in range(1, stocks + 1):
        returns = rng.uniform(0.7, 1.3) * market + rng.normal(0, 0.014, days)
        save(table(returns, rng.uniform(100, 3000)), folder, f"SAMPLE{n:02d}")
