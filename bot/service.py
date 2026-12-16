"""Long-running trading service for the Alpaca PAPER account.

    uv run python -m bot.service run             # trade, forever
    uv run python -m bot.service run --dry-run   # log decisions, place nothing
    uv run python -m bot.service status          # account + what it would do now

Daily cycle (times ET, from Alpaca's market calendar):
  open +10s    sell everything held overnight (SSO/QLD)
  10:30-15:30  hourly intraday checkpoints: TQQQ / SQQQ / flat  (bot/noise.py)
  in between   every 30s: sell the day trade if it is down 2% (stop-loss)
  close -5min  sell the day trade; buy SSO/QLD if the swing rules say to
               hold overnight (bot/swing.py)
Half days (1pm close): no day trading; the overnight step runs at 12:55.

Restart-safe: every step reads the real account first, and the overnight
signal is rebuilt from price history, so it keeps no state of its own.
Writes logs/heartbeat every 30s (for health checks) and logs/trades.csv.
Optional, via environment:
  NOTIFY_URL      ntfy topic URL: a phone alert per trade, error and day's end
  KUMA_PUSH_URL   Uptime Kuma Push monitor URL: checked in every 60s while
                  healthy; reported down when a step fails all its retries
Only ever talks to the paper endpoint (paper=True is hard-coded).
"""

from __future__ import annotations

import argparse
import csv
import os
import signal
import sys
import threading
import time as systime
import traceback
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta
from pathlib import Path

from alpaca.trading.requests import GetCalendarRequest
from dotenv import load_dotenv

from bot import noise, performance, swing
from bot.alpaca_io import ET, Broker, Market

ROOT = Path(__file__).resolve().parent.parent
LOGS = Path(os.getenv("LOG_DIR", ROOT / "logs"))
INTRADAY_FUNDS = (noise.LONG_FUND, noise.SHORT_FUND)
OVERNIGHT_FUNDS = tuple(swing.PAIRS.values())
POLL = 30            # seconds between heartbeats / stop checks
KUMA_EVERY = 60      # seconds between Uptime Kuma check-ins
CHECKPOINT_GRACE = timedelta(minutes=5)  # after a restart, still run a checkpoint this late
SWING_REPLAY_DAYS = 120


def now_et() -> datetime:
    return datetime.now(ET)


