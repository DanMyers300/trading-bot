"""Test intraday (flat-by-the-close) strategies on Alpaca 1-minute bars.

    uv run python research/intraday.py SPY
    uv run python research/intraday.py QQQ --cost-bps 5

Every strategy produces, for each day, a position path over the session's
390 minutes: +1 long, -1 short, 0 flat. Short and leveraged exposure would be
held through inverse/leveraged ETFs (SH/SDS/SPXU, PSQ/QID/SQQQ, SSO/UPRO,
QLD/TQQQ), whose intraday moves are ~L x the index, so a position at leverage L
earns L x the index's minute returns. Costs are charged per side on the money
traded (the leveraged fund's notional is the same as the account).

Decisions at minute t use only data up to the close of minute t, and the
position starts on the next minute.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
TRAIN = ("2016-01-01", "2021-12-31")
TEST = ("2022-01-01", "2026-12-31")
N = 390  # minutes in a full session


def load(sym: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.Series]:
    """Day x minute grids of close and vwap, plus each day's open and prior close."""
    m = pd.read_pickle(ROOT / "data_cache" / f"min_{sym}.pkl")
    m["day"] = m.index.normalize().tz_localize(None)
    m["k"] = (m.index.hour - 9) * 60 + m.index.minute - 30
    full = m.groupby("day")["k"].max() >= N - 5          # drop half days
    m = m[m.day.isin(full[full].index)]
    close = m.pivot_table(index="day", columns="k", values="close").reindex(columns=range(N)).ffill(axis=1)
    pv = (m.vwap * m.volume).groupby([m.day, m.k]).sum().unstack().reindex(columns=range(N)).fillna(0)
    vol = m.volume.groupby([m.day, m.k]).sum().unstack().reindex(columns=range(N)).fillna(0)
    vwap = (pv.cumsum(axis=1) / vol.cumsum(axis=1).replace(0, np.nan)).ffill(axis=1)
    first = m.groupby("day").first()
    opn = first.open
    prev_close = close[N - 1].shift()
    keep = close.notna().all(axis=1) & prev_close.notna()
    return close[keep], vwap[keep], opn[keep], prev_close[keep]


def daily_returns(pos: np.ndarray, close: pd.DataFrame, opn: pd.Series, lev: float,
                  cost_bps: float) -> pd.Series:
    """pos[d, t] = position decided at the end of minute t (held over minute t+1).
    A position at minute -1 (entered at the open) is pos column 'open' handled by caller."""
    px = np.column_stack([opn.values, close.values])           # price at open, then minute closes
    r = px[:, 1:] / px[:, :-1] - 1                             # return of each minute
    held = np.column_stack([np.zeros(len(pos)), pos[:, :-1]])  # held during minute t
    held[:, -1] = held[:, -1]                                  # last minute held, flat at close
    gross = (held * r).sum(axis=1) * lev
    turns = np.abs(np.diff(np.column_stack([np.zeros(len(pos)), held, np.zeros(len(pos))]), axis=1)).sum(axis=1)
    return pd.Series(gross - turns * cost_bps / 1e4, index=close.index)


# ---------------------------------------------------------------- strategies
# Each returns pos: array (days, N); pos[:, t] is the position after minute t's close.

def orb(close, vwap, opn, pc, minutes=15, stop=True):
    """Opening range breakout: after the first `minutes`, go long on the first
    close above the range high, short on the first close below its low; with
    `stop`, exit if price closes back through the other side of the range."""
    c = close.values
    hi = c[:, :minutes].max(axis=1)
    lo = c[:, :minutes].min(axis=1)
    pos = np.zeros_like(c)
    for d in range(len(c)):
        p = 0
        for t in range(minutes, N - 1):
            x = c[d, t]
            if p == 0:
                if x > hi[d]:
                    p = 1
                elif x < lo[d]:
                    p = -1
            elif stop and ((p == 1 and x < lo[d]) or (p == -1 and x > hi[d])):
                p = 0
                break
            pos[d, t] = p
    return pos


