"""
upstox_client.py — Upstox se data lana (candles, quotes, instrument master).

Token sirf config.upstox_token() se aata hai (env / token file). Kahin print nahi hota.
"""
from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional
from urllib.parse import quote

import pandas as pd
import requests

import config as C

log = logging.getLogger("upstox")

BASE_V2 = "https://api.upstox.com/v2"
BASE_V3 = "https://api.upstox.com/v3"
MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/{ex}.json.gz"


class TokenError(RuntimeError):
    """Upstox token expire / galat hai (HTTP 401)."""


class RateLimiter:
    """Upstox limits: 50/sec, 500/min, 2000/30 min. Hum thoda neeche rehte hain.
    30-min ka hisaab state file me bhi jaata hai, taaki GitHub Actions ke alag-alag
    runs milkar bhi limit paar na karein."""

    def __init__(self, per_sec: float, per_min: int, per_30min: int):
        self.min_gap = 1.0 / max(per_sec, 0.1)
        self.per_min = per_min
        self.per_30 = per_30min
        self.last = 0.0
        self.calls: deque = deque()   # wall-clock timestamps (time.time())
        self.lock = threading.Lock()

    def preload(self, history) -> None:
        """history = [[epoch_seconds, count], ...] pichhle runs se."""
        now = time.time()
        for ts, n in history or []:
            if now - float(ts) < 1800:
                self.calls.extend([float(ts)] * int(n))
        self.calls = deque(sorted(self.calls))

    def export(self) -> list:
        """30 min ke andar ke calls ko 10-sec buckets me compress karke."""
        now = time.time()
        buckets: Dict[int, int] = {}
        for t in self.calls:
            if now - t < 1800:
                k = int(t // 10 * 10)
                buckets[k] = buckets.get(k, 0) + 1
        return [[k, v] for k, v in sorted(buckets.items())]

    def _count_since(self, secs: float, now: float) -> int:
        n = 0
        for t in reversed(self.calls):
            if now - t >= secs:
                break
            n += 1
        return n

    def wait(self) -> None:
        with self.lock:
            while True:
                now = time.time()
                while self.calls and now - self.calls[0] >= 1800:
                    self.calls.popleft()
                if len(self.calls) >= self.per_30:
                    sleep_for = 1800 - (now - self.calls[0]) + 0.5
                    log.warning(f"30-min API limit: {sleep_for:.0f}s ruk raha hun")
                    time.sleep(max(sleep_for, 0.5))
                    continue
                if self._count_since(60, now) >= self.per_min:
                    time.sleep(1.0)
                    continue
                gap = self.last + self.min_gap - now
                if gap > 0:
                    time.sleep(gap)
                    continue
                self.calls.append(now)
                self.last = now
                return


class Upstox:
    def __init__(self):
        self.s = requests.Session()
        self.rl = RateLimiter(C.MAX_REQ_PER_SEC, C.MAX_REQ_PER_MIN, C.MAX_REQ_PER_30MIN)
        self.calls = 0

    # ── low level ──
    def _get(self, url: str, params: Optional[dict] = None) -> Optional[dict]:
        token = C.upstox_token()
        if not token:
            raise TokenError("UPSTOX_ACCESS_TOKEN set nahi hai")
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        for attempt in range(3):
            self.rl.wait()
            self.calls += 1
            try:
                r = self.s.get(url, params=params, headers=headers, timeout=20)
            except requests.RequestException as e:
                log.warning(f"network error ({attempt + 1}/3): {type(e).__name__}")
                time.sleep(2)
                continue
            if r.status_code == 401:
                raise TokenError("Upstox token expire/invalid (401)")
            if r.status_code == 429:
                time.sleep(3 + attempt * 3)
                continue
            if r.status_code >= 500:
                time.sleep(2)
                continue
            if not r.ok:
                log.debug(f"HTTP {r.status_code} {url.split('?')[0]}")
                return None
            try:
                return r.json()
            except ValueError:
                return None
        return None

    @staticmethod
    def _candles_to_df(data: Optional[dict]) -> pd.DataFrame:
        rows = ((data or {}).get("data") or {}).get("candles") or []
        if not rows:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = pd.DataFrame([r[:6] for r in rows],
                          columns=["ts", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ts"]).dt.tz_convert(C.IST)
        for c in ["open", "high", "low", "close", "volume"]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna().drop_duplicates("ts").sort_values("ts").set_index("ts")
        return df

    # ── candles ──
    def intraday_5m(self, key: str) -> pd.DataFrame:
        url = f"{BASE_V3}/historical-candle/intraday/{quote(key, safe='')}/minutes/5"
        return self._candles_to_df(self._get(url))

    def hist(self, key: str, unit: str, interval: int, frm: date, to: date) -> pd.DataFrame:
        url = (f"{BASE_V3}/historical-candle/{quote(key, safe='')}/{unit}/{interval}/"
               f"{to.isoformat()}/{frm.isoformat()}")
        return self._candles_to_df(self._get(url))

    # ── quotes (max 500 keys per call) ──
    def quotes(self, keys: Iterable[str]) -> Dict[str, dict]:
        keys = [k for k in dict.fromkeys(keys) if k]
        out: Dict[str, dict] = {}
        for i in range(0, len(keys), 450):
            chunk = keys[i:i + 450]
            data = self._get(f"{BASE_V2}/market-quote/quotes",
                             params={"instrument_key": ",".join(chunk)})
            for _, q in ((data or {}).get("data") or {}).items():
                tok = q.get("instrument_token")
                if tok:
                    out[tok] = q
        return out


# ── Instrument master (public file, token nahi lagta) ──
_master_cache: Dict[str, object] = {"day": None, "rows": []}


def load_master(exchanges: List[str]) -> List[dict]:
    today = datetime.now(C.IST).date().isoformat()
    if _master_cache["day"] == today and _master_cache["rows"]:
        return _master_cache["rows"]  # type: ignore[return-value]
    rows: List[dict] = []
    for ex in exchanges:
        url = MASTER_URL.format(ex=ex)
        try:
            r = requests.get(url, timeout=90, headers={"User-Agent": "s9-scanner"})
            r.raise_for_status()
            data = json.loads(gzip.decompress(r.content))
        except Exception as e:  # noqa: BLE001
            log.error(f"master {ex} load fail: {type(e).__name__}")
            continue
        for x in data:
            seg = x.get("segment") or ""
            if not seg.endswith("_FO"):
                continue
            itype = (x.get("instrument_type") or "").upper()
            if itype not in ("CE", "PE", "FUT"):
                continue
            exp = x.get("expiry")
            if isinstance(exp, (int, float)) and exp > 0:
                exp_d = datetime.fromtimestamp(exp / 1000, tz=C.IST).date()
            elif isinstance(exp, str) and exp:
                exp_d = date.fromisoformat(exp[:10])
            else:
                continue
            rows.append({
                "key": x.get("instrument_key"),
                "tsym": x.get("trading_symbol") or "",
                "seg": seg,
                "type": itype,
                "und": (x.get("underlying_symbol") or x.get("asset_symbol") or "").upper(),
                "und_key": x.get("underlying_key") or x.get("asset_key") or "",
                "und_type": (x.get("underlying_type") or x.get("asset_type") or "").upper(),
                "strike": float(x.get("strike_price") or 0),
                "expiry": exp_d,
                "weekly": bool(x.get("weekly", False)),
            })
        log.info(f"master {ex}: {len(data)} rows")
    _master_cache["day"], _master_cache["rows"] = today, rows
    return rows
