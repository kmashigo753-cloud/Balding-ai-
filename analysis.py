"""Pure ICT/SMC price-action analysis engine. No technical indicators."""


def detect_swings(candles, strength=None):
    """Swing highs/lows with strict comparisons, plateau dedup, cap 50."""
    n = len(candles)
    if strength is None:
        # A short screenshot cannot afford strength 5: scale the pivot width with
        # the candles actually read, otherwise a 90-candle chart has no swings.
        strength = max(2, min(5, n // 20))
    swings = []
    for i in range(strength, n - strength):
        h = candles[i]["high"]
        l = candles[i]["low"]
        left = candles[i - strength:i]
        right = candles[i + 1:i + 1 + strength]
        if all(h > c["high"] for c in left) and all(h > c["high"] for c in right):
            swings.append({"index": i, "type": "high", "price": h})
        if all(l < c["low"] for c in left) and all(l < c["low"] for c in right):
            swings.append({"index": i, "type": "low", "price": l})

    swings.sort(key=lambda s: s["index"])
    deduped = []
    for s in swings:
        if deduped and deduped[-1]["type"] == s["type"] and deduped[-1]["price"] == s["price"]:
            continue
        deduped.append(s)
    return deduped[-50:]


def detect_structure(candles, swings, avg=0.0, min_disp=0.45):
    """Track trend and BOS/CHoCH events. Returns (trend, events).

    A break only counts with displacement: an impulsive body, or a close that
    clears the level by a quarter of the average candle range. That keeps a
    one-tick poke through a swing from being read as a market structure shift.
    """
    swing_highs = [s for s in swings if s["type"] == "high"]
    swing_lows = [s for s in swings if s["type"] == "low"]
    trend = "undefined"
    events = []

    for i, c in enumerate(candles):
        rng = c["high"] - c["low"]
        body = abs(c["close"] - c["open"])
        impulsive = rng > 0 and body / rng >= min_disp
        last_sh = next((s for s in reversed(swing_highs) if s["index"] < i - 1), None)
        last_sl = next((s for s in reversed(swing_lows) if s["index"] < i - 1), None)

        if last_sh and c["close"] > last_sh["price"] and (
                impulsive or c["close"] - last_sh["price"] >= 0.25 * avg):
            kind = "BOS" if trend == "bullish" else "CHoCH"
            events.append({"index": i, "type": kind, "direction": "bullish",
                           "level": last_sh["price"]})
            trend = "bullish"
            swing_highs = [s for s in swing_highs if s["index"] != last_sh["index"]]

        if last_sl and c["close"] < last_sl["price"] and (
                impulsive or last_sl["price"] - c["close"] >= 0.25 * avg):
            kind = "BOS" if trend == "bearish" else "CHoCH"
            events.append({"index": i, "type": kind, "direction": "bearish",
                           "level": last_sl["price"]})
            trend = "bearish"
            swing_lows = [s for s in swing_lows if s["index"] != last_sl["index"]]

    return trend, events


def avg_range(candles, lookback=20):
    recent = candles[-lookback:]
    if not recent:
        return 0.0
    return sum(c["high"] - c["low"] for c in recent) / len(recent)


def detect_order_blocks(candles, direction, disp_ratio=0.6):
    """Unmitigated OBs in the given direction."""
    blocks = []
    n = len(candles)
    for i in range(n - 1):
        imp = candles[i + 1]
        rng = imp["high"] - imp["low"]
        if rng <= 0:
            continue
        body = abs(imp["close"] - imp["open"])
        displacement = body / rng >= disp_ratio
        if direction == "bullish":
            close_in_zone = (imp["close"] - imp["low"]) / rng >= 0.75
            if displacement and close_in_zone and candles[i]["close"] < candles[i]["open"]:
                top = candles[i]["open"]
                bottom = candles[i]["low"]
                # unmitigated: no later close below bottom
                if all(c["close"] >= bottom for c in candles[i + 2:]):
                    blocks.append({"index": i, "top": top, "bottom": bottom,
                                   "kind": "bullish"})
        else:
            close_in_zone = (imp["high"] - imp["close"]) / rng >= 0.75
            if displacement and close_in_zone and candles[i]["close"] > candles[i]["open"]:
                top = candles[i]["high"]
                bottom = candles[i]["open"]
                if all(c["close"] <= top for c in candles[i + 2:]):
                    blocks.append({"index": i, "top": top, "bottom": bottom,
                                   "kind": "bearish"})
    return blocks


def detect_fvgs(candles, direction):
    """Fair value gaps. Minimum gap 0.1 x average range of last 20 candles."""
    min_gap = 0.1 * avg_range(candles)
    gaps = []
    for i in range(1, len(candles) - 1):
        prev, nxt = candles[i - 1], candles[i + 1]
        if direction == "bullish" and prev["high"] < nxt["low"]:
            gap = nxt["low"] - prev["high"]
            if gap >= min_gap:
                if all(c["low"] > prev["high"] for c in candles[i + 2:]):
                    gaps.append({"index": i, "top": nxt["low"], "bottom": prev["high"],
                                 "kind": "bullish"})
        elif direction == "bearish" and prev["low"] > nxt["high"]:
            gap = prev["low"] - nxt["high"]
            if gap >= min_gap:
                if all(c["high"] < prev["low"] for c in candles[i + 2:]):
                    gaps.append({"index": i, "top": prev["low"], "bottom": nxt["high"],
                                 "kind": "bearish"})
    return gaps


def detect_liquidity(candles, avg=0.0):
    """Equal highs/lows (buy/sell-side liquidity) and sweeps of them.

    Equal is measured in price, not in percent: on gold a 0.05% band is under two
    points, so swing highs that a desk would call equal never clustered.
    """
    if not candles:
        return {"buy_side": [], "sell_side": [], "sweeps": []}
    tol = max(candles[-1]["close"] * 0.0005, 0.08 * avg, 1e-9)

    highs = {}
    lows = {}
    for c in candles:
        key_h = round(c["high"], 2)
        key_l = round(c["low"], 2)
        highs[key_h] = highs.get(key_h, 0) + 1
        lows[key_l] = lows.get(key_l, 0) + 1

    def cluster(values):
        vals = sorted(values)
        groups = []
        for v in vals:
            if groups and v - groups[-1][-1] <= tol:
                groups[-1].append(v)
            else:
                groups.append([v])
        return [round(sum(g) / len(g), 2) for g in groups]

    buy_side = cluster([v for v, n in highs.items() if n >= 2])
    sell_side = cluster([v for v, n in lows.items() if n >= 2])

    sweeps = []
    tail = candles[-3:]
    for level in buy_side:
        if any(c["high"] > level and c["close"] < level for c in tail):
            sweeps.append({"level": level, "side": "buy_side"})
    for level in sell_side:
        if any(c["low"] < level and c["close"] > level for c in tail):
            sweeps.append({"level": level, "side": "sell_side"})
    return {"buy_side": buy_side, "sell_side": sell_side, "sweeps": sweeps}


def premium_discount(swings):
    swing_highs = [s["price"] for s in swings if s["type"] == "high"]
    swing_lows = [s["price"] for s in swings if s["type"] == "low"]
    if not swing_highs or not swing_lows:
        return None
    hi = max(swing_highs)
    lo = min(swing_lows)
    mid = (hi + lo) / 2
    return {"high": hi, "low": lo, "equilibrium": mid}


def dealing_range(candles, swings, lookback=30):
    """The range price is trading in now, not the extremes of the whole screenshot."""
    recent = [s for s in swings if s["index"] >= len(candles) - lookback]
    highs = [s["price"] for s in recent if s["type"] == "high"]
    lows = [s["price"] for s in recent if s["type"] == "low"]
    if not highs or not lows:
        return premium_discount(swings)
    hi, lo = max(highs), min(lows)
    if hi <= lo:
        return premium_discount(swings)
    return {"high": hi, "low": lo, "equilibrium": (hi + lo) / 2.0}


def zone_of(price, pd):
    if pd is None or price is None:
        return None
    if price >= pd["equilibrium"]:
        return "premium"
    return "discount"


MODELS = ("smc", "ict")
MODEL_LABELS = {"smc": "SMC", "ict": "ICT"}


def normalize_model(model):
    """Only the two price-action models exist; anything else falls back to SMC."""
    model = str(model or "smc").strip().lower()
    return model if model in MODELS else "smc"


def analyze(candles, model=None, target_r=None):
    """Full price-action analysis with the chosen model. Returns result dict.

    target_r caps the take profit at that multiple of the stop distance (0.6 =
    risk 1 to make 0.6); None keeps the structural target.
    """
    model = normalize_model(model)
    result = {
        "signal": "NO TRADE",
        "entry": None, "stop_loss": None, "take_profit": None,
        "rr_ratio": None, "confidence": 0, "grade": None,
        "reasoning": [], "short_summary": "",
        "swings": [], "structure_events": [], "order_blocks": [],
        "fvgs": [], "liquidity": None, "trend": "undefined",
        "model": model, "components": [], "target_r": target_r,
    }
    if not candles or len(candles) < 10:
        result["reasoning"] = ["Fewer than 10 candles detected — structure unclear."]
        return result

    avg_rng = avg_range(candles)
    if avg_rng <= 0:
        result["reasoning"] = ["Candles have no range — a flat chart has nothing to trade."]
        return result
    swings = detect_swings(candles)
    trend, events = detect_structure(candles, swings, avg_rng)
    pd_zone = dealing_range(candles, swings)
    liquidity = detect_liquidity(candles, avg_rng)

    result["swings"] = swings
    result["structure_events"] = events
    result["liquidity"] = liquidity
    result["trend"] = trend

    last = candles[-1]
    price_ref = last["close"]
    avg = avg_rng or max(last["high"] - last["low"], 1e-9)

    recent_events = [e for e in events if e["index"] >= len(candles) - 30] or events[-3:]
    if recent_events:
        ev = recent_events[-1]
        direction = ev["direction"]
        basis = f"{ev['type']} {direction} confirmed at {ev['level']:.2f}."
    elif trend in ("bullish", "bearish"):
        direction = trend
        basis = f"Structure still {trend}, no fresh break — trading with the trend."
    else:
        direction = "bullish" if price_ref >= last["open"] else "bearish"
        basis = ("No clean break in the recent candles — leaning "
                 f"{'bullish' if direction == 'bullish' else 'bearish'} with the last candle.")

    bullish = direction == "bullish"
    blocks = detect_order_blocks(candles, direction)
    fvgs = detect_fvgs(candles, direction)
    opposing_blocks = detect_order_blocks(candles, "bearish" if bullish else "bullish")
    opposing_fvgs = detect_fvgs(candles, "bearish" if bullish else "bullish")

    wanted = "sell_side" if bullish else "buy_side"
    sweep = next((s for s in liquidity["sweeps"] if s["side"] == wanted), None)
    zone = zone_of(price_ref, pd_zone)
    aligned = zone == ("discount" if bullish else "premium")

    # Targets stay inside the visible dealing range: a level off the top or
    # bottom of the chart is not a target anyone can take.
    if pd_zone:
        lo_edge, hi_edge = pd_zone["low"], pd_zone["high"]
    else:
        lo_edge = min(c["low"] for c in candles)
        hi_edge = max(c["high"] for c in candles)

    if model == "ict":
        result.update(_plan_ict({
            "candles": candles, "bullish": bullish, "price_ref": price_ref,
            "avg": avg, "swings": swings, "pd_zone": pd_zone,
            "liquidity": liquidity, "blocks": blocks, "fvgs": fvgs,
            "opposing_blocks": opposing_blocks, "opposing_fvgs": opposing_fvgs,
            "sweep": sweep, "zone": zone, "aligned": aligned,
            "recent_events": recent_events, "lo_edge": lo_edge, "hi_edge": hi_edge,
            "basis": basis, "target_r": target_r,
        }))
        return result

    # Every candidate carries the edge that invalidates it — the far side of the
    # zone, above the entry for a short and below it for a long — so the stop
    # follows the structure rather than the nearest wick.
    candidates = [((b["top"] + b["bottom"]) / 2.0, "order block",
                   b["bottom"] if bullish else b["top"]) for b in blocks]
    candidates += [((f["top"] + f["bottom"]) / 2.0, "FVG",
                    f["bottom"] if bullish else f["top"]) for f in fvgs]
    if bullish:
        candidates += [(s["price"], "swing low", s["price"])
                       for s in swings if s["type"] == "low"]
    else:
        candidates += [(s["price"], "swing high", s["price"])
                       for s in swings if s["type"] == "high"]
    if pd_zone:
        # A mid-range entry has no zone under it: the stop belongs to the swing
        # that protects the leg, not to the far side of the whole dealing range.
        candidates.append((pd_zone["equilibrium"], None, None))

    # A retracement up to 2.5 average candles away is still a level worth
    # waiting for, nearest first; price beyond that has left the structure behind.
    if bullish:
        near = sorted([c for c in candidates if price_ref - 2.5 * avg <= c[0] < price_ref],
                      key=lambda c: price_ref - c[0])
    else:
        near = sorted([c for c in candidates if price_ref < c[0] <= price_ref + 2.5 * avg],
                      key=lambda c: c[0] - price_ref)

    # The protected swing is the most recent high (short) / low (long) behind the
    # entry: older ones have already been taken out, so they cannot invalidate it.
    if bullish:
        history = sorted([s for s in swings if s["type"] == "low"],
                         key=lambda s: s["index"])
    else:
        history = sorted([s for s in swings if s["type"] == "high"],
                         key=lambda s: s["index"])
    swing_name = "swing low" if bullish else "swing high"
    buffer = 0.2 * avg
    floor = 0.75 * avg  # never put a stop inside one candle's own noise

    def stop_plan(entry_price, protect, basis):
        swing = None
        for s in reversed(history):
            past = s["price"] < entry_price - 0.3 * avg if bullish else \
                s["price"] > entry_price + 0.3 * avg
            if past:
                swing = s["price"]
                break
        if swing is not None and abs(swing - entry_price) > 3 * avg:
            swing = None  # stale structure at the far end of the chart
        if protect is None:
            ref = swing if swing is not None else (
                entry_price - 1.2 * avg if bullish else entry_price + 1.2 * avg)
            basis = swing_name if swing is not None else "1.2x range fallback"
        else:
            ref = protect
            if swing is not None:
                wider = min(ref, swing) if bullish else max(ref, swing)
                if wider != ref:
                    ref = wider
                    basis = f"{basis} and the {swing_name}"
        stop = ref - buffer if bullish else ref + buffer
        if abs(entry_price - stop) < floor:
            stop = entry_price - floor if bullish else entry_price + floor
        return stop, basis

    def structural_targets(entry_price):
        return _target_candidates(entry_price, bullish, liquidity, swings,
                                  opposing_blocks, opposing_fvgs,
                                  lo_edge, hi_edge)

    # Take profit is the structure price has to reach next — a liquidity pool, a
    # swing, an unmitigated opposing zone or the range extreme — and the nearest
    # one at least 1R away, so a plan is never risked for less than it returns.
    # Where the nearest entry cannot reach one, the next level back in the
    # pullback is tried, since that is where the trade works.
    min_rr = 1.0
    plan = None
    for cand_entry, cand_basis, cand_protect in near:
        cand_sl, cand_sl_basis = stop_plan(cand_entry, cand_protect, cand_basis)
        cand_risk = abs(cand_entry - cand_sl) or avg
        target = next((t for t in structural_targets(cand_entry)
                       if abs(t[0] - cand_entry) >= min_rr * cand_risk), None)
        if target:
            plan = (cand_entry, cand_sl, cand_sl_basis, cand_risk, target, False)
            break

    if plan is None:
        cand_entry, cand_basis, cand_protect = near[0] if near else (price_ref, None, None)
        cand_sl, cand_sl_basis = stop_plan(cand_entry, cand_protect, cand_basis)
        cand_risk = abs(cand_entry - cand_sl) or avg
        plan = (cand_entry, cand_sl, cand_sl_basis, cand_risk, None, True)

    entry, sl, sl_basis, risk, target, projected = plan
    if projected:
        # No structural level at least 1R ahead: aim at the far range edge when it
        # is still ahead of entry, otherwise keep the measured 2R projection.
        edge = hi_edge if bullish else lo_edge
        gap = (edge - entry) if bullish else (entry - edge)
        if gap >= min_rr * risk:
            tp, tp_kind = edge, "range extreme"
        else:
            tp = entry + 2 * risk if bullish else entry - 2 * risk
            tp_kind = "2R projection"
    else:
        tp, tp_kind = target
    if target_r:
        tp = entry + target_r * risk if bullish else entry - target_r * risk
        tp_kind = f"{target_r:g}R target"
    rr = round(abs(tp - entry) / risk, 2)

    confluences = [
        bool(recent_events) and recent_events[-1]["type"] == "BOS",   # fresh break
        bool(blocks),                                                 # unmitigated OB
        bool(fvgs),                                                   # unfilled FVG
        bool(sweep),                                                  # liquidity grabbed
        aligned,                                                      # discount / premium
    ]
    component_names = ["fresh BOS", "order block", "FVG", "liquidity sweep",
                       "discount entry" if bullish else "premium entry"]
    hits = sum(1 for c in confluences if c)
    grade = ("A+" if hits >= 5 else "A" if hits == 4 else "B" if hits >= 2 else "C")

    score = 40
    if confluences[0]:
        score += 15
    elif recent_events:
        score += 10
    if confluences[1]:
        score += 12
    if confluences[2]:
        score += 8
    if confluences[3]:
        score += 8
    if confluences[4]:
        score += 7
    score = max(45, min(score, 95))

    reasoning = [basis, f"Setup grade {grade} ({hits}/5 confluence checks)."]
    if pd_zone:
        where = ("at market — no pullback left to wait for"
                 if abs(entry - price_ref) < 1e-9 else f"on the pullback at {entry:.2f}")
        reasoning.append(
            f"Price {price_ref:.2f} is in the {zone} of the dealing range "
            f"{pd_zone['low']:.2f} – {pd_zone['high']:.2f} "
            f"(equilibrium {pd_zone['equilibrium']:.2f}); entry {where}.")
    if blocks:
        reasoning.append(
            f"Unmitigated {'bullish' if bullish else 'bearish'} order block "
            f"{blocks[-1]['bottom']:.2f} – {blocks[-1]['top']:.2f}.")
    if fvgs:
        reasoning.append(
            f"{'Bullish' if bullish else 'Bearish'} FVG "
            f"{fvgs[-1]['bottom']:.2f} – {fvgs[-1]['top']:.2f} unfilled.")
    if sweep:
        reasoning.append(
            f"{sweep['side'].replace('_', ' ').title()} liquidity swept at {sweep['level']:.2f}.")
    if projected:
        reasoning.append(
            f"No structure at least 1R away — target is the {tp_kind} at {tp:.2f} ({rr}R).")
    else:
        reasoning.append(f"Target is the next {tp_kind} at {tp:.2f} ({rr}R away).")
    reasoning.append(f"Stop sits beyond the {sl_basis} with a 0.2x range buffer.")
    reasoning.append(f"Risk-reward {rr} with stop at {sl:.2f} and target {tp:.2f}.")

    result.update({
        "signal": "BUY" if bullish else "SELL",
        "entry": round(entry, 2), "stop_loss": round(sl, 2),
        "take_profit": round(tp, 2), "rr_ratio": rr,
        "confidence": score, "grade": grade,
        "reasoning": reasoning,
        "short_summary": (
            f"{grade} {'buy' if bullish else 'sell'} at {entry:.2f}, "
            f"stop {sl:.2f}, target {tp:.2f} (RR {rr})."),
        "order_blocks": blocks + opposing_blocks,
        "fvgs": fvgs + opposing_fvgs,
        "components": [name for name, hit in zip(component_names, confluences) if hit],
    })
    return result


# ---- ICT model -------------------------------------------------------------
# Same structure as SMC, stricter order: liquidity swept against the bias, a
# displacement leg, then a retracement into the 62-79% OTE where a PD array
# (order block or FVG) sits. Stops go beyond the leg's origin, targets to the
# next draw on liquidity.

ICT_KILL_ZONES = ((7, 10, "London open"), (12, 15, "New York AM"),
                  (17, 20, "New York PM"))


def _target_candidates(entry_price, bullish, liquidity, swings,
                       opposing_blocks, opposing_fvgs, lo_edge, hi_edge):
    """Structural levels price must reach next, nearest first, inside the range."""
    if bullish:
        out = [(p, "buy-side liquidity") for p in liquidity["buy_side"]
               if entry_price < p <= hi_edge]
        out += [(s["price"], "swing high") for s in swings
                if s["type"] == "high" and entry_price < s["price"] <= hi_edge]
        out += [(b["bottom"], "supply order block") for b in opposing_blocks
                if entry_price < b["bottom"] <= hi_edge]
        out += [(f["bottom"], "supply FVG") for f in opposing_fvgs
                if entry_price < f["bottom"] <= hi_edge]
        if entry_price < hi_edge:
            out.append((hi_edge, "range high"))
    else:
        out = [(p, "sell-side liquidity") for p in liquidity["sell_side"]
               if lo_edge <= p < entry_price]
        out += [(s["price"], "swing low") for s in swings
                if s["type"] == "low" and lo_edge <= s["price"] < entry_price]
        out += [(b["top"], "demand order block") for b in opposing_blocks
                if lo_edge <= b["top"] < entry_price]
        out += [(f["top"], "demand FVG") for f in opposing_fvgs
                if lo_edge <= f["top"] < entry_price]
        if lo_edge < entry_price:
            out.append((lo_edge, "range low"))
    out.sort(key=lambda t: abs(t[0] - entry_price))
    return out


def _kill_zone(candles):
    """ICT session of the latest candle, when the data carries a timestamp."""
    when = candles[-1].get("time") or candles[-1].get("datetime")
    if when is None:
        return None
    try:
        hour = when.hour if hasattr(when, "hour") else int(str(when)[11:13])
    except (TypeError, ValueError):
        return None
    return next((name for start, end, name in ICT_KILL_ZONES
                 if start <= hour < end), None)


def plan_smc(candles):
    """SMC plan: nearest order block / FVG / swing in the pullback."""
    return analyze(candles, "smc")


def plan_ict(candles):
    """ICT plan: sweep -> displacement -> OTE entry -> draw on liquidity."""
    return analyze(candles, "ict")


def _plan_ict(ctx):
    candles, bullish = ctx["candles"], ctx["bullish"]
    price_ref, avg = ctx["price_ref"], ctx["avg"]
    swings, pd_zone = ctx["swings"], ctx["pd_zone"]
    liquidity, blocks, fvgs = ctx["liquidity"], ctx["blocks"], ctx["fvgs"]
    opposing_blocks, opposing_fvgs = ctx["opposing_blocks"], ctx["opposing_fvgs"]
    sweep, zone, aligned = ctx["sweep"], ctx["zone"], ctx["aligned"]
    recent_events, basis = ctx["recent_events"], ctx["basis"]
    lo_edge, hi_edge = ctx["lo_edge"], ctx["hi_edge"]

    def no_trade(why):
        return {
            "signal": "NO TRADE", "entry": None, "stop_loss": None,
            "take_profit": None, "rr_ratio": None, "confidence": 0,
            "grade": None, "reasoning": [basis] + why, "short_summary": "",
            "order_blocks": blocks + opposing_blocks,
            "fvgs": fvgs + opposing_fvgs, "components": [],
        }

    # The leg is defined by the break that started it: no displacement, no trade.
    event = next((e for e in reversed(recent_events)
                  if e["direction"] == ("bullish" if bullish else "bearish")), None)
    if event is None:
        return no_trade(["No displacement break in the last 30 candles — "
                         "there is no leg to measure an OTE from."])
    origin = next((s for s in reversed(swings)
                   if s["index"] < event["index"]
                   and s["type"] == ("low" if bullish else "high")), None)
    if origin is None:
        return no_trade(["The break has no swing of origin on this chart, "
                         "so the leg cannot be measured."])
    after = candles[event["index"]:]
    extreme = max(c["high"] for c in after) if bullish else min(c["low"] for c in after)
    leg = (extreme - origin["price"]) if bullish else (origin["price"] - extreme)
    if leg <= 0:
        return no_trade(["The break did not displace price — the leg has no length."])

    # OTE: the 62% to 79% retracement of the leg.
    if bullish:
        band_low, band_high = extreme - 0.79 * leg, extreme - 0.62 * leg
    else:
        band_low, band_high = extreme + 0.62 * leg, extreme + 0.79 * leg
    if (price_ref < band_low) if bullish else (price_ref > band_high):
        return no_trade([
            f"Price {price_ref:.2f} retraced past the 79% level "
            f"({band_low:.2f}-{band_high:.2f}) — the leg is invalidated."])

    # The PD array inside the band sets the entry; otherwise the 70.5% midpoint.
    arrays = [((b["bottom"], b["top"]), "order block") for b in blocks]
    arrays += [((f["bottom"], f["top"]), "FVG") for f in fvgs]
    best = None
    for (zlow, zhigh), kind in arrays:
        top, bottom = min(zhigh, band_high), max(zlow, band_low)
        if top > bottom:  # the array must overlap the OTE band
            depth = (top + bottom) / 2.0
            if best is None or abs(depth - price_ref) < abs(best[0] - price_ref):
                best = (depth, kind)
    entry_kind = "OTE midpoint"
    if band_low <= price_ref <= band_high:
        entry, entry_kind = price_ref, "market inside the OTE"
    elif best is not None:
        entry, entry_kind = best[0], best[1] + " inside the OTE"
    else:
        entry = (band_low + band_high) / 2.0

    stop_basis = f"leg origin at {origin['price']:.2f}"
    buffer = 0.2 * avg
    stop = origin["price"] - buffer if bullish else origin["price"] + buffer
    floor = 0.75 * avg
    if abs(entry - stop) < floor:
        stop = entry - floor if bullish else entry + floor
        stop_basis = f"leg origin at {origin['price']:.2f}, widened to one range"
    risk = abs(entry - stop) or avg

    target = next((t for t in _target_candidates(
        entry, bullish, liquidity, swings, opposing_blocks, opposing_fvgs,
        lo_edge, hi_edge) if abs(t[0] - entry) >= risk), None)
    target_r = ctx["target_r"]
    if target_r:
        tp = entry + target_r * risk if bullish else entry - target_r * risk
        tp_kind = f"{target_r:g}R target"
    elif target is None:
        return no_trade([
            f"The OTE entry at {entry:.2f} has no liquidity or structure at "
            "least 1R away — there is nothing to draw on."])
    else:
        tp, tp_kind = target
    rr = round(abs(tp - entry) / risk, 2)
    kz = _kill_zone(candles)

    checks = [bool(sweep), best is not None, aligned, pd_zone is not None]
    hits = sum(1 for c in checks if c)
    grade = ("A+" if hits == 4 else "A" if hits == 3 else "B" if hits >= 2 else "C")
    confidence = max(45, min(95, 40 + 12 * hits + (8 if kz else 0)))

    parts = [f"displacement leg {origin['price']:.2f} to {extreme:.2f}",
             f"OTE {band_low:.2f}-{band_high:.2f}",
             entry_kind if entry_kind != "OTE midpoint" else "OTE midpoint entry"]
    if sweep:
        parts.insert(0, f"{sweep['side'].replace('_', '-')} swept at "
                        f"{sweep['level']:.2f}")
        if aligned:
            parts.append(f"{zone} entry")
    if pd_zone:
        parts.append("dealing range")

    reasoning = [
        basis,
        "ICT sequence: " + ("liquidity swept, " if sweep else "")
        + f"displacement through {event['level']:.2f}, "
        f"retracement into the OTE.",
    ]
    if pd_zone:
        reasoning.append(
            f"Dealing range {pd_zone['low']:.2f}-{pd_zone['high']:.2f}, "
            f"price in the {zone or 'middle'}.")
    reasoning.append(f"{len(blocks)} unmitigated order block(s) and "
                     f"{len(fvgs)} unfilled FVG(s) in the trade direction."
                     if blocks or fvgs else
                     "No unmitigated order block or FVG in the trade direction.")
    reasoning.append(f"Entry is the {entry_kind} at {entry:.2f} "
                     f"({abs(entry - extreme) / leg * 100:.0f}% retracement).")
    reasoning.append(f"Stop sits beyond the {stop_basis} with a 0.2x range buffer.")
    reasoning.append(
        f"Target is set at {tp:.2f}, {rr}R from entry (the scanner's fixed target)."
        if target_r else
        f"Target is the next {tp_kind} at {tp:.2f} ({rr}R away) — "
        "the ICT draw on liquidity.")
    reasoning.append(f"Kill zone: {kz}." if kz else
                     "Kill zone not checked: the chart carries no candle times.")
    reasoning.append(f"Setup grade {grade} ({hits}/4 ICT checks).")

    return {
        "signal": "BUY" if bullish else "SELL",
        "entry": round(entry, 2), "stop_loss": round(stop, 2),
        "take_profit": round(tp, 2), "rr_ratio": rr,
        "confidence": confidence, "grade": grade,
        "reasoning": reasoning,
        "short_summary": (
            f"{grade} ICT {'buy' if bullish else 'sell'} at {entry:.2f}, "
            f"stop {stop:.2f}, target {tp:.2f} (RR {rr})."),
        "order_blocks": blocks + opposing_blocks,
        "fvgs": fvgs + opposing_fvgs,
        "components": parts,
    }
