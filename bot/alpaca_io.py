"""Alpaca market data and order helpers shared by the service and tools.

Free data plan: full-market (SIP) bars are available up to 15 minutes ago;
the last 15 minutes come from the IEX real-time feed.
"""

from __future__ import annotations

import time as systime
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestTradeRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, TimeInForce
from alpaca.trading.requests import MarketOrderRequest

ET = ZoneInfo("America/New_York")
SESSION_MINUTES = 390
SIP_DELAY = timedelta(minutes=16)


def session_minute(ts: datetime) -> int:
    return (ts.hour - 9) * 60 + ts.minute - 30


class Market:
    def __init__(self, key: str, secret: str):
        self.data = StockHistoricalDataClient(key, secret)

    def minute_bars(self, sym: str, start: datetime, end: datetime, feed: DataFeed) -> pd.DataFrame:
        if end <= start:
            return pd.DataFrame()
        df = self.data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=sym, timeframe=TimeFrame.Minute, start=start, end=end, feed=feed,
            adjustment=Adjustment.RAW)).df
        if df.empty:
            return df
        df = df.droplevel(0)
        df.index = df.index.tz_convert(ET)
        k = np.array([session_minute(ts) for ts in df.index])
        keep = (k >= 0) & (k < SESSION_MINUTES)
        df = df[keep].copy()
        df["k"] = k[keep]
        df["day"] = df.index.normalize()
        return df

    def today_minutes(self, sym: str, now: datetime) -> pd.DataFrame:
        """Today's regular-session minute bars: SIP until 16 min ago, then IEX."""
        open_ = now.replace(hour=9, minute=30, second=0, microsecond=0)
        sip_end = max(open_, now - SIP_DELAY)
        sip = self.minute_bars(sym, open_, sip_end, DataFeed.SIP)
        iex = self.minute_bars(sym, sip_end, now, DataFeed.IEX)
        return pd.concat([x for x in (sip, iex) if not x.empty]) if len(sip) or len(iex) else sip

    def price(self, sym: str) -> float:
        t = self.data.get_stock_latest_trade(StockLatestTradeRequest(symbol_or_symbols=sym, feed=DataFeed.IEX))
        return float(t[sym].price)

    def history_grid(self, sym: str, today: datetime, days: int) -> tuple[np.ndarray, np.ndarray, float]:
        """(days x 390) minute closes and opens of the last `days` full sessions
        before today, plus the last full session's final minute close."""
        hist = self.minute_bars(sym, today - timedelta(days=days * 2 + 14), today, DataFeed.SIP)
        counts = hist.groupby("day").k.max()
        full = counts[counts >= SESSION_MINUTES - 5].index[-days:]
        if len(full) < days:
            raise RuntimeError(f"only {len(full)} full days of history for {sym}")
        hist = hist[hist.day.isin(full)]
        grid = hist.pivot_table(index="day", columns="k", values="close") \
                   .reindex(columns=range(SESSION_MINUTES)).ffill(axis=1)
        opens = hist.groupby("day").open.first().reindex(grid.index)
        return grid.values, opens.values, float(grid.iloc[-1, SESSION_MINUTES - 1])

    def daily_bars(self, sym: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Completed daily bars (Open/High/Low/Close), indexed by date."""
        df = self.data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=sym, timeframe=TimeFrame.Day, start=start, end=end,
            feed=DataFeed.SIP, adjustment=Adjustment.RAW)).df.droplevel(0)
        df.index = df.index.tz_convert(ET).normalize()
        return df.rename(columns=str.title)[["Open", "High", "Low", "Close"]]


class Broker:
    """Paper account only. With dry_run, prints instead of ordering."""

    def __init__(self, key: str, secret: str, dry_run: bool = False):
        self.client = TradingClient(key, secret, paper=True)
        self.dry_run = dry_run

    def holdings(self) -> dict[str, dict]:
        return {p.symbol: {"qty": float(p.qty), "value": float(p.market_value),
                           "plpc": float(p.unrealized_plpc)}
                for p in self.client.get_all_positions()}

    def equity(self) -> float:
        return float(self.client.get_account().equity)

    def _wait(self, order_id) -> None:
        for _ in range(90):
            o = self.client.get_order_by_id(order_id)
            if o.status == OrderStatus.FILLED:
                return
            if o.status in (OrderStatus.CANCELED, OrderStatus.REJECTED, OrderStatus.EXPIRED):
                raise RuntimeError(f"order for {o.symbol} {o.status.value}")
            systime.sleep(1)
        raise RuntimeError("order not filled after 90s")

    def sell_all(self, symbols, say=print) -> None:
        for sym, h in self.holdings().items():
            if sym in symbols:
                say(f"SELL all {sym} ({h['qty']:g} sh, ~${h['value']:,.2f})")
                if not self.dry_run:
                    self._wait(self.client.close_position(sym).id)

    def buy_split(self, funds: list[str], fraction: float = 0.98, say=print) -> None:
        """Spend `fraction` of available cash, split equally across `funds`."""
        if not funds:
            return
        acct = self.client.get_account()
        cash = float(acct.equity) if self.dry_run else min(float(acct.cash), float(acct.buying_power))
        each = round(cash * fraction / len(funds), 2)
        for fund in funds:
            if each < 1.0:
                say(f"only ${each:.2f} available for {fund}; skipping")
                continue
            say(f"BUY ${each:,.2f} of {fund}")
            if not self.dry_run:
                self._wait(self.client.submit_order(MarketOrderRequest(
                    symbol=fund, notional=each, side=OrderSide.BUY, time_in_force=TimeInForce.DAY)).id)
