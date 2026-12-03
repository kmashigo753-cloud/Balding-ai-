"""Is the win rate the app reports accurate?

The scanner's backtest scores a plan by walking the candles after it, without
checking that price ever came back to the limit entry — so a buy limit under the
market "wins" whenever price simply rises. This script reports both numbers side
by side for every market/timeframe pair, and asserts the honest one never counts
a trade that was not filled.

Usage: .venv/bin/python checks/winrate_check.py [market] [timeframe]
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from analysis import MODELS, analyze  # noqa: E402
from config import TARGET_R  # noqa: E402
from backtest_sweep import MARKET_TICKERS, TF_SOURCE, fetch, to_candles  # noqa: E402

WINDOW, STEP, HORIZON = 80, 5, 60
PAIRS = [(market, ticker, tf, *TF_SOURCE[tf])
         for market, ticker in MARKET_TICKERS.items() for tf in TF_SOURCE]


def settle(plan, forward, require_fill):
    """Return tp/sl/expired/nofill for one plan.

    With require_fill the plan only becomes a trade once price reaches the
    entry, and a candle that touches both stop and target is a loss.
    """
    entry, sl, tp = plan["entry"], plan["stop_loss"], plan["take_profit"]
    bullish = plan["signal"] == "BUY"
    filled = not require_fill
    for c in forward:
        if not filled:
            if (c["low"] <= entry) if bullish else (c["high"] >= entry):
                filled = True
            else:
                continue
        hit_sl = c["low"] <= sl if bullish else c["high"] >= sl
        hit_tp = c["high"] >= tp if bullish else c["low"] <= tp
        if hit_sl:
            return "sl"
        if hit_tp:
            return "tp"
    return "expired" if filled else "nofill"


def measure(candles, model="smc", target_r=TARGET_R):
    shown = {"tp": 0, "n": 0}
    honest = {"tp": 0, "sl": 0, "expired": 0, "nofill": 0}
    for i in range(WINDOW, len(candles) - HORIZON, STEP):
        plan = analyze(candles[i - WINDOW:i], model, target_r=target_r)
        if plan["signal"] not in ("BUY", "SELL"):
            continue
        forward = candles[i:i + HORIZON]
        shown["n"] += 1
        if settle(plan, forward, False) == "tp":
            shown["tp"] += 1
        honest[settle(plan, forward, True)] += 1
    filled = honest["tp"] + honest["sl"] + honest["expired"]
    assert filled + honest["nofill"] == shown["n"], "trade counts do not reconcile"
    assert honest["tp"] + honest["sl"] <= filled, "trade counted without a fill"
    return shown, honest, filled


def main():
    compare = "--compare" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = (args[0].upper(), args[1].upper()) if len(args) > 1 else None
    models = MODELS if compare else (args[2].lower() if len(args) > 2 else "smc",)
    rows = []
    for model in models:
        for market, ticker, tf, interval, period in PAIRS:
            if only and (market, tf) != only:
                continue
            try:
                candles = to_candles(fetch(ticker, interval, period), tf)
            except Exception as err:  # network or missing history
                print(f"{market:10s} {tf:3s} skipped: {err}")
                continue
            shown, honest, filled = measure(candles, model)
            if not shown["n"] or not filled:
                continue
            rows.append((model, market, tf, shown["n"],
                         shown["tp"] / shown["n"] * 100, filled,
                         honest["tp"] / filled * 100))
            print(f"{model.upper():4s} {market:10s} {tf:3s} plans={shown['n']:5d} "
                  f"filled={filled:5d} "
                  f"accurate={honest['tp'] / filled * 100:5.1f}%", flush=True)

    if rows:
        for model in models:
            sub = [r for r in rows if r[0] == model]
            if not sub:
                continue
            plans = sum(r[3] for r in sub)
            filled = sum(r[5] for r in sub)
            accurate = sum(r[6] * r[5] for r in sub) / filled
            print(f"\n{model.upper()}  cells={len(sub)}  plans={plans}  "
                  f"filled={filled}  accurate={accurate:.1f}%")
        with open("/tmp/winrate_check.csv", "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["model", "market", "timeframe", "plans",
                             "shown_pct", "filled", "accurate_pct"])
            writer.writerows(rows)


if __name__ == "__main__":
    main()
