"""Draw ICT/SMC evidence directly on the original screenshot."""
from PIL import Image, ImageDraw, ImageFont

GREEN = (0, 255, 136)
RED = (255, 68, 102)
WHITE = (230, 237, 243)
GREY = (139, 148, 158)
GOLD = (255, 215, 0)
CYAN = (0, 191, 255)


FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
)


def _font(size):
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def annotate(src_path, out_path, ohlc, result):
    img = Image.open(src_path).convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    w, h = img.size
    scale = max(1, h // 400)

    xs = [c["x"] for c in ohlc]
    x_min, x_max = min(xs), max(xs)
    # Plot area: stop before the printed price scale and stay clear of phone chrome
    plot_right = int(w * 0.86)
    chart_top = min(c["high_px"] for c in ohlc)
    chart_bot = max(c["low_px"] for c in ohlc)
    if len(xs) > 1:
        step = (x_max - x_min) / (len(xs) - 1)
    else:
        step = w / 10

    def y_of(price):
        # Invert the pixel->price map: find candle with closest high/low px
        best = min(ohlc, key=lambda c: min(abs(c["high"] - price), abs(c["low"] - price)))
        c = best
        hi, lo = c["high"], c["low"]
        if hi == lo:
            return c["high_px"]
        if abs(c["high"] - price) <= abs(c["low"] - price):
            frac = (hi - price) / (hi - lo) if hi != lo else 0
            base = c["high_px"]
        else:
            frac = (hi - price) / (hi - lo) if hi != lo else 0
            base = c["low_px"]
        return int(base + frac * (c["low_px"] - c["high_px"]))

    def x_of(idx):
        try:
            return ohlc[idx]["x"]
        except IndexError:
            return x_max + step

    def hline(price, colour, label, dashed=True):
        y = min(max(y_of(price), chart_top), chart_bot)
        y = min(max(y, 0), h - 1)
        if dashed:
            for x in range(0, plot_right, 12):
                draw.line([(x, y), (min(x + 6, plot_right), y)], fill=colour, width=scale)
        else:
            draw.line([(0, y), (plot_right, y)], fill=colour, width=scale)
        f = _font(11 * scale)
        tw = draw.textlength(label, font=f)
        ly = min(max(y - 16 * scale, 0), max(h - 16 * scale, 0))
        draw.rectangle([2, ly - 2, 12 + tw, ly + 16 * scale], fill=(5, 7, 15, 205))
        draw.text((6, ly), label, fill=colour, font=f)

    # Swings
    for s in result.get("swings", []):
        idx = s["index"]
        if idx >= len(ohlc):
            continue
        x = x_of(idx)
        y = y_of(s["price"])
        r = 4 * scale
        colour = GREEN if s["type"] == "high" else RED
        draw.polygon([(x, y - r if s["type"] == "high" else y + r),
                      (x - r, y + r if s["type"] == "high" else y - r),
                      (x + r, y + r if s["type"] == "high" else y - r)],
                     fill=colour)

    # BOS / CHoCH lines
    for ev in result.get("structure_events", [])[-5:]:
        y = min(max(y_of(ev["level"]), chart_top), chart_bot)
        colour = GOLD if ev["type"] == "BOS" else CYAN
        for x in range(0, plot_right, 10):
            draw.line([(x, y), (min(x + 5, plot_right), y)], fill=colour, width=scale)
        f = _font(10 * scale)
        tw = draw.textlength(ev["type"], font=f)
        draw.rectangle([2, y + 2 * scale, 12 + tw, y + 14 * scale], fill=(5, 7, 15, 205))
        draw.text((6, y + 2 * scale), ev["type"], fill=colour, font=f)

    # Order blocks
    for ob in result.get("order_blocks", [])[-4:]:
        if ob["index"] + 2 >= len(ohlc):
            continue
        x0 = min(max(x_of(ob["index"]) - step / 2, 0), plot_right)
        x1 = min(max(x_of(min(ob["index"] + 6, len(ohlc) - 1)) + step / 2, 0), plot_right)
        y0 = min(max(y_of(ob["top"]), chart_top), chart_bot)
        y1 = min(max(y_of(ob["bottom"]), chart_top), chart_bot)
        if y1 <= y0:
            continue
        fill = (0, 255, 136, 40) if ob["kind"] == "bullish" else (255, 68, 102, 40)
        draw.rectangle([x0, y0, x1, y1], fill=fill,
                       outline=GREEN if ob["kind"] == "bullish" else RED, width=scale)

    # FVGs
    for f in result.get("fvgs", [])[-4:]:
        x1 = plot_right
        x0 = min(max(x_of(max(f["index"] - 1, 0)), 0), plot_right)
        y0 = min(max(y_of(f["top"]), chart_top), chart_bot)
        y1 = min(max(y_of(f["bottom"]), chart_top), chart_bot)
        if y1 <= y0:
            continue
        fill = (0, 191, 255, 36) if f["kind"] == "bullish" else (255, 170, 0, 36)
        draw.rectangle([x0, y0, plot_right, y1], fill=fill)

    # Liquidity sweeps
    liq = result.get("liquidity") or {}
    for s in liq.get("sweeps", []):
        y = min(max(y_of(s["level"]), chart_top), chart_bot)
        x = plot_right - 20 * scale
        d = 6 * scale
        draw.line([(x - d, y - d), (x + d, y + d)], fill=GOLD, width=scale)
        draw.line([(x - d, y + d), (x + d, y - d)], fill=GOLD, width=scale)

    # Entry / SL / TP
    if result.get("entry") is not None:
        hline(result["entry"], WHITE, f"Entry {result['entry']}")
    if result.get("stop_loss") is not None:
        hline(result["stop_loss"], RED, f"SL {result['stop_loss']}")
    if result.get("take_profit") is not None:
        hline(result["take_profit"], GREEN, f"TP {result['take_profit']}")

    # Verdict label — inside the chart, below the phone status bar, clear of the clock
    signal = result.get("signal", "NO TRADE")
    colour = {"BUY": GREEN, "SELL": RED}.get(signal, GREY)
    label = signal
    f = _font(20 * scale)
    pad = 6 * scale
    bx0 = 10 * scale
    by0 = min(max(chart_top + 45 * scale, h // 20), h - 1)
    bb = draw.textbbox((0, 0), label, font=f)
    box_w = bb[2] - bb[0] + 2 * pad
    box_h = bb[3] - bb[1] + 2 * pad
    by1 = min(by0 + box_h, h - 1)
    draw.rectangle([bx0, by0, min(bx0 + box_w, w - 1), by1], fill=(5, 7, 15, 225),
                   outline=colour, width=scale)
    draw.text((bx0 + pad, by0 + pad - bb[1]), label, fill=colour, font=f)

    img.save(out_path)
    return out_path
