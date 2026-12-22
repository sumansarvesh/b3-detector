#!/usr/bin/env python3
"""TPS breakout scanner: one long run during market hours (GitHub Actions).

Data: Upstox (Analytics Token, read-only) when the env var UPSTOX_ANALYTICS_TOKEN is set and works,
otherwise Yahoo Finance (same as update_dashboard.py). The token is only read from the environment
(GitHub Secret); it is never printed or written to any file.

What it does:
  1. At start: history once per symbol (Upstox: 15-min for ~3 months, 5-min for 1 month, daily for 6 months).
  2. Then it waits for each candle to close and fetches today's 5-min candles for all symbols (1 request each):
       09:20, 09:25 ... 10:00 (every 5 min), then 10:15, 10:30 ... 15:30 (every 15 min), and a final full-day
       build at 16:20. Today's 15-min candles are made from the 5-min candles.
  3. After every fetch it builds the page (update_dashboard.build) and calls --publish-cmd (pushes the site and
     starts the Pages deploy workflow).
  It stops at --until (IST, HH:MM) or after --max-minutes, whichever comes first. A late start loses nothing:
  every fetch pulls the whole day so far.

Usage:
  python3 bb_scanner/live_upstox.py --out _site/bbscanner [--until 14:20] [--max-minutes 340] [--publish-cmd "bash x.sh"]
  python3 bb_scanner/live_upstox.py --out DIR --once       one fetch + build now, then exit (for a manual test)
"""
import argparse, datetime, gzip, json, os, subprocess, sys, time, urllib.parse, urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import update_dashboard as U  # noqa: E402

YFETCH = U.fetch          # Yahoo fetch, kept before build() is pointed at this module

IST = U.IST
API = "https://api.upstox.com/v3/historical-candle"
INSTR_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
INDEX_KEYS = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "SENSEX": "BSE_INDEX|SENSEX"}
TOKEN = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()


def log(msg):
    line = datetime.datetime.now(IST).strftime("%H:%M:%S") + "  " + msg
    print(line, flush=True)
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        with open(summ, "a") as fh:
            fh.write("- " + line + "\n")


# ---------------- rate limit: Upstox allows 50/s, 500/min, 2000/30 min ----------------
class Limiter:
    def __init__(self, per_sec=6, per_min=450, per_30=1900):
        self.gap, self.per_min, self.per_30 = 1.0 / per_sec, per_min, per_30
        self.t = deque()
        self.last = 0.0

    def wait(self):
        while True:
            now = time.time()
            while self.t and now - self.t[0] > 1800:
                self.t.popleft()
            in_min = sum(1 for x in self.t if now - x < 60)
            if len(self.t) >= self.per_30:
                time.sleep(max(1.0, 1800 - (now - self.t[0]) + 0.5))
                continue
            if in_min >= self.per_min:
                time.sleep(2)
                continue
            if now - self.last < self.gap:
                time.sleep(self.gap - (now - self.last))
                continue
            self.last = time.time()
            self.t.append(self.last)
            return


LIM = Limiter()


class TokenError(Exception):
    pass


def upstox_get(path):
    """GET api.upstox.com/v3/historical-candle/<path> -> list of candles (oldest first) or None."""
    url = API + "/" + path
    for attempt in range(4):
        LIM.wait()
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "Authorization": "Bearer " + TOKEN})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.loads(r.read().decode())
            c = body.get("data", {}).get("candles")
            return sorted(c, key=lambda x: x[0]) if c is not None else None
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise TokenError(f"HTTP {e.code}")
            if e.code == 429:
                time.sleep(10 * (attempt + 1))
                continue
            if e.code in (400, 404):
                return None
            time.sleep(2)
        except Exception:
            time.sleep(2)
    return None


