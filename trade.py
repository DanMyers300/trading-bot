"""Rebalance the Alpaca PAPER account to a strategy's target weights.

    uv run trade.py --dry-run          # show what it would do, place nothing
    uv run trade.py                    # place paper orders (market must be open)
    uv run trade.py --strategy trend_qqq

Run it once per trading day, ideally ~3:45pm US/Eastern. It mirrors the
backtest: the signal uses closes through *yesterday*, and fills happen today.
It is idempotent: running it twice in a day places no extra orders.

This script only ever talks to the paper endpoint (paper=True is hard-coded).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import MarketOrderRequest
from dotenv import load_dotenv

from bot.data import daily_closes
from bot.strategies import REBALANCE_BAND, STRATEGIES

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
LOG = ROOT / "logs" / "equity.csv"
CASH_BUFFER = 0.01   # keep 1% in cash so orders never exceed buying power
MIN_TRADE = 50.0     # ignore drifts smaller than this many dollars


def signal_closes(symbols: list[str], freq: str) -> pd.DataFrame:
    """Closes up to the bar the signal should be computed from."""
    closes = daily_closes(symbols, refresh=True)
    today = pd.Timestamp(datetime.now(ET).date())
    closes = closes[closes.index < today]  # drop today's partial bar
    if freq == "monthly":
        # Use the last close of the most recently *finished* month.
        last = closes.index[-1]
        if last.month == today.month:
            closes = closes[closes.index < last.replace(day=1)]
    return closes


def wait_for_fills(client: TradingClient, timeout_s: int = 60) -> None:
    """Block until no orders are open, so sale proceeds are settled cash."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest
    deadline = time.time() + timeout_s
    while client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN)):
        if time.time() > deadline:
            sys.exit("Sell orders still open after 60s; not buying. Rerun later.")
        time.sleep(2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="core_plus_trend", choices=STRATEGIES)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    key, secret = os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY")
    if not key or not secret:
        sys.exit("Missing APCA_API_KEY_ID / APCA_API_SECRET_KEY: copy .env.example to .env")
    client = TradingClient(key, secret, paper=True)

    fn, symbols, freq = STRATEGIES[args.strategy]
    closes = signal_closes(symbols, freq)
    target = fn(closes)
    print(f"[{datetime.now(ET):%Y-%m-%d %H:%M} ET] {args.strategy}: signal from "
          f"{closes.index[-1]:%Y-%m-%d} close -> "
          + ", ".join(f"{s} {w:.0%}" for s, w in target.items()))

    account = client.get_account()
    equity = float(account.equity)
    positions = {p.symbol: p for p in client.get_all_positions()}
    held_value = {s: float(p.market_value) for s, p in positions.items()}
    print(f"Account equity ${equity:,.2f}, cash ${float(account.cash):,.2f}, "
          f"positions: {', '.join(f'{s} ${v:,.0f}' for s, v in held_value.items()) or 'none'}")

    investable = equity * (1 - CASH_BUFFER)
    wanted = {s: investable * w for s, w in target.items() if w > 0}
    funds_change = set(wanted) != {s for s, v in held_value.items() if v > MIN_TRADE}
    max_drift = max((abs(wanted.get(s, 0.0) - held_value.get(s, 0.0)) / equity
                     for s in set(wanted) | set(held_value)), default=0.0)
    if not funds_change and max_drift < REBALANCE_BAND:
        wanted = held_value  # within the band: leave holdings alone
    sells, buys = [], []
    for sym in sorted(set(wanted) | set(held_value)):
        diff = wanted.get(sym, 0.0) - held_value.get(sym, 0.0)
        if sym not in wanted:
            sells.append((sym, None, held_value[sym]))  # exit entirely
        elif diff < -MIN_TRADE:
            sells.append((sym, -diff, None))
        elif diff > MIN_TRADE:
            buys.append((sym, diff))

    if not sells and not buys:
        print("Already on target: no orders.")
    clock = client.get_clock()
    if (sells or buys) and not args.dry_run and not clock.is_open:
        sys.exit(f"Market is closed (next open {clock.next_open}); no orders placed.")

    # Sells first, so their proceeds fund the buys.
    for sym, notional, full_value in sells:
        if full_value is not None:
            print(f"SELL all {sym} (~${full_value:,.0f})")
            if not args.dry_run:
                client.close_position(sym)
        else:
            print(f"SELL ${notional:,.0f} of {sym}")
            if not args.dry_run:
                client.submit_order(MarketOrderRequest(symbol=sym, notional=round(notional, 2),
                                                       side=OrderSide.SELL, time_in_force=TimeInForce.DAY))
    if sells and buys and not args.dry_run:
        wait_for_fills(client)
    for sym, notional in buys:
        print(f"BUY ${notional:,.0f} of {sym}")
        if not args.dry_run:
            client.submit_order(MarketOrderRequest(symbol=sym, notional=round(notional, 2),
                                                   side=OrderSide.BUY, time_in_force=TimeInForce.DAY))

    if not args.dry_run:
        LOG.parent.mkdir(exist_ok=True)
        new = not LOG.exists()
        with LOG.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp_et", "strategy", "equity", "target"])
            w.writerow([f"{datetime.now(ET):%Y-%m-%d %H:%M}", args.strategy, f"{equity:.2f}",
                        ";".join(f"{s}={wt:.2f}" for s, wt in target.items())])


if __name__ == "__main__":
    main()
