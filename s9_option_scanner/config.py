"""
S9 Pivot Confluence Blast — Option Scanner
config.py : saari settings ek jagah.

Secrets (token, bot token, chat id) sirf environment variables se aate hain.
Is file me kabhi koi key/token mat likhiye.
"""
import os
from datetime import time as dtime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# ── Secrets (sirf env se) ────────────────────────────────────────────
def upstox_token() -> str:
    """Har baar fresh padhta hai: env UPSTOX_ACCESS_TOKEN, ya UPSTOX_TOKEN_FILE wali file.
    File wala tareeka VPS ke liye hai — token badalne pe restart ki zaroorat nahi."""
    path = os.environ.get("UPSTOX_TOKEN_FILE", "").strip()
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                tok = f.read().strip()
            if tok:
                return tok
        except OSError:
            pass
    return os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()


TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

# DRY RUN = Telegram pe nahi bhejega, sirf screen/log pe print karega
DRY_RUN = _env_bool("S9_DRY_RUN", False)

# ── S9 rules (memory wale final rules) ──────────────────────────────
BB_PERIOD = 20
BB_STD = 2.0
# ── Signal candle (MANDATORY) ───────────────────────────────────────
SIGNAL_TF = _env_int("S9_SIGNAL_TF", 15)        # signal candle 15 minute ki
MIN_BODY_PCT = _env_float("S9_MIN_BODY_PCT", 0.75)  # green, body > 75% of (high - low)
# Volume: signal candle ka volume pichhli 10 candles ke sabse bade volume se zyada
#         YA pichhli 10 ke average se zyada — dono me se koi ek ho to chalega
VOL_LOOKBACK = _env_int("S9_VOL_LOOKBACK", 10)
MIN_VOLUME = _env_int("S9_MIN_VOLUME", 100)

# ── Base: signal candle se PEHLE BB squeeze YA flat (MANDATORY, 15M pe) ─
REQUIRE_BASE = _env_bool("S9_REQUIRE_BASE", True)
SQUEEZE_RATIO = _env_float("S9_SQUEEZE_RATIO", 0.7)   # width < 0.7 x pichhli 20 candle ki avg width
SQUEEZE_LOOKBACK = _env_int("S9_SQUEEZE_LOOKBACK", 20)
FLAT_LOOKBACK = _env_int("S9_FLAT_LOOKBACK", 8)       # pichhli 8 candle
FLAT_PCT = _env_float("S9_FLAT_PCT", 0.2)             # teeno band ka badlaav < 0.2%

# ── Sirf tag / remark (mandatory nahi) ──────────────────────────────
TAG_TFS = [s.strip().upper() for s in os.environ.get("S9_TAG_TFS", "5M,30M,1H,D").split(",") if s.strip()]
SPOT_CHECK = _env_bool("S9_SPOT_CHECK", True)   # CE: spot me bhi S9 upar; PE: spot me ulta (neeche)

# ── Band (optional) ─────────────────────────────────────────────────
JACKPOT_ON = _env_bool("S9_JACKPOT", False)     # aapne hataya — chahein to 1 karke wapas
FLAT_CANDLES = _env_int("S9_FLAT_CANDLES", 4)        # sirf JACKPOT ke liye
FLAT_THRESHOLD = _env_float("S9_FLAT_THRESHOLD", 0.002)
LADDER_ON = False                               # ladder abhi bana hi nahi (aapke kehne par)
UPGRADE_ON = _env_bool("S9_UPGRADE", False)     # star badhne ka UPGRADE alert — aapne hataya, 1 karke wapas
# Pichhle hafte ka data na ho to block — ab mandatory nahi (sirf weekly star bonus nahi milega)
BLOCK_IF_NO_WEEKLY = _env_bool("S9_BLOCK_IF_NO_WEEKLY", False)

# ── Stars ───────────────────────────────────────────────────────────
MAX_STARS = 6
BLACKLIST_AT_BASE = 5          # daily R3 cross (weekly bonus nahi ginta) = us din band
OPENING_WINDOW_MINS = 15       # 9:15–9:30 wali pehli 15M candle pe strict PDH gate

# ── Universe ─────────────────────────────────────────────────────────
TOP_N_STOCKS = _env_int("S9_TOP_STOCKS", 0)       # 0 = SABHI F&O stocks; N = OI+volume ranking se top N
OTM_STEPS = _env_int("S9_OTM_STEPS", 0)            # 0 = ATM (aapka faisla); 2 = 2 strike far OTM
INDEXES = [s.strip().upper() for s in
           os.environ.get("S9_INDEXES", "NIFTY,SENSEX").split(",") if s.strip()]
ROLL_DAYS_BEFORE_EXPIRY = 4    # stock options: expiry se 4 trading din pehle next month

# ── Session / schedule ───────────────────────────────────────────────
SESSION_OPEN = dtime(9, 15)
SESSION_CLOSE = dtime(15, 30)
SCAN_EVERY_MIN = 15            # 9:30, 9:45, ... 15:30
CANDLE_DELAY_SEC = _env_int("S9_CANDLE_DELAY_SEC", 25)  # candle close ke baad thoda ruk kar
CATCHUP_MIN = _env_int("S9_CATCHUP_MIN", 45)  # late run (GitHub Actions) me kitna peeche tak dekhe
UNIVERSE_REFRESH_MIN = 60      # har ghante ranking + 2-OTM strike refresh

# Extra chhutti ke din (YYYY-MM-DD, comma se). Weekend apne aap skip hota hai,
# aur jis din NIFTY ka koi candle nahi aata use bhi chhutti maan leta hai.
EXTRA_HOLIDAYS = {s.strip() for s in os.environ.get("S9_HOLIDAYS", "").split(",") if s.strip()}

# ── API limits ───────────────────────────────────────────────────────
MAX_REQ_PER_SEC = _env_float("S9_MAX_RPS", 8.0)
MAX_REQ_PER_MIN = _env_int("S9_MAX_RPM", 450)    # Upstox limit 500/min se neeche
MAX_REQ_PER_30MIN = _env_int("S9_MAX_RP30", 1900)  # Upstox limit 2000/30 min se neeche

STATE_DIR = os.environ.get("S9_STATE_DIR", "state")
