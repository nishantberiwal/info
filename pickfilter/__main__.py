"""Command line: python -m pickfilter <sample|login|fetch|check|backtest|oi-scan>"""
import argparse
import sys
from dataclasses import replace

import pandas as pd

from . import buildup, data, oi
from .backtest import EXITS, likely_range, run, split_date, stats, verdict
from .check import check, read_picks
from .rules import RULES, Params, evaluate


def pct(x):
    return "-" if x is None or pd.isna(x) else f"{x:+.1%}"


def line(name, s):
    if not s["trades"]:
        return f"  {name:<22}{0:>7}"
    return (
        f"  {name:<22}{s['trades']:>7}{s['win_rate']:>7.0%}{pct(s['avg_win']):>9}"
        f"{pct(s['avg_loss']):>9}{pct(s['avg_gain']):>9}{s['avg_r']:>+8.2f}"
        f"{pct(s['vs_nifty']):>10}{s['days']:>7.0f}"
    )


HEAD = (
    f"  {'':<22}{'trades':>7}{'wins':>7}{'avg win':>9}{'avg loss':>9}"
    f"{'average':>9}{'avg R':>8}{'vs NIFTY':>10}{'days':>7}"
)


def cmd_backtest(a):
    index, prices = data.load(a.data, [s.upper() for s in a.symbols] or None)
    if not prices:
        raise ValueError("No stocks to test")
    broken = [s for s, df in prices.items() if data.price_breaks(df)]
    for s in broken:
        del prices[s]
    if broken:
        print(f"Left out, prices look wrong (demerger or split): {', '.join(broken)}")
    if not prices:
        raise ValueError("No stocks left to test")
    p = Params(cost=a.cost / 100)
    cut = split_date(index)
    ready = {s: evaluate(df, index, p) for s, df in prices.items()}
    full = run(prices, index, exit_rule=a.exit, p=p, evaluated=ready)
    old, new = full[full.entry_date < cut], full[full.entry_date >= cut]

    print(f"\n{len(prices)} stocks, {index.index[0].date()} to {index.index[-1].date()}")
    print(f"Exit rule: {EXITS[a.exit]}. Costs: {a.cost}% per trade. R = the amount risked.\n")
    print("FULL FILTER")
    print(HEAD)
    print(line(f"before {cut.date()}", stats(old)))
    print(line("after (unseen)", stats(new)))
    if len(new):
        print(f"  Longest losing streak (unseen): {stats(new)['losing_streak']}")
        spread = likely_range(new)
        if spread:
            print(f"  Likely range of avg R (unseen): {spread[0]:+.2f} to {spread[1]:+.2f}")
    print(f"\n  {verdict(new)}")

    def before(**kw):
        t = run(prices, index, **{"exit_rule": a.exit, "p": p, "evaluated": ready, **kw})
        return stats(t[t.entry_date < cut])

    # Comparisons use the older period only, so the unseen period stays unseen.
    print(f"\nWHICH RULES HELP? (before {cut.date()})")
    print(HEAD)
    print(line("all rules", stats(old)))
    for r in RULES:
        print(line(f"without {r}", before(rules=[x for x in RULES if x != r])))
    print(line("no rules (any day)", before(rules=[])))

    print(f"\nWHICH EXIT WORKS? (before {cut.date()})")
    print(HEAD)
    for e in EXITS:
        print(line(e, before(exit_rule=e)))

    print(f"\nDO SMALL CHANGES BREAK IT? (before {cut.date()})")
    print(HEAD)
    for n in (16, 18, 20, 22, 25):
        print(line(f"{n}-day breakout", before(p=replace(p, breakout_days=n), evaluated=None)))

    print("\nYEAR BY YEAR (full filter)")
    print(HEAD)
    for year, t in full.groupby(full.entry_date.dt.year):
        print(line(str(year), stats(t)))
    if a.save:
        full.to_csv(a.save, index=False)
        print(f"\nAll trades saved to {a.save}")


def cmd_check(a):
    picks = [(s.upper(), pd.Timestamp(a.date) if a.date else None) for s in a.symbols]
    if a.file:
        picks += read_picks(a.file)
    if not picks:
        raise ValueError("Name at least one stock, or give a list with --file")
    index, _ = data.load(a.data, [])
    failed = False
    for symbol, date in picks:
        try:
            _, prices = data.load(a.data, [symbol])
            df = prices[symbol]
            r = check(symbol, df, index, date)
            show(r)
            recent = df[:r["date"]].index[-253:]
            for day in data.price_breaks(df):
                if day in recent:
                    print(f"  WARNING: prices jump on {day.date()}, probably a demerger or "
                          "split. Don't trust this result.")
        except (ValueError, FileNotFoundError) as e:
            failed = True
            print(f"\n{symbol}: could not check. {e}")
    print("\nNot checked here: results dates, news, and the option's spread, OI and IV.")
    print("Paper trade only: these rules lost money in their last test (see README).")
    return 1 if failed else 0


