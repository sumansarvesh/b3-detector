#!/usr/bin/env python3
"""TPS breakout scanner: builds the page data from Yahoo Finance (no key needed).

Usage:
  python3 -I update_dashboard.py              daily run (after 4:00 PM IST): full finished sessions
  python3 -I update_dashboard.py --intraday   market hours: also today's closed 15-min / 5-min candles ("live")
  python3 -I update_dashboard.py --verify FILE   compare the latest finished day's H/L/C with NSE bhavcopy text
  add  --out DIR  to write into another folder (used by the GitHub Pages build)

Every run rebuilds the data from scratch (60 sessions of 15-min, ~20 sessions of 5-min, daily),
so there is no state to keep between runs. Writes data.json, data5.json, meta.json, index.html (copy of template.html).

data.json v3:
  {"v":3, "dates":[...], "partial":{date,till,updated}?,
   "s":[{"n":SYM, "k":"idx" for indices, "o":first_slot, "m":[delta close x100 | null per 15-min slot],
         "x":[open-previous close (first bar: open-close), high-close, close-low  x100, per non-null bar], "vs":volume scale, "vol":[volume/vs per non-null bar],
         "d":[[H,L,C] x100 | null per date]}]}
  25 slots per date: 15-min bars starting 9:15..15:15 (labelled by end time 9:30..15:30).
data5.json: {"v":3,"dates":[...last ~20],"s":[{"n","o","m","e","ev"?}]} with 75 slots per date (5-min bars 9:15..15:25).
  "e": [open-close, high-close, close-low] x100 for each non-null bar in the first 9 slots of a day (09:15..09:55,
  labelled 09:20..10:00), in slot order; "ev": volume/vs (same vs as data.json) for those bars.
  partial may also carry "till5" (label of the last closed 5-min candle up to 10:00).
"""
import json, os, sys, subprocess, urllib.parse, datetime, shutil, math
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = 60            # 15-min sessions kept (page offers the last 50; first 10 are warm-up)
KEEP5 = 21           # 5-min sessions kept
IST = ZoneInfo("Asia/Kolkata")
INDICES = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN"}
ALT = {"ICICILIFE": ["ICICILIFE", "ICICIPRULI"], "TMPV": ["TMPV", "TATAMOTORS"], "LTM": ["LTM", "LTIM"],
       "ETERNAL": ["ETERNAL", "ZOMATO"]}
SLOTLBL = [f"{(570 + 15 * k) // 60:02d}:{(570 + 15 * k) % 60:02d}" for k in range(25)]
SLOT5LBL = [f"{(560 + 5 * j) // 60:02d}:{(560 + 5 * j) % 60:02d}" for j in range(9)]
EARLY5 = 9          # 5-min candles checked with OHLC: 09:20..10:00

def curl_json(url):
    r = subprocess.run(["curl", "-s", "-m", "30", "-A", "Mozilla/5.0", url], capture_output=True, text=True)
    return json.loads(r.stdout)

def ychart(ysym, interval, rng):
    q = urllib.parse.quote(ysym)
    for attempt in range(3):
        try:
            a = curl_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?interval={interval}&range={rng}")
            res = a["chart"]["result"]
            return res[0] if res else None
        except Exception:
            continue
    return None

def fetch(sym):
    names = [INDICES[sym]] if sym in INDICES else [y + ".NS" for y in ALT.get(sym, [sym])]
    for y in names:
        m15 = ychart(y, "15m", "60d")
        if not m15:
            continue
        return sym, m15, ychart(y, "5m", "1mo"), ychart(y, "1d", "6mo")
    return sym, None, None, None

def p100(v):
    return int(round(v * 100))

