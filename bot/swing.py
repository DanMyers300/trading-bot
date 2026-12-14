"""Short-term (swing) strategy: buy index dips that close near the day's low.

IBS ("internal bar strength") = (close - low) / (high - low): 0 means the fund
closed at the day's low, 1 at its high. Index ETFs that close near the low
have tended to bounce over the next few days.

Rules, checked once a day just before the close, for each signal fund:
  * flat and IBS < 0.2                          -> buy at today's close
  * holding and (IBS > 0.8 or close > yesterday's high) -> sell at today's close
Money is split equally among the funds currently held. The trades go into the
2x leveraged version of each index, because the strategy holds nothing more
than half the time.

The backtest and the live trader both call `decide`, so they follow the same rules.
"""

from __future__ import annotations

import pandas as pd

# signal fund -> fund actually traded (2x daily leveraged version)
PAIRS = {"SPY": "SSO", "QQQ": "QLD"}
ENTRY_IBS = 0.2
EXIT_IBS = 0.8


def ibs(bar: pd.Series) -> float:
    rng = bar.High - bar.Low
    return 0.5 if rng <= 0 else float((bar.Close - bar.Low) / rng)


def decide(today: dict[str, pd.Series], yesterday: dict[str, pd.Series],
           holding: set[str]) -> set[str]:
    """Return the signal funds to hold after today's close.

    today/yesterday: signal fund -> OHLC bar. holding: signal funds held now.
    """
    after = set()
    for sym in PAIRS:
        x = ibs(today[sym])
        if sym in holding:
            if not (x > EXIT_IBS or today[sym].Close > yesterday[sym].High):
                after.add(sym)
        elif x < ENTRY_IBS:
            after.add(sym)
    return after


def target_weights(active: set[str]) -> dict[str, float]:
    """Traded fund -> fraction of the account."""
    return {PAIRS[s]: 1 / len(active) for s in sorted(active)}
