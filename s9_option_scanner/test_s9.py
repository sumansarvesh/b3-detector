"""
test_s9.py — nakli (synthetic) data pe S9 logic aur scanner ki jaanch.
Chalayein:  python test_s9.py      (internet / token ki zaroorat nahi)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["S9_DRY_RUN"] = "1"
os.environ["S9_DAILY_START_MSG"] = "0"

import config as C  # noqa: E402
import s9_logic as L  # noqa: E402
from scanner import Engine, State, next_run_time  # noqa: E402

# Section 1-14 purane 5M rules wale tests (logic ke hisse alag se jaanchne ke liye).
# Final setup (15M, squeeze/flat, spot) ke tests section 15 se.
C.SIGNAL_TF, C.REQUIRE_BASE, C.SPOT_CHECK = 5, False, False
from universe import Instrument, pick_expiry, pick_otm, trading_days_until  # noqa: E402

PASS = 0


def check(cond, msg):
    global PASS
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    PASS += 1
    print("ok  ", msg)


def session_index(day):
    start = pd.Timestamp(datetime.combine(day, dtime(9, 15)), tz=C.IST)
    return [start + pd.Timedelta(minutes=5 * k) for k in range(75)]  # 9:15 .. 15:25


def make_history(today, days=30, seed=1):
    """Sab din ~100 ke aas-paas chhote moves. Daily = 5M se banaya."""
    rng = np.random.default_rng(seed)
    rows, d = [], today - timedelta(days=1)
    dates = []
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    for day in sorted(dates):
        for ts in session_index(day):
            c = 100 + rng.normal(0, 0.25)
            o = c + rng.normal(0, 0.1)
            rows.append((ts, o, max(o, c) + 0.1, min(o, c) - 0.1, c, 500 + rng.integers(0, 100)))
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    daily = df.groupby(df.index.date).agg(open=("open", "first"), high=("high", "max"),
                                          low=("low", "min"), close=("close", "last"),
                                          volume=("volume", "sum"))
    daily.index = pd.DatetimeIndex([pd.Timestamp(x, tz=C.IST) for x in daily.index])
    return df, daily


def today_frame(today, n, seed=2, blast_at=None, blast_close=103.0, blast_vol=5000, after=None,
                blast_open=99.8):
    """Aaj ki n candles; blast_at position pe blast candle; after = blast ke baad ke closes."""
    rng = np.random.default_rng(seed)
    idx = session_index(today)[:n]
    rows = []
    for k, ts in enumerate(idx):
        c = 100 + rng.normal(0, 0.2)
        o, v = c - 0.05, 500 + rng.integers(0, 100)
        if blast_at is not None and k == blast_at:
            o, c, v = blast_open, blast_close, blast_vol
        elif blast_at is not None and after and k > blast_at and k - blast_at - 1 < len(after):
            c = after[k - blast_at - 1]
            o = c - 0.3
        rows.append((ts, o, max(o, c) + 0.05, min(o, c) - 0.05, c, v))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")


# ───────── 1. Pivot formula (Kite R3) ─────────
pp, r1, r2, r3 = L.kite_pivots(110, 90, 100)
check(abs(pp - 100) < 1e-9 and r1 == 110 and r2 == 120 and r3 == 140, "Kite pivots: R3 = PP + 2*(H-L)")

pv = L.Pivots(100, 105, 110, 120, weekly_pp=102)
check(L.base_stars(101, pv) == 2 and L.total_stars(101, pv) == 2, "101: 2 star (PP cross, weekly nahi)")
check(L.total_stars(106, pv) == 4, "106: R1 + weekly bonus = 4 star")
check(L.base_stars(121, pv) == 5 and L.total_stars(121, pv) == 6, "121: base 5, total 6 (max)")
check(L.total_stars(99, pv) == 0, "99: 0 star")

# ───────── 2. Resample 9:15 anchored ─────────
today = date(2026, 12, 16)  # Wednesday
hist5, daily = make_history(today)
h = L.resample(hist5[hist5.index.date == daily.index[-1].date()], 60)
check(h.index[0].strftime("%H:%M") == "09:15" and h.index[1].strftime("%H:%M") == "10:15"
      and h.index[-1].strftime("%H:%M") == "15:15", "1H candles 9:15 / 10:15 ... 15:15")
check(L.resample(hist5.iloc[:75], 30).index[1].strftime("%H:%M") == "09:45", "30M candle 9:45 se")

# ───────── 3. Mid-day blast → alert ─────────
BLAST_I = 22  # 11:05 wali candle
t = today_frame(today, 30, blast_at=BLAST_I)
df5 = pd.concat([hist5, t])
i = len(hist5) + BLAST_I
sig, why = L.evaluate_blast(df5, daily, i, "NSE")
print("     reason:", why, "| pivots PP=%.2f R1=%.2f R2=%.2f" % (L.build_pivots(daily, today).pp,
      L.build_pivots(daily, today).r1, L.build_pivots(daily, today).r2))
check(sig is not None, "11:05 blast (vol 10x, close 103) pe S9 signal")
check(sig.close_time.strftime("%H:%M") == "11:10", "alert time = candle close 11:10")
check(sig.stars >= 2, f"stars = {sig.stars}")
print("     alert:\n" + L.format_alert("TEST 105 CE", sig.price, sig.stars, sig.close_time, sig.jackpot, kind=sig.kind))

# ───────── 4. Kam volume → koi alert nahi ─────────
t2 = today_frame(today, 30, blast_at=BLAST_I, blast_vol=520)
s2, w2 = L.evaluate_blast(pd.concat([hist5, t2]), daily, i, "NSE")
check(s2 is None, f"volume pichhli 10 ke max aur avg dono se kam → reject ({w2})")

# ───────── 5. Opening gate strict ─────────
g = pd.DataFrame({"open": [100.0, 100.0], "high": [101.0, 102.5], "low": [99.9, 99.9],
                  "close": [100.8, 102.0], "volume": [900, 900]},
                 index=[pd.Timestamp("2026-12-16 09:15", tz=C.IST), pd.Timestamp("2026-12-16 09:20", tz=C.IST)])
check(L.entry_gate(g, 1, prev_high=103.0, prev_vol=5000)[0] is False, "9:20: high 102.5 <= PDH 103 → FAIL")
check(L.entry_gate(g, 1, prev_high=102.0, prev_vol=5000)[0] is True, "9:20: high 102.5 > PDH 102 → OK")
check(L.entry_gate(g, 1, prev_high=None, prev_vol=5000)[0] is False, "opening: PDH missing → FAIL (no bypass)")
check(L.entry_gate(g, 1, prev_high=102.0, prev_vol=50)[0] is False, "opening: prev vol < 100 → FAIL (no bypass)")
g.index = g.index + pd.Timedelta(hours=2)
check(L.entry_gate(g, 1, prev_high=None, prev_vol=50)[0] is True, "mid-day: prev vol kam → bypass")
check(L.entry_gate(g, 1, prev_high=105, prev_vol=5000)[0] is True, "mid-day: high > day high → OK")

# ───────── 6. PP BB ke bahar (price kal se bahut upar) → reject ─────────
t4 = today_frame(today, 30, blast_at=BLAST_I)
t4[["open", "high", "low", "close"]] += 10  # aaj sab 110 pe — 5M BB me PP(100) nahi
s4, w4 = L.evaluate_blast(pd.concat([hist5, t4]), daily, i, "NSE")
check(s4 is None and "BB" in w4, f"PP 5M BB ke bahar → reject ({w4})")

# ───────── 7. Weekly data nahi (NSE) → block ─────────
short_daily = daily[daily.index.date >= today - timedelta(days=today.weekday())]
sd_ = short_daily if not short_daily.empty else daily.iloc[-2:]
s5b, _ = L.evaluate_blast(df5, sd_, i, "NSE")
check(s5b is not None and s5b.stars == s5b.base, "default: bina pichhle hafte data bhi alert (sirf weekly star nahi)")
C.BLOCK_IF_NO_WEEKLY = True
s5, w5 = L.evaluate_blast(df5, sd_, i, "NSE")
C.BLOCK_IF_NO_WEEKLY = False
check(s5 is None, f"S9_BLOCK_IF_NO_WEEKLY=1 karne par block ({w5})")

# ───────── 8. Engine: blast → upgrade → R3 blacklist → chup ─────────
pv_t = L.build_pivots(daily, today)
up_path = [pv_t.r1 + 0.3, pv_t.r2 + 0.3, pv_t.r3 + 0.3, pv_t.r3 + 1, pv_t.r3 + 2]
t5 = today_frame(today, 30, blast_at=BLAST_I, blast_close=pv_t.r2 - 0.1, after=up_path)  # R2 se neeche = BLAST
df_full = pd.concat([hist5, t5])
inst = Instrument(key="NSE_FO|TEST", name="TEST 105 CE", und="TEST", opt="CE",
                  strike=105, expiry="2026-12-29", seg="NSE")
sent_msgs = []
tmp = tempfile.mkdtemp()
C.UPGRADE_ON = True          # purana UPGRADE alert (ab default band) — chalu karke jaanch
try:
    def get_data(key, d, _cut=[None]):
        return df_full[df_full.index < _cut[0]], daily

    eng = Engine(get_data=get_data, make_universe=lambda d: ([inst], "1 test chart"),
                 notify=lambda m: sent_msgs.append(m) or True)
    st = State(today, folder=tmp)
    # 10:45 se 12:00 tak, har 15 min ek scan
    for hh, mm in [(10, 45), (11, 0), (11, 15), (11, 30), (11, 45), (12, 0)]:
        now = pd.Timestamp(datetime.combine(today, dtime(hh, mm, 30)), tz=C.IST)
        get_data.__defaults__[0][0] = now - pd.Timedelta(minutes=5)  # sirf band candles
        eng.run_cycle(now, st)
    for m in sent_msgs:
        print("     --\n     " + m.replace("\n", "\n     "))
    check(len(sent_msgs) >= 2 and "BLAST" in sent_msgs[0], "pehla BLAST, phir UPGRADE alerts")
    check(all("UPGRADE" in m for m in sent_msgs[1:]), "baad wale sab UPGRADE")
    check("⭐⭐⭐⭐⭐" in sent_msgs[-1], "R3 cross pe 5+ star")
    check("NSE_FO|TEST" in st.d["blacklist"], "R3 ke baad blacklist")
    n = len(sent_msgs)
    now = pd.Timestamp(datetime.combine(today, dtime(12, 15, 30)), tz=C.IST)
    get_data.__defaults__[0][0] = now
    eng.run_cycle(now, st)
    check(len(sent_msgs) == n, "blacklist ke baad koi alert nahi")
    # state file se dobara load (GitHub Actions jaisa naya run)
    st2 = State(today, folder=tmp)
    check(st2.d["last_until"] is not None and "NSE_FO|TEST" in st2.d["alerted"], "state file se yaad rehta hai")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
    C.UPGRADE_ON = False

# Default: UPGRADE band — wahi chart, sirf pehla alert, blacklist phir bhi
sent_off = []
tmp_off = tempfile.mkdtemp()
try:
    def get_data_off(key, d, _cut=[None]):
        return df_full[df_full.index < _cut[0]], daily
    eng_off = Engine(get_data=get_data_off, make_universe=lambda d: ([inst], "1 test chart"),
                     notify=lambda m: sent_off.append(m) or True)
    st_off = State(today, folder=tmp_off)
    for hh, mm in [(10, 45), (11, 0), (11, 15), (11, 30), (11, 45), (12, 0)]:
        now = pd.Timestamp(datetime.combine(today, dtime(hh, mm, 30)), tz=C.IST)
        get_data_off.__defaults__[0][0] = now - pd.Timedelta(minutes=5)
        eng_off.run_cycle(now, st_off)
    check(C.UPGRADE_ON is False and len(sent_off) == 1 and "BLAST" in sent_off[0]
          and not any("UPGRADE" in m for m in sent_off), "default: UPGRADE alert band, sirf pehla BLAST")
    check("NSE_FO|TEST" in st_off.d["blacklist"], "UPGRADE band ho tab bhi R3 ke baad blacklist")
    import scanner as _SCo
    check([r["type"] for r in _SCo.read_log(tmp_off)] == ["BLAST"], "CSV me UPGRADE line nahi")
finally:
    shutil.rmtree(tmp_off, ignore_errors=True)

# ───────── 9. Catch-up: late run bhi pichhli candles dekhta hai ─────────
sent_msgs.clear()
tmp = tempfile.mkdtemp()
try:
    t6 = today_frame(today, 30, blast_at=BLAST_I)
    df6 = pd.concat([hist5, t6])
    eng = Engine(get_data=lambda k, d: (df6[df6.index < pd.Timestamp(datetime.combine(today, dtime(11, 30)), tz=C.IST)], daily),
                 make_universe=lambda d: ([inst], "1"), notify=lambda m: sent_msgs.append(m) or True)
    st = State(today, folder=tmp)
    st.d["last_until"] = pd.Timestamp(datetime.combine(today, dtime(10, 45)), tz=C.IST).isoformat()
    eng.run_cycle(pd.Timestamp(datetime.combine(today, dtime(11, 34)), tz=C.IST), st)
    check(len(sent_msgs) == 1 and "time-11:10" in sent_msgs[0], "late run (11:34) ne 11:10 wala blast pakda")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ───────── 10. Universe helpers ─────────
opts = [{"strike": s, "type": t, "key": f"{t}{s}"} for s in range(900, 1101, 20) for t in ("CE", "PE")]
check(C.OTM_STEPS == 0, "default strike = ATM")
check(pick_otm(opts, 1003, "CE")["strike"] == 1000 and pick_otm(opts, 1003, "PE")["strike"] == 1000,
      "ATM: spot 1003 → CE 1000, PE 1000")
C.OTM_STEPS = 2
check(pick_otm(opts, 1003, "CE")["strike"] == 1040 and pick_otm(opts, 1003, "PE")["strike"] == 960,
      "S9_OTM_STEPS=2: spot 1003 → CE 1040, PE 960")
C.OTM_STEPS = 0

# ───────── 10b. Universe: SABHI F&O stocks, ATM CE+PE ─────────
import universe as UN  # noqa: E402
fake_master = []
for n, (und, spot) in enumerate([("AAA", 503), ("BBB", 1210), ("CCC", 87)]):
    fake_master.append({"key": f"NSE_FO|F{n}", "tsym": f"{und} FUT", "seg": "NSE_FO", "type": "FUT",
                        "und": und, "und_key": f"NSE_EQ|{und}", "und_type": "EQUITY", "strike": 0,
                        "expiry": date(2026, 12, 29), "weekly": False})
    gap = 10 if spot > 100 else 1
    for k in range(-5, 6):
        st_ = round(spot / gap) * gap + k * gap
        for t in ("CE", "PE"):
            fake_master.append({"key": f"NSE_FO|{und}{st_}{t}", "tsym": f"{und} {st_} {t} 29 DEC 26",
                                "seg": "NSE_FO", "type": t, "und": und, "und_key": f"NSE_EQ|{und}",
                                "und_type": "EQUITY", "strike": float(st_), "expiry": date(2026, 12, 29),
                                "weekly": False})


class FakeApi:
    def quotes(self, keys):
        spots = {"NSE_EQ|AAA": 503, "NSE_EQ|BBB": 1210, "NSE_EQ|CCC": 87}
        return {k: {"last_price": spots.get(k, 0), "oi": 1, "volume": 1} for k in keys}


UN.load_master = lambda ex: fake_master
insts, info = UN.build_universe(FakeApi(), date(2026, 12, 18))
names = sorted(i.name for i in insts)
print("     ", info, names)
check(len(insts) == 6, "3 stocks → 6 charts (sab stocks, koi top-N cut nahi)")
check("AAA 500 CE 29 DEC 26" in names and "AAA 500 PE 29 DEC 26" in names and "BBB 1210 CE 29 DEC 26" in names,
      "ATM CE + ATM PE chune gaye")

# ───────── 10c. 30-min API hisaab ─────────
from upstox_client import RateLimiter  # noqa: E402
import time as _t  # noqa: E402
rl = RateLimiter(1000, 10000, 1900)
rl.preload([[_t.time() - 600, 1300], [_t.time() - 2000, 500]])
check(len(rl.calls) == 1300, "pichhle run ke 1300 calls gine (30 min se purane chhod diye)")
check(sum(n for _, n in rl.export()) == 1300, "export/preload ka hisaab barabar")
exps = [date(2026, 12, 29), date(2027, 1, 26)]
check(pick_expiry(exps, date(2026, 12, 18), roll=True) == date(2026, 12, 29), "18 Dec: Dec expiry")
check(trading_days_until(date(2026, 12, 23), date(2026, 12, 29)) == 4, "23→29 Dec = 4 trading din")
check(pick_expiry(exps, date(2026, 12, 23), roll=True) == date(2027, 1, 26), "23 Dec: Jan pe roll")
check(pick_expiry(exps, date(2026, 12, 23), roll=False) == date(2026, 12, 29), "index: roll nahi")

# ───────── 11. Schedule ─────────
nr = next_run_time(datetime(2026, 12, 18, 9, 31, tzinfo=C.IST))
check(nr.strftime("%H:%M") == "09:45", "9:31 ke baad agla scan 9:45")
nr = next_run_time(datetime(2026, 12, 18, 15, 40, tzinfo=C.IST))
check(nr.strftime("%a %H:%M") == "Mon 09:30", "Friday 15:40 ke baad agla Monday 9:30")

# ───────── 12. Candle shape: body > 75%, PP aur 20 SMA cross ─────────
def _row(o, h, l, c):
    return pd.Series({"open": o, "high": h, "low": l, "close": c})
check(L.strong_body(_row(100, 103.2, 99.9, 103)), "body 3 / range 3.3 = 91% → pass")
check(not L.strong_body(_row(100, 103.5, 99.5, 103)), "body 3 / range 4 = 75% (barabar) → reject, 75% se zyada chahiye")
check(not L.strong_body(_row(100, 104, 99, 102)), "lambi wick (body 40%) → reject")
check(L.crosses(_row(99.8, 103, 99.7, 102.9), 100.0) and not L.crosses(_row(100.5, 103, 100.4, 102.9), 100.0),
      "PP/SMA level candle ke low-high ke beech ho tabhi cross")

# Badi wick wali candle (close BB ke upar, volume spike) → koi type nahi
t3 = today_frame(today, 30, blast_at=BLAST_I)
t3.iloc[BLAST_I, t3.columns.get_loc("high")] = 105.0
s3, w3 = L.evaluate_blast(pd.concat([hist5, t3]), daily, i, "NSE")
check(s3 is None, f"upar lambi wick, body 75% se kam → reject ({w3})")

# ───────── 13. Teen alert type: SIMPLE / BLAST / PERFECT ─────────
pvt = L.build_pivots(daily, today)
base_df = L.add_bb(pd.concat([hist5, today_frame(today, 30, blast_at=BLAST_I)]).iloc[: i + 1])
print("     PP=%.2f R1=%.2f R2=%.2f R3=%.2f" % (pvt.pp, pvt.r1, pvt.r2, pvt.r3))

def with_candle(o, h, l, c, upper, mid, prev_close=None):
    d = base_df.copy()
    for col, v in (("open", o), ("high", h), ("low", l), ("close", c), ("bb_upper", upper), ("bb_mid", mid)):
        d.iloc[i, d.columns.get_loc(col)] = v
    if prev_close is not None:
        d.iloc[i - 1, d.columns.get_loc("close")] = prev_close
    return d

pp_ = pvt.pp
# SIMPLE: PP aur SMA dono candle me, close band ke andar, R2 se neeche
dS = with_candle(pp_ - 0.1, pp_ + 0.42, pp_ - 0.12, pp_ + 0.4, upper=pp_ + 0.6, mid=pp_ + 0.1)
check(L.candle_kinds(dS, i, pvt) == ["SIMPLE"], f"PP + 20 SMA candle ke andar, band ke andar close → SIMPLE {L.candle_kinds(dS, i, pvt)}")
# SMA candle ke neeche → SIMPLE nahi
dS2 = with_candle(pp_ - 0.1, pp_ + 0.42, pp_ - 0.12, pp_ + 0.4, upper=pp_ + 0.6, mid=pp_ - 0.5)
check(L.candle_kinds(dS2, i, pvt) == [], "20 SMA candle ke bahar → SIMPLE nahi")
# BLAST: PP candle ke low ke neeche, close UBB ke upar, SMA cross zaroori nahi
lo = pp_ + 0.2
dB = with_candle(lo + 0.02, lo + 0.62, lo, lo + 0.6, upper=lo + 0.5, mid=pp_, prev_close=lo - 0.1)
check(L.candle_kinds(dB, i, pvt) == ["BLAST"], f"PP low ke neeche + UBB close → BLAST {L.candle_kinds(dB, i, pvt)}")
# BLAST: PP candle cross kare
dB2 = with_candle(pp_ - 0.1, pp_ + 0.62, pp_ - 0.12, pp_ + 0.6, upper=pp_ + 0.5, mid=pp_ - 0.3, prev_close=pp_)
check("BLAST" in L.candle_kinds(dB2, i, pvt), "PP candle ke andar + UBB close → BLAST")
# PP candle ke upar → BLAST nahi
dB3 = with_candle(pp_ - 1.0, pp_ - 0.38, pp_ - 1.02, pp_ - 0.4, upper=pp_ - 0.5, mid=pp_ - 0.8, prev_close=pp_ - 0.9)
check(L.candle_kinds(dB3, i, pvt) == [], "PP candle ke high se upar → BLAST nahi")
# Pichhli candle pehle se band ke bahar → naya breakout nahi
dB4 = with_candle(lo + 0.02, lo + 0.62, lo, lo + 0.6, upper=lo + 0.5, mid=pp_, prev_close=lo + 0.7)
check(L.candle_kinds(dB4, i, pvt) == [], "pichhli candle bhi UBB ke bahar → BLAST nahi")
# PERFECT: candle R2 cross karke upar close
r2 = pvt.r2
dP = with_candle(r2 - 0.3, r2 + 0.32, r2 - 0.32, r2 + 0.3, upper=r2 + 5, mid=r2 - 2)
check(L.candle_kinds(dP, i, pvt) == ["PERFECT"], f"R2 cross karke close upar → PERFECT {L.candle_kinds(dP, i, pvt)}")
# R2 ke upar shuru (cross nahi) aur R3 tak nahi → PERFECT nahi
dP2 = with_candle(r2 + 0.05, r2 + 0.32, r2 + 0.04, r2 + 0.3, upper=r2 + 5, mid=r2 - 2)
check(L.candle_kinds(dP2, i, pvt) == [], "candle R2 ke upar se shuru → PERFECT nahi")
# Upar wala test-candle (99.8 → 103): sabse strong type chuna jata hai
check(sig.kind == "PERFECT", f"ek candle pe kai type bane to sabse strong alert: {sig.kind}")
t_ = pd.Timestamp("2026-12-16 11:10", tz=C.IST)
check(L.format_alert("X 100 CE", 101, 2, t_, False, kind="SIMPLE").startswith("🚀 S9 SIMPLE")
      and L.format_alert("X 100 CE", 101, 4, t_, True, kind="PERFECT").startswith("🔥 JACKPOT S9 PERFECT"),
      "alert ki pehli line me type ka naam")

# ───────── 14. Engine: SIMPLE ke baad BLAST bane to naya alert ─────────
_orig = L.evaluate_signal
def _fake(df5_, daily_, i_, seg_):
    ts_ = df5_.index[i_]
    kind = {"11:05": "SIMPLE", "11:20": "BLAST", "11:30": "SIMPLE"}.get(ts_.strftime("%H:%M"))
    if not kind:
        return None, "no"
    pvx = L.Pivots(100, 105, 110, 120, weekly_pp=None)
    return L.Signal(ts=ts_, close_time=ts_ + pd.Timedelta(minutes=5), price=101, stars=2, base=2,
                    jackpot=False, pivots=pvx, kind=kind), "S9 " + kind
L.evaluate_signal = _fake
try:
    msgs2 = []
    eng2 = Engine(get_data=lambda k, d: (df_full[df_full.index < pd.Timestamp(datetime.combine(today, dtime(11, 40)), tz=C.IST)],
                                          daily.assign(high=300, low=200, close=250)),  # stars na badhe
                  make_universe=lambda d: ([inst], "1 test chart"), notify=lambda m: msgs2.append(m) or True)
    st2 = State(today, folder=tempfile.mkdtemp())
    eng2.run_cycle(pd.Timestamp(datetime.combine(today, dtime(11, 45, 30)), tz=C.IST), st2)
    heads = [m.split("\n")[0] for m in msgs2]
    check([h for h in heads if "S9" in h] == ["🚀 S9 SIMPLE ⭐⭐", "🚀 S9 BLAST ⭐⭐"],
          f"SIMPLE alert, phir BLAST bana to naya alert, phir SIMPLE dobara nahi {heads}")
finally:
    L.evaluate_signal = _orig

# ═════════ 15. FINAL SETUP: 15M signal, squeeze/flat, volume, spot, order ═════════
C.SIGNAL_TF, C.REQUIRE_BASE, C.SPOT_CHECK = 15, True, True

# Volume rule: pichhli 10 ke max se zyada YA avg se zyada
vd = pd.DataFrame({"volume": [100, 100, 100, 100, 100, 100, 100, 100, 100, 1000, 0]})
vd.iloc[10, 0] = 1200
check(L.volume_ok(vd, 10), "volume 1200 > pichhli 10 ka max 1000 → OK")
vd.iloc[10, 0] = 500
check(L.volume_ok(vd, 10), "volume 500: max (1000) se kam par avg (190) se zyada → OK (koi ek kaafi)")
vd.iloc[10, 0] = 150
check(not L.volume_ok(vd, 10), "volume 150 < avg 190 → reject")
vd2 = pd.DataFrame({"volume": [10] * 10 + [50]})
check(not L.volume_ok(vd2, 10), "volume 50 < MIN_VOLUME 100 → reject")

# Squeeze / flat (signal candle se pehle)
n_ = 40
mid_ = pd.Series([100.0] * n_)
wide = pd.Series([2.0] * 30 + [0.6] * 10)            # aakhir me band sikud gaye
bq = pd.DataFrame({"bb_mid": mid_, "bb_upper": mid_ + wide, "bb_lower": mid_ - wide})
sq_, fl_, is_sq_, is_fl_ = L.bb_base(bq, n_ - 1)
check(is_sq_ and sq_ > 30, f"width 0.7x avg se kam → SQUEEZE ({sq_:.0f}%)")
check(is_fl_ and fl_ < 0.2, f"pichhli 8 candle me band nahi hile → FLAT ({fl_:.2f}%)")
wave = pd.Series([2.0 + 0.5 * ((k % 2) * 2 - 1) for k in range(n_)])
bw_ = pd.DataFrame({"bb_mid": mid_ + wave - 2, "bb_upper": mid_ + wave, "bb_lower": mid_ - wave})
_, fl2, is_sq2, is_fl2 = L.bb_base(bw_, n_ - 1)
check(not is_sq2 and not is_fl2, f"band hil rahe, sikude nahi → na squeeze na flat ({fl2:.2f}%)")


def quiet_data(today, spot_mirror=False, sigma=0.01):
    """Shaant (flat) din + aaj 11:00-11:15 ki 15M blast (3 x 5M green candle)."""
    rng = np.random.default_rng(7)
    days, d = [], today - timedelta(days=1)
    while len(days) < 12:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    rows = []
    for day in sorted(days) + [today]:
        for ts in session_index(day):
            if day == today and ts.strftime("%H:%M") >= "11:15":
                break
            c = 100 + rng.normal(0, sigma)
            o, v = c - 0.005, 500 + rng.integers(0, 50)
            if day == today and ts.strftime("%H:%M") in ("11:00", "11:05", "11:10"):
                k = ["11:00", "11:05", "11:10"].index(ts.strftime("%H:%M"))
                o, c, v = 99.8 + 1.1 * k, 99.8 + 1.1 * (k + 1), 5000
            rows.append((ts, o, max(o, c) + 0.01, min(o, c) - 0.01, c, v))
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    if spot_mirror:   # girta hua spot (PE ke liye)
        df = pd.DataFrame({"open": 200 - df["open"], "high": 200 - df["low"], "low": 200 - df["high"],
                           "close": 200 - df["close"], "volume": df["volume"]}, index=df.index)
    hist = df[df.index.date < today]
    dly = hist.groupby(hist.index.date).agg(open=("open", "first"), high=("high", "max"),
                                            low=("low", "min"), close=("close", "last"),
                                            volume=("volume", "sum"))
    dly.index = pd.DatetimeIndex([pd.Timestamp(x, tz=C.IST) for x in dly.index])
    return df, dly


q5, qd = quiet_data(today)
i15 = len(q5) - 1                      # 11:10 wali 5M candle (15M 11:00 candle isi pe band)
s15, w15 = L.evaluate_signal(q5, qd, i15, "NSE")
print("     15M:", w15, "| remark:", L.signal_remark(s15) if s15 else "-")
check(s15 is not None and s15.close_time.strftime("%H:%M") == "11:15" and s15.ts.strftime("%H:%M") == "11:00",
      "15M signal candle 11:00, alert time 11:15")
check(s15.is_flat and s15.flat_pct is not None and s15.squeeze_pct is not None,
      f"base FLAT, squeeze/flat % remark me (sq {s15.squeeze_pct:.0f}%, flat {s15.flat_pct:.2f}%)")
s15b, w15b = L.evaluate_signal(q5, qd, i15 - 1, "NSE")
check(s15b is None and "band nahi" in w15b, f"11:05 wali 5M close pe 15M candle adhuri → check nahi ({w15b})")
C.FLAT_PCT, C.SQUEEZE_RATIO = 0.0001, 0.0001          # base kabhi pass na ho
s15c, w15c = L.evaluate_signal(q5, qd, i15, "NSE")
C.FLAT_PCT, C.SQUEEZE_RATIO = 0.2, 0.7
check(s15c is None and "squeeze/flat" in w15c, f"squeeze ya flat nahi → reject ({w15c})")

# 30M/1H/D/5M PP-in-BB sirf tag — fail ho tab bhi alert
check(set(s15.pp_tags) == {"5M", "30M", "1H", "D"}, f"PP-BB tag 5M/30M/1H/D: {s15.pp_tags}")
C.TAG_TFS = []
s15d, _ = L.evaluate_signal(q5, qd, i15, "NSE")
C.TAG_TFS = ["5M", "30M", "1H", "D"]
check(s15d is not None, "1H/Daily ka check mandatory nahi")

# Spot check
sp_up, spd_up = q5, qd
sp_dn, spd_dn = quiet_data(today, spot_mirror=True)
check(L.spot_check(sp_up, spd_up, s15.ts, s15.close_time, "CE").startswith("Spot ⬆️ ✅"),
      "CE: spot bhi upar S9 → Spot ✅")
check(L.spot_check(sp_dn, spd_dn, s15.ts, s15.close_time, "PE").startswith("Spot ⬇️ ✅"),
      "PE: spot neeche (LBB break, PP neeche cross) → Spot ✅")
check(L.spot_check(sp_up, spd_up, s15.ts, s15.close_time, "PE").startswith("Spot ⬇️ ❌"),
      "PE: par spot upar ja raha → Spot ❌")
idx_spot = sp_dn.assign(volume=0)
check(L.spot_check(idx_spot, spd_dn.assign(volume=0), s15.ts, s15.close_time, "PE").startswith("Spot ⬇️ ✅"),
      "index spot (volume nahi) → volume chhod ke check")

msg = L.format_alert("TEST 100 CE", s15.price, s15.stars, s15.close_time, False, kind=s15.kind,
                     remark=L.signal_remark(s15, "Spot ⬆️ ✅ BLAST PP-BB✅"))
print("     alert:\n     " + msg.replace("\n", "\n     "))
check(msg.count("\n") == 3 and "📝 Base: FLAT" in msg and "Squeeze" in msg, "alert me 4th line remark: base, squeeze, flat, spot")

# Engine: ek scan me order — zyada squeeze pehle, barabar ho to zyada flat
_orig2 = L.evaluate_signal
plan = {"K1": (20.0, 0.10), "K2": (55.0, 0.15), "K3": (55.0, 0.05)}
def _fake2(df5_, daily_, i_, seg_, _key=[None]):
    ts_ = df5_.index[i_]
    if ts_.strftime("%H:%M") != "11:10":
        return None, "no"
    sq, fl = plan[_key[0]]
    return L.Signal(ts=ts_ - pd.Timedelta(minutes=10), close_time=ts_ + pd.Timedelta(minutes=5), price=10,
                    stars=2, base=2, jackpot=False, pivots=L.Pivots(1, 2, 3, 4), kind="BLAST",
                    squeeze_pct=sq, flat_pct=fl, is_squeeze=sq > 30, is_flat=fl < 0.2, pp_tags={}), "S9 BLAST"
L.evaluate_signal = _fake2
try:
    insts3 = [Instrument(key=k, name=f"{k} 100 CE", und=k, opt="CE", strike=100, expiry="2026-12-29", seg="NSE")
              for k in ("K1", "K2", "K3")]
    msgs3 = []
    def gd3(key, d):
        _fake2.__defaults__[0][0] = key
        return q5, qd.assign(high=300, low=200, close=250)
    eng3 = Engine(get_data=gd3, make_universe=lambda d: (insts3, "3 test"), notify=lambda m: msgs3.append(m) or True)
    eng3.run_cycle(pd.Timestamp(datetime.combine(today, dtime(11, 15, 30)), tz=C.IST),
                   State(today, folder=tempfile.mkdtemp()))
    order = [m.split("\n")[1].split()[1] for m in msgs3 if "S9 BLAST" in m]
    check(order == ["K3", "K2", "K1"], f"alert order: squeeze 55 (flat 0.05), squeeze 55 (flat 0.15), squeeze 20 → {order}")
finally:
    L.evaluate_signal = _orig2

# ═════════ 16. Telegram test option + CLI ═════════
import scanner as SC  # noqa: E402
import subprocess  # noqa: E402
_tok, _cid, _dry = C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID, C.DRY_RUN
C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID, C.DRY_RUN = "", "", False
check(SC.telegram_test() == 1, "Telegram secrets nahi → test FAIL (1)")
C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID = "x", "y"
_st = SC.send_telegram
sent_t = []
SC.send_telegram = lambda t: sent_t.append(t) or True
check(SC.telegram_test() == 0 and "test message" in sent_t[0], "secrets hain → test message gaya (0)")
SC.send_telegram = lambda t: False
check(SC.telegram_test() == 1, "Telegram ne mana kiya → test FAIL (1)")
SC.send_telegram = _st
C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID, C.DRY_RUN = _tok, _cid, _dry

env_ = {k: v for k, v in os.environ.items() if k not in ("UPSTOX_ACCESS_TOKEN", "UPSTOX_TOKEN_FILE")}
r_ = subprocess.run([sys.executable, "scanner.py", "--once"], cwd=HERE, env=env_, capture_output=True, text=True)
check(r_.returncode == 1 and "UPSTOX_ACCESS_TOKEN" in r_.stderr + r_.stdout, "bina token --once → saaf error, crash nahi")
calls_ = []
class _FakeRunner:
    def run_once(self):
        calls_.append("once")
_R, _ut = SC.Runner, C.upstox_token
SC.Runner, C.upstox_token = _FakeRunner, (lambda: "t")
_argv = sys.argv
sys.argv = ["scanner.py", "--once"]
try:
    SC.main()
finally:
    sys.argv, SC.Runner, C.upstox_token = _argv, _R, _ut
check(calls_ == ["once"], "--once → ek scan chala")

_wf = os.path.join(HERE, ".github", "workflows", "s9_scan.yml")
if not os.path.exists(_wf):  # repo me workflow upar wale folder me hota hai
    _wf = os.path.join(os.path.dirname(HERE), ".github", "workflows", "s9_scan.yml")
wf = open(_wf, encoding="utf-8").read()
check("telegram_test" in wf and "--test-telegram" in wf and "working-directory: s9_option_scanner" in wf,
      "workflow me 'telegram_test' option aur folder s9_option_scanner")

# ═════════ 17. Signal CSV log (pichhle 5 trading din) ═════════
import csv as _csv  # noqa: E402
check(SC.plain("Spot ⬆️ ✅ BLAST PP-BB✅") == "Spot UP:Y BLAST PP-BB:Y", "spot text CSV me bina emoji")
check(SC.keep_dates(date(2026, 12, 21)) == {"2026-12-21", "2026-12-18", "2026-12-17", "2026-12-16", "2026-12-15"},
      "5 trading din: Mon 21 → 15..18 + 21 (Sat/Sun chhod ke)")

lt = tempfile.mkdtemp()
SC.append_log([{"date": "2026-12-10", "time": "10:00", "symbol": "OLD"},
               {"date": "2026-12-15", "time": "10:00", "symbol": "KEEP"}], date(2026, 12, 15), lt)
n_ = SC.append_log([{"date": "2026-12-21", "time": "11:15", "symbol": "NEW"}], date(2026, 12, 21), lt)
rows_ = SC.read_log(lt)
check(n_ == 2 and [r["symbol"] for r in rows_] == ["KEEP", "NEW"], "5 trading din se purani row hati, baaki bachi")
hdr = open(SC.log_path(lt), encoding="utf-8-sig").readline().strip().split(",")
check(hdr == SC.LOG_COLS and "volume_rule" in hdr and "spot" in hdr and "pp_bb" in hdr, "CSV columns sahi")

inst_ = Instrument(key="X", name="TEST 100 CE", und="TEST", opt="CE", strike=100, expiry="2026-12-29", seg="NSE")
row_ = SC.signal_row(inst_, s15, "Spot ⬆️ ✅ BLAST PP-BB✅", SC._vol_rule(q5, i15))
check(row_["date"] == "2026-12-16" and row_["time"] == "11:15" and row_["type"] == s15.kind
      and row_["CE_PE"] == "CE" and row_["strike"] == "100" and row_["expiry"] == "2026-12-29"
      and row_["buy_price"] == f"{s15.price:.2f}" and row_["volume_rule"] in ("MAX", "AVG")
      and "5M:" in row_["pp_bb"] and row_["flat_pct"] != "", f"signal row: {row_['type']} vol={row_['volume_rule']} pp={row_['pp_bb']}")
exp_ = s15.pivots.r3 - s15.pivots.pp
check(row_["r3_pp"] == f"{exp_:.2f}" and row_["r3_pp_pct"] == f"{exp_ / s15.pivots.pp * 100:.1f}",
      f"signal row me R3−PP {row_['r3_pp']} ({row_['r3_pp_pct']}% of PP)")
check(SC.r3_pp_cols(None) == {"r3_pp": "", "r3_pp_pct": ""} and "r3_pp" in hdr, "R3−PP: pivot nahi to khaali; CSV header me column")
up_ = SC.upgrade_row(inst_, 12.5, 4, pd.Timestamp(datetime.combine(today, dtime(12, 0)), tz=C.IST))
check(up_["type"] == "UPGRADE" and up_["stars"] == 4 and up_["time"] == "12:00", "S9_UPGRADE=1 karne par upgrade log me (type UPGRADE)")

# Engine: jo alert gaye wahi CSV me, usi order me; Telegram fail hua to row nahi
L.evaluate_signal = _fake2
try:
    st4 = State(today, folder=tempfile.mkdtemp())
    eng4 = Engine(get_data=gd3, make_universe=lambda d: (insts3, "3 test"),
                  notify=lambda m: "K2 " not in m)        # K2 ka Telegram fail
    eng4.run_cycle(pd.Timestamp(datetime.combine(today, dtime(11, 15, 30)), tz=C.IST), st4)
    lr = SC.read_log(st4.folder)
    check([r["underlying"] for r in lr] == ["K3", "K1"] and all(r["type"] == "BLAST" for r in lr),
          f"engine: bheje gaye alert CSV me, fail wala nahi → {[r['underlying'] for r in lr]}")
finally:
    L.evaluate_signal = _orig2

# Din ka aakhri scan (15:30) → log ek hi baar Telegram pe
eod = []
st5 = State(today, folder=tempfile.mkdtemp())
eng5 = Engine(get_data=lambda k, d: (q5, qd), make_universe=lambda d: ([inst_], "1"),
              notify=lambda m: True, send_log_fn=lambda d, f: eod.append((d, f)) or True)
eng5.run_cycle(pd.Timestamp(datetime.combine(today, dtime(15, 0, 30)), tz=C.IST), st5)
check(eod == [], "15:00 scan pe log nahi gaya")
eng5.run_cycle(pd.Timestamp(datetime.combine(today, dtime(15, 30, 30)), tz=C.IST), st5)
eng5.run_cycle(pd.Timestamp(datetime.combine(today, dtime(15, 45, 30)), tz=C.IST), st5)
check(eod == [(today, st5.folder)] and st5.d["log_sent"], "15:30 scan pe log ek baar gaya (baad wale run me dobara nahi)")
eod2 = []
st6 = State(today, folder=tempfile.mkdtemp())
st6.d["last_until"] = pd.Timestamp(datetime.combine(today, dtime(15, 30)), tz=C.IST).isoformat()
Engine(get_data=lambda k, d: (q5, qd), make_universe=lambda d: ([inst_], "1"), notify=lambda m: True,
       send_log_fn=lambda d, f: eod2.append(d) or True).run_cycle(
    pd.Timestamp(datetime.combine(today, dtime(15, 50)), tz=C.IST), st6)
check(eod2 == [today], "15:30 ke baad pehla run hi chala ho tab bhi log jata hai")

# send_log: khaali → message, rows → file
_sd, _st2 = SC.send_document, SC.send_telegram
got = []
SC.send_document = lambda p_, c_: got.append(("doc", os.path.basename(p_), c_)) or True
SC.send_telegram = lambda t: got.append(("msg", t)) or True
try:
    SC.send_log(date(2026, 12, 21), tempfile.mkdtemp())
    SC.send_log(date(2026, 12, 21), lt)
finally:
    SC.send_document, SC.send_telegram = _sd, _st2
check(got[0][0] == "msg" and "koi alert nahi" in got[0][1], "log khaali → saaf message")
check(got[1][0] == "doc" and got[1][1] == "signals.csv" and "2 alert" in got[1][2], f"log → CSV file: {got[1][2]}")

# sendDocument asli request ka format (internet nahi — requests.post nakli)
_post = SC.requests.post
posted = {}
class _Ok:
    ok, status_code = True, 200
def _fake_post(url, data=None, files=None, timeout=None):
    posted.update(url=url, data=data, name=files["document"][0])
    return _Ok()
C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID, C.DRY_RUN = "x", "y", False
SC.requests.post = _fake_post
try:
    ok_ = SC.send_document(SC.log_path(lt), "cap")
finally:
    SC.requests.post = _post
    C.TELEGRAM_BOT_TOKEN, C.TELEGRAM_CHAT_ID, C.DRY_RUN = _tok, _cid, _dry
check(ok_ and posted["url"].endswith("/sendDocument") and posted["name"] == "signals.csv"
      and posted["data"]["chat_id"] == "y", "Telegram sendDocument se file jati hai")

env2 = dict(os.environ, S9_STATE_DIR=lt, S9_DRY_RUN="1")
r2 = subprocess.run([sys.executable, "scanner.py", "--send-log"], cwd=HERE, env=env2, capture_output=True, text=True)
check(r2.returncode == 0, "--send-log CLI chala (exit 0)")
check("send_log" in wf and "--send-log" in wf, "workflow me 'send_log' option")
check("inputs.mode == 'scan'" in wf, "state save sirf scan wale run me (send_log se cache kharab nahi)")

print(f"\nSAB {PASS} TEST PASS ✅")
