"""
s9_logic.py — S9 Pivot Confluence Blast ka pura logic (sirf calculation, koi API nahi).

Rules (aapka final setup, 18 Dec):
  MANDATORY:
  1. Signal candle 15M: green, body > 75% of (high - low).
  2. 15M pe daily PP (prev day H+L+C/3) BB(20,2) ke andar.
  3. Signal candle se PEHLE 15M BB squeeze YA flat (dono ho to aur achha).
  4. Volume: pichhli 10 candles ke max se zyada YA unke average se zyada (aur >= MIN_VOLUME).
  5. Type (sirf sabse strong ka alert: PERFECT > BLAST > SIMPLE):
     SIMPLE  = daily PP aur 20 SMA dono candle ke low-high ke beech.
     BLAST   = close > BB upper (pichhli candle band ke andar), 20 SMA cross ya uske upar close,
               PP candle ke andar ya candle ke low ke neeche (upar nahi).
     PERFECT = isi candle ne R2 ya R3 cross kiya, close upar.
  6. Entry gate: 9:15 wali candle STRICT (high > PDH); baad me high > din ka ab tak ka high.
  SIRF TAG: PP-in-BB 5M/30M/1H/D, squeeze %, flat %, spot check, stars (Kite R3 = PP + 2*(H-L)).
  Base 5 (daily R3) = us din ke liye blacklist. JACKPOT band (config se on ho sakta hai).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import config as C

COLS = ["open", "high", "low", "close", "volume"]


# ───────────────────────── Indicators ─────────────────────────
def add_bb(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    mid = d["close"].rolling(C.BB_PERIOD).mean()
    sd = d["close"].rolling(C.BB_PERIOD).std(ddof=0)  # TradingView/Kite style (population std)
    d["bb_mid"] = mid
    d["bb_upper"] = mid + C.BB_STD * sd
    d["bb_lower"] = mid - C.BB_STD * sd
    return d


def resample(df5: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """5M candles se 15M/30M/1H banata hai — 9:15 se anchored (Kite jaisa: 9:15-10:15 ...)."""
    if df5 is None or df5.empty:
        return df5
    rule = f"{minutes}min"
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out = df5[COLS].resample(rule, offset="15min", label="left", closed="left").agg(agg)
    return out.dropna(subset=["open"])


# ───────────────────────── Pivots ─────────────────────────
@dataclass
class Pivots:
    pp: float
    r1: float
    r2: float
    r3: float
    weekly_pp: Optional[float] = None
    s1: Optional[float] = None
    s2: Optional[float] = None
    s3: Optional[float] = None


def kite_pivots(h: float, l: float, c: float) -> Tuple[float, float, float, float]:
    pp = (h + l + c) / 3.0
    rng = h - l
    return pp, 2 * pp - l, pp + rng, pp + 2 * rng


def prev_day_row(daily: pd.DataFrame, day: date) -> Optional[pd.Series]:
    if daily is None or daily.empty:
        return None
    prev = daily[daily.index.date < day]
    if prev.empty:
        return None
    return prev.iloc[-1]


def weekly_pp(daily: pd.DataFrame, day: date) -> Optional[float]:
    """Pichhle poore hafte (ISO week) ka H+L+C/3."""
    if daily is None or daily.empty:
        return None
    this_monday = day - timedelta(days=day.weekday())
    last_monday = this_monday - timedelta(days=7)
    wk = daily[(daily.index.date >= last_monday) & (daily.index.date < this_monday)]
    if wk.empty:
        return None
    return (float(wk["high"].max()) + float(wk["low"].min()) + float(wk["close"].iloc[-1])) / 3.0


def build_pivots(daily: pd.DataFrame, day: date) -> Optional[Pivots]:
    row = prev_day_row(daily, day)
    if row is None:
        return None
    h, l = float(row["high"]), float(row["low"])
    pp, r1, r2, r3 = kite_pivots(h, l, float(row["close"]))
    return Pivots(pp, r1, r2, r3, weekly_pp(daily, day),
                  s1=2 * pp - h, s2=pp - (h - l), s3=pp - 2 * (h - l))


def base_stars(close: float, pv: Pivots) -> int:
    stars = 0
    for s, lvl in ((2, pv.pp), (3, pv.r1), (4, pv.r2), (5, pv.r3)):
        if close > lvl:
            stars = s
        else:
            break
    return stars


def total_stars(close: float, pv: Pivots) -> int:
    bonus = 1 if (pv.weekly_pp is not None and close > pv.weekly_pp) else 0
    return min(base_stars(close, pv) + bonus, C.MAX_STARS)


# ───────────────────────── Checks ─────────────────────────
def pp_inside_bb_at(df_tf: pd.DataFrame, pp: float, at: pd.Timestamp) -> Optional[bool]:
    """Jis candle me `at` aata hai (us TF ki), uske BB ke andar PP hai ya nahi."""
    if df_tf is None or len(df_tf) < C.BB_PERIOD:
        return None
    d = add_bb(df_tf)
    d = d[d.index <= at]
    if d.empty:
        return None
    row = d.iloc[-1]
    up, lo = row["bb_upper"], row["bb_lower"]
    if pd.isna(up) or pd.isna(lo):
        return None
    return bool(lo < pp < up)


def bb_flat_before(df_tf: pd.DataFrame, at: pd.Timestamp) -> bool:
    """Blast wali candle se PEHLE ki FLAT_CANDLES candles me teeno band < threshold."""
    if df_tf is None or len(df_tf) < C.BB_PERIOD + C.FLAT_CANDLES:
        return False
    d = add_bb(df_tf)
    d = d[d.index < at].dropna(subset=["bb_upper", "bb_lower", "bb_mid"])
    if len(d) < C.FLAT_CANDLES:
        return False
    w = d.iloc[-C.FLAT_CANDLES:]

    def rng(s: pd.Series) -> float:
        m = float(s.mean())
        return 1.0 if m == 0 else float((s.max() - s.min()) / abs(m))

    return all(rng(w[c]) < C.FLAT_THRESHOLD for c in ("bb_upper", "bb_mid", "bb_lower"))


def strong_body(row) -> bool:
    """Green body candle ki poori range (high - low) ke 75% se zyada."""
    rng = float(row["high"]) - float(row["low"])
    if rng <= 0:
        return False
    return (float(row["close"]) - float(row["open"])) > C.MIN_BODY_PCT * rng


def crosses(row, level) -> bool:
    """Level (PP ya 20 SMA) candle ke low aur high ke beech ho."""
    if level is None or pd.isna(level):
        return False
    return float(row["low"]) <= float(level) <= float(row["high"])


# Alert ke teen type — upar wala type zyada strong (ek candle pe sirf sabse upar wala alert)
KIND_RANK = {"SIMPLE": 1, "BLAST": 2, "PERFECT": 3}


def volume_ok(d: pd.DataFrame, i: int) -> bool:
    """Volume pichhli VOL_LOOKBACK candles ke max se zyada YA average se zyada (koi ek kaafi)."""
    n = C.VOL_LOOKBACK
    if i < n:
        return False
    vol = float(d["volume"].iloc[i])
    prev = d["volume"].iloc[i - n:i].astype(float)
    if vol < C.MIN_VOLUME:
        return False
    return vol > float(prev.max()) or vol > float(prev.mean())


def _candle_ok(d: pd.DataFrame, i: int, check_volume: bool = True) -> bool:
    """Teeno type ke liye common: green, body > 75%, volume rule."""
    if i < 1:
        return False
    row = d.iloc[i]
    if not (row["close"] > row["open"]):              # green
        return False
    if not strong_body(row):                          # body > 75% of range
        return False
    if check_volume and not volume_ok(d, i):
        return False
    return True


def is_simple(d: pd.DataFrame, i: int, pp: float, check_volume: bool = True) -> bool:
    """S9 SIMPLE: daily PP aur 20 SMA dono candle ke low-high ke beech."""
    if not _candle_ok(d, i, check_volume):
        return False
    row = d.iloc[i]
    return crosses(row, pp) and crosses(row, row["bb_mid"])


def is_blast(d: pd.DataFrame, i: int, pp: Optional[float] = None, check_volume: bool = True) -> bool:
    """S9 BLAST (UBB blast): close > BB upper, pichhli candle band ke andar (naya breakout),
    20 SMA cross ya uske upar close. PP candle cross kare ya candle ke low ke neeche ho
    (PP <= high). PP candle ke upar = nahi."""
    if not _candle_ok(d, i, check_volume):
        return False
    row, prev = d.iloc[i], d.iloc[i - 1]
    if pd.isna(row["bb_upper"]) or pd.isna(prev["bb_upper"]):
        return False
    if not (row["close"] > row["bb_upper"]):
        return False
    if not (prev["close"] <= prev["bb_upper"]):        # fresh breakout
        return False
    if not (crosses(row, row["bb_mid"]) or row["close"] > row["bb_mid"]):   # 20 SMA cross / upar
        return False
    if pp is not None and not (float(pp) <= float(row["high"])):
        return False
    return True


def is_perfect(d: pd.DataFrame, i: int, pv: "Pivots", check_volume: bool = True) -> bool:
    """S9 PERFECT: isi candle ne R2 ya R3 (ya dono) cross kiya aur close uske upar."""
    if not _candle_ok(d, i, check_volume):
        return False
    row = d.iloc[i]
    lo, cl = float(row["low"]), float(row["close"])
    return any(lo <= lvl < cl for lvl in (pv.r2, pv.r3))


def candle_kinds(d: pd.DataFrame, i: int, pv: "Pivots", check_volume: bool = True) -> List[str]:
    """Is candle pe kaun kaun se type bane — sabse strong pehle."""
    out = []
    if is_perfect(d, i, pv, check_volume):
        out.append("PERFECT")
    if is_blast(d, i, pv.pp, check_volume):
        out.append("BLAST")
    if is_simple(d, i, pv.pp, check_volume):
        out.append("SIMPLE")
    return out


def bb_base(d: pd.DataFrame, i: int) -> Tuple[Optional[float], Optional[float], bool, bool]:
    """Signal candle (i) se PEHLE ka base. (squeeze %, flat %, squeeze hai?, flat hai?)
    squeeze % = (1 - pichhli candle ki BB width / pichhli 20 candle ki avg width) x 100 — jitna zyada utna tight
    flat %    = pichhli 8 candle me teeno band (upper/mid/lower) me sabse bada badlaav — jitna kam utna flat"""
    bw = (d["bb_upper"] - d["bb_lower"]) / d["bb_mid"]
    sq_pct = fl_pct = None
    n = C.SQUEEZE_LOOKBACK
    if i >= n:
        win = bw.iloc[i - n:i]
        if win.notna().all() and float(win.mean()) > 0:
            sq_pct = (1.0 - float(bw.iloc[i - 1]) / float(win.mean())) * 100.0
    m = C.FLAT_LOOKBACK
    if i >= m:
        w = d.iloc[i - m:i][["bb_upper", "bb_mid", "bb_lower"]]
        if w.notna().all().all():
            fl_pct = max(float((w[c].max() - w[c].min()) / abs(w[c].mean()) * 100.0) for c in w.columns)
    is_sq = sq_pct is not None and sq_pct > (1.0 - C.SQUEEZE_RATIO) * 100.0
    is_fl = fl_pct is not None and fl_pct < C.FLAT_PCT
    return sq_pct, fl_pct, is_sq, is_fl


def signal_frame(df5_upto: pd.DataFrame) -> pd.DataFrame:
    return df5_upto if C.SIGNAL_TF == 5 else resample(df5_upto, C.SIGNAL_TF)


def tf_frame(name: str, upto: pd.DataFrame, daily_hist: pd.DataFrame, day: date) -> pd.DataFrame:
    if name == "5M":
        return upto
    if name == "D":
        return daily_with_today(daily_hist, upto, day)
    mins = {"15M": 15, "30M": 30, "1H": 60}[name]
    return resample(upto, mins)


def mirror(df: pd.DataFrame) -> pd.DataFrame:
    """Chart ulta (PE ke liye spot): girna = chadhna. Phir wahi bullish rules lagte hain."""
    return pd.DataFrame({"open": -df["open"], "high": -df["low"], "low": -df["high"],
                         "close": -df["close"], "volume": df["volume"]}, index=df.index)


def mirror_pivots(pv: "Pivots") -> "Pivots":
    return Pivots(-pv.pp, -pv.s1, -pv.s2, -pv.s3, None)


def spot_check(spot5: pd.DataFrame, spot_daily: pd.DataFrame, sig_ts: pd.Timestamp,
               close_time: pd.Timestamp, opt: str) -> str:
    """Option ke signal wali candle pe spot chart. CE: spot me bhi S9 upar; PE: spot me ulta
    (LBB break, PP neeche cross, S2/S3 neeche). Sirf remark ke liye."""
    if spot5 is None or spot5.empty:
        return "Spot: data nahi"
    upto = spot5[spot5.index < close_time]
    day = sig_ts.date()
    pv = build_pivots(spot_daily, day)
    if pv is None or upto.empty:
        return "Spot: data nahi"
    f = signal_frame(upto)
    if f.empty or f.index[-1] != sig_ts:
        return "Spot: candle nahi"
    bear = opt == "PE"
    if bear:
        f, pv = mirror(f), mirror_pivots(pv)
    d = add_bb(f)
    j = len(d) - 1
    has_vol = float(f["volume"].iloc[max(0, j - C.VOL_LOOKBACK):j + 1].sum()) > 0  # index me volume nahi
    kinds = candle_kinds(d, j, pv, check_volume=has_vol)
    pp_ok = pp_inside_bb_at(f, pv.pp, sig_ts)
    arrow = "⬇️" if bear else "⬆️"
    pp_txt = "PP-BB✅" if pp_ok else "PP-BB❌"
    if kinds:
        return f"Spot {arrow} ✅ {kinds[0]} {pp_txt}"
    return f"Spot {arrow} ❌ {pp_txt}"


def session_open_dt(ts: pd.Timestamp) -> pd.Timestamp:
    return ts.normalize() + pd.Timedelta(hours=C.SESSION_OPEN.hour, minutes=C.SESSION_OPEN.minute)


def entry_gate(df5: pd.DataFrame, i: int, prev_high: Optional[float],
               prev_vol: Optional[float]) -> Tuple[bool, str]:
    row = df5.iloc[i]
    ts = df5.index[i]
    if row["close"] <= row["open"]:
        return False, "red candle"
    open_dt = session_open_dt(ts)
    if open_dt <= ts < open_dt + pd.Timedelta(minutes=C.OPENING_WINDOW_MINS):
        # STRICT — koi bypass nahi
        if prev_high is None:
            return False, "opening: PDH missing"
        if prev_vol is None or prev_vol < C.MIN_VOLUME:
            return False, "opening: prev-day volume kam"
        if row["high"] > prev_high:
            return True, "opening gate OK"
        return False, "opening: high <= PDH"
    # Mid-day
    if prev_vol is None or prev_vol < C.MIN_VOLUME:
        return True, "mid-day bypass (prev vol kam)"
    today = df5[(df5.index >= open_dt) & (df5.index < ts)]
    if today.empty:
        return True, "mid-day bypass (day high nahi)"
    if row["high"] > float(today["high"].max()):
        return True, "mid-day gate OK"
    return False, "mid-day: high <= day high"


def daily_with_today(daily_hist: pd.DataFrame, df5_upto: pd.DataFrame, day: date) -> pd.DataFrame:
    """Daily history (kal tak) + aaj ki adhuri daily candle (blast tak) jod deta hai."""
    hist = daily_hist[daily_hist.index.date < day] if daily_hist is not None else pd.DataFrame(columns=COLS)
    t = df5_upto[df5_upto.index.date == day]
    if t.empty:
        return hist
    today_row = pd.DataFrame({
        "open": [float(t["open"].iloc[0])], "high": [float(t["high"].max())],
        "low": [float(t["low"].min())], "close": [float(t["close"].iloc[-1])],
        "volume": [float(t["volume"].sum())],
    }, index=[pd.Timestamp(day, tz=C.IST)])
    return pd.concat([hist[COLS], today_row])


# ───────────────────────── Main evaluate ─────────────────────────
@dataclass
class Signal:
    ts: pd.Timestamp          # blast candle start
    close_time: pd.Timestamp  # blast candle close (alert me yahi time)
    price: float
    stars: int
    base: int
    jackpot: bool
    pivots: Pivots
    reason: str = ""
    kind: str = "BLAST"          # SIMPLE / BLAST / PERFECT
    squeeze_pct: Optional[float] = None
    flat_pct: Optional[float] = None
    is_squeeze: bool = False
    is_flat: bool = False
    pp_tags: Optional[Dict[str, Optional[bool]]] = None


def evaluate_signal(df5: pd.DataFrame, daily_hist: pd.DataFrame, i: int,
                    segment: str = "NSE") -> Tuple[Optional[Signal], str]:
    """5M position i pe jo candle band hui, uske saath SIGNAL_TF (15M) candle bhi band hui ho
    to us 15M candle pe S9 check. (signal, reason)."""
    ts5 = df5.index[i]
    close_time = ts5 + pd.Timedelta(minutes=5)
    tf = C.SIGNAL_TF
    open_dt = session_open_dt(ts5)
    if int((close_time - open_dt).total_seconds() // 60) % tf != 0:
        return None, f"{tf}M candle abhi band nahi"
    day = ts5.date()
    upto = df5.iloc[: i + 1]                    # aage ka data nahi dekhna (no look-ahead)
    f = signal_frame(upto)
    j = len(f) - 1
    ts = f.index[j]
    if ts + pd.Timedelta(minutes=tf) != close_time:
        return None, "adhuri candle"
    d = add_bb(f)
    if not _candle_ok(d, j):
        return None, "no S9 candle"

    pv = build_pivots(daily_hist, day)
    if pv is None:
        return None, "prev-day data nahi"
    kinds = candle_kinds(d, j, pv)
    if not kinds:
        return None, "no S9 candle (SIMPLE/BLAST/PERFECT koi nahi)"
    if BLOCK_NSE_NO_WEEKLY(segment) and pv.weekly_pp is None:
        return None, "pichhle hafte ka data nahi (blocked)"

    ok = pp_inside_bb_at(f, pv.pp, ts)             # MANDATORY: signal TF (15M) pe PP BB ke andar
    if ok is not True:
        return None, f"PP {tf}M BB ke andar nahi" if ok is False else f"{tf}M data kam"

    sq, fl, is_sq, is_fl = bb_base(d, j)
    if C.REQUIRE_BASE and not (is_sq or is_fl):
        return None, "BB squeeze/flat nahi"

    prev = prev_day_row(daily_hist, day)
    prev_high = float(prev["high"]) if prev is not None else None
    prev_vol = float(prev["volume"]) if prev is not None else None
    ok, why = entry_gate(f, j, prev_high, prev_vol)
    if not ok:
        return None, "gate: " + why

    tags = {}
    for name in C.TAG_TFS:                         # sirf remark
        tags[name] = pp_inside_bb_at(tf_frame(name, upto, daily_hist, day), pv.pp, ts5)
    jackpot = False
    if C.JACKPOT_ON:
        jackpot = bb_flat_before(resample(upto, 15), _bucket(ts, 15)) or \
            bb_flat_before(resample(upto, 60), _bucket(ts, 60))
    close = float(f["close"].iloc[-1])
    sig = Signal(ts=ts, close_time=close_time, price=close,
                 stars=total_stars(close, pv), base=base_stars(close, pv),
                 jackpot=jackpot, pivots=pv, reason=why, kind=kinds[0],
                 squeeze_pct=sq, flat_pct=fl, is_squeeze=is_sq, is_flat=is_fl, pp_tags=tags)
    return sig, "S9 " + kinds[0]


evaluate_blast = evaluate_signal   # purana naam


def base_tag(sig: "Signal") -> str:
    if sig.is_squeeze and sig.is_flat:
        return "SQUEEZE+FLAT"
    return "SQUEEZE" if sig.is_squeeze else ("FLAT" if sig.is_flat else "-")


def signal_remark(sig: "Signal", spot_txt: Optional[str] = None) -> str:
    parts = [f"Base: {base_tag(sig)}"]
    if sig.squeeze_pct is not None:
        parts.append(f"Squeeze {sig.squeeze_pct:.0f}%")
    if sig.flat_pct is not None:
        parts.append(f"Flat {sig.flat_pct:.2f}%")
    if sig.pp_tags:
        parts.append("PP-BB " + " ".join(f"{k}{'✅' if v else '❌'}" for k, v in sig.pp_tags.items()))
    if spot_txt:
        parts.append(spot_txt)
    return " | ".join(parts)


def sort_key(sig: "Signal") -> Tuple[float, float]:
    """Ek scan me pehle zyada squeeze, barabar ho to zyada flat (kam badlaav)."""
    sq = sig.squeeze_pct if sig.squeeze_pct is not None else -1e9
    fl = sig.flat_pct if sig.flat_pct is not None else 1e9
    return (-sq, fl)


def BLOCK_NSE_NO_WEEKLY(segment: str) -> bool:
    return C.BLOCK_IF_NO_WEEKLY and segment in ("NSE", "BSE")


def _bucket(ts: pd.Timestamp, minutes: int) -> pd.Timestamp:
    """ts jis HTF candle me aata hai uska start (9:15 anchored)."""
    open_dt = session_open_dt(ts)
    k = int((ts - open_dt).total_seconds() // (minutes * 60))
    return open_dt + pd.Timedelta(minutes=k * minutes)


# ───────────────────────── Alert text ─────────────────────────
def format_alert(name: str, sig_price: float, stars: int, close_time: pd.Timestamp,
                 jackpot: bool, upgrade: bool = False, kind: str = "BLAST",
                 remark: Optional[str] = None) -> str:
    kind = "UPGRADE" if upgrade else kind
    head = f"🔥 JACKPOT S9 {kind}" if jackpot else f"🚀 S9 {kind}"
    star_txt = "⭐" * stars if stars else "(0⭐)"
    txt = f"{head} {star_txt}\n📊 {name}\nBuy@{_px(sig_price)} time-{close_time.strftime('%H:%M')}"
    return txt + (f"\n📝 {remark}" if remark else "")


def _px(p: float) -> str:
    return f"{p:.2f}".rstrip("0").rstrip(".")
