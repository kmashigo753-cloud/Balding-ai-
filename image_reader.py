"""Screenshot reading: OCR the price scale, detect candles from pixels."""
import os
import re

import numpy as np
import cv2
from PIL import Image, ImageEnhance

try:
    import pytesseract
    _TESSERACT = True
except Exception:
    _TESSERACT = False


# Mirrors config.MARKETS so the header reader can run without importing the app.
DEFAULT_SYMBOLS = [
    "EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "GBPJPY", "EURJPY",
    "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "EURGBP", "CADJPY",
    "US30", "NAS100", "SPX500", "BTCUSD", "ETHUSD", "CRUDE OIL",
]

# What brokers print instead of the pair name (MT5 labels gold "GOLD", indices
# "US100" and so on), mapped onto the market list above.
SYMBOL_ALIASES = {
    "GOLD": "XAUUSD", "XAU": "XAUUSD", "SILVER": "XAGUSD",
    "BITCOIN": "BTCUSD", "BTC": "BTCUSD",
    "ETHEREUM": "ETHUSD", "ETH": "ETHUSD",
    "US100": "NAS100", "NASDAQ": "NAS100",
    "US500": "SPX500", "SPX": "SPX500",
    "CRUDE": "CRUDE OIL", "OIL": "CRUDE OIL",
}


def _is_bullish_px(r, g, b):
    return g > 110 and g > r + 30 and g > b - 40 and not (r > 150 and g > 150 and b > 150)


def _is_bearish_px(r, g, b):
    return r > 110 and r > g + 30 and not (r > 150 and g > 150 and b > 150)


def _is_textish_px(r, g, b):
    # Bright pixels that aren't clearly candle-coloured: price-scale text.
    bright = (int(r) + int(g) + int(b)) / 3 > 120
    return bright and not _is_bullish_px(r, g, b) and not _is_bearish_px(r, g, b)


def _ocr_price_points(crop):
    """OCR one strip of the image; return (y_pixel, price) pairs with confident digits."""
    os.environ["OMP_THREAD_LIMIT"] = "1"
    try:
        data = pytesseract.image_to_data(
            crop, config="--psm 6 -c tessedit_char_whitelist=0123456789.,",
            output_type=pytesseract.Output.DICT, timeout=30,
        )
    except Exception:
        return []
    points = []
    for i, txt in enumerate(data.get("text", [])):
        txt = txt.strip().replace(",", "").rstrip(".")
        if not txt or int(data["conf"][i]) < 40:
            continue
        try:
            price = float(txt)
        except ValueError:
            continue
        if price <= 0:
            continue
        y = data["top"][i] + data["height"][i] / 2
        points.append((y, price))
    points.sort(key=lambda p: p[0])
    cleaned = [points[0]] if points else []
    for y, price in points[1:]:
        if price != cleaned[-1][1]:
            cleaned.append((y, price))
    return cleaned


def read_price_scale_ocr(img):
    """OCR the price scale; return list of (y_pixel, price) or None.

    Right edge first; a chart cropped on the right often carries its scale on the
    left instead, so that strip is tried too before giving up.
    """
    if not _TESSERACT:
        return None
    w, h = img.size
    # Tesseract spawns OpenMP threads that fight each other on a small phone-class
    # server: one thread is 30x faster here with identical accuracy.
    os.environ["OMP_THREAD_LIMIT"] = "1"
    for left, right in ((0.78, 1.0), (0.0, 0.22)):
        points = _ocr_price_points(img.crop((int(w * left), 0, int(w * right), h)))
        if len(points) >= 2:
            return points
    return None


def read_chart_header(img, symbols=None):
    """Read the ticker and timeframe printed on the chart (header or legend).

    The header is small type, so the strip is upscaled before OCR and matched
    against the known market list rather than parsed digit by digit.
    """
    if not _TESSERACT:
        return {"symbol": None, "timeframe": None}
    w, h = img.size
    strip = img.crop((0, 0, w, max(1, int(h * 0.2))))
    strip = strip.resize((strip.width * 2, strip.height * 2))
    try:
        text = pytesseract.image_to_string(strip, config="--psm 6", timeout=30)
    except Exception:
        return {"symbol": None, "timeframe": None}
    compact = re.sub(r"[^A-Z0-9]", "", text.upper())
    symbol = None
    for name in sorted(symbols or DEFAULT_SYMBOLS, key=len, reverse=True):
        key = re.sub(r"[^A-Z0-9]", "", name.upper())
        if key and key in compact:
            symbol = name
            break
    if symbol is None:
        known = symbols or DEFAULT_SYMBOLS
        for word in re.findall(r"\b[A-Z]{3,}\b", text.upper()):
            alias = SYMBOL_ALIASES.get(word)
            if alias and alias in known:
                symbol = alias
                break
    timeframe = None
    for unit, n in re.findall(r"(?<![A-Z0-9])([MHDW])\s?(\d{1,2})(?![0-9])", text.upper()):
        if not 1 <= int(n) <= 60:
            continue
        if unit == "H":
            timeframe = f"{int(n)}H"
        elif unit == "D":
            timeframe = f"{int(n)}D"
        elif unit == "W":
            timeframe = f"{int(n)}W"
        else:
            timeframe = f"{int(n)}M"
        break
    return {"symbol": symbol, "timeframe": timeframe}


