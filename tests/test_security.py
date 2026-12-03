"""Security regressions: CSRF, login throttling, upload bombs, IDOR, headers.

Each test reproduces an attack the app must refuse, so a future edit that reopens
the hole fails here instead of on a user's account.
"""
import io
import os
import re
import tempfile

import pytest
from PIL import Image

_TMP = tempfile.mkdtemp(prefix="balding-sec-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["SECRET_KEY"] = "test-secret"

import app as web  # noqa: E402
from models import db, User, Scan  # noqa: E402

META_TOKEN = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "secret123"


@pytest.fixture(autouse=True)
def clean_db():
    with web.app.app_context():
        db.session.remove()
        db.drop_all()
        db.create_all()
    web._login_failures.clear()
    yield
    with web.app.app_context():
        db.session.remove()


@pytest.fixture
def client():
    web.app.config.update(TESTING=True, SERVER_NAME=None)
    with web.app.test_client() as c:
        yield c


def make_user(email="alpha@test.com", username="alpha", credits=20, admin=False):
    with web.app.app_context():
        user = User(email=email, username=username, credits=credits, is_admin=admin,
                    password_hash=web.bcrypt.generate_password_hash(PASSWORD).decode())
        db.session.add(user)
        db.session.commit()
        return user.id


def csrf(client, path="/login"):
    page = client.get(path).get_data(as_text=True)
    match = META_TOKEN.search(page)
    assert match, f"no CSRF token on {path}"
    return match.group(1)


def sign_in(client, email="alpha@test.com"):
    token = csrf(client)
    resp = client.post("/login", data={"email": email, "password": PASSWORD,
                                       "csrf_token": token})
    assert resp.status_code == 302, resp.get_data(as_text=True)[:300]
    return token


def png_bytes(width=120, height=80):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 12, 20)).save(buf, "PNG")
    buf.seek(0)
    return buf


def test_login_is_refused_without_the_csrf_token(client):
    make_user()
    client.get("/login")  # renders, so the session now carries a token
    resp = client.post("/login", data={"email": "alpha@test.com", "password": PASSWORD})
    assert resp.status_code == 303, "a POST without the session token must be refused"
    assert client.get("/api/history").status_code == 401, "the attacker's POST logged in"


def test_login_works_with_the_csrf_token(client):
    make_user()
    sign_in(client)
    assert client.get("/api/history").status_code == 200


def test_cross_site_origin_is_refused_even_with_a_valid_token(client):
    make_user()
    token = csrf(client)
    resp = client.post("/login",
                       data={"email": "alpha@test.com", "password": PASSWORD,
                             "csrf_token": token},
                       headers={"Origin": "https://evil.example"})
    assert resp.status_code == 303
    assert client.get("/api/history").status_code == 401


def test_api_write_from_another_site_returns_a_json_error(client):
    make_user()
    token = sign_in(client)
    resp = client.post("/api/journal", data={"pair": "XAUUSD"},
                       headers={"X-CSRF-Token": token,
                                "Origin": "https://evil.example"})
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_login_locks_after_repeated_wrong_passwords(client):
    make_user()
    token = csrf(client)
    for _ in range(web.LOGIN_MAX_FAILURES):
        client.post("/login", data={"email": "alpha@test.com", "password": "wrong",
                                    "csrf_token": token})
    resp = client.post("/login", data={"email": "alpha@test.com", "password": PASSWORD,
                                       "csrf_token": token})
    assert resp.status_code == 429, "brute force was not throttled"
    assert client.get("/api/history").status_code == 401


def test_scan_all_refuses_a_symbol_that_is_not_in_the_market_list(client):
    make_user()
    token = sign_in(client)
    resp = client.post("/api/scan-all",
                       data={"symbol": '<img src=x onerror="alert(1)">',
                             "images": (png_bytes(), "chart.png")},
                       content_type="multipart/form-data",
                       headers={"X-CSRF-Token": token})
    assert resp.status_code == 400
    assert "error" in resp.get_json()
    with web.app.app_context():
        user = User.query.filter_by(username="alpha").first()
        assert user.credits == 20, "a rejected request still charged credits"
        assert Scan.query.count() == 0


def test_header_upload_refuses_a_decompression_bomb(client, monkeypatch):
    make_user()
    token = sign_in(client)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    resp = client.post("/api/header",
                       data={"image": (png_bytes(60, 60), "bomb.png")},
                       content_type="multipart/form-data",
                       headers={"X-CSRF-Token": token})
    assert resp.status_code == 400
    assert "too large" in resp.get_json()["error"]


def test_journal_refuses_another_users_scan(client):
    owner_id = make_user(email="owner@test.com", username="owner")
    make_user(email="beta@test.com", username="beta")
    with web.app.app_context():
        scan = Scan(user_id=owner_id, symbol="XAUUSD", timeframe="15M", signal="BUY",
                    original_image_path="static/uploads/x.png")
        db.session.add(scan)
        db.session.commit()
        foreign_scan_id = scan.id

    token = sign_in(client, "beta@test.com")
    resp = client.post("/api/journal", data={"pair": "XAUUSD", "scan_id": foreign_scan_id},
                       headers={"X-CSRF-Token": token})
    assert resp.status_code == 404, "another user's scan was attached to the journal"


def test_setup_owner_page_never_echoes_the_key(client, monkeypatch):
    monkeypatch.setattr(web.Config, "OWNER_SETUP_KEY", "s3cret-key")
    resp = client.get("/setup-owner?key=s3cret-key")
    assert resp.status_code == 200
    assert "s3cret-key" not in resp.get_data(as_text=True)


def test_responses_carry_hardening_headers(client):
    for path in ("/", "/login"):
        resp = client.get(path)
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
        assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
