# Pick filter

Checks bullish stock picks against fixed rules, tests those rules on past prices, and scans
for rising open interest. It judges the **stock**, not the option premium. It gives no guarantee and places no orders.

## Result so far: the five rules FAILED, so paper trade only

Tested with prices up to 24 December 2026, on 97 large NSE stocks, with 10 years of Yahoo prices and 0.3% costs:

| Period | Trades | Wins | Average per trade | Compared with NIFTY |
|---|---|---|---|---|
| Before 19 April 2024 | 763 | 38% | +1.7% | +0.5% |
| After (unseen) | 245 | 27% | -1.4% | -1.5% |

## Set up

```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Every evening, after the market closes

```
python -m pickfilter fetch RELIANCE TCS
python -m pickfilter check RELIANCE TCS
```

| Answer | Meaning |
|---|---|
| **SKIP** | The market, trend or strength is wrong. Leave it. |
| **WAIT** | A good stock, but too early. It shows the price it must close above. |
| **ENTER** | Every rule passes today. It shows the stop. |

## The evening plan (open interest picks)

```
python -m pickfilter plan
```

Run it after about 7 pm on a trading day, when NSE has published the F&O file. The first run
downloads about 14 months of files, which takes a few minutes. It prints new trades with entry, stop, target and exit,
then trades already running, a watchlist, the momentum top 20, and a paper score for signals
since 28 December 2026. `--date 2026-12-23` shows the plan for a past day.

1. **Pick:** price, turnover and OI (all expiries added together) rose. Keep the 5 biggest OI
   increases in percent. Bonus and split days don't count.
2. **Wait for a dip:** within 5 days, a close 2% or more below the pick-day close, but no more
   than 3% below the pick-day low.
3. **Enter:** after the first close above the previous day's high, still within those 5 days, buy
   at the next open. Skip it if it opens more than 0.5 ATR higher. ATR is the average daily range.
4. **Stop:** 1.5 ATR below the buy price, 8% at most.
5. **Exit**, in two versions to compare on paper:
   - **3-day:** target at 1.5 times the risk, otherwise the close of day 3. If the trade is in
     profit then, the plan asks you to decide.
   - **20-day:** no target. Sell at the stop or at the close of day 20.

**Result: better than buying the list, but about break-even on unseen data.** Futures prices,
0.2% costs per trade:

| Average per trade | 2020-2024 | 2025-2026 (unseen) |
|---|---|---|
| Moneycontrol-style list, bought next morning | -0.22% | -0.32% |
| 3-day version | +0.52% (886 trades) | +0.06% (323 trades, likely range -0.61% to +0.69%) |
| 20-day version | +1.60% (884 trades) | +0.25% (293 trades, likely range -1.08% to +1.76%) |

- **20-day version, 2025-2026:** 37% won, average win +8.7%, average loss -4.6%. An account split
  over five positions lost 3% in total, and fell 22% at its worst.
- **More optimising made it worse.** The best of 120 stop, trailing-stop, holding and NIFTY-filter
  combinations made 17% a year in 2020-2024, then lost 18% a year in 2025-2026.
- **Carrying winners** past day 3 for 5 more days averaged +1.1% in 2020-2024 but +0.2% in 2025-2026.
- **At-the-money calls** on the 3-day version lost 1.1% of the premium per trade in 2020-2024 and 3.4% in
  2025-2026, assuming 3% for spread and charges. In-the-money calls did worse.
- The 2025-2026 period has now been looked at more than once, so only paper trades from here on
  are a truly fresh test.

### Extra checks on each new trade

Shown as notes, **not filters**. Average per trade of the 20-day version when the check says yes:

| Check on the signal day | 2020-22 | 2023-24 | 2025-26 |
|---|---|---|---|
| *All trades* | *+1.9%* | *+1.1%* | *+0.6%* |
| Put-call ratio (open interest) above 0.7 | +4.2% | +1.6% | +1.0% |
| MACD (12, 26) above zero | +2.1% | +1.9% | +0.8% |
| Delivery % above its 20-day average | +2.2% | +2.2% | +0.8% |
| Money Flow Index (14) above 50 | +2.1% | +1.8% | +0.7% |

These are the best of 56 filters, and about 7 would pass all three periods by luck. The paper score
compares trades with a yes and a no, so new trades can show which ones help. RSI, ADX, Supertrend,
Bollinger Bands, EMA crosses, volume, and a score combining over 30 indicators did not hold up. Entering only
stocks with an ATR of 3.5% or more cut stop-outs, but lowered the average gain in 2023-24.

## Momentum top 20

Part of the evening plan. On the last trading day of each month it ranks every F&O stock by its
6 and 12-month returns, each divided by volatility, and lists the top 20. On paper they are bought
in equal amounts at the next open and held until the next list.

| After 0.3% costs on changes | 2021-2024 | 2025-2026 |
|---|---|---|
| Momentum top 20 | +23.6% a year | +1.4% a year |
| NIFTY futures | +8.9% a year | -1.7% a year |

- Buying every F&O stock equally did about as well in 2025-2026, so the ranking itself is unproven there.
- It fell about 20% at its worst in both periods.
- **Breakout watch:** list stocks within 3% of their 20-day high. Being *near* it gave no advantage.
  Stocks that *closed above* it beat NIFTY by 1.8% (2021-2024) and 0.8% (2025-2026) over the next
  20 days, against 1.1% and 0.5% for any stock on the list. High volume did not reliably add to that.

## Test the rules

```
python -m pickfilter fetch --file stocks.txt
python -m pickfilter backtest
```

The last 30% of the dates are the **unseen** period, and the verdict uses only those.
Each time you change a rule after looking at the verdict, that period is a little less
unseen, so don't keep adjusting until it says PROMISING.

Use `--exit target`, `hold3` or `hold10` to try another exit rule.

## The rules

1. **Market:** NIFTY is above its rising 50-day average.
2. **Trend:** price > 50 > 150 > 200-day average, and the 200-day is rising.
3. **Leader:** beat NIFTY over 6 months, and is within 25% of its 52-week high.
4. **Breakout:** closed above the highest high of the previous 20 days.
5. **Volume:** at least 1.4x the 50-day average.

- **Buy** at the next day's open.
- **Stop** at 2x the average daily range below entry, and never more than 8%.
- **Sell** after a close below the 10-day low.

## Log your picks

Keep a `picks.csv` and add each pick *before* it moves:

```
date,symbol,reason
2026-01-05,RELIANCE,breakout from 3-week range
```

`python -m pickfilter check --file picks.csv` judges each pick as of its date and shows
how the stock and NIFTY moved over the next 1, 3, 5 and 10 days.

## Using Kite for prices

Yahoo prices are free and are the default. For Kite, which needs the paid plan, set
`KITE_API_KEY` and `KITE_API_SECRET` in your terminal, then each day:

```
python -m pickfilter login                    # prints a login link
python -m pickfilter login <request_token>
python -m pickfilter fetch RELIANCE --source kite
```

Never commit or share the secret.

## What the test can't tell you

- **Option results:** premium decay, IV changes and spreads can turn a right call into a loss.
- **Survivor bias:** `stocks.txt` lists companies that are large today, so past results look
  better than they would have been.
- **Bad prices:** stocks with an overnight jump above 25% are left out, because it is usually
  a demerger or split that was not adjusted. Smaller ones can slip through.
- **Results dates and news:** check these yourself.
- **Portfolio risk:** trades are counted separately, but several can lose together.

Run the tests with `python -m pytest`.