def _deskew(img):
    """Straighten a photographed chart; returns (image, tilt_degrees).

    Grid lines and candle wicks are strong verticals: their median tilt is the
    camera roll. Tilts under a degree are ignored, and nothing over 12 degrees is
    trusted as a chart.
    """
    gray = np.asarray(img.convert("L"), dtype=np.uint8)
    h, w = gray.shape
    shrink = 900.0 / max(h, w)
    small = cv2.resize(gray, None, fx=shrink, fy=shrink) if shrink < 1 else gray
    edges = cv2.Canny(small, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=60,
                            minLineLength=int(small.shape[0] * 0.2), maxLineGap=8)
    if lines is None:
        return img, 0.0
    angles = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        dx, dy = x2 - x1, y2 - y1
        if abs(dy) < abs(dx) * 3:
            continue  # near-horizontal: grid rows and axis ticks, not the vertical grid
        angles.append(float(np.degrees(np.arctan2(dx, dy))))
    if len(angles) < 2:
        return img, 0.0
    tilt = float(np.median(angles))
    if not (0.7 <= abs(tilt) <= 12):
        return img, 0.0
    return img.rotate(-tilt, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0)), tilt


def infer_scale_from_image(img, candles):
    """Fallback: build a synthetic price scale from detected candle pixels."""
    if not candles:
        return None
    highs = [c["high_px"] for c in candles]
    lows = [c["low_px"] for c in candles]
    top, bottom = min(highs), max(lows)
    span = bottom - top
    if span <= 0:
        return None
    mid = (top + bottom) / 2
    # Assume the visible range is roughly 1% of price around an arbitrary base of 100.
    base = 100.0
    price_span = base * 0.01
    scale = price_span / span
    return [(top, base + (mid - top) * scale), (bottom, base - (bottom - mid) * scale)]


class PixelScale:
    """Linear interpolation pixel Y -> price."""

    def __init__(self, points):
        self.points = sorted(points, key=lambda p: p[0])  # ascending y (top=high price)

    def to_price(self, y):
        pts = self.points
        if y <= pts[0][0]:
            top = pts[0]
            nxt = pts[1] if len(pts) > 1 else (top[0] + 1, top[1] - 1)
            slope = (nxt[1] - top[1]) / (nxt[0] - top[0] or 1)
            return top[1] + (y - top[0]) * slope
        if y >= pts[-1][0]:
            bot = pts[-1]
            prv = pts[-2] if len(pts) > 1 else (bot[0] - 1, bot[1] + 1)
            slope = (bot[1] - prv[1]) / (bot[0] - prv[0] or 1)
            return bot[1] + (y - bot[0]) * slope
        for i in range(len(pts) - 1):
            y0, p0 = pts[i]
            y1, p1 = pts[i + 1]
            if y0 <= y <= y1:
                frac = (y - y0) / ((y1 - y0) or 1)
                return p0 + frac * (p1 - p0)
        return pts[-1][1]


