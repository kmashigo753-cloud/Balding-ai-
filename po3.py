"""PO3 / AMD reading: session accumulation, manipulation sweep, distribution.

This is the public Power of Three concept only: an opening range, a wick that
sweeps one side and closes back inside, a displacement leg through the other
edge, a retracement entry, an invalidation beyond the sweep and a target.

Every threshold is a value in config.PO3_DEFAULTS and is surfaced on the
scanner form; this module invents nothing when a rule fails.
"""

from datetime import datetime, time, timezone

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - very old interpreters
    ZoneInfo = None

import config

PHASES = ("accumulation", "manipulation", "distribution", "none")


def _number(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return number if number == number and number not in (float("inf"), float("-inf")) else float(default)


def _positive(value, default):
    number = _number(value, default)
    return number if number > 0 else float(default)


def settings_from_form(form):
    """Validated PO3 settings from a request form, falling back to config defaults.

    The form is client input: every value is coerced and clamped here, and enum
    values are checked against the config lists instead of being echoed.
    """
    defaults = config.PO3_DEFAULTS
    session = str(form.get("po3_session") or defaults["session"]).strip().lower()
    if session not in config.PO3_SESSIONS:
        session = defaults["session"]
    mode = str(form.get("po3_entry_mode") or defaults["entry_mode"]).strip().lower()
    if mode not in dict(config.PO3_ENTRY_MODES):
        mode = defaults["entry_mode"]

    def text(name, fallback):
        value = str(form.get(name) or "").strip()
        return value or fallback

    def bounded(name, fallback, low, high):
        number = _number(form.get(name), fallback)
        return min(high, max(low, number))

    return {
        "symbol": str(form.get("symbol") or "").strip().upper(),
        "session": session,
        "start": text("po3_start", config.PO3_SESSIONS[session]["start"]),
        "end": text("po3_end", config.PO3_SESSIONS[session]["end"]),
        "sweep_bars": int(bounded("po3_sweep_bars", defaults["sweep_bars"], 1, 20)),
        "atr_multiple": bounded("po3_atr_multiple", defaults["atr_multiple"], 0.1, 10),
        "entry_mode": mode,
        "entry_ratio": defaults["entry_ratio"],
        "min_entry_pips": bounded("po3_min_pips", defaults["min_entry_pips"], 0, 1000),
        "stop_buffer_pips": bounded("po3_stop_buffer_pips", defaults["stop_buffer_pips"], 0, 1000),
        "target_r": bounded("po3_target_r", defaults["target_r"], 0.1, 10),
        "atr_length": int(bounded("po3_atr_length", defaults["atr_length"], 2, 200)),
        "pip_size": _positive(form.get("po3_pip_size"), defaults["pip_size"]),
        "account": _positive(form.get("po3_account"), defaults["account"]),
        "risk_pct": _positive(form.get("po3_risk_pct"), defaults["risk_pct"]),
    }


def _bar_time(bar):
    value = bar.get("time", bar.get("datetime", bar.get("t")))
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, (int, float)):
        moment = datetime.fromtimestamp(value, timezone.utc)
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _clock(value, fallback):
    try:
        hours, minutes = str(value).split(":")[:2]
        return time(int(hours), int(minutes))
    except (TypeError, ValueError):
        hours, minutes = str(fallback).split(":")[:2]
        return time(int(hours), int(minutes))


def _zone(name):
    if not name:
        return timezone.utc
    if ZoneInfo is None:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def session_range(session, bars, start=None, end=None, tz=None):
    """High/low of the most recent session's opening range, timezone-aware.

    Bars need a ``time`` (or ``datetime``/``t``) value; a screenshot has none and
    gets None back rather than a guessed range. Only the latest calendar day that
    carries bars inside the window is used, so an older session cannot leak in.
    """
    spec = config.PO3_SESSIONS.get(str(session or "").strip().lower())
    if spec is None:
        return None
    zone = _zone(tz or spec["tz"])
    open_at = _clock(start, spec["start"])
    close_at = _clock(end, spec["end"])

    inside = []
    for index, bar in enumerate(bars):
        moment = _bar_time(bar)
        if moment is None:
            continue
        local = moment.astimezone(zone)
        if open_at <= local.time() < close_at:
            inside.append((index, local, bar))
    if not inside:
        return None

    # The current session is the latest day that appears in the window.
    latest_day = max(local.date() for _, local, _ in inside)
    current = [(i, bar) for i, local, bar in inside if local.date() == latest_day]
    if not current:
        return None

    return {
        "session": str(session).strip().lower(),
        "label": spec["label"],
        "start": open_at.strftime("%H:%M"),
        "end": close_at.strftime("%H:%M"),
        "tz": str(tz or spec["tz"]),
        "high": max(bar["high"] for _, bar in current),
        "low": min(bar["low"] for _, bar in current),
        "first_index": current[0][0],
        "last_index": current[-1][0],
        "count": len(current),
    }


