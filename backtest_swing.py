"""Backtest the swing strategy in bot/swing.py against buy-and-hold.

    uv run backtest_swing.py
    uv run backtest_swing.py --cost-bps 5 --start 2017-01-01

Fills at the close of the signal day; the live bot does the same with
market-on-close orders, using the price ~15 minutes before the close.
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from bot.data import daily_ohlc
from bot.swing import PAIRS, decide, target_weights


def run(bars: dict[str, pd.DataFrame], start: str, end: str, cost_bps: float) -> pd.Series:
    dates = bars["SPY"].index
    for df in bars.values():
        dates = dates.intersection(df.index)
    closes = pd.DataFrame({s: bars[s].Close for s in bars}).loc[dates]
    rets = closes.pct_change().fillna(0.0)
    traded = list(PAIRS.values())
    w = pd.Series(0.0, index=traded)
    holding: set[str] = set()
    out = []
    for i in range(1, len(dates)):
        d = dates[i]
        day_ret = float((w * rets.loc[d, traded]).sum())  # held overnight into today
        holding = decide({s: bars[s].loc[d] for s in PAIRS},
                         {s: bars[s].loc[dates[i - 1]] for s in PAIRS}, holding)
        new_w = pd.Series(target_weights(holding), dtype=float).reindex(traded).fillna(0.0)
        day_ret -= float((new_w - w).abs().sum()) * cost_bps / 1e4
        w = new_w
        out.append((d, day_ret))
    r = pd.Series(dict(out))
    return r[(r.index >= pd.Timestamp(start)) & (r.index <= pd.Timestamp(end))]


def stats(r: pd.Series) -> dict:
    eq = (1 + r).cumprod()
    years = len(r) / 252
    yearly = (1 + r).groupby(r.index.year).prod() - 1
    return {
        "CAGR": f"{eq.iloc[-1] ** (1 / years) - 1:+.1%}",
        "Max drawdown": f"{(eq / eq.cummax() - 1).min():.0%}",
        "Sharpe": f"{r.mean() / r.std() * np.sqrt(252):.2f}",
        "Worst year": f"{yearly.min():+.0%}",
        "Days invested": f"{(r != 0).mean():.0%}",
        "$10k becomes": f"${10_000 * eq.iloc[-1]:,.0f}",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-07-01")
    ap.add_argument("--end", default="2100-01-01")
    ap.add_argument("--cost-bps", type=float, default=2.0)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    syms = list(PAIRS) + list(PAIRS.values())
    bars = {s: daily_ohlc(s, refresh=args.refresh) for s in syms}
    today = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)
    bars = {s: b[b.index < today] for s, b in bars.items()}  # drop a partial bar

    rows = {"swing (IBS, 2x)": stats(run(bars, args.start, args.end, args.cost_bps))}
    for s in PAIRS:
        r = bars[s].Close.pct_change()
        rows[f"buy & hold {s}"] = stats(r[(r.index >= args.start) & (r.index <= args.end)])
    print(f"{args.start} .. {min(args.end, str(today.date()))}, cost {args.cost_bps} bps/side\n")
    print(pd.DataFrame(rows).T.to_string())


if __name__ == "__main__":
    main()