def noise_boundary(close, vwap, opn, pc, lookback=14, every=30, band_mult=1.0):
    """Zarattini, Aziz & Barbon (2024): the band is the average absolute move
    from the open at each minute over the last `lookback` days. Checked every
    `every` minutes: long above open*(1+band), short below open*(1-band); exit
    when price crosses back over max/min(band edge, VWAP). Upper/lower edges use
    max/min of today's open and yesterday's close, as in the paper."""
    c, v = close.values, vwap.values
    move = np.abs(c / opn.values[:, None] - 1)
    sigma = pd.DataFrame(move).rolling(lookback).mean().shift(1).values * band_mult
    up_ref = np.maximum(opn.values, pc.values)[:, None]
    dn_ref = np.minimum(opn.values, pc.values)[:, None]
    upper, lower = up_ref * (1 + sigma), dn_ref * (1 - sigma)
    pos = np.zeros_like(c)
    for d in range(lookback + 1, len(c)):
        p = 0
        for t in range(every - 1, N - 1):
            x = c[d, t]
            if (t + 1) % every == 0:
                if x > upper[d, t]:
                    p = 1
                elif x < lower[d, t]:
                    p = -1
                elif p == 1 and x < max(upper[d, t], v[d, t]):
                    p = 0
                elif p == -1 and x > min(lower[d, t], v[d, t]):
                    p = 0
            pos[d, t] = p
    return pos


def late_momentum(close, vwap, opn, pc, signal_end=29, hold_from=359):
    """Sign of (prev close -> minute `signal_end`) held from `hold_from` to the close.
    Defaults: first half hour predicts the last half hour (Gao et al. 2018)."""
    c = close.values
    sig = np.sign(c[:, signal_end] / pc.values - 1)
    pos = np.zeros_like(c)
    pos[:, hold_from:N - 1] = sig[:, None]
    return pos


def vwap_reversion(close, vwap, opn, pc, k=2.0, start=30, lookback=20):
    """Fade stretches from VWAP: when price is more than k x its typical
    deviation (avg of |close/vwap-1| at that minute over `lookback` days) below
    VWAP, buy; above, short. Exit when price touches VWAP."""
    c, v = close.values, vwap.values
    dev = c / v - 1
    typ = pd.DataFrame(np.abs(dev)).rolling(lookback).mean().shift(1).values
    pos = np.zeros_like(c)
    for d in range(lookback + 1, len(c)):
        p = 0
        for t in range(start, N - 1):
            if p == 0:
                if dev[d, t] < -k * typ[d, t]:
                    p = 1
                elif dev[d, t] > k * typ[d, t]:
                    p = -1
            elif (p == 1 and dev[d, t] >= 0) or (p == -1 and dev[d, t] <= 0):
                p = 0
            pos[d, t] = p
    return pos


def stats(r: pd.Series, a: str, b: str) -> str:
    x = r[a:b]
    eq = (1 + x).cumprod()
    yrs = len(x) / 252
    cagr = eq.iloc[-1] ** (1 / yrs) - 1 if eq.iloc[-1] > 0 else -1
    sh = x.mean() / x.std() * np.sqrt(252) if x.std() > 0 else 0
    traded = (x != 0).mean()
    return f"{cagr:+7.1%} dd{(eq / eq.cummax() - 1).min():5.0%} sh{sh:5.2f} days{traded:4.0%}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol")
    ap.add_argument("--cost-bps", type=float, default=3.0)
    args = ap.parse_args()
    close, vwap, opn, pc = load(args.symbol)
    print(f"{args.symbol}: {len(close)} full days {close.index[0]:%Y-%m-%d}..{close.index[-1]:%Y-%m-%d}, "
          f"cost {args.cost_bps} bps/side\n")

    candidates = {"buy at open, sell at close": np.ones_like(close.values)}
    for mins in (5, 15, 30):
        for stop in (True, False):
            candidates[f"ORB {mins}m {'stop' if stop else 'no stop'}"] = orb(close, vwap, opn, pc, mins, stop)
    for every in (15, 30, 60):
        for bm in (1.0, 1.5):
            candidates[f"noise boundary every {every}m x{bm}"] = noise_boundary(close, vwap, opn, pc, 14, every, bm)
    candidates["late momentum: 1st 30m -> last 30m"] = late_momentum(close, vwap, opn, pc, 29, 359)
    candidates["late momentum: to 15:00 -> last hour"] = late_momentum(close, vwap, opn, pc, 329, 329)
    for k in (1.5, 2.0, 3.0):
        candidates[f"VWAP reversion k={k}"] = vwap_reversion(close, vwap, opn, pc, k)

    bh = close[N - 1] / pc - 1
    print(f"{'strategy':40s} {'lev':>3s} | TRAIN 2016-21                       | TEST 2022-26")
    print(f"{'buy & hold (overnight too)':40s} {1:3d} | {stats(bh, *TRAIN)} | {stats(bh, *TEST)}")
    for name, pos in candidates.items():
        pos[:, N - 1] = 0
        for lev in (1, 2, 3):
            r = daily_returns(pos, close, opn, lev, args.cost_bps)
            print(f"{name:40s} {lev:3d} | {stats(r, *TRAIN)} | {stats(r, *TEST)}")


if __name__ == "__main__":
    main()
