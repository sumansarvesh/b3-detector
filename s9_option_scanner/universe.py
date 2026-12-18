"""
universe.py — kaun se option charts scan honge.

  • SABHI NSE F&O stocks (S9_TOP_STOCKS=N do to OI + volume ranking se sirf top N)
  • Har stock ka ATM CE + ATM PE (S9_OTM_STEPS=2 do to 2 strike far OTM)
      - stock options monthly; expiry se 4 trading din pehle next month pe shift
  • Index options (default NIFTY + SENSEX), nearest expiry, ATM CE + PE
  • Har ghante ranking + strike refresh (scanner.py se)
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import config as C
from upstox_client import Upstox, load_master

log = logging.getLogger("universe")


@dataclass
class Instrument:
    key: str
    name: str
    und: str
    opt: str
    strike: float
    expiry: str          # ISO date
    seg: str             # NSE / BSE
    spot_key: str = ""   # underlying (stock/index) ka key — spot check ke liye

    def to_dict(self) -> dict:
        return asdict(self)


def trading_days_until(today: date, expiry: date) -> int:
    n, d = 0, today
    while d < expiry:
        d += timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in C.EXTRA_HOLIDAYS:
            n += 1
    return n


def pick_expiry(expiries: List[date], today: date, roll: bool) -> Optional[date]:
    fut = sorted(e for e in set(expiries) if e >= today)
    if not fut:
        return None
    if roll and len(fut) > 1 and trading_days_until(today, fut[0]) <= C.ROLL_DAYS_BEFORE_EXPIRY:
        return fut[1]
    return fut[0]


def pick_otm(options: List[dict], spot: float, opt: str) -> Optional[dict]:
    """ATM = spot ke sabse paas wala strike; CE = ATM + N strikes, PE = ATM - N strikes (N=0 → ATM)."""
    strikes = sorted({o["strike"] for o in options if o["strike"] > 0})
    if not strikes or spot <= 0:
        return None
    atm_i = min(range(len(strikes)), key=lambda k: abs(strikes[k] - spot))
    j = atm_i + C.OTM_STEPS if opt == "CE" else atm_i - C.OTM_STEPS
    if j < 0 or j >= len(strikes):
        return None
    target = strikes[j]
    return next((o for o in options if o["strike"] == target and o["type"] == opt), None)


def _pct_rank(values: Dict[str, float]) -> Dict[str, float]:
    order = sorted(values, key=lambda k: values[k])
    n = max(len(order) - 1, 1)
    return {k: i / n for i, k in enumerate(order)}


def rank_stocks(futs: Dict[str, dict], quotes: Dict[str, dict], top_n: int) -> List[str]:
    """futs: underlying -> near FUT row. OI + volume dono ka percentile rank jod kar."""
    oi, vol = {}, {}
    for und, row in futs.items():
        q = quotes.get(row["key"])
        if not q:
            continue
        oi[und] = float(q.get("oi") or 0)
        vol[und] = float(q.get("volume") or 0)
    if not oi:
        return []
    r_oi, r_vol = _pct_rank(oi), _pct_rank(vol)
    score = {u: r_oi[u] + r_vol[u] for u in oi}
    return sorted(score, key=lambda u: score[u], reverse=True)[:top_n]


def build_universe(api: Upstox, today: date) -> Tuple[List[Instrument], str]:
    exchanges = ["NSE"] + (["BSE"] if "SENSEX" in C.INDEXES or "BANKEX" in C.INDEXES else [])
    master = load_master(exchanges)
    if not master:
        return [], "instrument master load nahi hua"

    by_und: Dict[str, List[dict]] = {}
    for r in master:
        by_und.setdefault(r["und"], []).append(r)

    # ── stocks: near-month future se ranking ──
    stock_futs: Dict[str, dict] = {}
    for und, rows in by_und.items():
        if not rows or rows[0]["und_type"] == "INDEX" or rows[0]["seg"] != "NSE_FO":
            continue
        futs = [r for r in rows if r["type"] == "FUT" and r["expiry"] >= today]
        if futs:
            stock_futs[und] = min(futs, key=lambda r: r["expiry"])

    fut_quotes = api.quotes(r["key"] for r in stock_futs.values())
    if C.TOP_N_STOCKS > 0:
        top = rank_stocks(stock_futs, fut_quotes, C.TOP_N_STOCKS)
    else:
        top = sorted(stock_futs)           # sabhi F&O stocks

    # ── spot prices ──
    underlyings = top + [i for i in C.INDEXES if i in by_und]
    und_keys = {u: by_und[u][0]["und_key"] for u in underlyings if by_und[u][0]["und_key"]}
    spot_q = api.quotes(und_keys.values())

    insts: List[Instrument] = []
    for u in underlyings:
        rows = by_und[u]
        is_index = u in C.INDEXES
        opts = [r for r in rows if r["type"] in ("CE", "PE")]
        exp = pick_expiry([r["expiry"] for r in opts], today, roll=not is_index)
        if exp is None:
            continue
        opts = [r for r in opts if r["expiry"] == exp]
        spot = float((spot_q.get(und_keys.get(u, "")) or {}).get("last_price") or 0)
        if spot <= 0 and u in stock_futs:  # fallback: future ka LTP
            spot = float((fut_quotes.get(stock_futs[u]["key"]) or {}).get("last_price") or 0)
        for opt in ("CE", "PE"):
            o = pick_otm(opts, spot, opt)
            if o:
                insts.append(Instrument(key=o["key"], name=o["tsym"], und=u, opt=opt,
                                        strike=o["strike"], expiry=exp.isoformat(),
                                        seg="BSE" if o["seg"].startswith("BSE") else "NSE",
                                        spot_key=und_keys.get(u, "")))
    strike_txt = "ATM" if C.OTM_STEPS == 0 else f"{C.OTM_STEPS} OTM"
    info = f"{len(top)} F&O stocks + {len([i for i in C.INDEXES if i in by_und])} index, {strike_txt} CE+PE → {len(insts)} option charts"
    log.info("universe: " + info)
    return insts, info
