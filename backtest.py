"""Backtest every strategy on historical daily data and compare.

    uv run backtest.py                 # all strategies since mid-2007
    uv run backtest.py --start 2015-01-01

Execution model (deliberately pessimistic): the signal is computed from the
close on day t, and the trade fills at the close of day t+1. Each trade pays
`--cost-bps` on the dollars traded (spread + slippage; Alpaca has no commission).
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from bot.data import daily_closes
from bot.strategies import REBALANCE_BAND, STRATEGIES


def is_rebalance_day(dates: pd.DatetimeIndex, i: int, freq: str, first: int) -> bool:
    if freq == "daily":
        return True
    if freq == "monthly":  # last trading day of each month
        return i == len(dates) - 1 or dates[i].month != dates[i + 1].month
    return i == first  # "never": only the initial buy


def run(name: str, closes: pd.DataFrame, start: str, cost_bps: float) -> pd.Series:
    fn, symbols, freq = STRATEGIES[name]
    px = closes[symbols]
    rets = px.pct_change().fillna(0.0)
    dates = px.index
    first = dates.searchsorted(pd.Timestamp(start))

    held = pd.Series(0.0, index=symbols)  # weights actually held
    pending = None                         # target decided yesterday, fills today
    equity, curve = 1.0, []
    for i in range(first, len(dates)):
        # 1. today's market move on what we held overnight
        day_ret = float((held * rets.iloc[i]).sum())
        equity *= 1 + day_ret
        if day_ret != -1:
            held = held * (1 + rets.iloc[i]) / (1 + day_ret)  # weights drift
        # 2. fill yesterday's order at today's close
        if pending is not None:
            turnover = float((pending - held).abs().sum())
            equity *= 1 - turnover * cost_bps / 1e4
            held, pending = pending, None
        # 3. decide tomorrow's target from data up to today's close
        if is_rebalance_day(dates, i, freq, first) and i < len(dates) - 1:
            target = fn(px.iloc[: i + 1]).reindex(symbols).fillna(0.0)
            funds_change = set(target[target > 0].index) != set(held[held > 0.001].index)
            if funds_change or (target - held).abs().max() > REBALANCE_BAND:
                pending = target
        curve.append(equity)
    return pd.Series(curve, index=dates[first:], name=name)


def stats(curve: pd.Series) -> dict:
    daily = curve.pct_change().dropna()
    years = (curve.index[-1] - curve.index[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1 / years) - 1
    dd = (curve / curve.cummax() - 1).min()
    sharpe = daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else 0
    yearly = curve.resample("YE").last().pct_change().dropna()
    return {
        "Total return": f"{curve.iloc[-1] - 1:+.0%}",
        "CAGR": f"{cagr:+.1%}",
        "Max drawdown": f"{dd:.0%}",
        "Sharpe": f"{sharpe:.2f}",
        "Worst year": f"{yearly.min():+.0%}" if len(yearly) else "n/a",
        "$10k becomes": f"${10_000 * curve.iloc[-1]:,.0f}",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-07-01",
                    help="first trading day (needs ~1y of earlier data for signals)")
    ap.add_argument("--cost-bps", type=float, default=5.0)
    ap.add_argument("--refresh", action="store_true", help="re-download prices")
    ap.add_argument("--csv", help="write equity curves to this CSV")
    args = ap.parse_args()

    symbols = sorted({s for _, syms, _ in STRATEGIES.values() for s in syms})
    closes = daily_closes(symbols, refresh=args.refresh)
    print(f"Data: {closes.index[0]:%Y-%m-%d} .. {closes.index[-1]:%Y-%m-%d}, "
          f"backtest from {args.start}, cost {args.cost_bps} bps/trade\n")

    curves = {name: run(name, closes, args.start, args.cost_bps) for name in STRATEGIES}
    table = pd.DataFrame({n: stats(c) for n, c in curves.items()}).T
    print(table.to_string())
    if args.csv:
        pd.DataFrame(curves).to_csv(args.csv)
        print(f"\nEquity curves written to {args.csv}")


if __name__ == "__main__":
    main()
