"""Intraday "noise boundary" momentum on QQQ (after Zarattini, Aziz & Barbon, 2024).

Idea: most of each day's wandering away from the open is noise. When QQQ has
moved further from the open than it usually has by that time of day, a real
trend is more likely, so follow it until it fades. Always flat by the close.

Rules (checked once an hour: 10:30, 11:30, ..., 15:30 ET):
  * band(t)  = average |price(t) / open - 1| at the same minute over the last
               14 full trading days
  * upper    = max(today's open, yesterday's close) * (1 + band)
  * lower    = min(today's open, yesterday's close) * (1 - band)
  * price > upper           -> long  (hold TQQQ, 3x QQQ)
  * price < lower           -> short (hold SQQQ, 3x inverse QQQ)
  * long and price < max(upper, VWAP)   -> flat
  * short and price > min(lower, VWAP)  -> flat
  * between checkpoints: if the trade is down STOP_LOSS (2%, in fund terms,
    i.e. ~0.7% in QQQ) from entry -> flat; the next checkpoint may re-enter
  * 15:55 ET                -> flat, whatever happened

The backtests (backtest_intraday.py, backtest_combined.py) and the service
(bot/service.py) all call `decide`, so they follow the same rules.
"""

from __future__ import annotations

import numpy as np

SIGNAL = "QQQ"
LONG_FUND, SHORT_FUND = "TQQQ", "SQQQ"   # 3x and -3x QQQ
LEVERAGE = 3
LOOKBACK_DAYS = 14
CHECK_EVERY = 60                          # minutes
STOP_LOSS = 0.02                          # per trade, as a loss on the 3x fund
EXIT_MINUTE = 384                         # flat at the close of minute 384 = 15:55:00 ET
SESSION_MINUTES = 390
# minute-of-session indexes (0 = 9:30-9:31 bar) after whose close we decide
CHECKPOINTS = [t for t in range(SESSION_MINUTES - 1) if (t + 1) % CHECK_EVERY == 0]


def band(history_close: np.ndarray, history_open: np.ndarray, t: int) -> float:
    """history_close: (days, 390) minute closes of the previous LOOKBACK_DAYS
    full days; history_open: their opens. Returns the band at minute t."""
    return float(np.mean(np.abs(history_close[:, t] / history_open - 1)))


def decide(position: int, price: float, today_open: float, prev_close: float,
           band_t: float, vwap: float) -> int:
    """Return the new position (+1 long, -1 short, 0 flat) at a checkpoint."""
    upper = max(today_open, prev_close) * (1 + band_t)
    lower = min(today_open, prev_close) * (1 - band_t)
    if price > upper:
        return 1
    if price < lower:
        return -1
    if position == 1 and price < max(upper, vwap):
        return 0
    if position == -1 and price > min(lower, vwap):
        return 0
    return position
