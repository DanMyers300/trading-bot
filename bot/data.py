"""Daily price data. Uses Yahoo Finance (no account needed), cached on disk."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import yfinance as yf

CACHE = Path(__file__).resolve().parent.parent / "data_cache"


def daily_closes(symbols: list[str], start: str = "2007-06-01",
                 refresh: bool = False) -> pd.DataFrame:
    """Dividend-adjusted daily closes, one column per symbol."""
    CACHE.mkdir(exist_ok=True)
    frames = {}
    for sym in symbols:
        path = CACHE / f"{sym}.csv"
        if path.exists() and not refresh:
            s = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0]
        else:
            df = yf.download(sym, start=start, auto_adjust=True, progress=False)
            if df.empty:
                raise RuntimeError(f"No data returned for {sym}")
            s = df["Close"].squeeze()
            s.to_frame(sym).to_csv(path)
        s.name = sym
        frames[sym] = s
    return pd.DataFrame(frames).dropna()


def daily_ohlc(symbol: str, start: str = "2007-06-01", refresh: bool = False) -> pd.DataFrame:
    """Dividend-adjusted daily Open/High/Low/Close. During market hours the last
    row is today's bar so far (its Close is the latest price)."""
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"ohlc_{symbol}.csv"
    if path.exists() and not refresh:
        return pd.read_csv(path, index_col=0, parse_dates=True)
    df = yf.download(symbol, start=start, auto_adjust=True, progress=False)
    if df.empty:
        raise RuntimeError(f"No data returned for {symbol}")
    df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close"]].dropna()
    df.to_csv(path)
    return df
