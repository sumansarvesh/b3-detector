#!/usr/bin/env python3
"""Build the BB squeeze & breakout scanner site for GitHub Pages.

Run:  python bb_scanner/build_live.py _site/bbscanner
Fetches the last 60 days of 15-min and daily candles from Yahoo Finance (no key needed)
for every symbol in fo_list.txt, keeps finished sessions, and during market hours adds
today as a "live" day with only the 15-min candles that have fully closed.
Writes data.json, index.html and meta.json into the output folder.
"""
import os, sys, json, datetime, shutil
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bb_data as u  # noqa: E402

def main(out):
    os.makedirs(out, exist_ok=True)
    syms = [s.strip() for s in open(os.path.join(HERE, "fo_list.txt")) if s.strip()]
    now = datetime.datetime.now(u.IST)
    today, now_min = now.date().isoformat(), now.hour * 60 + now.minute
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda s: u.fetch(s, "60d"), syms))
    parsed, failed = {}, []
    for sym, m15, d1 in got:
        if m15 is None:
            failed.append(sym)
            continue
        try:
            parsed[sym] = u.parse(m15, d1)
        except Exception:
            failed.append(sym)
    if len(parsed) < 0.8 * len(syms):
        print(json.dumps({"error": "too many Yahoo failures", "failed": len(failed)}))
        sys.exit(1)
    closed = lambda k: 555 + 15 * k + 15 <= now_min           # candle end time has passed
    count = {}
    for bars, _ in parsed.values():
        for d, b in bars.items():
            if len(b) >= 20:
                count[d] = count.get(d, 0) + 1
    finished = sorted(d for d, n in count.items()
                      if n >= 0.8 * len(parsed) and (d < today or now_min >= 945))
    live = None
    if today not in finished and now.weekday() < 5:
        n_live = sum(1 for b, _ in parsed.values() if any(closed(k) for k in b.get(today, {})))
        if n_live >= 0.8 * len(parsed):
            live = today
    dates = (finished + ([live] if live else []))[-u.KEEP:]
    objs, till_k = [], -1
    for sym in syms:
        if sym not in parsed:
            continue
        bars, daily = parsed[sym]
        slots, hlc = [], []
        for d in dates:
            b = dict(bars.get(d, {}))
            if d == live:
                b = {k: v for k, v in b.items() if closed(k)}
                if b:
                    till_k = max(till_k, max(b))
                    cs = [b[k] for k in sorted(b)]
                    hlc.append([max(v[2] for v in cs), min(v[3] for v in cs), cs[-1][0]])
                else:
                    hlc.append(None)
            else:
                hlc.append(daily.get(d) if b else None)
            slots += [b.get(k) for k in range(25)]
        o, m, x, f = u.encode(slots)
        objs.append({"n": sym, "o": o, "m": m, "x": x, "f": f, "d": hlc})
    obj = {"v": 2, "dates": dates, "s": objs}
    meta = {"updated": now.strftime("%Y-%m-%d %H:%M IST"), "latest": dates[-1], "stocks": len(objs), "failed": failed}
    if live:
        obj["partial"] = {"date": live, "till": u.SLOTLBL[max(till_k, 0)], "updated": now.strftime("%H:%M")}
        meta["live_till"] = obj["partial"]["till"]
    with open(os.path.join(out, "data.json"), "w") as fh:
        json.dump(obj, fh, separators=(",", ":"))
    with open(os.path.join(out, "meta.json"), "w") as fh:
        json.dump(meta, fh)
    shutil.copyfile(os.path.join(HERE, "template.html"), os.path.join(out, "index.html"))
    print(json.dumps(meta))

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "_site/bbscanner")
