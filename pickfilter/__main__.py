"""Command line: python -m pickfilter <sample|login|fetch|check|backtest|plan>"""
import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pandas as pd

from . import buildup, checks, data, momentum, oi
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


def cmd_plan(a):
    today = pd.Timestamp.now(tz=data.IST).tz_localize(None).normalize()
    if a.date:
        today = min(today, pd.Timestamp(a.date))
    # Momentum needs a year of prices before the start of the current list.
    first = min(today, buildup.PAPER_START) - pd.Timedelta(days=430)
    with ThreadPoolExecutor(4) as pool:  # holidays have no file, and saved days are skipped
        list(pool.map(lambda day: oi.fetch_day(day, a.data), pd.bdate_range(first, today)))
    futures = oi.load_futures(a.data, first, today)
    joined = oi.join_contracts(futures)
    table = buildup.add_signals(joined)
    last, watch = buildup.watchlist(table)
    print(f"\nPLAN FOR THE NEXT TRADING DAY, from the close on {last:%a %d %b %Y}")
    if last < today:
        print(f"  Note: there is no NSE file for {today:%d %b}. It appears around 7 pm on trading days.")
    nifty = futures[(futures.symbol == "NIFTY")]
    nifty = nifty.sort_values("expiry").drop_duplicates("date").sort_values("date").close
    side = "above" if nifty.iloc[-1] > nifty.tail(20).mean() else "BELOW"
    print(f"  NIFTY is {side} its 20-day average.")

    print("\n1. NEW TRADES")
    plans = buildup.new_trades(table, futures, oi.load_calls(a.data, last))
    if not plans:
        print("  None. No stock passed today, so don't force a trade.")
    for p in plans:
        print(f"\n  {p['symbol']}  ({p['expiry']:%d %b} future closed at {p['close']:.2f})")
        print(f"    Buy     at the open. Skip it if it opens above {p['skip_above']:.2f}")
        print(f"    Stop    {p['risk']:.2f} below your buy price (about {p['stop']:.2f})")
        print(f"    3-day   sell {p['risk'] * buildup.TARGET_R:.2f} above your buy price "
              f"(about {p['target']:.2f}), or by 3:15 pm on day 3")
        print("    20-day  no target, sell by 3:15 pm on day 20")
        print("    The buying day is day 1.")
        if p["option"] is not None:
            c = p["option"]
            print(f"    Call    {c.strike:g} CE {c.expiry:%d %b}, closed at {c.close:.2f}. "
                  "3-day version only. Exit when the FUTURE hits the stop or target")
        print("    Checks (notes only, don't skip a trade because of them):")
        for name, passed in checks.judge(table, p["symbol"], last, a.data).items():
            print(f"      {'no data' if passed is None else 'yes' if passed else 'no':<8}{name}")

    print("\n2. TRADES ALREADY RUNNING")
    for plan in buildup.PLANS:
        print(f"\n  {plan} version")
        running = buildup.running_trades(table, futures, plan)
        if not running:
            print("    None.")
        for t in running:
            show_trade(t, plan)

    print("\n3. WATCHLIST (nearest future)")
    show_watch(watch[watch.status == "DIPPED"], "Dipped. Enter only after a close above:", "enter_above")
    show_watch(watch[watch.status == "WAIT FOR DIP"], "Strong OI, too early. Wait for a close below:",
               "dip_price")
    show_momentum(table)

    print(f"\n5. PAPER SCORE for signals since {buildup.PAPER_START:%d %b %Y}, after costs")
    for plan in buildup.PLANS:
        gains, still_open = buildup.paper_score(table, plan)
        result = (f"{sum(g > 0 for g in gains) / len(gains):.0%} won, "
                  f"average {sum(gains) / len(gains):+.2%}" if gains else "no result yet")
        print(f"  {plan:<7} {len(gains)} finished, {still_open} open: {result}")

    print("  Checks, 20-day version, average when yes / when no:")
    average = lambda g: f"{sum(g) / len(g):+.2%} ({len(g)})" if g else "no result yet"
    for name, (yes, no) in checks.score(table, a.data).items():
        print(f"    {name:<35}{average(yes)} / {average(no)}")

    months = momentum.performance(joined, buildup.PAPER_START)
    if months.empty:
        print("  Momentum: starts with the first list after "
              f"{buildup.PAPER_START:%d %b %Y}: no result yet")
    else:
        total, market = (1 + months).prod() - 1
        print(f"  Momentum since {months.index[0]:%d %b %Y}: {total:+.2%}, NIFTY {market:+.2%}")

    print("\nPaper trade only. None of these is proven, and buying calls lost money.")
    print("Check results dates and news yourself.")


