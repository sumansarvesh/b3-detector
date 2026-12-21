#!/usr/bin/env python3
"""Daily update for the BB squeeze scanner page (data format v2: 15-min OHLC).

Usage:
  python3 -I /mnt/project-files/trading-setup/dashboard/update_dashboard.py
      -> fetches Yahoo data, adds new finished NSE sessions to data.json,
         keeps the last KEEP sessions, writes index.html (copy of template.html),
         prints one JSON line summary.
  python3 -I .../update_dashboard.py --intraday
      -> during market hours: also adds TODAY with only the 15-min candles that have
         fully closed, marked as "partial" (page shows "Live ... till HH:MM").
         The next run (intraday or daily) replaces the partial day.
  python3 -I .../update_dashboard.py --verify BHAV_TEXT_FILE
      -> compares the latest day's daily H/L/C in data.json with NSE
         sec_bhavdata_full text (fetched via Exa) and prints JSON.
  python3 -I .../update_dashboard.py --rebuild RAW_DIR
      -> one-time: builds data.json from Yahoo JSON files {sym, m15, d1}
         (15m range=60d, 1d range=6mo), e.g. after a full re-fetch.
Stdlib only.

data.json v2:
  {"v":2, "dates":[YYYY-MM-DD...],
   "s":[{"n":SYM, "o":first_slot,
         "m":[delta close x100 or null per slot from first_slot],
         "x":[high-close, close-low (x100) for each non-null slot, flat],
         "f":[open of the day's first 15-min bar x100, or null, per date],
         "d":[[H,L,C] x100 daily, or null, per date]}]}
  25 slots per date: 15-min bars starting 9:15 ... 15:15 (labelled by end time 9:30 ... 15:30).
"""
import json, os, sys, subprocess, urllib.parse, datetime, shutil, glob
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data.json")
TEMPLATE = os.path.join(HERE, "template.html")
INDEX = os.path.join(HERE, "index.html")
KEEP = 60          # sessions kept (first 10 are warm-up; page offers the last 50)
IST = ZoneInfo("Asia/Kolkata")
ALT = {"ICICILIFE": ["ICICILIFE", "ICICIPRULI"], "TMPV": ["TMPV", "TATAMOTORS"], "LTM": ["LTM", "LTIM"],
       "ETERNAL": ["ETERNAL", "ZOMATO"]}

def curl_json(url):
    r = subprocess.run(["curl", "-s", "-m", "25", "-A", "Mozilla/5.0", url], capture_output=True, text=True)
    return json.loads(r.stdout)

def fetch(sym, rng="5d"):
    for y in ALT.get(sym, [sym]):
        q = urllib.parse.quote(y + ".NS")
        for attempt in range(2):
            try:
                a = curl_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?interval=15m&range={rng}")
                res = a["chart"]["result"]
                if not res:
                    break
                b = curl_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?interval=1d&range=6mo")
                return sym, res[0], b["chart"]["result"][0]
            except Exception:
                continue
    return sym, None, None

def p100(v):
    return int(round(v * 100))

