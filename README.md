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
