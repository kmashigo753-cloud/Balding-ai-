"""PO3 / AMD reading: rule-level units and the four behaviour fixtures."""

import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import po3  # noqa: E402

SETTINGS = {
    "symbol": "XAUUSD",
    "session": "london",
    "start": "07:00",
    "end": "10:00",
    "sweep_bars": 3,
    "atr_multiple": 1.0,
    "entry_mode": "retrace",
    "entry_ratio": 0.5,
    "min_entry_pips": 2.0,
    "stop_buffer_pips": 2.0,
    "target_r": 2.0,
    "atr_length": 14,
    "pip_size": 0.1,
    "account": 10000.0,
    "risk_pct": 1.0,
}


def at(hour, minute, day=3):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def bar(o, h, l, c, moment=None):
    return {"open": o, "high": h, "low": l, "close": c,
            "time": moment} if moment else {"open": o, "high": h, "low": l, "close": c}


def range_bars():
    """London 07:00-10:00 range: high 100.00, low 98.00."""
    return [
        bar(99.0, 99.5, 98.5, 99.0, at(9, 0)),
        bar(99.0, 100.0, 98.0, 99.0, at(9, 20)),
        bar(99.0, 99.5, 98.2, 99.0, at(9, 40)),
    ]


def swept_then_displaced():
    """Sweep of the high at 100.40, close 99.70, displacement to 97.40, retrace to 98.70."""
    return [
        bar(99.6, 100.4, 99.4, 99.7, at(10, 0)),
        bar(99.7, 99.8, 97.2, 97.4, at(10, 20)),
        bar(97.4, 98.7, 97.3, 98.2, at(10, 40)),
    ]


def clean_chart():
    return range_bars() + swept_then_displaced()


# ---- the four required fixtures -------------------------------------------------

def test_clean_sweep_produces_a_distribution_setup():
    out = po3.read(clean_chart(), SETTINGS)

    assert out["phase"] == "distribution"
    assert out["failedRule"] is None
    assert out["sweep"] == {"price": 100.4, "bar": 0}
    assert out["displacement"]["from"] == pytest.approx(99.7)
    assert out["displacement"]["to"] == pytest.approx(97.4)
    assert out["displacement"]["atrMultiple"] == pytest.approx(1.42, abs=0.01)

    setup = out["setup"]
    assert setup["direction"] == "short"
    assert setup["entry"] == pytest.approx(98.55)   # 50% of 99.70 -> 97.40
    assert setup["stop"] == pytest.approx(100.60)   # 100.40 sweep + 2 pip buffer
    assert setup["target"] == pytest.approx(94.45)  # 98.55 - 2 x 2.05
    assert setup["rr"] == pytest.approx(2.0)


def test_sweep_with_no_displacement_names_the_failed_rule():
    candles = range_bars() + [
        bar(99.6, 100.4, 99.4, 99.7, at(10, 0)),
        bar(99.6, 99.9, 99.0, 99.3, at(10, 20)),
        bar(99.3, 99.8, 99.1, 99.5, at(10, 40)),
    ]
    out = po3.read(candles, SETTINGS)

    assert out["phase"] == "manipulation"
    assert out["setup"] is None
    assert out["sweep"] == {"price": 100.4, "bar": 0}
    assert out["displacement"] is None
    assert out["failedRule"].startswith("displacement:")
    assert "98.00" in out["failedRule"]     # the edge it had to clear
    assert "closest close" in out["failedRule"]


def test_displacement_without_a_retracement_yet():
    candles = range_bars() + [
        bar(99.6, 100.4, 99.4, 99.7, at(10, 0)),
        bar(99.7, 99.8, 97.2, 97.4, at(10, 20)),
        bar(97.4, 97.6, 96.5, 96.9, at(10, 40)),
        bar(96.9, 97.1, 96.0, 96.3, at(11, 0)),
    ]
    out = po3.read(candles, SETTINGS)

    assert out["phase"] == "manipulation"
    assert out["setup"] is None
    assert out["displacement"]["to"] == pytest.approx(97.4)
    assert out["failedRule"].startswith("retracement:")
    assert "98.55" in out["failedRule"]     # the 50% entry never reached
    assert "97.60" in out["failedRule"]     # closest high to it


def test_a_range_that_never_swept_stays_accumulation():
    candles = range_bars() + [
        bar(99.2, 99.6, 98.6, 99.3, at(10, 0)),
        bar(99.3, 99.7, 98.8, 99.1, at(10, 20)),
        bar(99.1, 99.5, 98.7, 99.0, at(10, 40)),
    ]
    out = po3.read(candles, SETTINGS)

    assert out["phase"] == "accumulation"
    assert out["sweep"] is None
    assert out["setup"] is None
    assert out["failedRule"].startswith("sweep:")
    assert "99.70" in out["failedRule"]     # highest high seen
    assert "100.00" in out["failedRule"]    # range high needed


# ---- rule units -----------------------------------------------------------------

def test_session_range_uses_the_window_and_the_timezone():
    bars = range_bars() + [bar(99.0, 101.0, 99.0, 100.0, at(11, 0))]
    info = po3.session_range("london", bars)

    assert info["high"] == pytest.approx(100.0)
    assert info["low"] == pytest.approx(98.0)
    assert info["first_index"] == 0
    assert info["last_index"] == 2
    assert info["count"] == 3

    # 09:30 in a +02:00 zone is 07:30 UTC: inside the London window.
    offset = datetime(2026, 12, 3, 9, 30,
                      tzinfo=timezone.utc).astimezone(
        timezone(__import__("datetime").timedelta(hours=2)))
    bars = [bar(99.0, 102.0, 99.0, 101.0, offset)]
    assert po3.session_range("london", bars)["high"] == pytest.approx(102.0)


