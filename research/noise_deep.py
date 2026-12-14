"""Stress tests for the noise-boundary strategy on QQQ."""
import sys; sys.path.insert(0, 'research')
import numpy as np, pandas as pd
from intraday import load, noise_boundary, daily_returns, stats, TRAIN, TEST, N

close, vwap, opn, pc = load('QQQ')
base = noise_boundary(close, vwap, opn, pc, 14, 60, 1.0); base[:, N-1] = 0

print("--- cost sensitivity (3x) ---")
for c in [1, 3, 5, 8, 12]:
    r = daily_returns(base, close, opn, 3, c); print(f"{c:2d} bps/side | TRAIN {stats(r,*TRAIN)} | TEST {stats(r,*TEST)}")

print("--- lookback / check interval grid (3x, 3 bps) ---")
for lb in [10, 14, 20, 30]:
    for ev in [30, 45, 60, 90]:
        p = noise_boundary(close, vwap, opn, pc, lb, ev, 1.0); p[:, N-1] = 0
        r = daily_returns(p, close, opn, 3, 3)
        print(f"lookback {lb:2d} every {ev:2d}m | TRAIN {stats(r,*TRAIN)} | TEST {stats(r,*TEST)}")

print("--- long side vs short side (3x) ---")
for name, p in [("long only", np.where(base > 0, base, 0)), ("short only", np.where(base < 0, base, 0))]:
    r = daily_returns(p, close, opn, 3, 3); print(f"{name:10s} | TRAIN {stats(r,*TRAIN)} | TEST {stats(r,*TEST)}")

r = daily_returns(base, close, opn, 3, 3)
yr = (1 + r).groupby(r.index.year).prod() - 1
bh = (close[N-1] / pc - 1); bhy = (1 + bh).groupby(bh.index.year).prod() - 1
print("--- by year (3x) ---")
print(pd.DataFrame({'noise 3x': yr, 'QQQ hold': bhy}).map(lambda v: f"{v:+.0%}").T.to_string())

trades = (np.abs(np.diff(np.column_stack([np.zeros(len(base)), base]), axis=1)) > 0).sum(axis=1)
print(f"position changes per day: mean {trades.mean():.2f}, days with any trade {np.mean(trades>0):.0%}")
x = r[r != 0]; print(f"trading days: win rate {(x>0).mean():.0%}, avg win {x[x>0].mean():+.2%}, avg loss {x[x<0].mean():+.2%}, worst day {x.min():+.1%}")
print("--- same rules on SPY (3x) ---")
c2, v2, o2, p2 = load('SPY'); s = noise_boundary(c2, v2, o2, p2, 14, 60, 1.0); s[:, N-1] = 0
rs = daily_returns(s, c2, o2, 3, 3); print(f"SPY | TRAIN {stats(rs,*TRAIN)} | TEST {stats(rs,*TEST)}")