def show(r):
    print(f"\n{r['symbol']}  {r['status']}  (close {r['close']:.2f} on {r['date'].date()})")
    for rule, ok in r["passed"].items():
        extra = f" (now {r['volume_ratio']:.1f}x)" if rule == "volume" else ""
        print(f"  {'pass' if ok else 'FAIL'}  {RULES[rule]}{extra}")
    risk = 1 - r["stop"] / r["level"]
    if r["status"] == "ENTER":
        print(f"  Buy at the next open. Stop near {r['stop']:.2f} ({risk:.1%} below the close).")
    elif r["status"] == "WAIT":
        print(f"  Wait for a close above {r['level']:.2f} on 1.4x volume. "
              f"Stop would be near {r['stop']:.2f}.")
    if r["after"]:
        moves = ", ".join(f"{d}d {pct(s)} (NIFTY {pct(m)})" for d, (s, m) in r["after"].items())
        print(f"  Afterwards: {moves}")


def cmd_fetch(a):
    names = [s.upper() for s in a.symbols]
    if a.file:
        with open(a.file) as f:
            names += [x.strip().upper() for x in f if x.strip() and not x.startswith("#")]
    symbols = list(dict.fromkeys([data.INDEX, *names]))
    failed = False
    if a.source == "kite":
        kite = data.kite_client()
        tokens = data.kite_tokens(kite)
    for symbol in symbols:
        try:
            if a.source == "kite":
                df = data.fetch_kite(kite, tokens, symbol, a.years)
            else:
                df = data.fetch_yahoo(symbol, a.years)
            df = data.drop_unfinished_day(df)
            data.save(df, a.data, symbol)
            print(f"{symbol}: {len(df)} days, up to {df.index[-1].date()}")
        except Exception as e:  # one bad symbol should not stop the rest
            failed = True
            print(f"{symbol}: failed. {e}", file=sys.stderr)
    return 1 if failed else 0


def cmd_oi_scan(a):
    today = pd.Timestamp.now(tz=data.IST).tz_localize(None).normalize()
    for day in pd.bdate_range(end=today, periods=90):
        oi.fetch_day(day, a.data)  # holidays have no file, and saved days are skipped
    table = buildup.add_signals(oi.join_contracts(oi.load_futures(a.data, last=80)))
    last, t = buildup.watchlist(table)
    print(f"\nLong buildups after the close on {last.date()}. Prices are for the nearest future.\n")
    print(f"  {'':<14}{'':<14}{'close':>10}{'picked at':>11}{'dip below':>11}{'enter above':>13}"
          f"{'days left':>11}")
    for symbol, r in t[t.status != "EXPIRED"].iterrows():
        dip = f"{r.dip_price:.2f}" if r.status == "WAIT FOR DIP" else "-"
        above = f"{r.enter_above:.2f}" if r.status == "DIPPED" else "-"
        print(f"  {symbol:<14}{r.status:<14}{r.raw_close:>10.2f}{r.pick_price:>11.2f}{dip:>11}"
              f"{above:>13}{buildup.WINDOW - int(r.age):>11}")
    print("\nPaper trade only: this rule is unproven, and buying calls on it lost money (see README).")


def cmd_sample(a):
    data.make_sample(a.data)
    print(f"Made-up prices saved in {a.data}. Results from them mean nothing.")


def cmd_login(a):
    url = data.kite_login(a.request_token)
    print(f"Log in here, then run: login <request_token from the address bar>\n{url}"
          if url else "Logged in for today.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pickfilter")
    sub = parser.add_subparsers(required=True)

    def add(name, fn, help, folder="data"):
        s = sub.add_parser(name, help=help)
        s.set_defaults(fn=fn)
        s.add_argument("--data", default=folder, help=f"price folder (default: {folder})")
        return s

    add("sample", cmd_sample, "make random prices to try the tool", "data/sample")
    s = add("login", cmd_login, "log in to Kite for today")
    s.add_argument("request_token", nargs="?")
    s = add("fetch", cmd_fetch, "download daily prices")
    s.add_argument("symbols", nargs="*")
    s.add_argument("--file", help="text file with one symbol per line")
    s.add_argument("--source", choices=["yahoo", "kite"], default="yahoo")
    s.add_argument("--years", type=int, default=10)
    s = add("check", cmd_check, "judge your picks")
    s.add_argument("symbols", nargs="*")
    s.add_argument("--file", help="CSV with symbol and, optionally, date")
    s.add_argument("--date", help="judge as of this day, YYYY-MM-DD")
    add("oi-scan", cmd_oi_scan, "today's long buildups and when to enter", "data/fo")
    s = add("backtest", cmd_backtest, "test the filter on past prices")
    s.add_argument("symbols", nargs="*", help="default: every stock in the folder")
    s.add_argument("--exit", choices=list(EXITS), default="trail")
    s.add_argument("--cost", type=float, default=0.3, help="percent per round trip")
    s.add_argument("--save", help="write all trades to this CSV")

    a = parser.parse_args(argv)
    try:
        return a.fn(a) or 0
    except (ValueError, FileNotFoundError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
