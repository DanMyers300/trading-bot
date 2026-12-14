"""Download 1-minute bars (regular session) from Alpaca into data_cache/."""
import os, sys
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed, Adjustment

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
client = StockHistoricalDataClient(os.environ["APCA_API_KEY_ID"], os.environ["APCA_API_SECRET_KEY"])
end = datetime.now() - timedelta(minutes=20)  # free plan: SIP data older than 15 min
for sym in sys.argv[1:]:
    out = ROOT / "data_cache" / f"min_{sym}.pkl"
    parts = []
    for year in range(2016, end.year + 1):
        req = StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame.Minute,
                               start=datetime(year, 1, 1), end=min(datetime(year + 1, 1, 1), end),
                               feed=DataFeed.SIP, adjustment=Adjustment.ALL)
        df = client.get_stock_bars(req).df.droplevel(0)
        df.index = df.index.tz_convert("America/New_York")
        t = df.index.time
        df = df[(t >= pd.Timestamp("09:30").time()) & (t < pd.Timestamp("16:00").time())]
        parts.append(df[["open", "high", "low", "close", "volume", "vwap"]])
        print(sym, year, len(df), flush=True)
    pd.concat(parts).to_pickle(out)
    print("saved", out)
