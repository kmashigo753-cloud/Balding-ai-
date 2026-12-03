"""Walk-forward backtest of the analysis engine on real OHLC data.

Usage: .venv/bin/python checks/backtest_engine.py <csv> [window] [step] [horizon]

Reads Open/High/Low/Close columns, feeds the engine a sliding window of
`window` candles, then replays the next `horizon` candles to see whether the
take profit or the stop loss was hit first.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from analysis import analyze


def load_candles(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        try:
            o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        except (KeyError, ValueError):
            continue
        if h > l > 0:
            out.append({"open": o, "high": h, "low": l, "close": c})
    return out


def outcome(plan, forward):
    entry, sl, tp = plan["entry"], plan["stop_loss"], plan["take_profit"]
    bullish = plan["signal"] == "BUY"
    for i, c in enumerate(forward):
        hit_sl = c["low"] <= sl if bullish else c["high"] >= sl
        hit_tp = c["high"] >= tp if bullish else c["low"] <= tp
        if hit_sl and hit_tp:
            return "loss", i, True  # ambiguous candle, counted conservatively
        if hit_tp:
            return "tp", i, False
        if hit_sl:
            return "sl", i, False
    return "expired", None, False


def main():
    path = sys.argv[1]
    window, step, horizon = int(sys.argv[2]) if len(sys.argv) > 2 else 80, \
        int(sys.argv[3]) if len(sys.argv) > 3 else 5, \
        int(sys.argv[4]) if len(sys.argv) > 4 else 60
    candles = load_candles(path)
    trades, amb = [], 0
    for i in range(window, len(candles) - horizon, step):
        res = analyze(candles[i - window:i])
        if res["signal"] not in ("BUY", "SELL"):
            continue
        kind, idx, was_amb = outcome(res, candles[i:i + horizon])
        amb += was_amb
        trades.append({**res, "outcome": kind})

    def stats(subset):
        n = len(subset)
        if not n:
            return n, 0.0, 0.0
        wins = sum(1 for t in subset if t["outcome"] == "tp")
        exp = sum((1 if t["outcome"] == "tp" else -1 if t["outcome"] == "sl"
                   else 0) * (t["rr_ratio"] or 0) for t in subset) / n
        return n, wins / n * 100, exp

    print(f"{path}: {len(candles)} candles, {len(trades)} trades "
          f"(window={window}, step={step}, horizon={horizon}, ambiguous={amb})")
    for kind in ("tp", "sl", "expired"):
        k = sum(1 for t in trades if t["outcome"] == kind)
        print(f"  {kind:<8} {k:4d} ({k / max(len(trades), 1) * 100:4.1f}%)")
    n, wr, exp = stats(trades)
    print(f"ALL      n={n:4d}  win rate {wr:5.1f}%  expectancy {exp:+.2f}R")
    for grade in ("A+", "A", "B", "C"):
        n, wr, exp = stats([t for t in trades if t["grade"] == grade])
        if n:
            print(f"grade {grade:<3} n={n:4d}  win rate {wr:5.1f}%  expectancy {exp:+.2f}R")
    for lo, hi in ((60, 70), (70, 80), (80, 96)):
        n, wr, exp = stats([t for t in trades if lo <= t["confidence"] < hi])
        if n:
            print(f"conf {lo}-{hi} n={n:4d}  win rate {wr:5.1f}%  expectancy {exp:+.2f}R")
    buys = [t for t in trades if t["signal"] == "BUY"]
    if buys:
        n, wr, exp = stats(buys)
        print(f"BUY      n={n:4d}  win rate {wr:5.1f}%  expectancy {exp:+.2f}R")
    sells = [t for t in trades if t["signal"] == "SELL"]
    if sells:
        n, wr, exp = stats(sells)
        print(f"SELL     n={n:4d}  win rate {wr:5.1f}%  expectancy {exp:+.2f}R")


if __name__ == "__main__":
    main()
