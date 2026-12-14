# Trading bot (paper only)

Rules-based ETF strategies, backtested on daily data and traded on an
[Alpaca](https://alpaca.markets) **paper** account. `trade.py` hard-codes
`paper=True`, so it can't place real orders.

## Setup
1. Create a free Alpaca account, switch to the Paper account, and generate API keys.
2. `cp .env.example .env` and paste the keys in.

## Use
    uv run backtest.py                       # compare all strategies since 2008
    uv run backtest.py --start 2016-01-01 --cost-bps 20
    uv run trade.py --dry-run                # what it would trade today
    uv run trade.py                          # place paper orders (market hours)

Run `trade.py` once per trading day around 3:45pm ET. Each run is appended
to `logs/equity.csv`.

## Strategies (`bot/strategies.py`)
| name | rule | rebalance |
|---|---|---|
| buy_and_hold_spy / _qqq | benchmark: 100% in the index | never |
| trend_qqq / trend_spy | hold index while above its 200-day average (±2% band), else T-bills (BIL) | daily check |
| **core_plus_trend (default)** | 50% QQQ always; other 50% in QLD (2x QQQ) while QQQ is above its 200-day average (±2% band), else T-bills | daily check, ~2 switches/yr |
| core_plus_trend_spy | same with SPY + SSO (2x SPY) | daily check |
| dual_momentum | hold SPY or QQQ, whichever rose more over 12 months, if that beats T-bills; else bonds (IEF) | monthly |

## Short-term swing strategy (`bot/swing.py`)
Buys index dips that close near the day's low and sells on the bounce,
usually within a few days (~50 round trips/yr across both funds).

- IBS = (close − low) / (high − low), from SPY and QQQ.
- Flat and IBS < 0.2 → buy the 2x fund (SSO for SPY, QLD for QQQ) at the close.
- Holding and (IBS > 0.8 or close > yesterday's high) → sell at the close.
- Money is split equally among the funds held.

    uv run backtest_swing.py                 # vs buy & hold, 2008 onward
    uv run backtest_swing.py --end 2016-12-31 --cost-bps 5
    uv run trade_swing.py --dry-run          # today's decision
    uv run trade_swing.py                    # market-on-close paper orders

Run `trade_swing.py` every trading day between 3:35 and 3:49pm ET; Alpaca
stops accepting market-on-close orders at 3:50pm.

**Small accounts (under $5,000):** whole shares of SSO/QLD cost $100+, and
Alpaca allows fractional shares only in regular day orders. Under $5,000 the
bot switches to fractional market orders automatically; run it between
3:52 and 3:57pm ET instead. Expect higher costs per dollar traded: at 10 bps
a side the backtest drops from ~23%/yr to ~15%/yr, and at 20 bps to ~6%/yr. Each run is logged to
`logs/swing.csv`.

## Intraday strategy (`bot/noise.py`): day trading, flat every night
Follows QQQ when it moves further from the open than it usually does by that
time of day (after Zarattini, Aziz & Barbon, 2024). Long through TQQQ (3x),
short through SQQQ (3x inverse), so it needs no margin or short selling and
works with $100 via fractional shares. Checks at 10:30, 11:30, ... 15:30 ET;
sells everything at 15:58 ET.

    uv run python research/fetch_minutes.py QQQ   # 1-min bars since 2016 (needs keys)
    uv run backtest_intraday.py                   # vs holding QQQ
    uv run backtest_intraday.py --cost-bps 5
    uv run python research/intraday.py QQQ        # all intraday ideas tested
    uv run trade_intraday.py --dry-run            # decision at the latest checkpoint
    uv run trade_intraday.py --loop               # trade all day (start before 10:30 ET)

Backtest, 3 bps/side: +23%/yr 2016-21 (rules chosen here), +27%/yr 2022-26.
Breaks even at ~10 bps/side; measured TQQQ/SQQQ half-spreads are ~1 bp.
Worst single day -15%. Works on QQQ, barely on SPY.
