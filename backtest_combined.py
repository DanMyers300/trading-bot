"""Backtest the full daily cycle the service runs:

  overnight: hold SSO/QLD (2x SPY/QQQ) from the close while the swing rules
             (bot/swing.py) say so, and sell at the next open
  intraday:  noise-boundary day trades in TQQQ/SQQQ (bot/noise.py) with all the
             money, 2% stop, flat at 15:55

    uv run backtest_combined.py
    uv run backtest_combined.py --overnight-cost-bps 5

Needs minute data: uv run python research/fetch_minutes.py SPY QQQ
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from backtest_intraday import positions, summary
from bot.data import daily_ohlc
from bot.noise import LEVERAGE, SESSION_MINUTES as N
from bot.swing import PAIRS, decide as swing_decide
from research.intraday import TEST, TRAIN, daily_returns, load

OVERNIGHT_LEVERAGE = 2  # SSO/QLD


def swing_holdings(index: pd.DatetimeIndex) -> pd.Series:
    """For each day in index: the signal funds held from the previous close."""
    bars = {s: daily_ohlc(s) for s in PAIRS}
    dates = bars["SPY"].index.intersection(bars["QQQ"].index)
    holding, after = set(), {}
    for i in range(1, len(dates)):
        holding = swing_decide({s: bars[s].loc[dates[i]] for s in PAIRS},
                               {s: bars[s].loc[dates[i - 1]] for s in PAIRS}, holding)
        after[dates[i]] = frozenset(holding)
    return pd.Series(after).shift(1).reindex(index)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost-bps", type=float, default=3.0, help="intraday trades, per side")
    ap.add_argument("--overnight-cost-bps", type=float, default=3.0, help="overnight trades, per side")
    args = ap.parse_args()

    grids = {s: load(s) for s in PAIRS}
    close, vwap, opn, pc = grids["QQQ"]
    intra = daily_returns(positions(close, vwap, opn, pc), close, opn, LEVERAGE, args.cost_bps)
    held = swing_holdings(close.index)
    overnight = pd.Series(0.0, index=close.index)
    for d, funds in held.items():
        if not isinstance(funds, frozenset) or not funds:
            continue
        for s in funds:
            _, _, o, p = grids[s]
            if d in o.index:
                overnight[d] += (OVERNIGHT_LEVERAGE * (o[d] / p[d] - 1)
                                 - 2 * args.overnight_cost_bps / 1e4) / len(funds)
    total = (1 + overnight) * (1 + intra) - 1
    hold = close[N - 1] / pc - 1

    rows = {}
    for label, (a, b) in [("2016-2021", TRAIN), ("2022-2026", TEST), ("all", (TRAIN[0], TEST[1]))]:
        rows[f"combined {label}"] = summary(total[a:b])
        rows[f"  intraday only {label}"] = summary(intra[a:b])
        rows[f"  hold QQQ {label}"] = summary(hold[a:b])
    print(f"{close.index[0]:%Y-%m-%d}..{close.index[-1]:%Y-%m-%d}, intraday cost {args.cost_bps} bps, "
          f"overnight cost {args.overnight_cost_bps} bps per side\n")
    print(pd.DataFrame(rows).T.to_string())
    yr = lambda r: (1 + r).groupby(r.index.year).prod() - 1
    print("\n" + pd.DataFrame({"combined": yr(total), "QQQ": yr(hold)}).map(lambda v: f"{v:+.0%}").T.to_string())
    print(f"\nnights held overnight: {(overnight != 0).mean():.0%}, days with a day trade: "
          f"{(intra != 0).mean():.0%}")


if __name__ == "__main__":
    main()
