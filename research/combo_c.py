"""Robustness of option C: overnight IBS leg (close -> next open) + intraday."""
import numpy as np, pandas as pd
from bot.data import daily_ohlc
from research.combo import intra, grid, show, qc
from research.intraday import N

idx = qc.index
bars = {s: daily_ohlc(s) for s in ("SPY", "QQQ")}


def overnight(lev, lo, cost_bps, syms=("SPY", "QQQ")):
    """Buy at close d-1 when IBS<lo, sell at open d. Money split among signals."""
    sig = {}
    for s in syms:
        b = bars[s]
        ibs = (b.Close - b.Low) / (b.High - b.Low)
        sig[s] = (ibs < lo).shift(1).reindex(idx).fillna(False)
    k = sum(sig[s].astype(int) for s in syms)
    r = pd.Series(0.0, index=idx)
    for s in syms:
        c, o, p = grid[s]
        on = (o / p - 1).reindex(idx).fillna(0)
        w = sig[s].astype(float) / k.where(k > 0, 1)
        r += w * (lev * on - 2 * cost_bps / 1e4)
    return r


def combo(on):
    return (1 + on) * (1 + intra.reindex(idx).fillna(0)) - 1


if __name__ == "__main__":
    show("overnight leg alone (2x, IBS<0.2, 3bps)", overnight(2, 0.2, 3))
    for lo in (0.1, 0.15, 0.2, 0.3):
        show(f"C: IBS<{lo}", combo(overnight(2, lo, 3)))
    for lev in (1, 3):
        show(f"C: overnight leverage {lev}x", combo(overnight(lev, 0.2, 3)))
    for c in (5, 10):
        show(f"C: overnight cost {c} bps/side", combo(overnight(2, 0.2, c)))
    show("C: QQQ signal only", combo(overnight(2, 0.2, 3, ("QQQ",))))
    r = combo(overnight(2, 0.2, 3))
    print(pd.DataFrame({"C": (1 + r).groupby(r.index.year).prod() - 1}).map(lambda v: f"{v:+.0%}").T.to_string())
    on = overnight(2, 0.2, 3)
    print(f"overnight leg: active {(on != 0).mean():.0%} of nights, worst night {on.min():+.1%}")
