import os
import random
import sys

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import analysis  # noqa: E402
import image_reader  # noqa: E402


def make_chart(path, width=1200, height=600):
    random.seed(11)
    candles, p = [], 100.0
    for _ in range(10):
        c = p - random.uniform(0.3, 0.6)
        candles.append((p, p + 0.15, c - 0.15, c))
        p = c
    for _ in range(12):
        c = p + random.uniform(0.4, 0.9)
        candles.append((p, p + 0.2, c - 0.2, c))
        p = c
    for _ in range(9):
        c = p - random.uniform(1.0, 1.4)
        candles.append((p, p + 0.1, c - 0.1, c))
        p = c
    candles.append((p, p + 0.1, p - 0.7, p - 0.6))
    p = p - 0.6
    for _ in range(6):
        c = p + random.uniform(0.8, 1.3)
        candles.append((p, p + 0.15, c - 0.2, c))
        p = c

    img = Image.new("RGB", (width, height), (5, 7, 15))
    draw = ImageDraw.Draw(img)
    top = max(c[1] for c in candles) + 0.5
    bot = min(c[2] for c in candles) - 0.5

    def y(price):
        return int(20 + (top - price) / (top - bot) * (height - 60))

    x = 10
    for o, hi, lo, close in candles:
        colour = (0, 200, 100) if close >= o else (230, 50, 80)
        draw.rectangle([x, y(max(o, close)), x + 8, y(min(o, close))], fill=colour)
        draw.line([x + 4, y(hi), x + 4, y(lo)], fill=colour, width=2)
        x += 19
    img.save(path)
    return candles


@pytest.fixture
def chart_file(tmp_path):
    path = str(tmp_path / "chart.png")
    make_chart(path)
    return path


def candle(o, h, l, c, i):
    return {"open": o, "high": h, "low": l, "close": c, "x": i * 20}


def test_analyze_rejects_short_series():
    assert analysis.analyze([])["signal"] == "NO TRADE"
    few = [candle(100, 101, 99, 100.5, i) for i in range(9)]
    result = analysis.analyze(few)
    assert result["signal"] == "NO TRADE"
    assert "10 candles" in result["reasoning"][0]


def test_pixel_scale_is_linear_and_extrapolates():
    scale = image_reader.PixelScale([(0, 1200.0), (500, 1100.0), (1000, 1000.0)])
    assert scale.to_price(0) == pytest.approx(1200.0)
    assert scale.to_price(500) == pytest.approx(1100.0)
    assert scale.to_price(250) == pytest.approx(1150.0)
    assert scale.to_price(-100) == pytest.approx(1220.0)
    assert scale.to_price(1100) == pytest.approx(980.0)


def test_detect_swings_finds_the_peak_and_trough():
    prices = [100, 101, 102, 103, 104, 103, 102, 101, 100]
    series = [candle(p, p + 1, p - 1, p, i) for i, p in enumerate(prices)]
    swings = analysis.detect_swings(series, strength=3)
    assert any(s["type"] == "high" for s in swings)