class Service:
    def __init__(self, dry_run: bool):
        load_dotenv(ROOT / ".env")
        key, secret = os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY")
        if not key or not secret:
            sys.exit("Missing APCA_API_KEY_ID / APCA_API_SECRET_KEY")
        self.market = Market(key, secret)
        self.broker = Broker(key, secret, dry_run)
        self.dry_run = dry_run
        self.notify_url = os.getenv("NOTIFY_URL")
        self.kuma_url = os.getenv("KUMA_PUSH_URL")
        self._last_kuma = 0.0
        self._history_day: date | None = None
        self.stopping = threading.Event()   # set by SIGTERM; checked between steps
        LOGS.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ plumbing
    def say(self, msg: str, notify: bool = False, priority: str = "default", tags: str = "chart_with_upwards_trend") -> None:
        line = f"{now_et():%Y-%m-%d %H:%M:%S} {'[dry-run] ' if self.dry_run else ''}{msg}"
        print(line, flush=True)
        if notify and self.notify_url:
            try:
                req = urllib.request.Request(self.notify_url, data=msg.encode(), method="POST", headers={
                    "Title": f"Trading bot{' (dry run)' if self.dry_run else ''}",
                    "Priority": priority, "Tags": tags})
                urllib.request.urlopen(req, timeout=10).close()
            except Exception as e:
                print(f"(notify failed: {e})", flush=True)

    def kuma(self, status: str = "up", msg: str = "OK", force: bool = False) -> None:
        """Check in with the Uptime Kuma Push monitor (at most every KUMA_EVERY s)."""
        if not self.kuma_url or (not force and systime.monotonic() - self._last_kuma < KUMA_EVERY):
            return
        self._last_kuma = systime.monotonic()
        url = self.kuma_url.split("?")[0] + "?" + urllib.parse.urlencode({"status": status, "msg": msg[:200], "ping": ""})
        try:
            urllib.request.urlopen(url, timeout=10).close()
        except Exception as e:
            print(f"(uptime kuma push failed: {e})", flush=True)

    def trade(self, msg: str) -> None:
        """A trade-related message: print, notify, and append to trades.csv
        (real orders only: dry runs don't touch the trade log)."""
        self.say(msg, notify=True)
        if self.dry_run:
            return
        path = LOGS / "trades.csv"
        new = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp_et", "dry_run", "event", "equity"])
            w.writerow([f"{now_et():%Y-%m-%d %H:%M:%S}", self.dry_run, msg, f"{self.broker.equity():.2f}"])

    def heartbeat(self) -> None:
        (LOGS / "heartbeat").write_text(now_et().isoformat())
        self.kuma()

    def session(self, day: date):
        """(open, close) datetimes in ET, or None if the market is closed that day."""
        cal = self.broker.client.get_calendar(GetCalendarRequest(start=day, end=day))
        if not cal or cal[0].date != day:
            return None
        c = cal[0]
        as_et = lambda x: x.replace(tzinfo=ET) if x.tzinfo is None else x.astimezone(ET)
        return as_et(c.open), as_et(c.close)

    # ------------------------------------------------------------ positions
    def intraday_position(self) -> int:
        h = self.broker.holdings()
        long_, short_ = noise.LONG_FUND in h, noise.SHORT_FUND in h
        if long_ and short_:
            self.trade("holding both TQQQ and SQQQ; selling both")
            self.broker.sell_all(INTRADAY_FUNDS, self.trade)
            return 0
        return 1 if long_ else -1 if short_ else 0

    # ------------------------------------------------------------ steps
    def morning_exit(self) -> None:
        held = [s for s in self.broker.holdings() if s in OVERNIGHT_FUNDS + INTRADAY_FUNDS]
        if held:
            self.broker.sell_all(OVERNIGHT_FUNDS + INTRADAY_FUNDS, self.trade)
        else:
            self.say("open: nothing held overnight")

    def checkpoint(self, t: int) -> None:
        now = now_et()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if self._history_day != today.date():
            self._hist = self.market.history_grid(noise.SIGNAL, today, noise.LOOKBACK_DAYS)
            self._history_day = today.date()
        hist_c, hist_o, prev_close = self._hist
        bars = self.market.today_minutes(noise.SIGNAL, now)
        if bars.empty:
            raise RuntimeError("no minute bars for today")
        today_open = float(bars.open.iloc[0])
        vwap = float((bars.vwap * bars.volume).sum() / bars.volume.sum())
        price = self.market.price(noise.SIGNAL)
        b = noise.band(hist_c, hist_o, t)
        pos = self.intraday_position()
        target = noise.decide(pos, price, today_open, prev_close, b, vwap)
        upper = max(today_open, prev_close) * (1 + b)
        lower = min(today_open, prev_close) * (1 - b)
        names = {1: f"long {noise.LONG_FUND}", -1: f"short via {noise.SHORT_FUND}", 0: "flat"}
        self.say(f"checkpoint: QQQ {price:.2f}, no-trade range {lower:.2f}..{upper:.2f} "
                 f"-> {names[pos]} => {names[target]}")
        if target != pos:
            self.broker.sell_all(INTRADAY_FUNDS, self.trade)
            if target:
                self.broker.buy_split([noise.LONG_FUND if target == 1 else noise.SHORT_FUND], say=self.trade)

    def stop_check(self) -> None:
        for sym, h in self.broker.holdings().items():
            if sym in INTRADAY_FUNDS and h["plpc"] < -noise.STOP_LOSS:
                self.trade(f"stop-loss: {sym} down {h['plpc']:.1%}")
                self.broker.sell_all([sym], self.trade)

    def overnight_signal(self, now: datetime) -> set[str]:
        """Swing rules: which of SPY/QQQ to hold from today's close."""
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        daily = {s: self.market.daily_bars(s, today - timedelta(days=SWING_REPLAY_DAYS), today)
                 for s in swing.PAIRS}
        dates = daily["SPY"].index.intersection(daily["QQQ"].index)
        dates = dates[dates < today]
        holding: set[str] = set()
        for i in range(1, len(dates)):
            holding = swing.decide({s: daily[s].loc[dates[i]] for s in swing.PAIRS},
                                   {s: daily[s].loc[dates[i - 1]] for s in swing.PAIRS}, holding)
        todays, yesterdays = {}, {}
        for s in swing.PAIRS:
            m = self.market.today_minutes(s, now)
            price = self.market.price(s)
            todays[s] = daily[s].iloc[-1].copy()
            todays[s][["Open", "High", "Low", "Close"]] = [
                m.open.iloc[0], max(m.high.max(), price), min(m.low.min(), price), price]
            yesterdays[s] = daily[s].loc[dates[-1]]
            self.say(f"{s}: {price:.2f}, today {todays[s].Low:.2f}-{todays[s].High:.2f}, "
                     f"IBS {swing.ibs(todays[s]):.2f}, yesterday's high {yesterdays[s].High:.2f}, "
                     f"{'holding' if s in holding else 'not holding'} before today")
        return swing.decide(todays, yesterdays, holding)

    def end_of_day(self) -> None:
        if any(s in INTRADAY_FUNDS for s in self.broker.holdings()):
            self.broker.sell_all(INTRADAY_FUNDS, self.trade)
        active = self.overnight_signal(now_et())
        funds = [swing.PAIRS[s] for s in sorted(active)]
        held = [s for s in self.broker.holdings() if s in OVERNIGHT_FUNDS]
        if held:
            self.say(f"already holding {held} for tonight")
        elif funds:
            self.say(f"overnight: hold {', '.join(funds)}")
            self.broker.buy_split(funds, say=self.trade)
        else:
            self.say("overnight: stay in cash")
        equity = self.broker.equity()
        if self.dry_run:
            self.say(f"end of day: equity ${equity:,.2f}")
            return
        try:  # performance excluding deposits/withdrawals; never let it block the day's end
            row = performance.record(self.broker.client, now_et().date(), equity)
            msg = "end of day: " + performance.summary(row, performance.read()[0]["date"])
        except Exception as e:
            msg = f"end of day: equity ${equity:,.2f} (performance ledger failed: {e})"
        self.say(msg, notify=True, priority="default", tags="moneybag")

    # ------------------------------------------------------------ scheduling
    def schedule(self, open_: datetime, close: datetime) -> list[tuple[datetime, str, object]]:
        events = [(open_ + timedelta(seconds=10), "open", self.morning_exit)]
        if close.time() == time(16, 0):
            for t in noise.CHECKPOINTS:
                events.append((open_ + timedelta(minutes=t + 1, seconds=20), f"checkpoint {t}",
                               lambda t=t: self.checkpoint(t)))
        events.append((close - timedelta(minutes=5), "end of day", self.end_of_day))
        return events

    def run_step(self, name: str, fn) -> None:
        for attempt in range(1, 6):
            try:
                fn()
                return
            except Exception as e:
                final = attempt == 5
                self.say(f"ERROR in {name} (attempt {attempt}/5{', giving up' if final else ''}): {e}",
                         notify=attempt in (1, 5), priority="high" if final else "default", tags="warning")
                traceback.print_exc()
                if final:
                    self.kuma("down", f"{name} failed: {e}", force=True)
                    return
                if self.stopping.wait(10):
                    raise SystemExit(0)

    def wait_until(self, when: datetime, in_session: bool) -> None:
        while True:
            self.heartbeat()
            left = (when - now_et()).total_seconds()
            if left <= 0:
                return
            if in_session:
                try:
                    self.stop_check()
                except Exception as e:
                    self.say(f"ERROR in stop check: {e}")
            if self.stopping.wait(min(POLL, left)):
                self.say("stopping (signal received)", notify=True, priority="low", tags="stop_sign")
                raise SystemExit(0)

    def catch_up(self, open_: datetime, close: datetime, events) -> list:
        """Started mid-session: fix anything a missed step left behind and
        return the events still to come."""
        now = now_et()
        if now < open_:
            return events
        held = self.broker.holdings()
        eod = events[-1][0]
        if now < eod and any(s in OVERNIGHT_FUNDS for s in held):
            self.say("catch-up: overnight position still held after the open")
            self.run_step("catch-up open", self.morning_exit)
        if eod <= now < close - timedelta(minutes=1):
            self.say("catch-up: running the end-of-day step late")
            self.run_step("end of day", self.end_of_day)
        upcoming = [e for e in events if e[0] > now_et()]
        # A checkpoint that passed less than CHECKPOINT_GRACE ago (e.g. a restart
        # at 10:31): run it now instead of waiting an hour for the next one.
        late = [e for e in events if e[1].startswith("checkpoint")
                and e[0] <= now < e[0] + CHECKPOINT_GRACE and now < eod]
        if late:
            when, name, fn = late[-1]
            self.say(f"catch-up: {name} was due at {when:%H:%M:%S}; running it now")
            upcoming.insert(0, (now, f"{name} (late)", fn))
        return upcoming

    def run(self) -> None:
        self.say(f"service started (paper account, {'DRY RUN' if self.dry_run else 'live paper orders'})",
                 notify=True, priority="low", tags="rocket")
        self.kuma("up", "started", force=True)
        while True:
            today = now_et().date()
            sess = self.session(today)
            if sess:
                open_, close = sess
                events = self.catch_up(open_, close, self.schedule(open_, close))
                for when, name, fn in events:
                    self.wait_until(when, in_session=open_ <= when <= close)
                    self.say(f"-- {name}")
                    self.run_step(name, fn)
            # sleep until 08:00 ET tomorrow
            tomorrow = datetime.combine(today + timedelta(days=1), time(8, 0), ET)
            self.say(f"done for {today}; next check {tomorrow:%a %Y-%m-%d %H:%M} ET")
            self.wait_until(tomorrow, in_session=False)

    def status(self) -> None:
        # A preview: never alert the phone or check in with Uptime Kuma.
        self.notify_url = self.kuma_url = None
        now = now_et()
        acct = self.broker.client.get_account()
        print(f"{now:%Y-%m-%d %H:%M:%S} ET  equity ${float(acct.equity):,.2f}  cash ${float(acct.cash):,.2f}")
        for s, h in self.broker.holdings().items():
            print(f"  {s}: {h['qty']:g} sh, ${h['value']:,.2f} ({h['plpc']:+.1%})")
        sess = self.session(now.date())
        if sess:
            print(f"today's session {sess[0]:%H:%M}-{sess[1]:%H:%M} ET; schedule:")
            for when, name, _ in self.schedule(*sess):
                print(f"  {when:%H:%M:%S} {name}{'  (done)' if when < now else ''}")
        else:
            print("market closed today")
        ledger = performance.read()
        if ledger:
            print("performance (excludes deposits): " + performance.summary(ledger[-1], ledger[0]["date"])
                  + f"  [as of {ledger[-1]['date']}]")
        if sess and sess[0] < now:
            past = [t for t in noise.CHECKPOINTS if sess[0] + timedelta(minutes=t + 1) <= now]
            if past and sess[1].time() == time(16, 0):
                print("intraday decision if a checkpoint ran now, with the latest checkpoint's range (no orders):")
                self.broker.dry_run = self.dry_run = True
                self.checkpoint(past[-1])
            print("overnight decision if the day ended now:")
            active = self.overnight_signal(now)
            print(f"  -> {', '.join(swing.PAIRS[s] for s in sorted(active)) or 'cash'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run", "status"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    svc = Service(dry_run=args.dry_run)
    # Finish the step in progress (e.g. an order being filled), then exit.
    signal.signal(signal.SIGTERM, lambda *_: svc.stopping.set())
    signal.signal(signal.SIGINT, lambda *_: svc.stopping.set())
    if args.command == "status":
        svc.status()
    else:
        svc.run()


if __name__ == "__main__":
    main()
