"""Run the swing strategy (bot/swing.py) on the Alpaca PAPER account.

    uv run trade_swing.py --dry-run    # show today's decision, place nothing
    uv run trade_swing.py              # place market-on-close orders

Run it every trading day between 3:35 and 3:49pm US/Eastern. It reads today's
high/low/price so far, decides, and sends market-on-close (MOC) orders, which
fill at the official closing price like the backtest assumes. Alpaca stops
accepting MOC orders at 3:50pm.

Idempotent: it skips any fund that already has an open order today.
Only ever talks to the paper endpoint (paper=True is hard-coded).
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest
from dotenv import load_dotenv

from bot.data import daily_ohlc
from bot.swing import PAIRS, decide, ibs, target_weights

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
LOG = ROOT / "logs" / "swing.csv"
INVEST_FRACTION = 0.98     # leave 2% cash so MOC buys never exceed buying power
MIN_REBALANCE = 0.05       # ignore weight drift smaller than 5% of the account
WINDOW = (time(15, 35), time(15, 49))


def todays_bars() -> tuple[dict, dict]:
    today = pd.Timestamp(datetime.now(ET).date())
    t, y = {}, {}
    for sym in PAIRS:
        df = daily_ohlc(sym, refresh=True)
        if df.index[-1] != today:
            sys.exit(f"No bar for today in {sym} data (last {df.index[-1].date()}); is the market open?")
        t[sym], y[sym] = df.iloc[-1], df.iloc[-2]
    return t, y


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--anytime", action="store_true",
                    help="skip the 3:35-3:49pm check and use plain market orders (testing only)")
    args = ap.parse_args()

    now = datetime.now(ET)
    in_window = WINDOW[0] <= now.time() <= WINDOW[1]
    if not (in_window or args.dry_run or args.anytime):
        sys.exit(f"It's {now:%H:%M} ET. Run between {WINDOW[0]:%H:%M} and {WINDOW[1]:%H:%M} ET "
                 "(or use --dry-run).")

    load_dotenv(ROOT / ".env")
    key, secret = os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY")
    if not key or not secret:
        sys.exit("Missing APCA_API_KEY_ID / APCA_API_SECRET_KEY: copy .env.example to .env")
    client = TradingClient(key, secret, paper=True)
    if not client.get_clock().is_open and not args.dry_run:
        sys.exit("Market is closed.")

    today, yesterday = todays_bars()
    positions = {p.symbol: p for p in client.get_all_positions()}
    holding = {s for s, t in PAIRS.items() if t in positions and float(positions[t].qty) > 0}
    active = decide(today, yesterday, holding)
    weights = target_weights(active)

    print(f"[{now:%Y-%m-%d %H:%M} ET]")
    for s in PAIRS:
        print(f"  {s}: price {today[s].Close:.2f}, range {today[s].Low:.2f}-{today[s].High:.2f}, "
              f"IBS {ibs(today[s]):.2f}, yesterday's high {yesterday[s].High:.2f} -> "
              f"{'HOLD' if s in active else 'flat'} {PAIRS[s]}"
              + (" (was holding)" if s in holding else ""))

    equity = float(client.get_account().equity)
    open_orders = {o.symbol for o in client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))}
    tif = TimeInForce.CLS if not args.anytime else TimeInForce.DAY
    orders = []
    for fund in PAIRS.values():
        price = float(daily_ohlc(fund, refresh=True).Close.iloc[-1])
        have = int(float(positions[fund].qty)) if fund in positions else 0
        want = math.floor(equity * INVEST_FRACTION * weights.get(fund, 0.0) / price)
        delta = want - have
        set_changed = (want > 0) != (have > 0)
        if delta == 0 or (not set_changed and abs(delta) * price < MIN_REBALANCE * equity):
            continue
        if fund in open_orders:
            print(f"  {fund}: order already open, skipping")
            continue
        orders.append((fund, delta, price))

    print(f"  equity ${equity:,.2f}")
    if not orders:
        print("  no orders")
    for fund, delta, price in sorted(orders, key=lambda o: o[1]):  # sells first
        side = OrderSide.BUY if delta > 0 else OrderSide.SELL
        print(f"  {side.value.upper()} {abs(delta)} {fund} (~${abs(delta) * price:,.0f}) "
              f"{'market-on-close' if tif == TimeInForce.CLS else 'market'}")
        if not args.dry_run:
            client.submit_order(MarketOrderRequest(symbol=fund, qty=abs(delta), side=side,
                                                   time_in_force=tif))

    if not args.dry_run:
        LOG.parent.mkdir(exist_ok=True)
        new = not LOG.exists()
        with LOG.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp_et", "equity", "holding_before", "holding_after", "orders"])
            w.writerow([f"{now:%Y-%m-%d %H:%M}", f"{equity:.2f}", "+".join(sorted(holding)),
                        "+".join(sorted(active)),
                        ";".join(f"{f}:{d:+d}" for f, d, _ in orders)])


if __name__ == "__main__":
    main()