def show_momentum(table):
    chosen = momentum.lists(momentum.scores(momentum.wide(table)))
    print("\n4. MOMENTUM TOP 20")
    if not chosen:
        print("  Not enough price history.")
        return
    *earlier, latest = chosen
    last = table.index.get_level_values("date").max()
    names = chosen[latest]
    when = "buy at the next open" if latest == last else "held until the next month-end list"
    print(f"  List from {latest:%d %b %Y}, {when}. Strongest first:")
    for i in range(0, len(names), 7):
        print("    " + ", ".join(names[i:i + 7]))
    if earlier:
        old = chosen[earlier[-1]]
        print(f"  Joined: {', '.join(s for s in names if s not in old) or 'none'}")
        print(f"  Dropped: {', '.join(s for s in old if s not in names) or 'none'}")
    b = momentum.breakouts(table, names)
    print("\n  Breakout watch (nearest future). Each must close above its 20-day high:")
    print(f"    {'':<13}{'':<11}{'close':>10}{'level':>11}{'away':>7}")
    for r in b[b.status != ""].sort_values("status").itertuples():
        print(f"    {r.symbol:<13}{r.status:<11}{r.close:>10.2f}{r.level:>11.2f}{r.gap:>7.1%}"
              f"{'  1-year high' if r.year_high else ''}")
    if (b.status == "").all():
        print("    None is within 3% of its 20-day high.")


def show_trade(t, plan):
    days = buildup.PLANS[plan]["max_days"]
    print(f"    {t['symbol']}  bought {t['buy']:.2f}, now {t['close']:.2f} "
          f"({t['close'] / t['buy'] - 1:+.1%}), day {t['day']} of {days}")
    levels = f"Stop {t['stop']:.2f}" + (f", target {t['target']:.2f}" if t["target"] else "")
    if t["status"] == "SKIPPED":
        print("      SKIPPED. It opened too high to buy.")
    elif t["status"] != "OPEN":
        print(f"      {t['status']}. Sold at {t['sold']:.2f} ({t['sold'] / t['buy'] - 1:+.1%}).")
    elif t["day"] < days - 1:
        print(f"      HOLD. {levels}.")
    elif plan == "3-day":
        print(f"      THE NEXT TRADING DAY IS DAY 3. {levels}. At 3:15 pm:")
        print(f"        Below {t['buy']:.2f}: sell.")
        print(f"        Above {t['buy']:.2f}: YOUR DECISION. Sell, or carry it as a 20-day trade.")
    else:
        print(f"      LAST DAY NEXT. {levels}. Sell by 3:15 pm.")


def show_watch(t, title, level):
    if len(t):
        print(f"\n  {title}")
    for symbol, r in t.iterrows():
        print(f"    {symbol:<13}{r[level]:>10.2f}   now {r.raw_close:>10.2f}"
              f"   {buildup.WINDOW - int(r.age)} days left")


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
    s = add("plan", cmd_plan, "the evening plan: entries, stops, targets and exits", "data/fo")
    s.add_argument("--date", help="plan as of this past day, YYYY-MM-DD")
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
