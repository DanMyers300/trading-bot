"""Andrews' Pitchfork, made mechanical, tested intraday on QQQ 1-minute data.

Pivots: on 5-minute closes from today only, bar j is a swing high (low) if it
is the highest (lowest) of the k bars on each side. It is only known k bars
later (no look-ahead). Same-type pivots in a row keep the more extreme one,
so pivots alternate high/low.

Fork from the last three pivots P1, P2, P3: median line from P1 through the
midpoint of P2-P3; upper/lower tines parallel to it through P2 and P3.

Variants (decisions at 5-minute bar closes from 10:00; 2% stop checked every
minute; flat at 15:55; 3x via TQQQ/SQQQ):
  reversion  touch an outer tine -> trade toward the median; exit at the median
  breakout   close beyond a tine against the fork's slope -> trade the break;
             exit when price returns to the median
  pullback   with the slope, price crosses the median -> enter; exit at the
             far tine or a close beyond the near tine
  filter     the current noise-boundary strategy, but only trades that agree
             with the fork's slope (no fork yet = allowed)

    uv run python -m research.pitchfork
"""

import numpy as np

from bot.noise import CHECKPOINTS, EXIT_MINUTE, LEVERAGE, LOOKBACK_DAYS, STOP_LOSS, band, decide
from research.intraday import TEST, TRAIN, daily_returns, load, stats

START = 29  # first decision after the 10:00 bar


def pivots_until(x: np.ndarray, j: int, k: int) -> list[tuple[int, float, int]]:
    """Alternating pivots (bar, price, +1 high / -1 low) confirmed by bar j."""
    piv: list[tuple[int, float, int]] = []
    for i in range(k, j - k + 1):
        w = x[i - k:i + k + 1]
        typ = 1 if x[i] == w.max() else -1 if x[i] == w.min() else 0
        if not typ:
            continue
        if piv and piv[-1][2] == typ:
            if (typ == 1 and x[i] > piv[-1][1]) or (typ == -1 and x[i] < piv[-1][1]):
                piv[-1] = (i, x[i], typ)
            continue
        piv.append((i, x[i], typ))
    return piv


def fork(piv, j):
    """(median, upper, lower, slope) at bar j, or None."""
    if len(piv) < 3:
        return None
    (t1, p1, _), (t2, p2, _), (t3, p3, _) = piv[-3:]
    tm, pm = (t2 + t3) / 2, (p2 + p3) / 2
    if tm == t1:
        return None
    slope = (pm - p1) / (tm - t1)
    med = p1 + slope * (j - t1)
    a = p2 + slope * (j - t2)
    b = p3 + slope * (j - t3)
    return med, max(a, b), min(a, b), slope


def positions(close, vwap, opn, pc, variant: str, k: int) -> np.ndarray:
    c, v, o, p = close.values, vwap.values, opn.values, pc.values
    pos = np.zeros_like(c)
    for d in range(LOOKBACK_DAYS, len(c)):
        x5 = c[d, 4::5]                      # 5-min closes: bar j closes at minute 5j+4
        hc, ho = c[d - LOOKBACK_DAYS:d], o[d - LOOKBACK_DAYS:d]
        x, entry, prev_side = 0, 0.0, 0
        for t in range(START, EXIT_MINUTE):
            if t % 5 == 4:
                j = (t - 4) // 5
                f = fork(pivots_until(x5, j, k), j)
                price = c[d, t]
                nx = x
                if variant == "filter":
                    if t in CHECKPOINTS:
                        nx = decide(x, price, o[d], p[d], band(hc, ho, t), v[d, t])
                        if nx != 0 and f is not None and np.sign(f[3]) != nx:
                            nx = 0
                elif f is not None:
                    med, up, lo, slope = f
                    side = 1 if price > med else -1
                    if variant == "reversion":
                        if x == 0:
                            nx = -1 if price >= up else 1 if price <= lo else 0
                        elif (x == 1 and price >= med) or (x == -1 and price <= med):
                            nx = 0
                    elif variant == "breakout":
                        if x == 0:
                            nx = 1 if (price > up and slope < 0) else -1 if (price < lo and slope > 0) else 0
                        elif (x == 1 and price <= med) or (x == -1 and price >= med):
                            nx = 0
                    elif variant == "pullback":
                        if x == 0:
                            if slope > 0 and prev_side == -1 and side == 1:
                                nx = 1
                            elif slope < 0 and prev_side == 1 and side == -1:
                                nx = -1
                        elif (x == 1 and (price >= up or price < lo)) or (x == -1 and (price <= lo or price > up)):
                            nx = 0
                    prev_side = side
                if nx != x and nx != 0:
                    entry = price
                x = nx
            elif x != 0 and LEVERAGE * x * (c[d, t] / entry - 1) < -STOP_LOSS:
                x = 0
            pos[d, t] = x
    return pos


def show(name, r):
    a, b = r[TRAIN[0]:TRAIN[1]], r[TEST[0]:TEST[1]]
    print(f"{name:34s} | 2016-21 {stats(r, *TRAIN)} worst {a.min():+5.1%} | 2022-26 {stats(r, *TEST)} worst {b.min():+5.1%}")


if __name__ == "__main__":
    from backtest_intraday import positions as current_positions
    close, vwap, opn, pc = load("QQQ")
    show("current strategy (no fork)", daily_returns(current_positions(close, vwap, opn, pc), close, opn, LEVERAGE, 3))
    for variant in ("reversion", "breakout", "pullback", "filter"):
        for k in (2, 3, 6):
            r = daily_returns(positions(close, vwap, opn, pc, variant, k), close, opn, LEVERAGE, 3)
            show(f"pitchfork {variant}, k={k}", r)
