"""Calendar effects and a VIX filter, on top of the full current strategy.

Base: overnight swing (SSO/QLD, sold at the open) + intraday noise boundary
(TQQQ/SQQQ, 2% stop, out by 15:55), as in backtest_combined.py.

Calendar: on nights the swing rules hold nothing, hold SSO+QLD 50/50 into
  turn-of-month days (last trading day of the month, first 3 of the next)
  and/or pre-holiday days (last trading day before a weekday market holiday).
VIX: scale both legs by the previous day's VIX close.

    uv run python -m research.calendar_vix
"""

import numpy as np
import pandas as pd

from backtest_combined import OVERNIGHT_LEVERAGE, swing_holdings
from backtest_intraday import positions
from bot.data import daily_closes, daily_ohlc
from bot.noise import LEVERAGE
from research.intraday import TEST, TRAIN, daily_returns, load, stats

COST = 3 / 1e4


def show(name, r):
    a, b = r[TRAIN[0]:TRAIN[1]], r[TEST[0]:TEST[1]]
    print(f"{name:40s} | 2016-21 {stats(r, *TRAIN)} worst {a.min():+5.1%} "
          f"| 2022-26 {stats(r, *TEST)} worst {b.min():+5.1%}")


grids = {s: load(s) for s in ("SPY", "QQQ")}
close, vwap, opn, pc = grids["QQQ"]
idx = close.index
intra = daily_returns(positions(close, vwap, opn, pc), close, opn, LEVERAGE, 3)
held = swing_holdings(idx)

# overnight return of each 2x fund into day d (prev close -> today's open), incl. a round trip of costs
night = pd.DataFrame({s: OVERNIGHT_LEVERAGE * (grids[s][2] / grids[s][3] - 1) - 2 * COST for s in grids}).reindex(idx)

# trading calendar from the full daily history (includes half days)
days = daily_ohlc("SPY").index
days = days[days < pd.Timestamp("2026-12-14")]
cal = pd.DataFrame(index=days)
month = days.to_period("M")
pos_in_month = pd.Series(1, index=days).groupby(month).cumsum()
last_in_month = pd.Series(days.month, index=days) != pd.Series(days.month, index=days).shift(-1)
cal["tom"] = last_in_month.values | (pos_in_month <= 3).values
nxt = pd.Series(days, index=days).shift(-1)
cal["preholiday"] = [pd.notna(n) and np.busday_count(d.date(), n.date()) > 1 for d, n in zip(days, nxt)]
cal = cal.reindex(idx).fillna(False)

vix = daily_closes(["^VIX"])["^VIX"].shift(1).reindex(idx).ffill()


def overnight(extra_nights: pd.Series | None = None) -> pd.Series:
    out = pd.Series(0.0, index=idx)
    for d in idx:
        funds = held.get(d)
        if isinstance(funds, frozenset) and funds:
            syms = list(funds)
        elif extra_nights is not None and extra_nights.get(d, False):
            syms = ["SPY", "QQQ"]
        else:
            continue
        out[d] = night.loc[d, syms].mean()
    return out


def combine(on, intra_r, scale=None):
    s = 1.0 if scale is None else scale
    return (1 + s * on.fillna(0)) * (1 + s * intra_r.reindex(idx).fillna(0)) - 1


if __name__ == "__main__":
    base_on = overnight()
    show("current bot", combine(base_on, intra))
    print("-- calendar effects")
    show("+ turn of month", combine(overnight(cal.tom), intra))
    show("+ pre-holiday", combine(overnight(cal.preholiday), intra))
    show("+ turn of month + pre-holiday", combine(overnight(cal.tom | cal.preholiday), intra))
    tom_only = overnight(cal.tom) - base_on
    print(f"   turn-of-month extra nights: {(tom_only != 0).mean():.0%} of days, "
          f"avg {tom_only[tom_only != 0].mean():+.2%} per night after costs")
    print("-- VIX filter (previous close)")
    for th in (25, 30, 35):
        show(f"half size when VIX > {th}", combine(base_on, intra, np.where(vix > th, 0.5, 1.0)))
    for base in (20, 25):
        show(f"size = {base} / VIX (max 1)", combine(base_on, intra, (base / vix).clip(upper=1).values))
    show("skip when VIX > 30", combine(base_on, intra, np.where(vix > 30, 0.0, 1.0)))
    print(f"   VIX > 30 on {(vix > 30).mean():.0%} of days, > 25 on {(vix > 25).mean():.0%}")
    r = combine(base_on, intra)
    for lab, mask in [("VIX <= 20", vix <= 20), ("20 < VIX <= 30", (vix > 20) & (vix <= 30)), ("VIX > 30", vix > 30)]:
        x = r[mask.values]
        print(f"   current bot on {lab:15s} days: avg {x.mean():+.2%}/day, sharpe {x.mean() / x.std() * np.sqrt(252):.2f}, n={len(x)}")
