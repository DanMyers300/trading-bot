"""Does checking earlier than 10:30 help? Same rules (2% stop, exit 15:55), different checkpoint times."""
import numpy as np, pandas as pd
from bot.noise import EXIT_MINUTE, LEVERAGE, LOOKBACK_DAYS, STOP_LOSS, band, decide
from research.intraday import TEST, TRAIN, daily_returns, load, stats

def positions(close, vwap, opn, pc, checkpoints):
    c, v, o, p = close.values, vwap.values, opn.values, pc.values
    cps = set(checkpoints); first = min(checkpoints)
    pos = np.zeros_like(c)
    for d in range(LOOKBACK_DAYS, len(c)):
        hc, ho = c[d - LOOKBACK_DAYS:d], o[d - LOOKBACK_DAYS:d]
        x, entry = 0, 0.0
        for t in range(first, EXIT_MINUTE):
            if t in cps:
                nx = decide(x, c[d, t], o[d], p[d], band(hc, ho, t), v[d, t])
                if nx != x and nx != 0:
                    entry = c[d, t]
                x = nx
            elif x != 0 and LEVERAGE * x * (c[d, t] / entry - 1) < -STOP_LOSS:
                x = 0
            pos[d, t] = x
    return pos

m = lambda hhmm: (int(hhmm[:2]) - 9) * 60 + int(hhmm[3:]) - 30 - 1   # bar index whose close is at hh:mm
hourly = [m(f"{h}:30") for h in range(10, 16)]                         # 10:30 .. 15:30 (current)
schedules = {
    "current: 10:30, 11:30 ... 15:30": hourly,
    "add 10:00": [m("10:00")] + hourly,
    "add 9:45": [m("09:45")] + hourly,
    "add 9:45 and 10:00": [m("09:45"), m("10:00")] + hourly,
    "hourly from 10:00 (10:00 ... 15:00)": [m(f"{h}:00") for h in range(10, 16)],
    "every 30 min from 10:00": [m(f"{h}:{mm}") for h in range(10, 16) for mm in ("00", "30")],
}
close, vwap, opn, pc = load("QQQ")
for name, cps in schedules.items():
    r = daily_returns(positions(close, vwap, opn, pc, cps), close, opn, LEVERAGE, 3)
    print(f"{name:38s} | 2016-21 {stats(r, *TRAIN)} worst {r[TRAIN[0]:TRAIN[1]].min():+5.1%} "
          f"| 2022-26 {stats(r, *TEST)} worst {r[TEST[0]:TEST[1]].min():+5.1%}")
