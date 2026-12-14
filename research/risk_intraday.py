"""Intraday risk controls: stop-losses, daily loss limit, leverage, vol sizing."""
import numpy as np, pandas as pd
from bot.noise import CHECKPOINTS, LOOKBACK_DAYS, SESSION_MINUTES as N, band, decide
from research.intraday import TEST, TRAIN, daily_returns, load, stats

LEV = 3


def positions_ext(close, vwap, opn, pc, exit_t=384, stop=None, day_stop=None):
    """Like backtest_intraday.positions, plus:
    stop: exit a trade when it is down `stop` (in fund terms, i.e. 3x QQQ move) from entry;
          the next checkpoint may re-enter.
    day_stop: once the day is down `day_stop` (fund terms), flat for the rest of the day.
    exit_t: last minute held (384 = exit at 15:55)."""
    c, v, o, p = close.values, vwap.values, opn.values, pc.values
    pos = np.zeros_like(c)
    for d in range(LOOKBACK_DAYS, len(c)):
        hc, ho = c[d - LOOKBACK_DAYS:d], o[d - LOOKBACK_DAYS:d]
        x, entry, day_eq, locked = 0, 0.0, 1.0, False
        for t in range(CHECKPOINTS[0], exit_t):
            if t > CHECKPOINTS[0] and x != 0:
                day_eq *= 1 + LEV * x * (c[d, t] / c[d, t - 1] - 1)
            if t in CHECKPOINTS and not locked:
                nx = decide(x, c[d, t], o[d], p[d], band(hc, ho, t), v[d, t])
                if nx != x and nx != 0:
                    entry = c[d, t]
                x = nx
            elif x != 0 and stop is not None and LEV * x * (c[d, t] / entry - 1) < -stop:
                x = 0
            if day_stop is not None and day_eq - 1 < -day_stop:
                x, locked = 0, True
            pos[d, t] = x
    return pos


def show(name, r):
    print(f"{name:38s} | TRAIN {stats(r, *TRAIN)} worst {r[TRAIN[0]:TRAIN[1]].min():+5.1%} "
          f"| TEST {stats(r, *TEST)} worst {r[TEST[0]:TEST[1]].min():+5.1%}")


if __name__ == "__main__":
    close, vwap, opn, pc = load("QQQ")
    base = positions_ext(close, vwap, opn, pc, exit_t=N - 1)
    show("base (exit 15:59)", daily_returns(base, close, opn, LEV, 3))
    p55 = positions_ext(close, vwap, opn, pc)
    show("exit 15:55", daily_returns(p55, close, opn, LEV, 3))
    for lev in (1, 2):
        show(f"leverage {lev}x", daily_returns(p55, close, opn, lev, 3))
    for s in (0.01, 0.02, 0.03, 0.05):
        show(f"trade stop {s:.0%}", daily_returns(positions_ext(close, vwap, opn, pc, stop=s), close, opn, LEV, 3))
    for s in (0.02, 0.03, 0.05):
        show(f"daily loss limit {s:.0%}", daily_returns(positions_ext(close, vwap, opn, pc, day_stop=s), close, opn, LEV, 3))
    # vol sizing: fraction of account in the 3x fund = min(1, target / (3 x 14-day QQQ daily vol))
    qret = close[N - 1] / pc - 1
    sig = qret.rolling(14).std().shift(1)
    for tgt in (0.03, 0.04, 0.05):
        f = (tgt / (LEV * sig)).clip(upper=1).fillna(0).values[:, None]
        show(f"vol sizing, target {tgt:.0%}/day (avg {np.nanmean(f):.0%} invested)",
             daily_returns(p55 * f, close, opn, LEV, 3))