def sweep(range_info, bars, max_bars=None):
    """First wick beyond a range edge that closes back inside, within N bars.

    ``bars`` are the bars after the range. Returns the sweep price, the bar's
    index in ``bars`` and which side was swept, or None.
    """
    limit = int(_number(max_bars, config.PO3_DEFAULTS["sweep_bars"]))
    limit = max(1, limit)
    high, low = range_info["high"], range_info["low"]
    for index, bar in enumerate(bars[:limit]):
        if bar["high"] > high and bar["close"] <= high:
            return {"price": bar["high"], "bar": index, "index": index,
                    "side": "high", "close": bar["close"], "open": bar["open"]}
        if bar["low"] < low and bar["close"] >= low:
            return {"price": bar["low"], "bar": index, "index": index,
                    "side": "low", "close": bar["close"], "open": bar["open"]}
    return None


def atr(candles, length=None):
    """Average true range over the last ``length`` candles (simple mean)."""
    length = int(_number(length, config.PO3_DEFAULTS["atr_length"]))
    if not candles:
        return 0.0
    window = candles[-max(1, length):]
    ranges = []
    previous_close = None
    for bar in window:
        tr = bar["high"] - bar["low"]
        if previous_close is not None:
            tr = max(tr, abs(bar["high"] - previous_close), abs(bar["low"] - previous_close))
        ranges.append(tr)
        previous_close = bar["close"]
    return sum(ranges) / len(ranges) if ranges else 0.0


def _displacement_detail(sweep_info, bars, range_info, atr_value, min_multiple):
    short = sweep_info["side"] == "high"
    edge = range_info["low"] if short else range_info["high"]
    start = sweep_info["index"] + 1
    best = None
    for index in range(start, len(bars)):
        bar = bars[index]
        close = bar["close"]
        if best is None or (close < best[1] if short else close > best[1]):
            best = (index, close)
        beyond = close < edge if short else close > edge
        if not beyond:
            continue
        moved = abs(sweep_info["close"] - close)
        multiple = moved / atr_value if atr_value else 0.0
        if multiple >= min_multiple:
            return {
                "from": sweep_info["close"], "to": close, "index": index,
                "atrMultiple": round(multiple, 2), "side": "short" if short else "long",
            }, None
    detail = {"edge": edge, "best": best, "atr": atr_value, "multiple": min_multiple}
    return None, detail


def displacement(sweep_info, bars, range_info, atr_value, min_multiple=None):
    """Body close beyond the opposite range edge, at least ``min_multiple`` ATRs."""
    min_multiple = _positive(min_multiple, config.PO3_DEFAULTS["atr_multiple"])
    info, _ = _displacement_detail(sweep_info, bars, range_info, atr_value, min_multiple)
    return info


def retracement_entry(sweep_info, displacement_info, range_info, mode="retrace",
                      ratio=0.5, min_pips=2.0, pip_size=0.1):
    """Entry at the configured fraction of the leg, or at the structure break.

    None when the level would sit closer to the sweep than ``min_pips`` allows.
    """
    short = sweep_info["side"] == "high"
    if str(mode) == "structure":
        entry = range_info["low"] if short else range_info["high"]
        basis = "structure break level"
    else:
        entry = displacement_info["from"] + ratio * (displacement_info["to"] - displacement_info["from"])
        basis = f"{ratio:.0%} of the displacement leg"
    distance = abs(sweep_info["price"] - entry)
    if distance < min_pips * pip_size:
        return None
    return {"direction": "short" if short else "long", "entry": entry,
            "basis": basis, "distance": distance}


