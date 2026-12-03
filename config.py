import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-key-change-me")
    # Session cookie: unreadable from JS, never sent from another site's POST,
    # and Secure once the app is served over HTTPS (set COOKIE_SECURE=1).
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///baldingai.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").lower()
    BANK_NAME = os.environ.get("BANK_NAME", "Bank not configured")
    BANK_ACCOUNT = os.environ.get("BANK_ACCOUNT", "0000000000")
    APP_URL = os.environ.get("APP_URL", "")
    OWNER_SETUP_KEY = os.environ.get("OWNER_SETUP_KEY", "")
    UNLIMITED_CODE = os.environ.get("UNLIMITED_CODE", "BALDINGVIP").strip().upper()
    UNLIMITED_DAYS = int(os.environ.get("UNLIMITED_DAYS", "365"))
    UPLOAD_FOLDER = os.path.join("static", "uploads")
    RESULT_FOLDER = os.path.join("static", "results")
    ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg"}


MARKETS = [
    "EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "GBPJPY", "EURJPY",
    "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "EURGBP", "CADJPY",
    "US30", "NAS100", "SPX500", "BTCUSD", "ETHUSD", "CRUDE OIL",
]

TIMEFRAMES = ["5M", "15M", "30M", "1H", "4H", "1D"]

# Price-action model the scanner runs by default: ICT, which measured 34.0% fill-aware
# accuracy against SMC's 30.6% (108 market/timeframe cells, 2026-12-01). The scanner
# has a toggle per scan; this is what it starts on.
SCAN_MODELS = (("smc", "SMC"), ("ict", "ICT"))
SCANNER_MODEL = os.environ.get("SCANNER_MODEL", "ict").strip().lower()
if SCANNER_MODEL not in dict(SCAN_MODELS):
    SCANNER_MODEL = "ict"

# Take profit as a multiple of the stop distance. 0.6 measured best across every
# market and timeframe (65.2% fill-aware, +0.13R per trade); "structure" keeps the
# target the engine picks from the chart.
TARGET_OPTIONS = (("structure", "Structure"), ("0.6", "0.6R"), ("0.4", "0.4R"))
TARGET_R = float(os.environ.get("TARGET_R", "0.6"))
if f"{TARGET_R:g}" not in dict(TARGET_OPTIONS):
    TARGET_R = 0.6

# Best-performing timeframe per market from checks/backtest_sweep.py (walk-forward,
# 2026-11-30, SMC model): the highest timeframe within 0.05R of each market's best.
SUGGESTED_TIMEFRAMES = {
    "EURUSD": {"tf": "1D", "tp": 59.8, "exp": 0.41},
    "GBPUSD": {"tf": "1D", "tp": 64.1, "exp": 0.55},
    "USDJPY": {"tf": "15M", "tp": 64.8, "exp": 0.61},
    "XAUUSD": {"tf": "4H", "tp": 65.8, "exp": 0.68},
    "GBPJPY": {"tf": "4H", "tp": 65.2, "exp": 0.59},
    "EURJPY": {"tf": "4H", "tp": 65.9, "exp": 0.67},
    "AUDUSD": {"tf": "1D", "tp": 57.8, "exp": 0.38},
    "NZDUSD": {"tf": "1D", "tp": 63.7, "exp": 0.55},
    "USDCAD": {"tf": "4H", "tp": 62.7, "exp": 0.67},
    "USDCHF": {"tf": "4H", "tp": 56.8, "exp": 0.46},
    "EURGBP": {"tf": "1D", "tp": 55.6, "exp": 0.32},
    "CADJPY": {"tf": "4H", "tp": 67.6, "exp": 0.69},
    "US30": {"tf": "1D", "tp": 63.7, "exp": 0.61},
    "NAS100": {"tf": "1D", "tp": 66.2, "exp": 0.64},
    "SPX500": {"tf": "30M", "tp": 65.3, "exp": 0.60},
    "BTCUSD": {"tf": "30M", "tp": 65.4, "exp": 0.65},
    "ETHUSD": {"tf": "1D", "tp": 66.6, "exp": 0.70},
    "CRUDE OIL": {"tf": "4H", "tp": 66.6, "exp": 0.69},
}

# ---- PO3 (Power of Three / AMD) -------------------------------------------------
# Every threshold below is surfaced on the scanner form; po3.py reads these only
# as defaults for a request that leaves a field out.
# Session anchor default: London, opening range 07:00-10:00 UTC. The New York
# anchor is 13:30-16:00 UTC (the cash open plus its first two and a half hours).
PO3_SESSIONS = {
    "london": {"label": "London", "start": "07:00", "end": "10:00", "tz": "UTC"},
    "new_york": {"label": "New York", "start": "13:30", "end": "16:00", "tz": "UTC"},
}
PO3_SESSION = os.environ.get("PO3_SESSION", "london").strip().lower()
if PO3_SESSION not in PO3_SESSIONS:
    PO3_SESSION = "london"

# Entry default: the 50% retracement of the displacement leg. The other option,
# "structure", uses the session range edge that displacement broke.
PO3_ENTRY_MODES = (("retrace", "50% retrace"), ("structure", "Structure break"))
PO3_DEFAULTS = {
    "session": PO3_SESSION,
    "start": PO3_SESSIONS[PO3_SESSION]["start"],
    "end": PO3_SESSIONS[PO3_SESSION]["end"],
    "sweep_bars": 3,          # a wick must close back inside within this many bars
    "atr_multiple": 1.0,      # displacement leg must be at least this many ATRs
    "entry_mode": "retrace",  # "retrace" | "structure"
    "entry_ratio": 0.5,       # retracement of the displacement leg
    "min_entry_pips": 2.0,    # entry may never sit closer than this to the sweep
    "stop_buffer_pips": 2.0,  # stop sits this far beyond the sweep wick
    "target_r": 2.0,          # default target in R (a nearer pool can win)
    "atr_length": 14,
    "pip_size": 0.1,          # XAUUSD default; the form overrides it per market
    "account": 10000.0,
    "risk_pct": 1.0,
}

# Lots -> money per price unit, per market. pip_size is one pip in price terms.
PO3_CONTRACTS = {
    "XAUUSD": {"pip_size": 0.1, "value_per_pip_per_lot": 10.0,
               "min_lot": 0.01, "lot_step": 0.01, "label": "100 oz gold"},
    "US100": {"pip_size": 1.0, "value_per_pip_per_lot": 1.0,
              "min_lot": 0.1, "lot_step": 0.1, "label": "US100 index CFD"},
    "US30": {"pip_size": 1.0, "value_per_pip_per_lot": 1.0,
             "min_lot": 0.1, "lot_step": 0.1, "label": "US30 index CFD"},
}
PO3_DEFAULT_CONTRACT = {"pip_size": 1.0, "value_per_pip_per_lot": 1.0,
                        "min_lot": 0.01, "lot_step": 0.01, "label": "1 pip = 1 price unit"}

# What a scan can be marked as once the trade plays out
OUTCOMES = ("tp", "sl", "cancelled")

PACKAGES = [
    {"name": "Starter", "price": 100, "credits": 10},
    {"name": "Pro", "price": 400, "credits": 50},
    {"name": "Gold", "price": 700, "credits": 100},
    {"name": "Elite", "price": 1200, "credits": 150},
    {"name": "Diamond", "price": 2000, "credits": 280},
    {"name": "Unlimited", "price": 800, "credits": 0},
]
