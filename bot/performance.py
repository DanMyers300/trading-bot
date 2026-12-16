"""Performance that excludes deposits and withdrawals.

A daily ledger (logs/performance.csv): account value, net money added that
day (deposits/withdrawals/transfers, from Alpaca account activities), the
day's return and the return since the start. Daily returns use the Modified
Dietz method, so money moving in or out isn't counted as profit or loss:

    r = (value - previous value - money added) / (previous value + money added / 2)

The service records a row at each day's end-of-day step. To start or rebuild
the ledger from Alpaca's daily history:

    uv run python -m bot.performance backfill --since 2026-12-14
    uv run python -m bot.performance            # print the ledger
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date, datetime
from pathlib import Path

from alpaca.trading.client import TradingClient

from bot.alpaca_io import ET

ROOT = Path(__file__).resolve().parent.parent
LOGS = Path(os.getenv("LOG_DIR", ROOT / "logs"))
LEDGER = LOGS / "performance.csv"
FIELDS = ["date", "equity", "money_added", "day_return", "total_return", "profit", "total_added"]
# CSD deposit, CSW withdrawal, JNLC cash journal (transfers; how paper accounts are funded)
FLOW_TYPES = "CSD,CSW,JNLC"


def money_added(client: TradingClient, after: date | None, until: date) -> float:
    """Net cash added in (after, until], by activity date."""
    total, token = 0.0, None
    while True:
        params = {"activity_types": FLOW_TYPES, "direction": "desc", "page_size": 100}
        if token:
            params["page_token"] = token
        page = client.get("/account/activities", params) or []
        for a in page:
            d = date.fromisoformat(a.get("date") or a["transaction_time"][:10])
            if after is not None and d <= after:
                return total
            if d <= until and a.get("status", "executed") == "executed":
                total += float(a["net_amount"])
        if len(page) < 100:
            return total
        token = page[-1]["id"]


def read() -> list[dict]:
    if not LEDGER.exists():
        return []
    with LEDGER.open() as f:
        return list(csv.DictReader(f))


def write(rows: list[dict]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(LEDGER)


def next_row(prev: dict | None, day: date, equity: float, added: float) -> dict:
    if prev is None:  # first day: the starting point
        return {"date": day.isoformat(), "equity": f"{equity:.2f}", "money_added": "0.00",
                "day_return": "0.000000", "total_return": "0.000000", "profit": "0.00", "total_added": "0.00"}
    pe = float(prev["equity"])
    base = pe + added / 2
    r = (equity - pe - added) / base if base > 0 else 0.0
    total = (1 + float(prev["total_return"])) * (1 + r) - 1
    return {"date": day.isoformat(), "equity": f"{equity:.2f}", "money_added": f"{added:.2f}",
            "day_return": f"{r:.6f}", "total_return": f"{total:.6f}",
            "profit": f"{float(prev['profit']) + equity - pe - added:.2f}",
            "total_added": f"{float(prev['total_added']) + added:.2f}"}


def record(client: TradingClient, day: date, equity: float) -> dict:
    """Add (or replace) today's row. Safe to call more than once a day."""
    rows = [r for r in read() if r["date"] != day.isoformat()]
    prev = rows[-1] if rows else None
    added = money_added(client, date.fromisoformat(prev["date"]), day) if prev else 0.0
    row = next_row(prev, day, equity, added)
    write(rows + [row])
    return row


def summary(row: dict, start: str) -> str:
    """One line for the end-of-day alert."""
    added = float(row["total_added"])
    msg = (f"${float(row['equity']):,.2f} | today {float(row['day_return']):+.2%} | "
           f"since {start}: {float(row['total_return']):+.2%} ({float(row['profit']):+,.2f})")
    if float(row["money_added"]):
        msg += f" | added today ${float(row['money_added']):,.2f}"
    elif added:
        msg += f" | added in total ${added:,.2f}"
    return msg


def backfill(client: TradingClient, since: date) -> list[dict]:
    """Rebuild the ledger from Alpaca's daily closing values since `since`."""
    h = client.get("/account/portfolio/history", {"period": "1A", "timeframe": "1D"})
    points = [(datetime.fromtimestamp(ts, ET).date(), eq) for ts, eq in zip(h["timestamp"], h["equity"])
              if eq is not None]
    points = [(d, eq) for d, eq in points if d >= since]
    rows: list[dict] = []
    for d, eq in points:
        prev = rows[-1] if rows else None
        added = money_added(client, date.fromisoformat(prev["date"]), d) if prev else 0.0
        rows.append(next_row(prev, d, float(eq), added))
    write(rows)
    return rows


def main() -> None:
    from dotenv import load_dotenv
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="show", choices=["show", "backfill"])
    ap.add_argument("--since", type=date.fromisoformat, help="first day (backfill)")
    args = ap.parse_args()
    load_dotenv(ROOT / ".env")
    client = TradingClient(os.environ["APCA_API_KEY_ID"], os.environ["APCA_API_SECRET_KEY"], paper=True)
    if args.command == "backfill":
        if not args.since:
            sys.exit("backfill needs --since YYYY-MM-DD")
        backfill(client, args.since)
    rows = read()
    print(f"{'date':10s} {'value':>10s} {'added':>8s} {'day':>8s} {'total':>8s} {'profit':>9s}")
    for r in rows:
        print(f"{r['date']:10s} {float(r['equity']):>10,.2f} {float(r['money_added']):>8,.2f} "
              f"{float(r['day_return']):>+8.2%} {float(r['total_return']):>+8.2%} {float(r['profit']):>+9,.2f}")


if __name__ == "__main__":
    main()