def to_chart(candles):
    """Upstox candles -> the Yahoo chart shape that update_dashboard.parse_* reads."""
    if not candles:
        return None
    ts, o, h, l, c, v = [], [], [], [], [], []
    for x in candles:
        ts.append(int(datetime.datetime.fromisoformat(x[0]).timestamp()))
        o.append(x[1]); h.append(x[2]); l.append(x[3]); c.append(x[4]); v.append(x[5] or 0)
    return {"timestamp": ts, "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c, "volume": v}]}}


def merge(*charts):
    """Join chart dicts (later ones win on the same timestamp)."""
    rows = {}
    for ch in charts:
        if not ch:
            continue
        q = ch["indicators"]["quote"][0]
        for i, t in enumerate(ch["timestamp"]):
            rows[t] = (q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i])
    if not rows:
        return None
    ts = sorted(rows)
    cols = list(zip(*[rows[t] for t in ts]))
    return {"timestamp": ts, "indicators": {"quote": [dict(zip(["open", "high", "low", "close", "volume"], map(list, cols)))]}}


def daily_from(ch5):
    """Today's 5-min chart -> one daily candle (high, low, last close) for the PP of the next day."""
    if not ch5:
        return None
    q = ch5["indicators"]["quote"][0]
    t0 = datetime.datetime.fromtimestamp(ch5["timestamp"][0], IST).replace(hour=0, minute=0, second=0)
    return {"timestamp": [int(t0.timestamp())], "indicators": {"quote": [{"open": [q["open"][0]], "high": [max(q["high"])],
            "low": [min(q["low"])], "close": [q["close"][-1]], "volume": [sum(v or 0 for v in q["volume"])]}]}}


