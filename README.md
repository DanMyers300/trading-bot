# Trading bot (Alpaca paper account)

A service that trades a small Alpaca **paper** account every market day.
Every order goes to the paper endpoint (`paper=True` is hard-coded).

> **Disclaimer:** This is a personal experiment, not financial advice. It
> trades a simulated (paper) account. The returns below are backtests on past
> data, which tend to overstate what a strategy earns live, and they say
> nothing certain about the future. The strategies use 2x/3x leveraged and
> inverse ETFs, which can lose money quickly. If you trade real money with
> this code, you do so at your own risk; it comes with no warranty.

## The strategy: one daily cycle (`bot/service.py`)
| time (ET) | step |
|---|---|
| open +10s | sell whatever was held overnight |
| 10:30, 11:30 … 15:30 | **day trade** (`bot/noise.py`): if QQQ has moved further from the open than it usually has by that time of day, follow it with TQQQ (3x) or SQQQ (3x inverse); flat when it fades |
| every 30s between | **stop-loss**: sell the day trade if it's down 2% |
| 15:55 | sell the day trade; **hold overnight** (`bot/swing.py`) SSO/QLD (2x SPY/QQQ) if SPY/QQQ closed near the day's low (IBS < 0.2) and hasn't bounced yet |

No margin or short selling needed (works under $2,000): "short" is SQQQ,
leverage comes from 2x/3x funds, all bought with fractional dollar amounts.
Half days (1pm close): no day trading; the overnight step runs at 12:55.

Backtest 2016-2026 on Alpaca minute data, 3 bps/side (`backtest_combined.py`):

| | per year | worst drop | worst day |
|---|---|---|---|
| combined, 2016-21 (rules chosen here) | +50% | -19% | -7.6% |
| combined, 2022-26 (never seen when choosing) | +45% | -23% | -10.8% |
| hold QQQ, 2016-26 | +18% | -35% | -12.6% |

Losing years happen (2019: -1%), and 2018/2020 carry a lot of the total.

## Run it on a server (Docker)
    cp .env.example .env          # paper keys; optionally NOTIFY_URL and KUMA_PUSH_URL
    docker compose up -d --build
    docker compose logs -f
    docker compose exec trading-bot /app/.venv/bin/python -m bot.service status
    docker compose exec trading-bot cat /app/logs/trades.csv

Alerts (optional, in `.env`): `NOTIFY_URL` sends an ntfy push for every trade,
error (urgent if a step fails all retries) and the day's closing equity;
`KUMA_PUSH_URL` checks in with an Uptime Kuma Push monitor every 60s and
reports down when a step fails, so Kuma alerts if the bot stops or breaks.

Performance excluding deposits and withdrawals is kept in
`logs/performance.csv` (one row per trading day; the 3:55pm alert shows today's
and the total return). Start or rebuild it from Alpaca's daily history:
`python -m bot.performance backfill --since YYYY-MM-DD`; print it with
`python -m bot.performance`.

Restart-safe: if it's down during a step, it catches up when it starts again
(sells a forgotten overnight position, runs a missed 15:55 step). Healthcheck
fails if the heartbeat is older than 5 minutes. **If it's down at 15:55, a
day trade can be held overnight**; it is sold at the next open.
Keep the server's clock synced (NTP).

Without Docker: see `deploy/trading-bot.service` (systemd).

## Locally
    uv run python -m bot.service status            # account + what it would do now
    uv run python -m bot.service run --dry-run     # full schedule, no orders

## Research and backtests
    uv run python research/fetch_minutes.py SPY QQQ   # Alpaca 1-min bars since 2016
    uv run backtest_combined.py [--overnight-cost-bps 5]
    uv run backtest_intraday.py [--no-stop]
    uv run python -m research.intraday QQQ            # intraday ideas (most lose)
    uv run python -m research.risk_intraday           # stops, loss limits, sizing
    uv run python -m research.combo                   # ways to combine
    uv run backtest_swing.py / backtest.py            # earlier daily strategies

Older standalone traders: `trade.py` (long-term rebalancer), `trade_swing.py`
(swing only, holds through the day). Don't run them on the same account as
the service.