def test_session_range_refuses_untimed_screenshots():
    assert po3.session_range("london", [bar(1, 2, 1, 2)]) is None


def test_sweep_needs_the_close_back_inside_the_range():
    info = {"high": 100.0, "low": 98.0}
    # Broken and held above the range: a breakout, not a sweep.
    breakout = [bar(99.0, 101.0, 99.0, 100.8)]
    assert po3.sweep(info, breakout) is None
    # Wick above, close back inside: a sweep of the high.
    swept = [bar(99.0, 101.0, 99.0, 99.8)]
    found = po3.sweep(info, swept)
    assert found["price"] == 101.0
    assert found["bar"] == 0
    assert found["side"] == "high"


def test_displacement_requires_both_the_break_and_the_atr_floor():
    info = {"high": 100.0, "low": 98.0}
    found = {"price": 100.4, "bar": 0, "index": 0, "side": "high",
             "close": 99.7, "open": 99.6}
    # Clears the low but only moves 2.00 with a 3.00 ATR: under the 1.0x floor.
    weak = [found, bar(99.7, 99.8, 97.8, 97.7)]
    assert po3.displacement(found, weak, info, atr_value=3.0, min_multiple=1.0) is None
    # Same bars with a smaller ATR clears the floor.
    assert po3.displacement(found, weak, info, atr_value=0.2, min_multiple=1.0)["to"] == 97.7


def test_retracement_entry_never_sits_on_the_sweep():
    info = {"high": 100.0, "low": 98.0}
    found = {"price": 100.2, "bar": 0, "index": 0, "side": "high",
             "close": 99.9, "open": 99.8}
    disp = {"from": 99.9, "to": 97.0, "atrMultiple": 2.0, "index": 1}
    assert po3.retracement_entry(found, disp, info, "retrace", 0.5, 20.0, 0.1) is None
    assert po3.retracement_entry(found, disp, info, "retrace", 0.5, 0.5, 0.1)["entry"] == \
        pytest.approx(98.45)


def test_structure_entry_is_the_broken_range_edge():
    info = {"high": 100.0, "low": 98.0}
    found = {"price": 100.4, "bar": 0, "index": 0, "side": "high",
             "close": 99.7, "open": 99.6}
    disp = {"from": 99.7, "to": 97.4, "atrMultiple": 1.5, "index": 1}
    entry = po3.retracement_entry(found, disp, info, "structure", 0.5, 2.0, 0.1)
    assert entry["entry"] == pytest.approx(98.0)
    assert entry["basis"] == "structure break level"


def test_invalidation_sits_beyond_the_sweep_by_the_buffer():
    found = {"price": 100.4, "side": "high"}
    assert po3.invalidation(found, 2.0, 0.1)["stop"] == pytest.approx(100.6)
    assert po3.invalidation({"price": 97.0, "side": "low"}, 2.0, 0.1)["stop"] == \
        pytest.approx(96.8)


def test_target_prefers_a_nearer_liquidity_pool():
    default = po3.target(100.0, 102.0, r=2.0, direction="short")
    assert default["target"] == pytest.approx(96.0)
    nearer = po3.target(100.0, 102.0, r=2.0, liquidity=97.5, direction="short")
    assert nearer["target"] == pytest.approx(97.5)
    assert nearer["rr"] == pytest.approx(1.25)
    # A pool on the wrong side is ignored.
    wrong_side = po3.target(100.0, 102.0, r=2.0, liquidity=101.0, direction="short")
    assert wrong_side["target"] == pytest.approx(96.0)


def test_risk_size_shows_the_maths_and_rounds_down():
    sizing = po3.risk_size(10000, 1.0, 10.0, config.PO3_CONTRACTS["XAUUSD"])
    assert sizing["risk_amount"] == pytest.approx(100.0)
    assert sizing["stop_pips"] == pytest.approx(100.0)
    assert sizing["value_per_lot"] == pytest.approx(1000.0)
    assert sizing["lots_rounded"] == pytest.approx(0.10)
    assert sizing["math"][0] == "Risk 1% of 10,000.00 = 100.00"
    assert sizing["math"][-1] == "Rounded down to the 0.01 step = 0.10 lots"

    tiny = po3.risk_size(100, 0.1, 10.0, config.PO3_CONTRACTS["XAUUSD"])
    assert tiny["lots_rounded"] == 0.0
    assert "minimum lot" in tiny["math"][-1]


def test_read_with_an_untimed_chart_says_why_it_cannot_start():
    out = po3.read([bar(99, 100, 98, 99)] * 6, SETTINGS)
    assert out["phase"] == "none"
    assert out["failedRule"].startswith("session_range:")


def test_read_accepts_a_supplied_range_and_returns_the_documented_shape():
    out = po3.read(clean_chart()[2:], SETTINGS, session_high=100.0, session_low=98.0)
    assert set(out) >= {"phase", "sweep", "displacement", "setup",
                        "failedRule", "confluences"}
    assert out["phase"] == "distribution"
    assert out["setup"]["entry"] == pytest.approx(98.55)
    assert out["sizing"]["lots_rounded"] == pytest.approx(0.48)
    assert isinstance(out["confluences"], list) and out["confluences"]


def test_no_confidence_percentage_is_invented():
    out = po3.read(clean_chart(), SETTINGS)
    assert "confidence" not in out
    assert "confidence" not in out["setup"]
