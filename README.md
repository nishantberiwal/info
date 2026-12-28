# Pick filter

Checks bullish stock picks against fixed rules, and tests those rules on past prices.
It judges the **stock**, not the option premium. It gives no guarantee and places no orders.

## Result so far: the rules FAILED, so paper trade only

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
