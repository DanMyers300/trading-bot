"""Option C with the swing state machine (hold overnight whenever swing would be holding)."""
import pandas as pd
import bot.swing as sw
from bot.data import daily_ohlc
from research.combo import intra, grid, show, qc

idx = qc.index
bars = {s: daily_ohlc(s) for s in ("SPY", "QQQ")}
dates = bars["SPY"].index.intersection(bars["QQQ"].index)
dates = dates[dates < pd.Timestamp("2026-12-14")]


def run(entry, exit_, lev=2, cost_bps=3):
    sw.ENTRY_IBS, sw.EXIT_IBS = entry, exit_
    holding, after = set(), {}
    for i in range(1, len(dates)):
        d = dates[i]
        holding = sw.decide({s: bars[s].loc[d] for s in sw.PAIRS},
                            {s: bars[s].loc[dates[i - 1]] for s in sw.PAIRS}, holding)
        after[d] = set(holding)
    held_in = pd.Series(after).shift(1)
    on = pd.Series(0.0, index=idx)
    for d in idx:
        inn = held_in.get(d)
        if not isinstance(inn, set) or not inn:
            continue
        for s in inn:
            c, o, p = grid[s]
            on[d] += (lev * (o[d] / p[d] - 1) - 2 * cost_bps / 1e4) / len(inn)
    return (1 + on) * (1 + intra.reindex(idx).fillna(0)) - 1, on


if __name__ == "__main__":
    for e, x in [(0.1, 0.8), (0.2, 0.8), (0.3, 0.8), (0.2, 0.7), (0.2, 0.9)]:
        show(f"C2: entry<{e} exit>{x}", run(e, x)[0])
    for c in (5, 10):
        show(f"C2: overnight cost {c} bps/side", run(0.2, 0.8, cost_bps=c)[0])
    for lev in (1, 3):
        show(f"C2: overnight {lev}x", run(0.2, 0.8, lev=lev)[0])
    r, on = run(0.2, 0.8)
    show("overnight leg alone", on)
    print(pd.DataFrame({"C2": (1 + r).groupby(r.index.year).prod() - 1}).map(lambda v: f"{v:+.0%}").T.to_string())
    print(f"overnight active {(on != 0).mean():.0%} of nights, worst night {on.min():+.1%}, worst day {r.min():+.1%}")