def invalidation(sweep_info, buffer_pips=None, pip_size=None):
    """Stop beyond the sweep wick, plus a configurable buffer."""
    buffer_pips = _number(buffer_pips, config.PO3_DEFAULTS["stop_buffer_pips"])
    pip_size = _positive(pip_size, config.PO3_DEFAULTS["pip_size"])
    buffer = buffer_pips * pip_size
    short = sweep_info["side"] == "high"
    stop = sweep_info["price"] + buffer if short else sweep_info["price"] - buffer
    return {"stop": stop, "buffer": buffer,
            "basis": f"{buffer_pips:g} pip buffer beyond the {sweep_info['price']:.2f} sweep"}


def target(entry, stop, r=None, liquidity=None, direction=None):
    """Default target in R; a nearer opposite liquidity pool wins when supplied."""
    r = _positive(r, config.PO3_DEFAULTS["target_r"])
    short = direction == "short" if direction else stop > entry
    risk = abs(entry - stop)
    default_target = entry - r * risk if short else entry + r * risk
    chosen, basis = default_target, f"{r:g}R target"
    if liquidity is not None:
        pool = float(liquidity)
        beyond = pool < entry if short else pool > entry
        closer = abs(pool - entry) < abs(default_target - entry)
        if beyond and closer:
            chosen, basis = pool, "nearer opposite liquidity pool"
    rr = abs(chosen - entry) / risk if risk else 0.0
    return {"target": chosen, "basis": basis, "rr": round(rr, 2)}


def risk_size(account, risk_pct, stop_distance, contract_spec):
    """Lot size for a stop distance, with each step of the maths returned."""
    account = _positive(account, 0)
    risk_pct = _positive(risk_pct, 0)
    stop_distance = _positive(stop_distance, 0)
    spec = dict(config.PO3_DEFAULT_CONTRACT)
    spec.update(contract_spec or {})
    pip_size = _positive(spec.get("pip_size"), 1.0)
    value_per_pip = _positive(spec.get("value_per_pip_per_lot"), 1.0)
    min_lot = _positive(spec.get("min_lot"), 0.01)
    step = _positive(spec.get("lot_step"), 0.01)

    risk_amount = account * risk_pct / 100.0
    stop_pips = stop_distance / pip_size
    value_per_lot = stop_pips * value_per_pip
    raw_lots = risk_amount / value_per_lot if value_per_lot else 0.0
    storable = 0.0 if raw_lots < min_lot else raw_lots
    lots = (int(storable / step) * step) if storable else 0.0
    lots = round(lots, 4)

    maths = [
        f"Risk {risk_pct:g}% of {account:,.2f} = {risk_amount:,.2f}",
        f"Stop distance {stop_distance:.2f} / pip size {pip_size:g} = {stop_pips:,.1f} pips",
        f"1.00 lot risks {stop_pips:,.1f} pips x {value_per_pip:,.2f} = {value_per_lot:,.2f}",
        f"{risk_amount:,.2f} / {value_per_lot:,.2f} = {raw_lots:.4f} lots",
        (f"Below the {min_lot:g} minimum lot - no position at this risk"
         if raw_lots < min_lot else
         f"Rounded down to the {step:g} step = {lots:.2f} lots"),
    ]
    return {"risk_amount": round(risk_amount, 2), "stop_pips": round(stop_pips, 2),
            "value_per_lot": round(value_per_lot, 2), "lots": round(raw_lots, 4),
            "lots_rounded": lots, "contract": spec.get("label", "contract"),
            "math": maths}