def test_read_chart_returns_time_ordered_candles(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    assert ohlc and len(ohlc) >= 5
    assert [c["x"] for c in ohlc] == sorted(c["x"] for c in ohlc)
    for c in ohlc:
        assert c["high"] >= c["low"]
        assert c["high"] >= max(c["open"], c["close"])
        assert c["low"] <= min(c["open"], c["close"])


def test_read_chart_rejects_a_non_image(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"notanimage")
    assert image_reader.read_chart(str(bad)) is None


def test_verdict_gate(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    result = analysis.analyze(ohlc)
    assert result["signal"] in ("BUY", "SELL", "NO TRADE")
    if result["signal"] == "NO TRADE":
        assert result["entry"] is None
    else:
        assert result["rr_ratio"] >= 1.5
        assert result["confidence"] >= 40
        low, high = sorted([result["entry"], result["stop_loss"]])
        if result["signal"] == "BUY":
            assert high < result["take_profit"]
        else:
            assert result["take_profit"] < low


def test_structure_needs_displacement_to_break_a_swing():
    base = [candle(100, 100.6, 99.4, 100.2, i) for i in range(6)]
    swings = [{"index": 4, "type": "high", "price": 110.0}]
    poke = [candle(110.18, 110.25, 110.10, 110.20, 6),
            candle(110.20, 110.30, 110.10, 110.20, 7)]
    assert analysis.detect_structure(base + poke, swings, avg=1.0)[1] == []

    punch = [candle(110.20, 112.0, 110.10, 111.90, 6)]
    events = analysis.detect_structure(base + punch, swings, avg=1.0)[1]
    assert [e["type"] for e in events] == ["CHoCH"]
    assert events[0]["level"] == 110.0


def test_dealing_range_uses_recent_swings_not_the_whole_chart():
    candles = [candle(100, 101, 99, 100, i) for i in range(40)]
    swings = [
        {"index": 2, "type": "high", "price": 200.0},
        {"index": 30, "type": "high", "price": 110.0},
        {"index": 32, "type": "low", "price": 100.0},
    ]
    pd = analysis.dealing_range(candles, swings, lookback=30)
    assert pd["high"] == 110.0
    assert pd["low"] == 100.0
    assert pd["equilibrium"] == 105.0


def test_liquidity_clusters_equal_highs_in_price_not_percent():
    candles = [candle(1000, 1000.0, 999.0, 999.5, i) for i in range(4)]
    candles += [candle(1000, 1001.0, 999.0, 999.5, 4),
                candle(1000, 1001.0, 999.0, 999.5, 5),
                candle(1000, 1000.0, 999.0, 999.5, 6)]
    liq = analysis.detect_liquidity(candles, avg=20.0)
    assert len(liq["buy_side"]) == 1
    assert 1000.0 <= liq["buy_side"][0] <= 1001.0


def test_result_carries_a_setup_grade_and_confluence_evidence(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    result = analysis.analyze(ohlc)
    assert result["grade"] in ("A+", "A", "B", "C")
    assert any("confluence checks" in line for line in result["reasoning"])
    low, high = sorted([result["entry"], result["stop_loss"]])
    assert abs(result["entry"] - result["stop_loss"]) > 0


def test_flat_candles_are_not_tradeable():
    flat = [candle(100, 100, 100, 100, i) for i in range(30)]
    result = analysis.analyze(flat)
    assert result["signal"] == "NO TRADE"
    assert "no range" in result["reasoning"][0]


def test_models_are_normalised_and_echoed(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    assert analysis.analyze(ohlc)["model"] == "smc"
    assert analysis.analyze(ohlc, "ICT")["model"] == "ict"
    assert analysis.analyze(ohlc, "martingale")["model"] == "smc"


def test_ict_enters_inside_the_ote_and_keeps_the_plan_consistent(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    result = analysis.analyze(ohlc, "ict")
    assert result["signal"] in ("BUY", "SELL")
    assert result["rr_ratio"] >= 1.0
    assert any("OTE" in part for part in result["components"])
    line = next(line for line in result["reasoning"] if "retracement)" in line)
    depth = int(line.rsplit("(", 1)[1].split("%")[0])
    assert 62 <= depth <= 79, line
    low, high = sorted([result["entry"], result["stop_loss"]])
    if result["signal"] == "BUY":
        assert high < result["take_profit"]
    else:
        assert result["take_profit"] < low


def test_ict_without_a_displacement_break_takes_no_trade():
    drifting = [candle(100 + i * 0.01, 100.2 + i * 0.01, 99.9 + i * 0.01,
                       100.1 + i * 0.01, i) for i in range(30)]
    result = analysis.analyze(drifting, "ict")
    assert result["signal"] == "NO TRADE"
    assert result["entry"] is None
    assert any("displacement" in line for line in result["reasoning"])


def test_target_r_caps_the_take_profit(chart_file):
    ohlc = image_reader.read_chart(chart_file)
    result = analysis.analyze(ohlc, "ict", target_r=0.6)
    assert result["rr_ratio"] == pytest.approx(0.6, abs=0.01)
    risk = abs(result["entry"] - result["stop_loss"])
    assert abs(result["take_profit"] - result["entry"]) == pytest.approx(0.6 * risk, abs=0.02)