def parse(m15, d1):
    """-> {date: {slot: (c,o,h,l) x100}}, {date: [H,L,C] x100}"""
    bars = {}
    q = m15["indicators"]["quote"][0]
    for t, o, h, l, c in zip(m15["timestamp"], q["open"], q["high"], q["low"], q["close"]):
        if None in (o, h, l, c):
            continue
        dt = datetime.datetime.fromtimestamp(t, IST)
        mins = dt.hour * 60 + dt.minute
        if mins < 555 or mins > 915:
            continue
        bars.setdefault(dt.date().isoformat(), {})[(mins - 555) // 15] = (p100(c), p100(o), p100(h), p100(l))
    daily = {}
    q = d1["indicators"]["quote"][0]
    for t, h, l, c in zip(d1["timestamp"], q["high"], q["low"], q["close"]):
        if None in (h, l, c):
            continue
        daily[datetime.datetime.fromtimestamp(t, IST).date().isoformat()] = [p100(h), p100(l), p100(c)]
    return bars, daily

def decode(st, nd):
    """-> list of nd*25 slots, each None or (c,o,h,l) x100.
    Open is stored only for each day's first bar; other bars use the previous close."""
    slots = [None] * (nd * 25)
    p, j, x, f = None, 0, st.get("x", []), st.get("f", [None] * nd)
    for i, v in enumerate(st["m"]):
        if v is None:
            continue
        k = st["o"] + i
        prev = p
        p = v if p is None else p + v
        hc, cl = x[2 * j], x[2 * j + 1]
        j += 1
        first_of_day = all(slots[k - r] is None for r in range(1, k % 25 + 1))
        o = f[k // 25] if (first_of_day and f[k // 25] is not None) else (prev if prev is not None else p)
        slots[k] = (p, o, p + hc, p - cl)
    return slots

def encode(slots):
    """-> first, m, x, f (f = first-bar open per date)"""
    nd = len(slots) // 25
    f = []
    for d in range(nd):
        b = next((v for v in slots[d * 25:(d + 1) * 25] if v is not None), None)
        f.append(b[1] if b else None)
    first = next((i for i, v in enumerate(slots) if v is not None), None)
    if first is None:
        return 0, [], [], f
    m, x, prev = [], [], None
    for v in slots[first:]:
        if v is None:
            m.append(None)
            continue
        c, o, h, l = v
        m.append(c if prev is None else c - prev)
        prev = c
        x += [h - c, c - l]
    while m and m[-1] is None:
        m.pop()
    return first, m, x, f

def write_index():
    shutil.copyfile(TEMPLATE, INDEX)

def save(obj):
    tmp = DATA + ".tmp"
    json.dump(obj, open(tmp, "w"), separators=(",", ":"))
    os.replace(tmp, DATA)

def build(parsed_by_sym, dates, order):
    out = []
    for sym in order:
        bars, daily = parsed_by_sym[sym]
        slots = []
        hlc = []
        for d in dates:
            b = bars.get(d, {})
            slots += [b.get(k) for k in range(25)]
            hlc.append(daily.get(d) if b else None)
        o, m, x, f = encode(slots)
        out.append({"n": sym, "o": o, "m": m, "x": x, "f": f, "d": hlc})
    return {"v": 2, "dates": dates, "s": out}

def rebuild(raw):
    parsed, dates = {}, set()
    for fn in sorted(glob.glob(os.path.join(raw, "*.json"))):
        j = json.load(open(fn))
        bars, daily = parse(j["m15"], j["d1"])
        parsed[j["sym"]] = (bars, daily)
        dates |= {d for d, b in bars.items() if len(b) >= 20}
    dates = sorted(d for d in dates if sum(1 for b, _ in parsed.values() if len(b.get(d, {})) >= 20) >= 0.8 * len(parsed))[-KEEP:]
    obj = build(parsed, dates, sorted(parsed))
    save(obj)
    write_index()
    print(json.dumps({"rebuilt": True, "dates": [dates[0], dates[-1]], "sessions": len(dates), "stocks": len(parsed)}))

SLOTLBL = [f"{(570 + 15 * k) // 60:02d}:{(570 + 15 * k) % 60:02d}" for k in range(25)]

def update(intraday=False):
    data = json.load(open(DATA))
    if data.get("v") != 2:
        print(json.dumps({"error": "data.json is not format v2; run --rebuild"}))
        return
    dates = list(data["dates"])
    nd0 = len(dates)
    stocks = data["s"]
    # drop an earlier partial (live) day; it is rebuilt below from fresh data
    part = data.get("partial")
    drop = 1 if part and dates and dates[-1] == part.get("date") else 0
    keep_n = nd0 - drop
    base = {}
    for st in stocks:
        base[st["n"]] = (decode(st, nd0)[:keep_n * 25], st["d"][:keep_n])
    dates = dates[:keep_n]
    last = dates[-1]
    now = datetime.datetime.now(IST)
    today = now.date().isoformat()
    now_min = now.hour * 60 + now.minute
    syms = [x["n"] for x in stocks]
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(fetch, syms))
    parsed, warnings, last_bar = {}, [], 0
    for sym, m15, d1 in got:
        if m15 is None:
            warnings.append(f"{sym}: Yahoo fetch failed")
            continue
        try:
            parsed[sym] = parse(m15, d1)
            ts = [t for t in m15.get("timestamp", []) if t]
            if ts:
                last_bar = max(last_bar, max(ts))
        except Exception as e:
            warnings.append(f"{sym}: parse error {e}")
    count = {}
    for bars, daily in parsed.values():
        for d, b in bars.items():
            if d > last and len(b) >= 20 and d in daily:
                count[d] = count.get(d, 0) + 1
    finished = sorted(d for d, n in count.items()
                      if n >= 0.8 * len(syms) and (d < today or (d == today and now_min >= 960)))
    live = None
    if intraday and today not in finished and today > last and now.weekday() < 5:
        closed = lambda k: 555 + 15 * k + 15 <= now_min      # candle end time has passed
        n_with = sum(1 for b, _ in parsed.values() if any(closed(k) for k in b.get(today, {})))
        if n_with >= 0.8 * len(syms):
            live = today
    new = finished + ([live] if live else [])
    summary = {"mode": "intraday" if intraday else "daily", "latest_date": last, "added_dates": finished,
               "live_date": live, "stocks": len(syms), "warnings": warnings}
    if last_bar:
        lb = datetime.datetime.fromtimestamp(last_bar, IST)
        summary["yahoo_latest_bar_start"] = lb.strftime("%Y-%m-%d %H:%M")
    if not new and not drop:
        write_index()
        summary["note"] = "No new NSE session or live candles since " + last + ". Nothing changed."
        print(json.dumps(summary))
        return
    alld = dates + new
    cut = max(0, len(alld) - KEEP)
    out, short, till_k = [], [], -1
    for st in stocks:
        sym = st["n"]
        slots, hlc = base[sym]
        slots = slots + [None] * (25 * len(new))
        hlc = hlc + [None] * len(new)
        if sym in parsed:
            bars, daily = parsed[sym]
            for j, d in enumerate(new):
                b = dict(bars.get(d, {}))
                if d == live:
                    b = {k: v for k, v in b.items() if 555 + 15 * k + 15 <= now_min}
                    if b:
                        till_k = max(till_k, max(b))
                        cs = [b[k] for k in sorted(b)]
                        hlc[len(dates) + j] = [max(v[2] for v in cs), min(v[3] for v in cs), cs[-1][0]]
                elif d in daily and b:
                    hlc[len(dates) + j] = daily[d]
                for k, v in b.items():
                    slots[(len(dates) + j) * 25 + k] = v
                if d != live and len(b) < 24:
                    short.append(f"{sym} {d}: {len(b)} bars")
        o, m, x, f = encode(slots[cut * 25:])
        out.append({"n": sym, "o": o, "m": m, "x": x, "f": f, "d": hlc[cut:]})
    if short:
        warnings.append(f"{len(short)} stock-days with under 24 candles, e.g. " + ", ".join(short[:5]))
    obj = {"v": 2, "dates": alld[cut:], "s": out}
    if live:
        obj["partial"] = {"date": live, "till": SLOTLBL[till_k] if till_k >= 0 else SLOTLBL[0],
                          "updated": now.strftime("%H:%M")}
        summary["live_till"] = obj["partial"]["till"]
        summary["lag_note"] = (f"latest closed candle {obj['partial']['till']} at run time {now.strftime('%H:%M')} IST")
    else:
        missing = [x["n"] for x in out if x["d"][-1] is None]
        if missing:
            warnings.append("no data for latest day: " + ", ".join(missing[:15]))
    save(obj)
    write_index()
    summary["latest_date"] = alld[-1]
    if finished:
        summary["verify_url"] = ("https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_"
                                 + datetime.date.fromisoformat(finished[-1]).strftime("%d%m%Y") + ".csv")
    print(json.dumps(summary))

def verify(path):
    data = json.load(open(DATA))
    di = len(data["dates"]) - 1
    if data.get("partial", {}).get("date") == data["dates"][di]:
        di -= 1
    want = {x["n"]: x["d"][di] for x in data["s"] if x["d"][di]}
    checked, bad = 0, []
    for line in open(path, encoding="utf-8", errors="ignore"):
        p = [x.strip() for x in line.split(",")]
        if len(p) < 9 or p[1] != "EQ" or p[0] not in want:
            continue
        try:
            h, l, c = float(p[5]), float(p[6]), float(p[8])
        except ValueError:
            continue
        H, L, C = (v / 100 for v in want[p[0]])
        checked += 1
        if abs(h - H) > 0.011 or abs(l - L) > 0.011 or abs(c - C) > 0.011:
            bad.append(f"{p[0]} NSE {h}/{l}/{c} vs data {H}/{L}/{C}")
    print(json.dumps({"date": data["dates"][di], "checked": checked, "mismatches": bad}))

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--verify":
        verify(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "--rebuild":
        rebuild(sys.argv[2])
    elif len(sys.argv) > 1 and sys.argv[1] == "--intraday":
        update(intraday=True)
    else:
        update()
