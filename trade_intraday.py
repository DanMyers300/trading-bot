"""Day-trade the noise-boundary strategy (bot/noise.py) on the Alpaca PAPER account.

    uv run trade_intraday.py --dry-run     # what it would do right now
    uv run trade_intraday.py               # act now if at a checkpoint / exit time
    uv run trade_intraday.py --loop        # run all day (start before 10:30 ET)

Long = TQQQ (3x QQQ), short = SQQQ (3x inverse QQQ), bought with fractional
dollar amounts, so it works with a $100 account and no margin or shorting.
It never holds anything overnight: everything is sold at 15:58 ET. Half
trading days (1pm close) are skipped.

Data: the free Alpaca plan gives full-market (SIP) data only up to 15 minutes
ago, so the 14-day bands and today's open come from SIP bars and the current
price from the IEX real-time feed. (VWAP, from SIP through 15 min ago, can't
change a decision under these rules; it is kept for completeness.)

Only ever talks to the paper endpoint (paper=True is hard-coded).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time as systime
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestTradeRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, TimeInForce
from alpaca.trading.requests import MarketOrderRequest
from dotenv import load_dotenv

from bot.noise import (CHECKPOINTS, LONG_FUND, LOOKBACK_DAYS, SESSION_MINUTES as N, SHORT_FUND,
                       SIGNAL, band, decide)

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
LOG = ROOT / "logs" / "intraday.csv"
OPEN = time(9, 30)
EXIT_AT = time(15, 58)
CHECK_GRACE = timedelta(minutes=5)   # act on a checkpoint up to 5 min late
INVEST_FRACTION = 0.98
MIN_ORDER = 1.0


def session_minute(ts: datetime) -> int:
    return (ts.hour - 9) * 60 + ts.minute - 30


def checkpoint_time(day: datetime, t: int) -> datetime:
    """Wall-clock time at which minute t's bar has closed."""
    return datetime.combine(day.date(), OPEN, ET) + timedelta(minutes=t + 1)


class Market:
    def __init__(self, key: str, secret: str):
        self.data = StockHistoricalDataClient(key, secret)

    def minute_bars(self, start: datetime, end: datetime, feed: DataFeed) -> pd.DataFrame:
        df = self.data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=SIGNAL, timeframe=TimeFrame.Minute, start=start, end=end, feed=feed)).df
        if df.empty:
            return df
        df = df.droplevel(0)
        df.index = df.index.tz_convert(ET)
        k = np.array([session_minute(ts) for ts in df.index])
        df = df[(k >= 0) & (k < N)].copy()
        df["k"] = k[(k >= 0) & (k < N)]
        df["day"] = df.index.normalize()
        return df

    def state(self, now: datetime) -> dict:
        """Everything decide() needs, as of now."""
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        sip_end = now - timedelta(minutes=16)
        hist = self.minute_bars(today - timedelta(days=35), today, DataFeed.SIP)
        counts = hist.groupby("day").k.max()
        full_days = counts[counts >= N - 5].index[-LOOKBACK_DAYS:]
        if len(full_days) < LOOKBACK_DAYS:
            raise RuntimeError("not enough history for the bands")
        hist = hist[hist.day.isin(full_days)]
        grid = hist.pivot_table(index="day", columns="k", values="close").reindex(columns=range(N)).ffill(axis=1)
        opens = hist.groupby("day").open.first()
        prev_close = float(grid.iloc[-1, N - 1])

        todays = self.minute_bars(today + timedelta(hours=9, minutes=30), sip_end, DataFeed.SIP)
        if todays.empty:
            raise RuntimeError("no SIP bars for today yet (they arrive 15 min late)")
        today_open = float(todays.open.iloc[0])
        vwap = float((todays.vwap * todays.volume).sum() / todays.volume.sum())
        trade = self.data.get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=SIGNAL, feed=DataFeed.IEX))[SIGNAL]
        return {"hist_close": grid.values, "hist_open": opens.reindex(grid.index).values,
                "prev_close": prev_close, "open": today_open, "vwap": vwap,
                "price": float(trade.price), "price_time": trade.timestamp.astimezone(ET)}


class Broker:
    def __init__(self, key: str, secret: str, dry_run: bool):
        self.client = TradingClient(key, secret, paper=True)
        self.dry_run = dry_run

    def position(self) -> int:
        held = {p.symbol: float(p.qty) for p in self.client.get_all_positions()}
        long_, short_ = held.get(LONG_FUND, 0) > 0, held.get(SHORT_FUND, 0) > 0
        if long_ and short_:
            return 2  # inconsistent: holding both; caller flattens
        return 1 if long_ else -1 if short_ else 0

    def wait_filled(self, order_id) -> None:
        for _ in range(60):
            o = self.client.get_order_by_id(order_id)
            if o.status == OrderStatus.FILLED:
                return
            if o.status in (OrderStatus.CANCELED, OrderStatus.REJECTED, OrderStatus.EXPIRED):
                raise RuntimeError(f"order {o.symbol} {o.status}")
            systime.sleep(1)
        raise RuntimeError("order not filled after 60s")

    def flatten(self) -> None:
        for p in self.client.get_all_positions():
            if p.symbol in (LONG_FUND, SHORT_FUND):
                print(f"  SELL all {p.symbol} ({p.qty} sh, ~${float(p.market_value):,.2f})")
                if not self.dry_run:
                    self.wait_filled(self.client.close_position(p.symbol).id)

    def go(self, target: int) -> None:
        self.flatten()
        if target == 0:
            return
        fund = LONG_FUND if target == 1 else SHORT_FUND
        acct = self.client.get_account()
        notional = round(min(float(acct.cash), float(acct.buying_power)) * INVEST_FRACTION, 2)
        if self.dry_run:
            notional = round(float(acct.equity) * INVEST_FRACTION, 2)
        if notional < MIN_ORDER:
            print(f"  only ${notional:.2f} available; not buying")
            return
        print(f"  BUY ${notional:,.2f} of {fund}")
        if not self.dry_run:
            self.wait_filled(self.client.submit_order(MarketOrderRequest(
                symbol=fund, notional=notional, side=OrderSide.BUY, time_in_force=TimeInForce.DAY)).id)


