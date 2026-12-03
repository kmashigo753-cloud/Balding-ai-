"""Sweep the analysis engine across every market and timeframe in config.

Downloads OHLC from Yahoo Finance (cached under /tmp/bt_data), resamples 1H to
4H, then runs the walk-forward backtest for each market/timeframe pair.

Usage: .venv/bin/python checks/backtest_sweep.py
"""
import os
import sys

import pandas as pd
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "checks"))

from analysis import analyze  # noqa: E402
from config import TARGET_R  # noqa: E402
from backtest_engine import outcome  # noqa: E402

CACHE = "/tmp/bt_data"
WINDOW, STEP, HORIZON = 80, 5, 60

MARKET_TICKERS = {
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
    "XAUUSD": "GC=F", "GBPJPY": "GBPJPY=X", "EURJPY": "EURJPY=X",
    "AUDUSD": "AUDUSD=X", "NZDUSD": "NZDUSD=X", "USDCAD": "USDCAD=X",
    "USDCHF": "USDCHF=X", "EURGBP": "EURGBP=X", "CADJPY": "CADJPY=X",
    "US30": "YM=F", "NAS100": "NQ=F", "SPX500": "ES=F",
    "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD", "CRUDE OIL": "CL=F",
}

# timeframe -> (yahoo interval, period); 4H is resampled from 1H
TF_SOURCE = {
    "5M": ("5m", "60d"), "15M": ("15m", "60d"), "30M": ("30m", "60d"),
    "1H": ("1h", "730d"), "4H": ("1h", "730d"), "1D": ("1d", "10y"),
}


def fetch(ticker, interval, period):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{ticker.replace('=', '_')}_{interval}_{period}.csv")
    if not os.path.exists(path):
        df = yf.download(ticker, period=period, interval=interval,
                         progress=False, auto_adjust=False)
        if len(df) == 0:
            return None
        df.to_csv(path)
    df = pd.read_csv(path, index_col=0, header=[0, 1])
    df.columns = [c[0] for c in df.columns]
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df[df.index.notna()]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def to_candles(df, timeframe):
    if timeframe == "4H":
        o = df["Open"].resample("4h").first()
        h = df["High"].resample("4h").max()
        l = df["Low"].resample("4h").min()
        c = df["Close"].resample("4h").last()
        df = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c}).dropna()
    out = []
    for _, r in df.iterrows():
        o, h, l, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
        if h > l > 0:
            out.append({"open": o, "high": h, "low": l, "close": c})
    return out


def run(candles, model="smc", target_r=TARGET_R):
    trades = []
    for i in range(WINDOW, len(candles) - HORIZON, STEP):
        res = analyze(candles[i - WINDOW:i], model, target_r=target_r)
        if res["signal"] not in ("BUY", "SELL"):
            continue
        kind, _, _ = outcome(res, candles[i:i + HORIZON])
        trades.append({**res, "outcome": kind})
    n = len(trades)
    if not n:
        return None
    tp = sum(1 for t in trades if t["outcome"] == "tp")
    sl = sum(1 for t in trades if t["outcome"] == "sl")
    exp = sum((1 if t["outcome"] == "tp" else -1 if t["outcome"] == "sl" else 0)
              * (t["rr_ratio"] or 0) for t in trades) / n
    return n, tp / n * 100, sl / n * 100, exp


def main():
    model = (sys.argv[sys.argv.index("--model") + 1].lower()
             if "--model" in sys.argv else "smc")
    print(f"model: {model}")
    rows = []
    for market, ticker in MARKET_TICKERS.items():
        for tf, (interval, period) in TF_SOURCE.items():
            df = fetch(ticker, interval, period)
            if df is None or len(df) < WINDOW + HORIZON:
                print(f"{market:10s} {tf:3s} no data")
                continue
            candles = to_candles(df, tf)
            r = run(candles, model)
            if r is None:
                print(f"{market:10s} {tf:3s} no trades")
                continue
            rows.append((market, tf, *r))
            print(f"{market:10s} {tf:3s} n={r[0]:4d} tp={r[1]:5.1f}% "
                  f"sl={r[2]:5.1f}% exp={r[3]:+.2f}R", flush=True)

    with open("/tmp/bt_sweep.csv", "w") as f:
        f.write("market,timeframe,trades,tp_pct,sl_pct,expectancy\n")
        for row in rows:
            f.write(",".join(str(round(x, 2)) if isinstance(x, float) else str(x)
                             for x in row) + "\n")

    print("\nExpectancy by timeframe (averaged across markets):")
    for tf in TF_SOURCE:
        sub = [r for r in rows if r[1] == tf]
        if sub:
            print(f"  {tf:3s} n={len(sub):2d} markets  "
                  f"avg tp {sum(r[3] for r in sub) / len(sub):5.1f}%  "
                  f"avg exp {sum(r[5] for r in sub) / len(sub):+.2f}R")


if __name__ == "__main__":
    main()
