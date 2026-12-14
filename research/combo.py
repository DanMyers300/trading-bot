"""Combine the overnight swing strategy with the intraday strategy in one account."""
import numpy as np, pandas as pd
from bot.data import daily_ohlc
from bot.swing import PAIRS, decide as swing_decide, target_weights
from research.intraday import TEST, TRAIN, daily_returns, load, stats
from research.risk_intraday import positions_ext

COST = 3 / 1e4
SW_LEV = 2

# ---- intraday (QQQ, 3x, 2% trade stop, exit 15:55)
qc, qv, qo, qp = load("QQQ")
intra = daily_returns(positions_ext(qc, qv, qo, qp, stop=0.02), qc, qo, 3, 3)

# ---- swing signals from daily bars; held_in[d] = funds held from close d-1 into day d
bars = {s: daily_ohlc(s) for s in list(PAIRS) + list(PAIRS.values())}
dates = bars["SPY"].index.intersection(bars["QQQ"].index)
dates = dates[dates < pd.Timestamp("2026-12-14")]
holding, after = set(), {}
for i in range(1, len(dates)):
    d = dates[i]
    holding = swing_decide({s: bars[s].loc[d] for s in PAIRS}, {s: bars[s].loc[dates[i - 1]] for s in PAIRS}, holding)
    after[d] = set(holding)
after = pd.Series(after)
held_in = after.shift(1)

# minute grids for the stop simulation
sc, sv, so, sp = load("SPY")
grid = {"SPY": (sc, so, sp), "QQQ": (qc, qo, qp)}


def swing_day(d, stop=None, overnight_only=False):
    """Return of the swing sleeve on day d (close d-1 -> close d), incl. costs.
    With stop: exit a fund when its 2x loss from yesterday's close exceeds stop.
    overnight_only: sell at today's open."""
    inn = held_in.get(d) or set()
    out = after.get(d) or set()
    w_in = {s: 1 / len(inn) for s in inn} if inn else {}
    r = 0.0
    for s, w in w_in.items():
        c, o, p = grid[s]
        if d not in c.index:
            return np.nan
        path = c.loc[d].values / p[d] - 1
        op = o[d] / p[d] - 1
        if overnight_only:
            r += w * (SW_LEV * op - COST)
            continue
        if stop is not None:
            if SW_LEV * op < -stop:           # gapped through the stop
                r += w * (SW_LEV * op - COST); continue
            hit = np.where(SW_LEV * path < -stop)[0]
            if len(hit):
                r += w * (SW_LEV * path[hit[0]] - COST); continue
        r += w * SW_LEV * path[-1]
        if s not in out:
            r -= w * COST
    if not overnight_only:
        for s in out - inn:
            r -= COST / len(out)               # entry at today's close
    return r


def swing_series(**kw):
    return pd.Series({d: swing_day(d, **kw) for d in qc.index}).dropna()


def entry_cost(d):  # overnight-only variant pays entry at close d for tomorrow
    out = after.get(d) or set()
    return COST if out else 0.0


def show(name, r):
    print(f"{name:40s} | TRAIN {stats(r, *TRAIN)} worst {r[TRAIN[0]:TRAIN[1]].min():+5.1%} "
          f"| TEST {stats(r, *TEST)} worst {r[TEST[0]:TEST[1]].min():+5.1%}")


if __name__ == "__main__":
    idx = qc.index
    hold = (qc[389] / qp - 1)
    show("hold QQQ", hold)
    show("intraday alone (3x, 2% stop)", intra)
    sw = swing_series()
    show("swing alone (2x)", sw)
    for s in (0.03, 0.05, 0.08):
        show(f"swing alone, {s:.0%} stop", swing_series(stop=s))
    busy = held_in.reindex(idx).apply(lambda x: bool(x) if isinstance(x, set) else False)
    show("A: 50/50 split", 0.5 * sw.reindex(idx).fillna(0) + 0.5 * intra.reindex(idx).fillna(0))
    combo_b = pd.Series(np.where(busy, sw.reindex(idx).fillna(0), intra.reindex(idx).fillna(0)), idx)
    # on days swing exits at the close it held all day; on days it enters at close, intraday ran first
    entry_only = pd.Series({d: -COST if (after.get(d) and not held_in.get(d)) else 0.0 for d in idx})
    combo_b = combo_b + np.where(busy, 0, entry_only)
    show("B: overnight trade first", combo_b)
    for s in (0.05,):
        swS = swing_series(stop=s).reindex(idx).fillna(0)
        cb = pd.Series(np.where(busy, swS, intra.reindex(idx).fillna(0)), idx) + np.where(busy, 0, entry_only)
        show(f"B + {s:.0%} swing stop", cb)
    on = swing_series(overnight_only=True).reindex(idx).fillna(0)
    ec = pd.Series({d: -entry_cost(d) for d in idx})
    combo_c = (1 + on) * (1 + intra.reindex(idx).fillna(0)) - 1 + ec
    show("C: overnight leg only + intraday", combo_c)
    r = combo_b
    yr = (1 + r).groupby(r.index.year).prod() - 1
    yi = (1 + intra).groupby(intra.index.year).prod() - 1
    ys = (1 + sw).groupby(sw.index.year).prod() - 1
    yq = (1 + hold).groupby(hold.index.year).prod() - 1
    print(pd.DataFrame({"B combo": yr, "intraday": yi, "swing": ys, "QQQ": yq}).map(lambda v: f"{v:+.0%}").T.to_string())
    print("correlation swing vs intraday daily returns:", round(sw.corr(intra), 2))
