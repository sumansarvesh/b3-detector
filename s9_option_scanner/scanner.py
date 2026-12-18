"""
scanner.py — S9 Option Scanner ka main file.

Chalane ke tareeke:
  python scanner.py              → loop mode (server/VPS/Railway): har 15 min candle close pe scan
  python scanner.py --once       → ek scan karke band (GitHub Actions cron ke liye)
  python scanner.py --test-telegram → Telegram pe ek test message
  S9_DRY_RUN=1 python scanner.py --once → alerts sirf screen pe, Telegram pe nahi

Har scan pichhle scan ke baad band hui saari 5M candles check karta hai, isliye
GitHub Actions late chale to bhi koi candle chhootti nahi (S9_CATCHUP_MIN tak).
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import pickle
import sys
import time
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional

import pandas as pd
import requests

import config as C
import s9_logic as L
from universe import Instrument, build_universe
from upstox_client import TokenError, Upstox

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("s9")

NIFTY_INDEX_KEY = "NSE_INDEX|Nifty 50"


# ───────────────────────── Telegram ─────────────────────────
def send_telegram(text: str) -> bool:
    if C.DRY_RUN or not (C.TELEGRAM_BOT_TOKEN and C.TELEGRAM_CHAT_ID):
        print("\n[ALERT]\n" + text + "\n", flush=True)
        if not C.DRY_RUN:
            log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID set nahi — sirf print kiya")
        return True
    url = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}/sendMessage"
    for attempt in range(3):
        try:
            r = requests.post(url, data={"chat_id": C.TELEGRAM_CHAT_ID, "text": text,
                                         "disable_web_page_preview": "true"}, timeout=15)
            if r.ok:
                return True
            if r.status_code == 429:
                time.sleep(int(r.json().get("parameters", {}).get("retry_after", 3)))
                continue
            log.error(f"Telegram HTTP {r.status_code}")
            return False
        except requests.RequestException as e:
            log.warning(f"Telegram network error: {type(e).__name__}")
            time.sleep(2)
    return False


# ───────────────────────── State (din bhar ka hisaab) ─────────────────────────
class State:
    def __init__(self, day: date, folder: str = C.STATE_DIR):
        self.folder = folder
        self.path = os.path.join(folder, f"state_{day.isoformat()}.json")
        os.makedirs(folder, exist_ok=True)
        # 7 din se purani state files hata do
        for f in os.listdir(folder):
            old = (f.startswith("state_") and f[6:16] < (day - timedelta(days=7)).isoformat()) or \
                  (f.startswith("hist_") and f[5:15] < day.isoformat())
            if old:
                try:
                    os.remove(os.path.join(folder, f))
                except OSError:
                    pass
        self.d: dict = {"last_until": None, "alerted": {}, "blacklist": [],
                        "universe": [], "universe_at": None, "universe_info": "",
                        "token_warned": False, "start_msg": False, "holiday": False,
                        "log_sent": False}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self.d.update(json.load(f))
            except (OSError, ValueError):
                log.warning("state file kharab — naya shuru")

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


# ───────────────────────── Signal CSV log (backtest ke liye) ─────────────────────────
LOG_FILE = "signals.csv"
LOG_DAYS = 5                  # pichhle 5 trading din (aaj samet) ki rows rakhte hain
LOG_COLS = ["date", "time", "symbol", "underlying", "CE_PE", "strike", "expiry", "type",
            "stars", "buy_price", "squeeze_pct", "flat_pct", "base", "pp_bb", "spot", "volume_rule",
            "r3_pp", "r3_pp_pct"]
_EMOJI = {"✅": "Y", "❌": "N", "⬆️": "UP", "⬇️": "DOWN"}


def log_path(folder: Optional[str] = None) -> str:
    return os.path.join(folder or C.STATE_DIR, LOG_FILE)


def plain(text: Optional[str]) -> str:
    """Excel/CSV ke liye emoji hata kar saaf text."""
    if not text:
        return ""
    for k, v in _EMOJI.items():
        text = text.replace(k, v if k in ("⬆️", "⬇️") else ":" + v)
    return " ".join(text.replace(" :", ":").split())


def keep_dates(today: date, n: int = LOG_DAYS) -> set:
    """Aaj se peeche ke n trading din (ISO date)."""
    out, d = set(), today
    for _ in range(40):
        if len(out) >= n:
            break
        if is_trading_day(d):
            out.add(d.isoformat())
        d -= timedelta(days=1)
    return out


def read_log(folder: Optional[str] = None) -> List[dict]:
    path = log_path(folder)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error):
        log.warning("signals.csv padh nahi paya — naya shuru")
        return []


def append_log(rows: List[dict], today: date, folder: Optional[str] = None) -> int:
    """Nayi rows jodo, 5 trading din se purani hatao. File me kul rows lautata hai."""
    keep = keep_dates(today)
    old = [r for r in read_log(folder) if r.get("date", "") in keep or r.get("date", "") > today.isoformat()]
    allr = old + [{c: r.get(c, "") for c in LOG_COLS} for r in rows]
    path = log_path(folder)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(allr)
    os.replace(tmp, path)
    return len(allr)


def send_document(path: str, caption: str) -> bool:
    if C.DRY_RUN or not (C.TELEGRAM_BOT_TOKEN and C.TELEGRAM_CHAT_ID):
        print(f"\n[FILE] {os.path.basename(path)} — {caption}\n", flush=True)
        return True
    url = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}/sendDocument"
    for attempt in range(3):
        try:
            with open(path, "rb") as fh:
                r = requests.post(url, data={"chat_id": C.TELEGRAM_CHAT_ID, "caption": caption},
                                  files={"document": (os.path.basename(path), fh, "text/csv")}, timeout=30)
            if r.ok:
                return True
            if r.status_code == 429:
                time.sleep(int(r.json().get("parameters", {}).get("retry_after", 3)))
                continue
            log.error(f"Telegram sendDocument HTTP {r.status_code}")
            return False
        except requests.RequestException as e:
            log.warning(f"Telegram network error: {type(e).__name__}")
            time.sleep(2)
    return False


def send_log(today: date, folder: Optional[str] = None) -> bool:
    """signals.csv Telegram pe file ki tarah. Khaali ho to sirf message."""
    rows = [r for r in read_log(folder) if r.get("date", "") in keep_dates(today)]
    if not rows:
        return send_telegram(f"📄 S9 log: pichhle {LOG_DAYS} trading din me koi alert nahi "
                             "(ya GitHub ne purani state mita di).")
    days = sorted({r["date"] for r in rows})
    cap = f"📄 S9 signals log — {len(rows)} alert, {days[0]} se {days[-1]} ({len(days)} din)"
    return send_document(log_path(folder), cap)


def _vol_rule(df5: pd.DataFrame, i: int) -> str:
    """Signal candle ka volume: pichhli candles ke MAX se upar ya sirf AVG se upar."""
    try:
        f = L.signal_frame(df5.iloc[: i + 1])
        j, n = len(f) - 1, C.VOL_LOOKBACK
        if j < n:
            return ""
        vol = float(f["volume"].iloc[j])
        prev = f["volume"].iloc[j - n:j].astype(float)
        if vol > float(prev.max()):
            return "MAX"
        return "AVG" if vol > float(prev.mean()) else ""
    except Exception:  # noqa: BLE001 — log ke liye hai, scan na ruke
        return ""


def signal_row(inst: Instrument, sig: L.Signal, spot_txt: Optional[str], vol_rule: str) -> dict:
    t = sig.close_time
    return {"date": t.date().isoformat(), "time": t.strftime("%H:%M"), "symbol": inst.name,
            "underlying": inst.und, "CE_PE": inst.opt, "strike": f"{inst.strike:g}",
            "expiry": inst.expiry, "type": sig.kind, "stars": sig.stars,
            "buy_price": f"{sig.price:.2f}",
            "squeeze_pct": "" if sig.squeeze_pct is None else f"{sig.squeeze_pct:.1f}",
            "flat_pct": "" if sig.flat_pct is None else f"{sig.flat_pct:.3f}",
            "base": L.base_tag(sig),
            "pp_bb": " ".join(f"{k}:{'Y' if v else 'N'}" for k, v in (sig.pp_tags or {}).items()),
            "spot": plain(spot_txt), "volume_rule": vol_rule, **r3_pp_cols(sig.pivots)}


def r3_pp_cols(pv: Optional[L.Pivots]) -> dict:
    """Daily R3 − PP (Kite pivots, wahi jo s9_logic use karta hai): points aur PP ka %."""
    if pv is None or not pv.pp:
        return {"r3_pp": "", "r3_pp_pct": ""}
    diff = pv.r3 - pv.pp
    return {"r3_pp": f"{diff:.2f}", "r3_pp_pct": f"{diff / pv.pp * 100:.1f}"}


def upgrade_row(inst: Instrument, price: float, stars: int, t_close: pd.Timestamp) -> dict:
    return {"date": t_close.date().isoformat(), "time": t_close.strftime("%H:%M"), "symbol": inst.name,
            "underlying": inst.und, "CE_PE": inst.opt, "strike": f"{inst.strike:g}",
            "expiry": inst.expiry, "type": "UPGRADE", "stars": stars, "buy_price": f"{price:.2f}"}


# ───────────────────────── Data cache ─────────────────────────
class Data:
    """Har instrument ka pichhle dino ka 5M aur daily data din me ek hi baar laata hai
    (file me save — GitHub Actions ke agle run me bhi kaam aata hai).
    Har scan pe sirf aaj ka intraday 5M naya aata hai: 1 API call per chart."""

    def __init__(self, api: Upstox, folder: str = C.STATE_DIR):
        self.api = api
        self.folder = folder
        self.day: Optional[date] = None
        self.hist5: Dict[str, pd.DataFrame] = {}
        self.daily: Dict[str, pd.DataFrame] = {}
        self.dirty = False

    def _path(self, day: date) -> str:
        return os.path.join(self.folder, f"hist_{day.isoformat()}.pkl")

    def load(self, day: date) -> None:
        if self.day == day:
            return
        self.day, self.hist5, self.daily, self.dirty = day, {}, {}, False
        path = self._path(day)
        if os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    blob = pickle.load(f)
                self.hist5, self.daily = blob.get("hist5", {}), blob.get("daily", {})
                log.info(f"history cache: {len(self.hist5)} charts file se")
            except Exception:  # noqa: BLE001
                log.warning("history cache file kharab — dobara laayenge")

    def save(self) -> None:
        if not self.dirty or self.day is None:
            return
        os.makedirs(self.folder, exist_ok=True)
        tmp = self._path(self.day) + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"hist5": self.hist5, "daily": self.daily}, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, self._path(self.day))
        self.dirty = False

    def get(self, key: str, today: date):
        self.load(today)
        if key not in self.hist5:
            self.hist5[key] = self.api.hist(key, "minutes", 5, today - timedelta(days=14),
                                            today - timedelta(days=1))
            self.dirty = True
        if key not in self.daily:
            self.daily[key] = self.api.hist(key, "days", 1, today - timedelta(days=200),
                                            today - timedelta(days=1))
            self.dirty = True
        intra = self.api.intraday_5m(key)
        parts = [p for p in (self.hist5[key], intra) if p is not None and not p.empty]
        df5 = pd.concat(parts) if parts else pd.DataFrame(columns=L.COLS)
        if not df5.empty:
            df5 = df5[~df5.index.duplicated(keep="last")].sort_index()
        return df5, self.daily[key]


# ───────────────────────── Time helpers ─────────────────────────
def now_ist() -> datetime:
    return datetime.now(C.IST)


def at(day: date, t) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, t), tz=C.IST)


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in C.EXTRA_HOLIDAYS


def last_closed_5m(now: pd.Timestamp) -> pd.Timestamp:
    """Abhi tak band hui aakhri 5M candle ka CLOSE time (candle delay ke baad)."""
    t = now - pd.Timedelta(seconds=C.CANDLE_DELAY_SEC)
    t = t.floor("5min")
    close = at(now.date(), C.SESSION_CLOSE)
    return min(t, close)


# ───────────────────────── Engine ─────────────────────────
class Engine:
    def __init__(self, get_data: Callable[[str, date], tuple],
                 make_universe: Callable[[date], tuple],
                 notify: Callable[[str], bool] = send_telegram,
                 holiday_check: Optional[Callable[[date], bool]] = None,
                 send_log_fn: Optional[Callable[[date, str], bool]] = None):
        self.send_log_fn = send_log_fn or send_log
        self.get_data = get_data
        self.make_universe = make_universe
        self.notify = notify
        self.holiday_check = holiday_check

    def run_cycle(self, now: pd.Timestamp, state: State) -> int:
        """Ek scan. Kitne alert gaye wo lautata hai."""
        today = now.date()
        open_ts, close_ts = at(today, C.SESSION_OPEN), at(today, C.SESSION_CLOSE)
        if not is_trading_day(today) or state.d.get("holiday"):
            log.info("aaj market band hai")
            return 0
        if now < open_ts + pd.Timedelta(minutes=5):
            log.info("market abhi khula nahi")
            return 0

        until = last_closed_5m(now)
        last = state.d.get("last_until")
        start = pd.Timestamp(last) if last else open_ts
        start = max(start, until - pd.Timedelta(minutes=C.CATCHUP_MIN), open_ts)
        if until <= start:
            log.info("koi nayi candle band nahi hui")
            if self._end_of_day_log(until, close_ts, today, state):
                state.save()
            return 0

        if self.holiday_check and now > open_ts + pd.Timedelta(minutes=20) and self.holiday_check(today):
            state.d["holiday"] = True
            state.save()
            log.info("NIFTY ka aaj koi candle nahi — chhutti maan raha hun")
            return 0

        # universe: pehli baar ya har ghante refresh
        uat = state.d.get("universe_at")
        if not state.d["universe"] or not uat or \
                now - pd.Timestamp(uat) >= pd.Timedelta(minutes=C.UNIVERSE_REFRESH_MIN):
            insts, info = self.make_universe(today)
            if insts:
                state.d["universe"] = [i.to_dict() for i in insts]
                state.d["universe_at"] = now.isoformat()
                state.d["universe_info"] = info
                if not state.d.get("start_msg") and os.environ.get("S9_DAILY_START_MSG", "1") != "0":
                    self.notify(f"✅ S9 scanner chalu — {info}\nAlerts 15-min candle close pe.")
                    state.d["start_msg"] = True
            elif not state.d["universe"]:
                log.error("universe nahi bana: " + info)
                return 0
            state.save()

        sent = 0
        pending = []          # (sort key, text, csv row) — scan ke aakhir me order se bhejna
        self._spot_cache = {}
        blacklist = set(state.d["blacklist"])
        log.info(f"scan: candles {start.strftime('%H:%M')}–{until.strftime('%H:%M')} close, "
                 f"{len(state.d['universe'])} charts")
        for idict in state.d["universe"]:
            inst = Instrument(**idict)
            if inst.key in blacklist:
                continue
            try:
                df5, daily = self.get_data(inst.key, today)
            except TokenError:
                raise
            except Exception as e:  # noqa: BLE001 — ek chart ki galti se scan na ruke
                log.warning(f"{inst.name}: data error {type(e).__name__}")
                continue
            if df5 is None or df5.empty:
                continue
            pending += self._scan_one(inst, df5, daily, start, until, state, blacklist)

        # Naye signal: pehle zyada squeeze, phir zyada flat. Upgrade alert unke baad.
        pending.sort(key=lambda x: x[0])
        rows = []
        for _, txt, row in pending:
            if self.notify(txt):
                sent += 1
                rows.append(row)
        if rows:
            try:
                append_log(rows, today, state.folder)
            except OSError as e:
                log.warning(f"signals.csv likh nahi paya: {type(e).__name__}")

        state.d["blacklist"] = sorted(blacklist)
        state.d["last_until"] = until.isoformat()
        self._end_of_day_log(until, close_ts, today, state)
        state.save()
        log.info(f"scan done — {sent} alert")
        return sent

    def _end_of_day_log(self, until: pd.Timestamp, close_ts: pd.Timestamp, today: date,
                        state: State) -> bool:
        """Din ka aakhri scan (15:30 candle) — signals.csv ek baar Telegram pe."""
        if until < close_ts or state.d.get("log_sent"):
            return False
        if self.send_log_fn(today, state.folder):
            state.d["log_sent"] = True
            return True
        return False

    def _spot(self, inst: Instrument, sig: L.Signal) -> Optional[str]:
        """Spot chart check — sirf signal aane par data mangata hai (API bachane ke liye)."""
        if not C.SPOT_CHECK:
            return None
        if not inst.spot_key:
            return "Spot: data nahi"
        try:
            if inst.spot_key not in self._spot_cache:
                self._spot_cache[inst.spot_key] = self.get_data(inst.spot_key, sig.ts.date())
            s5, sd = self._spot_cache[inst.spot_key]
            return L.spot_check(s5, sd, sig.ts, sig.close_time, inst.opt)
        except TokenError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning(f"{inst.name}: spot data error {type(e).__name__}")
            return "Spot: data nahi"

    def _scan_one(self, inst: Instrument, df5: pd.DataFrame, daily: pd.DataFrame,
                  start: pd.Timestamp, until: pd.Timestamp, state: State, blacklist: set) -> list:
        """Is chart ke alert (sort key, text, csv row) list me lautata hai — bhejta run_cycle hai."""
        closes = df5.index + pd.Timedelta(minutes=5)
        idx = [i for i, c in enumerate(closes) if start < c <= until]
        out = []
        for i in idx:
            rec = state.d["alerted"].get(inst.key)
            sig, why = L.evaluate_signal(df5, daily, i, inst.seg)
            if rec is None or (sig is not None and
                               L.KIND_RANK[sig.kind] > L.KIND_RANK.get(rec.get("kind", "BLAST"), 2)):
                # Naya alert — ya pehle wale se strong type (SIMPLE ke baad BLAST/PERFECT)
                if sig is None:
                    continue
                spot_txt = self._spot(inst, sig)
                remark = L.signal_remark(sig, spot_txt)
                txt = L.format_alert(inst.name, sig.price, sig.stars, sig.close_time, sig.jackpot,
                                     kind=sig.kind, remark=remark)
                out.append(((0,) + L.sort_key(sig), txt, signal_row(inst, sig, spot_txt, _vol_rule(df5, i))))
                state.d["alerted"][inst.key] = {"stars": max(sig.stars, rec["stars"] if rec else 0),
                                                "jackpot": sig.jackpot or bool(rec and rec.get("jackpot")),
                                                "kind": sig.kind, "at": sig.close_time.isoformat()}
                if sig.base >= C.BLACKLIST_AT_BASE:
                    blacklist.add(inst.key)
                    break
            else:
                # Alert ke baad har 5M close pe star recheck — badhe to UPGRADE alert (sirf S9_UPGRADE=1 pe).
                # R3 cross pe blacklist upgrade band hone par bhi lagta hai.
                pv = L.build_pivots(daily, df5.index[i].date())
                if pv is None:
                    continue
                close = float(df5["close"].iloc[i])
                stars, base = L.total_stars(close, pv), L.base_stars(close, pv)
                if stars > rec["stars"] and C.UPGRADE_ON:
                    t_close = df5.index[i] + pd.Timedelta(minutes=5)
                    txt = L.format_alert(inst.name, close, stars, t_close,
                                         rec.get("jackpot", False), upgrade=True)
                    out.append(((1, t_close.timestamp(), 0.0), txt, upgrade_row(inst, close, stars, t_close)))
                    rec["stars"] = stars
                if base >= C.BLACKLIST_AT_BASE:
                    blacklist.add(inst.key)
                    break
        return out


# ───────────────────────── Runner ─────────────────────────
class Runner:
    def __init__(self):
        self.api = Upstox()
        self.data = Data(self.api)

        def holiday_check(day: date) -> bool:
            df = self.api.intraday_5m(NIFTY_INDEX_KEY)
            return df.empty or not (df.index.date == day).any()

        self.engine = Engine(get_data=self.data.get,
                             make_universe=lambda d: build_universe(self.api, d),
                             holiday_check=holiday_check)

    def run_once(self) -> None:
        now = pd.Timestamp(now_ist())
        state = State(now.date())
        if not self.api.rl.calls:          # naya process (GitHub run) — pichhle runs ka hisaab
            self.api.rl.preload(state.d.get("api_calls", []))
        t0, c0 = time.time(), self.api.calls
        try:
            self.engine.run_cycle(now, state)
        except TokenError as e:
            log.error(str(e))
            if not state.d.get("token_warned"):
                send_telegram("⚠️ S9 scanner: Upstox token expire/galat hai. GitHub Secret "
                              "UPSTOX_ACCESS_TOKEN me naya Analytics Token daaliye.")
                state.d["token_warned"] = True
        finally:
            self.data.save()
            state.d["api_calls"] = self.api.rl.export()
            state.save()
            log.info(f"is run me {self.api.calls - c0} API calls, {time.time() - t0:.0f}s")


def next_run_time(now: datetime) -> datetime:
    """Agla 15-min candle close (9:30, 9:45 ... 15:30) + thoda delay."""
    d = now.date()
    for _ in range(10):
        if is_trading_day(d):
            t = datetime.combine(d, C.SESSION_OPEN, tzinfo=C.IST)
            end = datetime.combine(d, C.SESSION_CLOSE, tzinfo=C.IST)
            while t <= end:
                t += timedelta(minutes=C.SCAN_EVERY_MIN)
                run = t + timedelta(seconds=C.CANDLE_DELAY_SEC)
                if t <= end and run > now:
                    return run
        d += timedelta(days=1)
    return now + timedelta(hours=1)


def loop(runner: "Runner") -> None:
    log.info("loop mode shuru — Ctrl+C se band")
    while True:
        nxt = next_run_time(now_ist())
        log.info(f"agla scan: {nxt.strftime('%a %d-%b %H:%M:%S')}")
        while True:
            wait = (nxt - now_ist()).total_seconds()
            if wait <= 0:
                break
            time.sleep(min(wait, 300))
        runner.run_once()


def telegram_test() -> int:
    """Telegram secrets sahi hain ya nahi — ek test message. 0 = theek, 1 = gadbad."""
    if not (C.TELEGRAM_BOT_TOKEN and C.TELEGRAM_CHAT_ID):
        log.error("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID set nahi hai — GitHub Secrets dekhiye")
        return 1
    if C.DRY_RUN:
        log.error("S9_DRY_RUN=1 hai — Telegram test ke liye ise hataiye")
        return 1
    ok = send_telegram("✅ S9 scanner test message — Telegram theek chal raha hai")
    if ok:
        log.info("Telegram test message gaya ✅")
    else:
        log.error("Telegram test message nahi gaya — bot token ya chat id galat ho sakta hai")
    return 0 if ok else 1


def main() -> None:
    p = argparse.ArgumentParser(description="S9 Pivot Confluence Blast option scanner")
    p.add_argument("--once", action="store_true", help="ek scan karke band (GitHub Actions)")
    p.add_argument("--test-telegram", action="store_true", help="Telegram test message")
    p.add_argument("--send-log", action="store_true", help="signals.csv abhi Telegram pe bhejo")
    a = p.parse_args()
    if a.test_telegram:
        sys.exit(telegram_test())
    if a.send_log:
        sys.exit(0 if send_log(now_ist().date()) else 1)
    if not C.upstox_token():
        log.error("UPSTOX_ACCESS_TOKEN set nahi hai — README dekhiye")
        sys.exit(1)
    runner = Runner()
    if a.once:
        runner.run_once()
    else:
        loop(runner)


if __name__ == "__main__":
    main()
