"""Strategies turn a price history into target portfolio weights.

Every strategy is a function: (closes: DataFrame of daily closes, one column per
symbol, indexed by date) -> Series of target weights for the *last* row's date.
Weights sum to <= 1; whatever is left over sits in cash.

The backtester and the live trader call the exact same functions, so what you
backtest is what you trade.
"""

from __future__ import annotations

import pandas as pd

CASH_PROXY = "BIL"  # 1-3 month T-bill ETF: "cash" that earns interest


def buy_and_hold(closes: pd.DataFrame, symbol: str = "SPY") -> pd.Series:
    """Benchmark: 100% in one index fund, forever."""
    return pd.Series({symbol: 1.0})


def trend_filter(closes: pd.DataFrame, symbol: str = "QQQ", sma_days: int = 200,
                 band: float = 0.02, hold: str | None = None) -> pd.Series:
    """Hold `symbol` while it trades above its long moving average; else T-bills.

    `hold` lets the signal come from one fund while buying another, e.g. watch
    QQQ's trend but hold QLD (2x QQQ).

    The +/- `band` around the average stops it flip-flopping when price hovers
    near the line (each flip costs spread and, in a taxable account, taxes).
    """
    px = closes[symbol].dropna()
    if len(px) < sma_days:
        return pd.Series({CASH_PROXY: 1.0})
    sma = px.rolling(sma_days).mean()
    # Walk the history to find the current state, honouring the hysteresis band.
    invested = False
    for p, s in zip(px.iloc[sma_days - 1:], sma.iloc[sma_days - 1:]):
        if not invested and p > s * (1 + band):
            invested = True
        elif invested and p < s * (1 - band):
            invested = False
    return pd.Series({hold or symbol: 1.0} if invested else {CASH_PROXY: 1.0})


def core_plus_trend(closes: pd.DataFrame, core: str = "QQQ", leveraged: str = "QLD",
                    core_weight: float = 0.5) -> pd.Series:
    """Always hold `core_weight` in the index. Put the rest in its 2x leveraged
    version while the index is above its 200-day average, and in T-bills when not.

    Market exposure is 1.5x in uptrends and 0.5x in downtrends. Leverage adds
    return in long rallies; the trend filter sidesteps most of the long crashes
    that wreck a leveraged fund held through them (QLD alone fell 76% in 2008).
    """
    sleeve = trend_filter(closes, core, hold=leveraged) * (1 - core_weight)
    return sleeve.add(pd.Series({core: core_weight}), fill_value=0.0)


def dual_momentum(closes: pd.DataFrame, risk_assets: tuple[str, ...] = ("SPY", "QQQ"),
                  safe_asset: str = "IEF", lookback_days: int = 252) -> pd.Series:
    """Hold whichever risk asset had the best trailing return, but only if that
    return beats T-bills (absolute momentum); otherwise hold intermediate bonds.
    """
    if len(closes) <= lookback_days:
        return pd.Series({CASH_PROXY: 1.0})
    window = closes.iloc[[-lookback_days - 1, -1]]
    rets = window.iloc[1] / window.iloc[0] - 1
    best = max(risk_assets, key=lambda s: rets[s])
    if rets[best] > rets[CASH_PROXY]:
        return pd.Series({best: 1.0})
    return pd.Series({safe_asset: 1.0})


# Only rebalance when a holding is this far (as a fraction of the account) from
# its target, or the set of funds changes. Avoids trading on every day's drift.
REBALANCE_BAND = 0.05

# name -> (function, symbols it needs, how often it rebalances)
STRATEGIES = {
    "buy_and_hold_spy": (lambda c: buy_and_hold(c, "SPY"), ["SPY"], "never"),
    "buy_and_hold_qqq": (lambda c: buy_and_hold(c, "QQQ"), ["QQQ"], "never"),
    "trend_qqq": (lambda c: trend_filter(c, "QQQ"), ["QQQ", CASH_PROXY], "daily"),
    "trend_spy": (lambda c: trend_filter(c, "SPY"), ["SPY", CASH_PROXY], "daily"),
    "core_plus_trend": (core_plus_trend, ["QQQ", "QLD", CASH_PROXY], "daily"),
    "core_plus_trend_spy": (lambda c: core_plus_trend(c, "SPY", "SSO"), ["SPY", "SSO", CASH_PROXY], "daily"),
    "dual_momentum": (dual_momentum, ["SPY", "QQQ", "IEF", CASH_PROXY], "monthly"),
}
