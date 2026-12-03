"""End-to-end check: register, credit gate, scan, history, annotated image."""
import os
import random
import re
import sqlite3

import requests
from PIL import Image, ImageDraw

BASE = os.environ.get("CHECK_BASE", "http://127.0.0.1:3000")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "instance", "baldingai.db")

PUBLIC_PAGES = ["/", "/about", "/faq", "/pricing", "/login", "/register"]
MEMBER_PAGES = ["/dashboard", "/journal", "/backtest", "/accuracy", "/redeem"]
HREF = re.compile(r'(?:href|src)="([^"]+)"')
META_TOKEN = re.compile(r'name="csrf-token" content="([^"]+)"')
# GETs that change the session on purpose: crawling them would log the crawler out.
SKIP_LINKS = {"/logout"}

_tokens = {}


def csrf(session):
    """The session's CSRF token, read off the sign-in page (writes carry it as a header)."""
    key = id(session)
    if key not in _tokens:
        page = session.get(BASE + "/login").text
        match = META_TOKEN.search(page)
        assert match, "no CSRF token on /login"
        _tokens[key] = match.group(1)
    return _tokens[key]


def post(session, path, **kwargs):
    headers = dict(kwargs.pop("headers", {}))
    headers["X-CSRF-Token"] = csrf(session)
    return session.post(BASE + path, headers=headers, **kwargs)


def chart(path):
    random.seed(11)
    candles = []
    p = 100.0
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
    ob = (p, p + 0.1, p - 0.7, p - 0.6)
    candles.append(ob)
    p = ob[3]
    for _ in range(6):
        c = p + random.uniform(0.8, 1.3)
        candles.append((p, p + 0.15, c - 0.2, c))
        p = c

    img = Image.new("RGB", (1200, 600), (5, 7, 15))
    draw = ImageDraw.Draw(img)
    top = max(c[1] for c in candles) + 0.5
    bot = min(c[2] for c in candles) - 0.5

    def y(price):
        return int(20 + (top - price) / (top - bot) * 540)

    x = 10
    for o, hi, lo, close in candles:
        colour = (0, 200, 100) if close >= o else (230, 50, 80)
        draw.rectangle([x, y(max(o, close)), x + 8, y(min(o, close))], fill=colour)
        draw.line([x + 4, y(hi), x + 4, y(lo)], fill=colour, width=2)
        x += 19
    img.save(path)


def db_session():
    return sqlite3.connect(DB)


def purge_user(conn, email):
    row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if not row:
        return
    uid = row[0]
    for table in ("scans", "journal_entries", "backtest_runs", "pending_payments"):
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
    conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    conn.commit()


def check_links(client, pages, seen):
    for page in pages:
        r = client.get(BASE + page)
        assert r.status_code == 200, f"{page} -> {r.status_code}"
        for href in HREF.findall(r.text):
            if href.startswith(("http://", "https://", "mailto:", "#", "data:")):
                continue
            if "{{" in href or "{%" in href:
                continue
            href = href.split("#")[0]
            if href in SKIP_LINKS:
                continue
            seen.add(href)
    for href in sorted(seen):
        r = client.get(BASE + href)
        assert r.status_code == 200, f"dead link {href} (from a page) -> {r.status_code}"


def main():
    path = "/tmp/e2e_chart.png"
    email = f"e2e_{os.getpid()}@test.com"
    username = f"e2e_{os.getpid()}"

    conn = db_session()
    purge_user(conn, email)
    conn.close()

    try:
        chart(path)
        s = requests.Session()
        assert s.get(BASE + "/login").status_code == 200

        r = post(s, "/register",
                 data={"email": email, "username": username, "password": "secret123"},
                 allow_redirects=False)
        assert r.status_code == 302, f"register -> {r.status_code}"
        r = post(s, "/login", data={"email": email, "password": "secret123"})
        assert r.status_code == 200
        assert "Upload a chart" in r.text
        links = set()
        check_links(s, MEMBER_PAGES, links)
        check_links(requests.Session(), PUBLIC_PAGES, links)

        s.get(BASE + "/logout")
        r = post(s, "/login", data={"email": email, "password": "wrong-password"})
        assert "Upload a chart" not in r.text, "wrong password was accepted"
        r = post(s, "/login", data={"email": username.upper(), "password": "secret123"})
        assert r.status_code == 200, f"username login -> {r.status_code}"
        assert "Upload a chart" in r.text, "username login did not reach the dashboard"

        fields = {"symbol": "XAUUSD", "timeframe": "15M"}
        with open(path, "rb") as fh:
            r = post(s, "/api/scan", files={"image": fh}, data=fields)
        assert r.status_code == 402, f"expected credit block, got {r.status_code}"

        conn = db_session()
        conn.execute("UPDATE users SET credits=5 WHERE username = ?", (username,))
        conn.commit()
        conn.close()

        with open(path, "rb") as fh:
            r = post(s, "/api/scan", files={"image": fh}, data=fields)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["signal"] in ("BUY", "SELL", "NO TRADE")
        if j["entry"] is None:
            assert j["rr_ratio"] is None and j["confidence"] < 40
        else:
            assert j["rr_ratio"] > 0 and j["stop_loss"] and j["take_profit"]
            assert j["confidence"] >= 40
        assert s.get(BASE + j["annotated_image_url"]).status_code == 200

        history = s.get(BASE + "/api/history").json()["scans"]
        assert all(h["signal"] in ("BUY", "SELL", "NO TRADE") for h in history)
        conn = db_session()
        stored = conn.execute("SELECT COUNT(*) FROM scans WHERE user_id IN "
                              "(SELECT id FROM users WHERE username = ?)", (username,)).fetchone()[0]
        credits = conn.execute("SELECT credits FROM users WHERE username = ?",
                               (username,)).fetchone()[0]
        conn.close()
        assert len(history) == stored, f"history {len(history)} rows, db {stored}"
        assert 5 - credits in (0, 1), f"one scan charged {5 - credits} credits"
        assert credits >= 0

        print(f"e2e check OK: {j['signal']} rr={j['rr_ratio']} conf={j['confidence']} "
              f"credits={credits} links={len(links)} history={len(history)}")
    finally:
        conn = db_session()
        files = [row[0] for row in conn.execute(
            "SELECT annotated_image_path FROM scans WHERE user_id IN "
            "(SELECT id FROM users WHERE email = ?)", (email,))]
        files += [row[0] for row in conn.execute(
            "SELECT original_image_path FROM scans WHERE user_id IN "
            "(SELECT id FROM users WHERE email = ?)", (email,))]
        purge_user(conn, email)
        conn.close()
        for f in files:
            if f and os.path.exists(os.path.join(ROOT, f)):
                os.remove(os.path.join(ROOT, f))
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