def agg15(ch5):
    """Today's 5-min chart -> 15-min chart (groups 9:15, 9:30, ...)."""
    if not ch5:
        return None
    q = ch5["indicators"]["quote"][0]
    g = {}
    for i, t in enumerate(ch5["timestamp"]):
        dt = datetime.datetime.fromtimestamp(t, IST)
        m = dt.hour * 60 + dt.minute
        if m < 555:
            continue
        start = 555 + (m - 555) // 15 * 15
        key = int(dt.replace(hour=start // 60, minute=start % 60, second=0).timestamp())
        g.setdefault(key, []).append((t, q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i]))
    ts = sorted(g)
    rows = []
    for k in ts:
        b = sorted(g[k])
        rows.append((b[0][1], max(x[2] for x in b), min(x[3] for x in b), b[-1][4], sum(x[5] or 0 for x in b)))
    cols = list(zip(*rows))
    return {"timestamp": ts, "indicators": {"quote": [dict(zip(["open", "high", "low", "close", "volume"], map(list, cols)))]}}


# ---------------- instruments ----------------
def instrument_keys(syms):
    raw = subprocess.run(["curl", "-s", "-m", "60", INSTR_URL], capture_output=True).stdout
    data = json.loads(gzip.decompress(raw))
    eq = {x["trading_symbol"]: x["instrument_key"] for x in data
          if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ"}
    keys = {}
    for s in syms:
        if s in INDEX_KEYS:
            keys[s] = INDEX_KEYS[s]
            continue
        for name in U.ALT.get(s, [s]):
            if name in eq:
                keys[s] = eq[name]
                break
    return keys


# ---------------- fetching ----------------
class Source:
    def __init__(self):
        self.syms = list(U.INDICES) + [s.strip() for s in open(os.path.join(HERE, "fo_list.txt")) if s.strip()]
        self.hist = {}        # sym -> (m15, m5, d1) charts up to yesterday
        self.today5 = {}      # sym -> today's 5-min chart
        self.today1 = {}      # sym -> today's daily candle (after 15:45, for the official close)
        self.keys = {}
        self.upstox = bool(TOKEN)
        self.yahoo_only = set()

    def start(self):
        if self.upstox:
            try:
                self.keys = instrument_keys(self.syms)
                log(f"Upstox: instrument keys found for {len(self.keys)} of {len(self.syms)} symbols")
                test = upstox_get(f"intraday/{urllib.parse.quote(self.keys['NIFTY'], safe='')}/minutes/5")
                log("Upstox token works" + ("" if test is not None else " (no NIFTY candles yet today)"))
            except TokenError as e:
                log(f"UPSTOX TOKEN NOT ACCEPTED ({e}). Using Yahoo for this run. Check the GitHub secret.")
                self.upstox = False
            except Exception as e:
                log(f"Upstox not reachable ({type(e).__name__}). Using Yahoo for this run.")
                self.upstox = False
        else:
            log("No UPSTOX_ANALYTICS_TOKEN secret: using Yahoo")
        self.load_history()

    def _hist_upstox(self, sym):
        k = urllib.parse.quote(self.keys[sym], safe="")
        today = datetime.datetime.now(IST).date()
        y = today - datetime.timedelta(days=1)
        m15 = []
        for back in (0, 31, 62):                    # 3 x 1 month of 15-min candles
            to = y - datetime.timedelta(days=back)
            fr = to - datetime.timedelta(days=30)
            c = upstox_get(f"{k}/minutes/15/{to}/{fr}")
            if c:
                m15 += c
        m5 = upstox_get(f"{k}/minutes/5/{y}/{y - datetime.timedelta(days=30)}")
        d1 = upstox_get(f"{k}/days/1/{y}/{y - datetime.timedelta(days=200)}")
        return to_chart(sorted(m15, key=lambda x: x[0])), to_chart(m5), to_chart(d1)

    def load_history(self):
        t0 = time.time()
        if self.upstox:
            ok = 0
            for s in self.syms:
                if s not in self.keys:
                    self.yahoo_only.add(s)
                    continue
                try:
                    h = self._hist_upstox(s)
                except TokenError:
                    log("UPSTOX TOKEN STOPPED WORKING. Switching to Yahoo.")
                    self.upstox = False
                    break
                if h[0]:
                    self.hist[s] = h
                    ok += 1
                else:
                    self.yahoo_only.add(s)
            log(f"Upstox history for {ok} symbols in {time.time() - t0:.0f}s")
        rest = [s for s in self.syms if s not in self.hist]
        if rest:
            with ThreadPoolExecutor(8) as ex:
                for sym, m15, m5, d1 in ex.map(YFETCH, rest):
                    if m15 is not None:
                        self.hist[sym] = (m15, m5, d1)
                        self.yahoo_only.add(sym)
            log(f"Yahoo data for {len(rest)} symbols")

    def refresh_today(self):
        """Today's 5-min candles for every symbol (Upstox), or a full Yahoo refetch."""
        t0 = time.time()
        if self.upstox:
            n = 0
            for s in self.syms:
                if s in self.yahoo_only or s not in self.keys:
                    continue
                try:
                    c = upstox_get(f"intraday/{urllib.parse.quote(self.keys[s], safe='')}/minutes/5")
                except TokenError:
                    log("UPSTOX TOKEN STOPPED WORKING. Switching to Yahoo.")
                    self.upstox = False
                    break
                if c is not None:
                    self.today5[s] = to_chart(c)
                    n += 1
                now = datetime.datetime.now(IST)
                if now.hour * 60 + now.minute >= 945:
                    d = upstox_get(f"intraday/{urllib.parse.quote(self.keys[s], safe='')}/days/1")
                    if d:
                        self.today1[s] = to_chart(d)
            log(f"Upstox: today's candles for {n} symbols in {time.time() - t0:.0f}s")
        ys = [s for s in self.syms if s in self.yahoo_only or not self.upstox]
        if ys:
            with ThreadPoolExecutor(8) as ex:
                for sym, m15, m5, d1 in ex.map(YFETCH, ys):
                    if m15 is not None:
                        self.hist[sym] = (m15, m5, d1)
                        self.today5.pop(sym, None)
            log(f"Yahoo: refreshed {len(ys)} symbols")

    def fetch(self, sym):
        """Called by update_dashboard.build in place of its Yahoo fetch."""
        if sym not in self.hist:
            return sym, None, None, None
        m15, m5, d1 = self.hist[sym]
        t5 = self.today5.get(sym)
        if t5:
            return sym, merge(m15, agg15(t5)), merge(m5, t5), merge(d1, self.today1.get(sym) or daily_from(t5))
        return sym, m15, m5, d1


# ---------------- schedule ----------------
def targets():
    """Minutes of the day (IST) right after which a fetch is due."""
    t = [555 + 5 * j for j in range(1, 10)]                 # 09:20 .. 10:00
    t += [600 + 15 * k for k in range(1, 23)]               # 10:15 .. 15:30
    t.append(980)                                           # 16:20 final full day
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--until", default=None, help="IST HH:MM to stop (default: 14:20 if started before 14:00, else 16:25)")
    ap.add_argument("--max-minutes", type=int, default=340)
    ap.add_argument("--publish-cmd", default="")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--delay", type=int, default=40, help="seconds to wait after a candle closes")
    a = ap.parse_args()

    start = datetime.datetime.now(IST)
    if a.until:
        hh, mm = map(int, a.until.split(":"))
    else:
        hh, mm = (14, 20) if start.hour < 14 else (16, 25)
    stop = start.replace(hour=hh, minute=mm, second=0, microsecond=0)
    stop = min(stop, start + datetime.timedelta(minutes=a.max_minutes))
    log(f"Run started; will stop by {stop.strftime('%H:%M')} IST")

    src = Source()
    src.start()
    U.fetch = src.fetch

    def cycle(label, refresh=True):
        if refresh:
            src.refresh_today()
        now = datetime.datetime.now(IST)
        meta = U.build(a.out, intraday=now.hour * 60 + now.minute < 960)
        if "error" in meta:
            log(f"{label}: build failed: {meta['error']}")
            return None
        meta_path = os.path.join(a.out, "meta.json")
        m = json.load(open(meta_path))
        m["source"] = "upstox" if src.upstox else "yahoo"
        json.dump(m, open(meta_path, "w"), separators=(",", ":"))
        log(f"{label}: built ({m['source']}), latest {meta.get('latest')}, live till {meta.get('live_till')}")
        if a.publish_cmd:
            r = subprocess.run(a.publish_cmd, shell=True)
            log(f"{label}: publish {'ok' if r.returncode == 0 else 'FAILED'}")
        return meta

    cycle("start", refresh=src.upstox)      # Yahoo history was just loaded; Upstox needs today's candles
    if a.once:
        return
    sm = start.hour * 60 + start.minute + start.second / 60
    done = {t for t in targets() if t + a.delay / 60 <= sm}   # already covered by the start build
    while True:
        now = datetime.datetime.now(IST)
        if now >= stop:
            log("Stop time reached")
            return
        nm = now.hour * 60 + now.minute + now.second / 60
        due = [t for t in targets() if t not in done and t + a.delay / 60 <= nm]
        nxt = [t for t in targets() if t + a.delay / 60 > nm]
        if due:
            done.update(due)
            if nm - max(due) < 14:            # skip candles long past (late start already covered by 'start')
                meta = cycle(f"{max(due) // 60:02d}:{max(due) % 60:02d}")
                today = now.date().isoformat()
                if max(due) >= 585 and meta and meta.get("latest") != today and not meta.get("live_till"):
                    log("No candles today by 09:45 (market holiday?). Stopping.")
                    return
            continue
        if not nxt:
            log("No more candles today")
            return
        wake = now.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(minutes=nxt[0], seconds=a.delay)
        if wake >= stop:
            log("Next candle is after stop time")
            return
        time.sleep(max(1, (wake - now).total_seconds()))


if __name__ == "__main__":
    main()
