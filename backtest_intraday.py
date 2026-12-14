"""Backtest the intraday noise-boundary strategy (bot/noise.py) on Alpaca
1-minute data. Fetch the data first: uv run python research/fetch_minutes.py QQQ

    uv run backtest_intraday.py
    uv run backtest_intraday.py --cost-bps 5
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from bot.noise import (CHECKPOINTS, EXIT_MINUTE, LEVERAGE, LOOKBACK_DAYS, SESSION_MINUTES as N, SIGNAL,
                       STOP_LOSS, band, decide)
from research.intraday import TEST, TRAIN, daily_returns, load


def positions(close: pd.DataFrame, vwap: pd.DataFrame, opn: pd.Series, pc: pd.Series,
              stop: float | None = STOP_LOSS, exit_minute: int = EXIT_MINUTE) -> np.ndarray:
    """pos[d, t] = position after the close of minute t."""
    c, v, o, p = close.values, vwap.values, opn.values, pc.values
    pos = np.zeros_like(c)
    for d in range(LOOKBACK_DAYS, len(c)):
        hist_c, hist_o = c[d - LOOKBACK_DAYS:d], o[d - LOOKBACK_DAYS:d]
        x, entry = 0, 0.0
        for t in range(CHECKPOINTS[0], exit_minute):
            if t in CHECKPOINTS:
                nx = decide(x, c[d, t], o[d], p[d], band(hist_c, hist_o, t), v[d, t])
                if nx != x and nx != 0:
                    entry = c[d, t]
                x = nx
            elif x != 0 and stop is not None and LEVERAGE * x * (c[d, t] / entry - 1) < -stop:
                x = 0
            pos[d, t] = x
    return pos


def summary(r: pd.Series) -> dict:
    eq = (1 + r).cumprod()
    yrs = len(r) / 252
    return {"CAGR": f"{eq.iloc[-1] ** (1 / yrs) - 1:+.1%}",
            "Max drawdown": f"{(eq / eq.cummax() - 1).min():.0%}",
            "Sharpe": f"{r.mean() / r.std() * np.sqrt(252):.2f}",
            "Worst day": f"{r.min():+.1%}",
            "$100 becomes": f"${100 * eq.iloc[-1]:,.0f}"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost-bps", type=float, default=3.0)
    ap.add_argument("--no-stop", action="store_true")
    args = ap.parse_args()
    close, vwap, opn, pc = load(SIGNAL)
    r = daily_returns(positions(close, vwap, opn, pc, None if args.no_stop else STOP_LOSS), close, opn, LEVERAGE, args.cost_bps)
    hold = close[N - 1] / pc - 1
    rows = {}
    for label, (a, b) in [("2016-2021", TRAIN), ("2022-2026", TEST), ("all", (TRAIN[0], TEST[1]))]:
        rows[f"noise 3x {label}"] = summary(r[a:b])
        rows[f"hold QQQ {label}"] = summary(hold[a:b])
    print(f"{SIGNAL} minute data {close.index[0]:%Y-%m-%d}..{close.index[-1]:%Y-%m-%d}, "
          f"cost {args.cost_bps} bps/side\n")
    print(pd.DataFrame(rows).T.to_string())


if __name__ == "__main__":
    main()