def detect_candles(img):
    """Scan columns for candle bodies and wicks. Returns list of dicts with px values."""
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    h, w, _ = arr.shape
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)

    bull = (g > 110) & (g > r + 30) & (g > b - 40) & ~((r > 150) & (g > 150) & (b > 150))
    bull = bull | ((b > 110) & (b > r + 30) & (b > g - 40) & ~((r > 150) & (g > 150) & (b > 150)))
    bear = (r > 110) & (r > g + 30) & ~((r > 150) & (g > 150) & (b > 150))
    candle_mask = bull | bear

    min_body_height = max(2, h // 100)
    min_body_width = max(2, w // 400)

    # Connected components on the mask -> merge overlapping x-ranges into candles
    mask_u8 = (candle_mask.astype(np.uint8)) * 255
    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=8)
    boxes = []
    for i in range(1, num):
        x0, y0, bw, bh, area = stats[i]
        if bh >= min_body_height and bw <= w * 0.05 and area >= min_body_height:
            boxes.append([x0, x0 + bw, y0, y0 + bh])
    boxes.sort(key=lambda b: b[0])

    candles = []

    def flush_cluster(boxes_):
        if not boxes_:
            return
        x_start = min(b[0] for b in boxes_)
        x_end = max(b[1] for b in boxes_)
        y_top = min(b[2] for b in boxes_)
        y_bot = max(b[3] for b in boxes_)
        if x_end - x_start > w * 0.05:
            return
        sub_bull = bull[:, x_start:x_end]
        sub_bear = bear[:, x_start:x_end]
        body_rows = np.where(
            (sub_bull.sum(axis=1) + sub_bear.sum(axis=1)) >= max(1, (x_end - x_start) * 0.5)
        )[0]
        # A candle body can only sit inside its own wick range; stray matching pixels
        # from labels or phone chrome further down the column must not stretch it.
        body_rows = body_rows[(body_rows >= y_top) & (body_rows <= y_bot)]
        if len(body_rows) == 0:
            body_top, body_bot = y_top, y_bot
        else:
            body_top, body_bot = int(body_rows.min()), int(body_rows.max())
        bullish = int(sub_bull.sum()) >= int(sub_bear.sum())
        candles.append({
            "x": (x_start + x_end) // 2,
            "high_px": int(y_top),
            "low_px": int(y_bot),
            "body_top_px": body_top,
            "body_bot_px": body_bot,
            "bullish": bool(bullish),
        })

    # Neighbouring candles in mobile MT5/TradingView screenshots usually touch, so
    # grouping by the gap between boxes merges the whole chart into one blob. Group
    # by x-centre instead: a candle's body and wick share a centre, the next candle
    # sits a full pitch away.
    tol = max(1.5, w / 300.0)
    group = []
    group_cx = None
    for box in boxes:
        cx = (box[0] + box[1]) / 2.0
        if group and cx - group_cx <= tol:
            group.append(box)
            group_cx = sum((b[0] + b[1]) / 2.0 for b in group) / len(group)
        else:
            flush_cluster(group)
            group = [box]
            group_cx = cx
    flush_cluster(group)

    # Drop degenerate wide detections (axes, legends): anything wider than the median span
    if candles:
        widths = sorted(c["low_px"] - c["high_px"] for c in candles)
        median_w = widths[len(widths) // 2]
        if median_w > 0:
            candles = [c for c in candles if (c["low_px"] - c["high_px"]) <= median_w * 4]
    return candles


def _chart_passes(img):
    """Candidate views of a screenshot, cheapest and cleanest first.

    A photograph may need the whole width (chrome or a legend can overlap) or a
    colour boost (glare, low contrast) before its candles stand out.
    """
    w, h = img.size
    yield img.crop((0, 0, int(w * 0.86), h))
    yield img
    boosted = ImageEnhance.Contrast(img).enhance(1.5)
    boosted = ImageEnhance.Color(boosted).enhance(1.6)
    yield boosted.crop((0, 0, int(w * 0.86), h))


def _candles_to_ohlc(candles, scale_pts, scale_from_ocr):
    scale = PixelScale(scale_pts)
    ohlc = []
    for c in candles:
        o_px, c_px = c["body_top_px"], c["body_bot_px"]
        high = scale.to_price(c["high_px"])
        low = scale.to_price(c["low_px"])
        body_hi = scale.to_price(o_px)
        body_lo = scale.to_price(c_px)
        if c["bullish"]:
            op, cl = body_lo, body_hi
        else:
            op, cl = body_hi, body_lo
        op = min(max(op, low), high)
        cl = min(max(cl, low), high)
        ohlc.append({
            "open": round(float(op), 5),
            "high": round(float(high), 5),
            "low": round(float(low), 5),
            "close": round(float(cl), 5),
            "x": c["x"],
            "high_px": c["high_px"],
            "low_px": c["low_px"],
            "body_top_px": o_px,
            "body_bot_px": c_px,
            "bullish": c["bullish"],
        })

    # Drop flat/degenerate candles
    ohlc = [c for c in ohlc if c["high"] > c["low"]]
    if scale_from_ocr:
        # The printed price labels bound the plotted range: anything beyond them by
        # more than one grid step is phone chrome (status icons), not a candle.
        prices = [p for _, p in scale_pts]
        top_p, bot_p = max(prices), min(prices)
        pad = (top_p - bot_p) / max(1, len(prices) - 1)
        ohlc = [c for c in ohlc if c["high"] <= top_p + pad and c["low"] >= bot_p - pad]
    return ohlc


def read_document(path, symbols=None):
    """Read a screenshot end to end.

    Returns {"ohlc", "symbol", "timeframe", "scale_source", "tilt"} or None.
    scale_source is "ocr" when the printed price axis was read and "estimated"
    when the prices are a geometric guess and the levels are therefore rough.
    """
    try:
        img = Image.open(path).convert("RGB")
    except Exception:
        return None

    header = read_chart_header(img, symbols)
    upright, tilt = _deskew(img)

    best = []
    for candidate in _chart_passes(upright):
        candles = detect_candles(candidate)
        if len(candles) > len(best):
            best = candles
        if len(best) >= 8:
            break
    if len(best) < 5:
        return None

    scale_pts = read_price_scale_ocr(upright)
    scale_from_ocr = scale_pts is not None
    if scale_pts is None:
        scale_pts = infer_scale_from_image(upright, best)
    if scale_pts is None:
        return None

    ohlc = _candles_to_ohlc(best, scale_pts, scale_from_ocr)
    if len(ohlc) < 5:
        return None
    return {
        "ohlc": ohlc,
        "symbol": header["symbol"],
        "timeframe": header["timeframe"],
        "scale_source": "ocr" if scale_from_ocr else "estimated",
        "tilt": round(tilt, 2),
    }


def read_chart(path, symbols=None):
    """Main entry: read a screenshot, return OHLC list in time order (or None)."""
    doc = read_document(path, symbols)
    return doc["ohlc"] if doc else None