def log(row: dict) -> None:
    LOG.parent.mkdir(exist_ok=True)
    new = not LOG.exists()
    with LOG.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def step(market: Market, broker: Broker, now: datetime, force_checkpoint: int | None = None) -> None:
    """Do whatever is due at `now`."""
    clock = broker.client.get_clock()
    if not clock.is_open and not broker.dry_run:
        print(f"[{now:%H:%M:%S}] market closed")
        return
    if clock.next_close.astimezone(ET).time() < time(16, 0):
        print(f"[{now:%H:%M:%S}] half trading day: staying flat")
        broker.flatten()
        return

    pos = broker.position()
    if pos == 2:
        print("holding both TQQQ and SQQQ: flattening")
        broker.flatten()
        pos = 0
    if now.time() >= EXIT_AT:
        print(f"[{now:%H:%M:%S}] end of day: flat")
        broker.flatten()
        return

    due = [t for t in CHECKPOINTS if checkpoint_time(now, t) <= now < checkpoint_time(now, t) + CHECK_GRACE]
    t = force_checkpoint if force_checkpoint is not None else (due[0] if due else None)
    if t is None:
        nxt = [checkpoint_time(now, c) for c in CHECKPOINTS if checkpoint_time(now, c) > now]
        print(f"[{now:%H:%M:%S}] no checkpoint due (next: {nxt[0]:%H:%M} ET)" if nxt else
              f"[{now:%H:%M:%S}] no more checkpoints today; exit at {EXIT_AT:%H:%M}")
        return

    s = market.state(now)
    b = band(s["hist_close"], s["hist_open"], t)
    upper = max(s["open"], s["prev_close"]) * (1 + b)
    lower = min(s["open"], s["prev_close"]) * (1 - b)
    target = decide(pos, s["price"], s["open"], s["prev_close"], b, s["vwap"])
    name = {1: f"LONG {LONG_FUND}", -1: f"SHORT via {SHORT_FUND}", 0: "FLAT"}
    print(f"[{now:%H:%M:%S}] checkpoint {checkpoint_time(now, t):%H:%M}: {SIGNAL} {s['price']:.2f} "
          f"(as of {s['price_time']:%H:%M:%S}), open {s['open']:.2f}, prev close {s['prev_close']:.2f}, "
          f"band {b:.2%} -> range {lower:.2f}..{upper:.2f}")
    print(f"  {name[pos]} -> {name[target]}")
    if target != pos:
        broker.go(target)
    if not broker.dry_run:
        acct = broker.client.get_account()
        log({"timestamp_et": f"{now:%Y-%m-%d %H:%M:%S}", "checkpoint": f"{checkpoint_time(now, t):%H:%M}",
             "price": f"{s['price']:.2f}", "lower": f"{lower:.2f}", "upper": f"{upper:.2f}",
             "from": pos, "to": target, "equity": acct.equity})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="show the decision, place nothing")
    ap.add_argument("--loop", action="store_true", help="run until the end of the trading day")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    key, secret = os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY")
    if not key or not secret:
        sys.exit("Missing APCA_API_KEY_ID / APCA_API_SECRET_KEY in .env")
    market, broker = Market(key, secret), Broker(key, secret, args.dry_run)

    if not args.loop:
        now = datetime.now(ET)
        force = None
        if args.dry_run:  # evaluate the latest checkpoint that has passed, if any
            past = [t for t in CHECKPOINTS if checkpoint_time(now, t) <= now]
            force = past[-1] if past and now.time() < EXIT_AT else None
        step(market, broker, now, force)
        return

    # Loop: wake at each checkpoint (+20s for the bar to settle) and at the exit time.
    while True:
        now = datetime.now(ET)
        times = [checkpoint_time(now, t) + timedelta(seconds=20) for t in CHECKPOINTS]
        times.append(datetime.combine(now.date(), EXIT_AT, ET))
        upcoming = [x for x in times if x > now]
        if not upcoming:
            print("done for today")
            return
        wake = upcoming[0]
        print(f"sleeping until {wake:%H:%M:%S} ET", flush=True)
        systime.sleep(max(0.0, (wake - datetime.now(ET)).total_seconds()))
        for attempt in range(5):  # retry so a network blip can't skip the 15:58 exit
            try:
                step(market, broker, datetime.now(ET))
                break
            except Exception as e:
                print(f"ERROR (attempt {attempt + 1}/5): {e}", flush=True)
                systime.sleep(10)


if __name__ == "__main__":
    main()
