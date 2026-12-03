import os
import sys

import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import image_reader  # noqa: E402


FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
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


def make_chart(path, tilt=0.0, wash=0.0, crop_axis=False):
    """Draw a chart screenshot: candles, grid, a printed price scale and a header."""
    width, height = 760, 900
    img = Image.new("RGB", (width, height), (8, 10, 18))
    draw = ImageDraw.Draw(img)
    font = _font(17)
    head = _font(20)
    draw.text((14, 12), "XAUUSD   H4", fill=(210, 220, 235), font=head)

    top, bot = 3620.0, 3380.0
    axis_x = int(width * 0.87)

    def y(price):
        return int(70 + (top - price) / (top - bot) * (height - 120))

    for i in range(9):
        price = bot + (top - bot) * i / 8
        py = y(price)
        draw.line([(0, py), (axis_x, py)], fill=(30, 34, 46), width=1)
        draw.text((axis_x + 12, py - 9), f"{price:.2f}", fill=(190, 198, 212), font=font)

    draw.line([(axis_x, 70), (axis_x, height - 50)], fill=(70, 76, 90), width=2)

    step = 14
    x = 18
    price = 3500.0
    while x < axis_x - 24:
        move = ((x // step) % 7 - 3) * 6.0
        close = price + move
        high = max(price, close) + 7.0
        low = min(price, close) - 7.0
        colour = (0, 190, 110) if close >= price else (225, 60, 85)
        draw.rectangle([x, y(max(price, close)), x + 8, y(min(price, close))], fill=colour)
        draw.line([(x + 4, y(high)), (x + 4, y(low))], fill=colour, width=2)
        price = close
        x += step

    if crop_axis:
        img = img.crop((0, 0, axis_x - 6, height))
    if wash:
        img = Image.blend(img, Image.new("RGB", img.size, (150, 155, 165)), wash)
    if tilt:
        img = img.rotate(tilt, resample=Image.BICUBIC, expand=True, fillcolor=(8, 10, 18))

    img.save(path)
    return path


@pytest.fixture(scope="module")
def chart(tmp_path_factory):
    return make_chart(str(tmp_path_factory.mktemp("charts") / "chart.png"))


def test_reads_candles_and_printed_prices(chart):
    doc = image_reader.read_document(chart)
    assert doc is not None
    assert len(doc["ohlc"]) >= 20
    assert doc["scale_source"] == "ocr"
    prices = [c["close"] for c in doc["ohlc"]]
    assert 3300 < min(prices) < max(prices) < 3700
    assert doc["tilt"] == 0.0


def test_reads_the_printed_header(chart):
    with Image.open(chart) as img:
        header = image_reader.read_chart_header(img.convert("RGB"))
    assert header["symbol"] == "XAUUSD"
    assert header["timeframe"] == "4H"


def test_tilted_photo_is_straightened(tmp_path):
    path = make_chart(str(tmp_path / "tilted.png"), tilt=4)
    doc = image_reader.read_document(path)
    assert doc is not None
    assert len(doc["ohlc"]) >= 15
    assert abs(doc["tilt"]) > 2.5


def test_washed_out_photo_still_reads(tmp_path):
    path = make_chart(str(tmp_path / "washed.png"), wash=0.45)
    doc = image_reader.read_document(path)
    assert doc is not None
    assert len(doc["ohlc"]) >= 10


def test_cropped_axis_falls_back_to_estimated_scale(tmp_path):
    path = make_chart(str(tmp_path / "cropped.png"), crop_axis=True)
    doc = image_reader.read_document(path)
    assert doc is not None
    assert len(doc["ohlc"]) >= 15
    assert doc["scale_source"] == "estimated"


def test_unreadable_file_returns_none(tmp_path):
    path = tmp_path / "notes.png"
    path.write_bytes(b"not an image")
    assert image_reader.read_document(str(path)) is None