def parse_intraday(r, step):
    """-> {date: {slot: (c,o,h,l,vol)}} ; step = 15 or 5 minutes; bars 9:15..15:15 (15m) or 9:15..15:25 (5m)"""
    out = {}
    if not r or "timestamp" not in r:
        return out
    q = r["indicators"]["quote"][0]
    last_start = 915 if step == 15 else 925
    for t, o, h, l, c, v in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"], q.get("volume", [])):
        if None in (o, h, l, c):
            continue
        dt = datetime.datetime.fromtimestamp(t, IST)
        mins = dt.hour * 60 + dt.minute
        if mins < 555 or mins > last_start or (mins - 555) % step:
            continue
        out.setdefault(dt.date().isoformat(), {})[(mins - 555) // step] = (p100(c), p100(o), p100(h), p100(l), int(v or 0))
    return out

def parse_daily(r):
    daily = {}
    if not r or "timestamp" not in r:
        return daily
    q = r["indicators"]["quote"][0]
    for t, h, l, c in zip(r["timestamp"], q["high"], q["low"], q["close"]):
        if None in (h, l, c):
            continue
        daily[datetime.datetime.fromtimestamp(t, IST).date().isoformat()] = [p100(h), p100(l), p100(c)]
    return daily

def encode_closes(slots):
    first = next((i for i, v in enumerate(slots) if v is not None), None)
    if first is None:
        return 0, [], []
    m, bars, prev = [], [], None
    for v in slots[first:]:
        if v is None:
            m.append(None)
            continue
        m.append(v[0] if prev is None else v[0] - prev)
        prev = v[0]
        bars.append(v)
    while m and m[-1] is None:
        m.pop()
    return first, m, bars

def decode_closes(st, n_slots):
    """-> list of n_slots: None or close x100 (for tests)"""
    out = [None] * n_slots
    p = None
    for i, v in enumerate(st["m"]):
        if v is None:
            continue
        p = v if p is None else p + v
        out[st["o"] + i] = p
    return out

def build(out_dir, intraday=False):
    os.makedirs(out_dir, exist_ok=True)
    syms = list(INDICES) + [s.strip() for s in open(os.path.join(HERE, "fo_list.txt")) if s.strip()]
    now = datetime.datetime.now(IST)
    today, now_min = now.date().isoformat(), now.hour * 60 + now.minute
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(fetch, syms))
    P, failed = {}, []
    for sym, m15, m5, d1 in got:
        if m15 is None:
            failed.append(sym)
            continue
        P[sym] = (parse_intraday(m15, 15), parse_intraday(m5, 5), parse_daily(d1))
    stocks = [s for s in syms if s in P and s not in INDICES]
    if len(stocks) < 0.8 * (len(syms) - len(INDICES)):
        return {"error": "too many Yahoo failures", "failed": failed}
    closed15 = lambda k: 555 + 15 * k + 15 <= now_min
    closed5 = lambda k: 555 + 5 * k + 5 <= now_min
    count = {}
    for s in stocks:
        for d, b in P[s][0].items():
            if len(b) >= 20:
                count[d] = count.get(d, 0) + 1
    finished = sorted(d for d, n in count.items()
                      if n >= 0.8 * len(stocks) and (d < today or now_min >= 960))
    live = None
    if intraday and today not in finished and now.weekday() < 5:
        n_live = sum(1 for s in stocks if any(closed15(k) for k in P[s][0].get(today, {}))
                     or any(closed5(k) for k in P[s][1].get(today, {}) if k < EARLY5))
        if n_live >= 0.8 * len(stocks):
            live = today
    dates = (finished + ([live] if live else []))[-KEEP:]
    dates5 = dates[-KEEP5:]
    S, S5, till_k, till_j = [], [], -1, -1
    for sym in syms:
        if sym not in P:
            continue
        b15, b5, daily = P[sym]
        slots, hlc = [], []
        for d in dates:
            b = dict(b15.get(d, {}))
            if d == live:
                b = {k: v for k, v in b.items() if closed15(k)}
                if b:
                    till_k = max(till_k, max(b))
                    cs = [b[k] for k in sorted(b)]
                    hlc.append([max(v[2] for v in cs), min(v[3] for v in cs), cs[-1][0]])
                else:
                    hlc.append(None)
            else:
                hlc.append(daily.get(d) if b else None)
            slots += [b.get(k) for k in range(25)]
        o, m, bars = encode_closes(slots)
        x, pc = [], None
        for c, op, h, l, v in bars:
            x += [op - (pc if pc is not None else c), h - c, c - l]   # open stored vs previous close
            pc = c
        rec = {"n": sym, "o": o, "m": m, "x": x, "d": hlc}
        if sym in INDICES:
            rec["k"] = "idx"
        vols = [v for *_, v in bars]
        if sym not in INDICES and any(vols):
            pos = sorted(v for v in vols if v > 0)
            med = pos[len(pos) // 2] if pos else 1
            vs = 10 ** max(0, int(math.log10(max(med, 1))) - 2)
            rec["vs"] = vs
            rec["vol"] = [int(round(v / vs)) for v in vols]
        S.append(rec)
        slots5 = []
        for d in dates5:
            b = b5.get(d, {})
            if d == live:
                b = {k: v for k, v in b.items() if closed5(k)}
                early = [k for k in b if k < EARLY5]
                if early:
                    till_j = max(till_j, max(early))
            slots5 += [b.get(k) for k in range(75)]
        o5, m5, _ = encode_closes(slots5)
        r5 = {"n": sym, "o": o5, "m": m5, "e": []}
        ev = []
        for idx, v in enumerate(slots5):
            if v is not None and idx % 75 < EARLY5:
                c, op, h, l, vol = v
                r5["e"] += [op - c, h - c, c - l]
                ev.append(vol)
        if "vs" in rec and any(ev):
            r5["ev"] = [int(round(v / rec["vs"])) for v in ev]
        S5.append(r5)
    obj = {"v": 3, "dates": dates, "s": S}
    meta = {"updated": now.strftime("%Y-%m-%d %H:%M IST"), "latest": dates[-1], "stocks": len(stocks),
            "indices": [s for s in INDICES if s in P], "failed": failed, "mode": "intraday" if intraday else "daily"}
    if live:
        obj["partial"] = {"date": live, "till": SLOTLBL[till_k] if till_k >= 0 else None, "updated": now.strftime("%H:%M")}
        if till_j >= 0:
            obj["partial"]["till5"] = SLOT5LBL[till_j]
        tl = [t for t in (obj["partial"]["till"], obj["partial"].get("till5")) if t]
        meta["live_till"] = max(tl) if tl else None
    for name, o_ in (("data.json", obj), ("data5.json", {"v": 3, "dates": dates5, "s": S5}), ("meta.json", meta)):
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "w") as fh:
            json.dump(o_, fh, separators=(",", ":"))
        os.replace(tmp, os.path.join(out_dir, name))
    shutil.copyfile(os.path.join(HERE, "template.html"), os.path.join(out_dir, "index.html"))
    if finished:
        meta["verify_url"] = ("https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_"
                              + datetime.date.fromisoformat(finished[-1]).strftime("%d%m%Y") + ".csv")
    meta["sessions"] = [dates[0], dates[-1]]
    return meta

def verify(path, out_dir):
    data = json.load(open(os.path.join(out_dir, "data.json")))
    di = len(data["dates"]) - 1
    if data.get("partial", {}).get("date") == data["dates"][di]:
        di -= 1
    want = {x["n"]: x["d"][di] for x in data["s"] if x["d"][di] and x.get("k") != "idx"}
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
    return {"date": data["dates"][di], "checked": checked, "mismatches": bad}

if __name__ == "__main__":
    args = sys.argv[1:]
    out = HERE
    if "--out" in args:
        i = args.index("--out"); out = args[i + 1]; del args[i:i + 2]
    if args[:1] == ["--verify"]:
        print(json.dumps(verify(args[1], out)))
    else:
        print(json.dumps(build(out, intraday=args[:1] == ["--intraday"])))