def read(candles, settings=None, session_high=None, session_low=None, liquidity=None):
    """Classify the current session and, when complete, return the PO3 setup.

    ``session_high``/``session_low`` let a caller supply an opening range read
    off a chart with no candle times; without them the range comes from the
    candle timestamps. Nothing is filled in when a rule fails.
    """
    cfg = dict(config.PO3_DEFAULTS)
    cfg.update({k: v for k, v in (settings or {}).items() if v is not None})
    session = cfg["session"]
    pip_size = _positive(cfg["pip_size"], config.PO3_DEFAULTS["pip_size"])

    out = {"phase": "none", "sweep": None, "displacement": None,
           "setup": None, "failedRule": None, "confluences": [],
           "session": None, "rules": [], "sizing": None}
    rules = out["rules"]

    if not candles:
        out["failedRule"] = "session_range: no candles to read."
        rules.append({"name": "session_range", "ok": False, "saw": "0 candles",
                      "needed": "at least one session bar"})
        return out

    manual = session_high is not None and session_low is not None
    if manual:
        high, low = float(session_high), float(session_low)
        if high < low:
            high, low = low, high
        range_info = {"high": high, "low": low, "label": "supplied range",
                      "start": cfg["start"], "end": cfg["end"],
                      "last_index": -1, "count": 0, "session": session}
        post = list(candles)
    else:
        range_info = session_range(session, candles, cfg["start"], cfg["end"])
        if range_info is None:
            out["failedRule"] = (
                f"session_range: no {config.PO3_SESSIONS.get(session, {}).get('label', session)} "
                f"bars between {cfg['start']} and {cfg['end']} - the candles carry no "
                "timestamps. Supply the range high and low, or use candles with times.")
            rules.append({"name": "session_range", "ok": False,
                          "saw": "no timestamped candles in the window",
                          "needed": f"bars {cfg['start']}-{cfg['end']}"})
            return out
        post = candles[range_info["last_index"] + 1:]

    out["session"] = {"label": range_info["label"], "high": range_info["high"],
                      "low": range_info["low"], "start": range_info["start"],
                      "end": range_info["end"], "tz": range_info.get("tz", "UTC")}
    rules.append({"name": "session_range", "ok": True,
                  "saw": f"{range_info['high']:.2f} / {range_info['low']:.2f}",
                  "needed": "range high / low"})
    height = range_info["high"] - range_info["low"]
    out["confluences"].append(
        f"Opening range {range_info['low']:.2f}-{range_info['high']:.2f} "
        f"({height:.2f} wide)")

    if not post:
        out["failedRule"] = "sweep: no candles after the opening range."
        rules.append({"name": "sweep", "ok": False, "saw": "0 bars after the range",
                      "needed": f"a wick within {cfg['sweep_bars']} bars"})
        return out

    found = sweep(range_info, post, cfg["sweep_bars"])
    if found is None:
        window = post[:int(cfg["sweep_bars"])]
        highest = max(bar["high"] for bar in window)
        lowest = min(bar["low"] for bar in window)
        out["phase"] = "accumulation"
        out["failedRule"] = (
            f"sweep: no wick beyond {range_info['high']:.2f} (high) or "
            f"{range_info['low']:.2f} (low) closed back inside within "
            f"{cfg['sweep_bars']} bars (highest high {highest:.2f}, "
            f"lowest low {lowest:.2f}).")
        rules.append({"name": "sweep", "ok": False,
                      "saw": f"high {highest:.2f}, low {lowest:.2f}",
                      "needed": f"beyond {range_info['high']:.2f}/{range_info['low']:.2f} "
                                f"and close back inside within {cfg['sweep_bars']} bars"})
        return out

    out["sweep"] = {"price": round(found["price"], 5), "bar": found["bar"]}
    rules.append({"name": "sweep", "ok": True,
                  "saw": f"{found['price']:.2f} on bar {found['bar']}",
                  "needed": f"wick beyond the range edge, close inside"})
    out["confluences"].append(
        f"{'High' if found['side'] == 'high' else 'Low'} swept at "
        f"{found['price']:.2f} and closed back inside the range")

    atr_value = atr(candles, cfg["atr_length"])
    disp, detail = _displacement_detail(
        found, post, range_info, atr_value, cfg["atr_multiple"])
    if disp is None:
        out["phase"] = "manipulation"
        best_index, best_close = detail["best"]
        edge = detail["edge"]
        beyond = best_close < edge if found["side"] == "high" else best_close > edge
        moved = abs(found["close"] - best_close)
        multiple = moved / detail["atr"] if detail["atr"] else 0.0
        if beyond:
            out["failedRule"] = (
                f"displacement: close {best_close:.2f} cleared {edge:.2f} but the "
                f"leg was {multiple:.2f}x ATR, under the {cfg['atr_multiple']:g}x "
                f"minimum (ATR {detail['atr']:.2f}).")
        else:
            out["failedRule"] = (
                f"displacement: no body close beyond {edge:.2f} - closest close "
                f"{best_close:.2f} (leg {moved:.2f}, ATR {detail['atr']:.2f}, "
                f"needed {cfg['atr_multiple']:g}x ATR).")
        rules.append({"name": "displacement", "ok": False,
                      "saw": f"leg {moved:.2f} ({multiple:.2f}x ATR)",
                      "needed": f"close beyond {edge:.2f} and "
                                f"{cfg['atr_multiple']:g}x ATR"})
        return out

    out["displacement"] = {"from": round(disp["from"], 5),
                           "to": round(disp["to"], 5),
                           "atrMultiple": disp["atrMultiple"]}
    rules.append({"name": "displacement", "ok": True,
                  "saw": f"{disp['atrMultiple']:g}x ATR, close {disp['to']:.2f}",
                  "needed": f"close beyond the opposite edge, "
                            f"at least {cfg['atr_multiple']:g}x ATR"})
    out["confluences"].append(
        f"Displacement {disp['from']:.2f} to {disp['to']:.2f} "
        f"({disp['atrMultiple']:g}x ATR)")

    entry_info = retracement_entry(
        found, disp, range_info, cfg["entry_mode"], cfg["entry_ratio"],
        cfg["min_entry_pips"], pip_size)
    if entry_info is None:
        out["phase"] = "manipulation"
        short = found["side"] == "high"
        if cfg["entry_mode"] == "structure":
            level = range_info["low"] if short else range_info["high"]
            basis = "structure break level"
        else:
            level = disp["from"] + cfg["entry_ratio"] * (disp["to"] - disp["from"])
            basis = f"{cfg['entry_ratio']:.0%} of the displacement leg"
        out["failedRule"] = (
            f"retracement: the {basis} entry {level:.2f} sits "
            f"{abs(found['price'] - level):.2f} from the sweep at {found['price']:.2f}, "
            f"closer than the {cfg['min_entry_pips']:g}-pip minimum "
            f"({cfg['min_entry_pips'] * pip_size:.2f} price units).")
        rules.append({"name": "retracement_entry", "ok": False,
                      "saw": f"{abs(found['price'] - level):.2f} from the sweep",
                      "needed": f"at least {cfg['min_entry_pips']:g} pips"})
        return out

    short = entry_info["direction"] == "short"
    entry = entry_info["entry"]
    after = post[disp["index"] + 1:]
    # A short waits for price to rise back to the entry; a long for it to fall.
    touched = any((bar["high"] >= entry) if short else (bar["low"] <= entry)
                  for bar in after)
    if not touched:
        closest = (max(bar["high"] for bar in after) if after else None) if short else (
            min(bar["low"] for bar in after) if after else None)
        out["phase"] = "manipulation"
        out["failedRule"] = (
            f"retracement: price has not returned to the {entry_info['basis']} entry "
            f"{entry:.2f} - closest {'high' if short else 'low'} "
            f"{closest:.2f}." if after else
            f"retracement: no bars after displacement to reach the entry {entry:.2f}.")
        rules.append({"name": "retracement_entry", "ok": False,
                      "saw": f"closest {'high' if short else 'low'} "
                             f"{closest:.2f}" if after else "no bars after displacement",
                      "needed": f"price to reach {entry:.2f}"})
        return out

    stop_info = invalidation(found, cfg["stop_buffer_pips"], pip_size)
    target_info = target(entry, stop_info["stop"], cfg["target_r"],
                         liquidity=liquidity, direction=entry_info["direction"])
    risk = abs(entry - stop_info["stop"])
    rr = abs(target_info["target"] - entry) / risk if risk else 0.0

    out["phase"] = "distribution"
    out["setup"] = {
        "direction": entry_info["direction"],
        "entry": round(entry, 5),
        "stop": round(stop_info["stop"], 5),
        "target": round(target_info["target"], 5),
        "rr": round(rr, 2),
    }
    rules.append({"name": "retracement_entry", "ok": True,
                  "saw": f"entry {entry:.2f} reached", "needed": "price at the entry"})
    rules.append({"name": "invalidation", "ok": True,
                  "saw": f"stop {stop_info['stop']:.2f}",
                  "needed": f"beyond the {found['price']:.2f} sweep"})
    rules.append({"name": "target", "ok": True,
                  "saw": f"{target_info['target']:.2f} ({rr:.2f}R)",
                  "needed": f"{cfg['target_r']:g}R or the nearer pool"})

    contract = config.PO3_CONTRACTS.get(
        str(cfg.get("symbol") or "").upper(), config.PO3_DEFAULT_CONTRACT)
    out["sizing"] = risk_size(cfg["account"], cfg["risk_pct"], risk, contract)
    out["confluences"].append(f"Entry at the {entry_info['basis']} ({entry:.2f})")
    out["confluences"].append(stop_info["basis"])
    out["confluences"].append(f"Target {target_info['target']:.2f} - {target_info['basis']}")
    return out


# The request named the rules in camelCase; keep those names as the public API.
sessionRange = session_range
retracementEntry = retracement_entry
riskSize = risk_size
