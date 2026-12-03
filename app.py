import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlparse

from flask import (Flask, jsonify, redirect, render_template, request,
                   send_from_directory, url_for, flash, session)
from flask_login import (LoginManager, current_user, login_required,
                         login_user, logout_user)
from flask_bcrypt import Bcrypt
from apscheduler.schedulers.background import BackgroundScheduler
from PIL import Image
from sqlalchemy import inspect, text

from config import (Config, MARKETS, TIMEFRAMES, PACKAGES, OUTCOMES, SCAN_MODELS,
                    SCANNER_MODEL, SUGGESTED_TIMEFRAMES, TARGET_OPTIONS, TARGET_R,
                    PO3_SESSIONS, PO3_ENTRY_MODES, PO3_DEFAULTS)
from models import db, User, Scan, PendingPayment, BacktestRun, JournalEntry
import image_reader
import analysis as analysis_mod
import image_annotator
import po3

bcrypt = Bcrypt()

app = Flask(__name__)
app.config.from_object(Config)

# A 10 MB PNG can decode to gigabytes of pixels; refuse anything above ~40 MP so a
# crafted "decompression bomb" screenshot cannot exhaust the worker.
Image.MAX_IMAGE_PIXELS = 40_000_000

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
os.makedirs(app.config["RESULT_FOLDER"], exist_ok=True)

db.init_app(app)
bcrypt.init_app(app)
# Edit a template and the next request picks it up, so a copy change never needs a
# restart (and never leaves the preview 404-ing while the process bounces).
app.config["TEMPLATES_AUTO_RELOAD"] = True

login_manager = LoginManager(app)
login_manager.login_view = "login"

with app.app_context():
    db.create_all()


def _add_missing_columns():
    """create_all() leaves an existing table alone, so later columns are added here."""
    added = {
        "scans": {"grade": "VARCHAR(4)", "outcome": "VARCHAR(16)", "outcome_at": "DATETIME",
                  "model": "VARCHAR(8)"},
    }
    inspector = inspect(db.engine)
    with db.engine.begin() as conn:
        for table, columns in added.items():
            have = {c["name"] for c in inspector.get_columns(table)}
            for name, decl in columns.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {decl}"))


with app.app_context():
    _add_missing_columns()


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


# ---- Request hardening ------------------------------------------------------
# Every state-changing POST needs a session-bound token or a same-origin request:
# without it a page on another site could spend a signed-in user's credits, or trip
# an admin's "approve payment" button while their session cookie rides along.

CSRF_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def csrf_token():
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


def _csrf_rejection():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Your session expired. Reload the page and try again."}), 400
    flash("That form expired. Reload the page and submit it again.", "error")
    return redirect(request.path), 303


@app.before_request
def csrf_guard():
    if request.method not in CSRF_UNSAFE:
        return None
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if source and urlparse(source).netloc != request.host:
        return _csrf_rejection()
    expected = session.get("_csrf")
    if not expected:
        # No page has been rendered in this session yet, so there is no token to
        # compare against; the origin check above already covered browser posts.
        return None
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if sent and hmac.compare_digest(sent, expected):
        return None
    return _csrf_rejection()


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' "
        "https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
    )
    if request.is_secure:
        resp.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# ---- Login throttling -------------------------------------------------------
# 8 wrong passwords in 15 minutes per address+account, then a short lockout, so a
# stolen email list cannot be brute-forced through the login form.

LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_MAX_FAILURES = 8
_login_failures = {}


def _login_key():
    identifier = (request.form.get("email") or "").strip().lower()
    return f"{request.remote_addr}|{identifier}"


def _recent_failures(key):
    now = datetime.now(timezone.utc)
    hits = [t for t in _login_failures.get(key, []) if now - t < LOGIN_WINDOW]
    if hits:
        _login_failures[key] = hits
    else:
        _login_failures.pop(key, None)
    return hits


def login_is_locked(key):
    if len(_login_failures) > 5000:
        for stale in [k for k in list(_login_failures) if not _recent_failures(k)]:
            _login_failures.pop(stale, None)
    return len(_recent_failures(key)) >= LOGIN_MAX_FAILURES


def record_login_failure(key):
    _login_failures.setdefault(key, []).append(datetime.now(timezone.utc))


def clear_login_failures(key):
    _login_failures.pop(key, None)


def password_matches(password_hash, password):
    """A row whose hash is missing or not a real bcrypt hash must fail the login,
    not raise and turn the form into a 500 page."""
    try:
        return bcrypt.check_password_hash(password_hash or "", password)
    except ValueError:
        return False


GATED_PAGES = {
    "/dashboard": ("Scanner", "Upload a chart and the scanner returns BUY, SELL or NO TRADE."),
    "/journal": ("Trade journal", "Your private trade journal and every logged entry."),
    "/backtest": ("Backtest", "Run backtest on your historical screenshots to compile a summary."),
    "/accuracy": ("Your accuracy", "Win rate, average RR and Rand profit from your journal."),
    "/admin": ("Admin access only", "Review pending payments and manage user credits."),
    "/logout": ("Log out", "Sign in to manage your account."),
}


@login_manager.unauthorized_handler
def unauthorized():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Sign in first.", "redirect": "/login"}), 401
    heading, note = GATED_PAGES.get(request.path, ("Balding AI", "Sign in to open that page."))
    return render_template("gated.html", heading=heading, note=note), 200


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return render_template("gated.html", heading="Admin access only",
                                   note="Sign in with an admin account to open the admin panel."), 200
        if not current_user.is_admin:
            return render_template("not_authorised.html"), 200
        return f(*args, **kwargs)
    return wrapper


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in Config.ALLOWED_EXTENSIONS


def save_upload(file_storage, folder):
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    name = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(folder, name)
    file_storage.save(path)
    return path


def scans_used_allowed(user):
    return user.is_admin or user.has_unlimited() or (
        Config.ADMIN_EMAIL and user.email.lower() == Config.ADMIN_EMAIL)


def apply_code(user, raw_code):
    """Apply an unlock or referral code. Returns (message, ok)."""
    code = (raw_code or "").strip().upper()
    if not code:
        return "Enter a code to unlock your account.", False
    if code == user.referral_code:
        return "That is your own referral code — share it with a friend instead.", False
    if Config.UNLIMITED_CODE and code == Config.UNLIMITED_CODE:
        if user.has_unlimited():
            return "Unlimited scans are already active on this account.", False
        user.unlimited_until = datetime.now(timezone.utc) + timedelta(days=Config.UNLIMITED_DAYS)
        return (f"Unlimited scans unlocked until "
                f"{user.unlimited_until.strftime('%d %b %Y')}."), True
    referrer = User.query.filter_by(referral_code=code).first()
    if referrer:
        if user.referred_by:
            return "This account already used a referral code.", False
        user.referred_by = code
        return "Referral code saved — it pays out when you make your first purchase.", True
    return "That code was not recognised. Check the spelling and try again.", False


def charge_credits(user, amount):
    """Charge a user; returns (ok, error_message)."""
    if scans_used_allowed(user):
        return True, None
    if user.credits < amount:
        return False, "Not enough credits. Top up on the pricing page."
    user.credits -= amount
    return True, None


_TARGET_UNSET = object()


def _target_r(value):
    """Scanner form value -> target multiple. "structure" keeps the chart's target."""
    if value == "structure":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return TARGET_R
    return number if f"{number:g}" in dict(TARGET_OPTIONS) else TARGET_R


def run_scanner(path, symbol, timeframe, user, persist=True, model=None,
                target_r=_TARGET_UNSET, po3_settings=None):
    """Full pipeline for one image. Returns (result_dict, scan_or_none, error)."""
    doc = image_reader.read_document(path, MARKETS)
    if doc is None:
        return None, None, "Could not read the chart image. Try a clearer screenshot."
    ohlc = doc["ohlc"]

    if target_r is _TARGET_UNSET:
        target_r = TARGET_R
    result = analysis_mod.analyze(ohlc, model or SCANNER_MODEL, target_r=target_r)
    annotated_path = os.path.join(Config.RESULT_FOLDER, f"ann_{uuid.uuid4().hex}.png")
    image_annotator.annotate(path, annotated_path, ohlc, result)

    scan = None
    if persist and result["signal"] in ("BUY", "SELL"):
        scan = Scan(
            user_id=user.id, symbol=symbol, timeframe=timeframe,
            model=result["model"],
            signal=result["signal"], entry=result["entry"],
            stop_loss=result["stop_loss"], take_profit=result["take_profit"],
            rr_ratio=result["rr_ratio"], confidence=result["confidence"],
            grade=result["grade"],
            reasoning="\n".join(result["reasoning"]),
            short_summary=result["short_summary"],
            original_image_path=path, annotated_image_path=annotated_path,
        )
        db.session.add(scan)
        db.session.commit()

    payload = {
        "signal": result["signal"],
        "entry": result["entry"],
        "stop_loss": result["stop_loss"],
        "take_profit": result["take_profit"],
        "rr_ratio": result["rr_ratio"],
        "confidence": result["confidence"],
        "grade": result["grade"],
        "model": result["model"],
        "target_r": result.get("target_r"),
        "components": result.get("components") or [],
        "reasoning": result["reasoning"],
        "short_summary": result["short_summary"],
        "annotated_image_url": "/" + annotated_path,
        "symbol": symbol,
        "timeframe": timeframe,
        "scan_id": scan.id if scan else None,
        "detected": {"symbol": doc["symbol"], "timeframe": doc["timeframe"]},
        "scale_source": doc["scale_source"],
    }
    # PO3 is a separate reading of the same candles: it never changes the verdict
    # above, and it reports the rule that failed instead of inventing a setup.
    po3_settings = dict(po3_settings or {})
    if not po3_settings.get("symbol"):
        po3_settings["symbol"] = symbol
    payload["po3"] = po3.read(
        ohlc, po3_settings,
        session_high=po3_settings.get("range_high"),
        session_low=po3_settings.get("range_low"))
    return payload, scan, None


# ---------------- Page routes ----------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        if request.method == "GET":
            return render_template("register.html", signed_in=True)
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        referral = request.form.get("referral_code", "").strip().upper()
        if not email or not username or not password:
            flash("Email, username and password are required.", "error")
        elif User.query.filter_by(email=email).first():
            flash("That email is already registered.", "error")
        elif User.query.filter_by(username=username).first():
            flash("That username is taken.", "error")
        else:
            user = User(email=email, username=username,
                        password_hash=bcrypt.generate_password_hash(password).decode())
            db.session.add(user)
            db.session.commit()
            if referral:
                message, ok = apply_code(user, referral)
                db.session.commit()
                flash(message, "success" if ok else "warn")
            login_user(user)
            return redirect(url_for("dashboard"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        if request.method == "GET":
            return render_template("login.html", signed_in=True)
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        key = _login_key()
        if login_is_locked(key):
            flash("Too many wrong passwords. Wait 15 minutes and try again.", "error")
            return render_template("login.html"), 429
        identifier = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = None
        if identifier:
            user = User.query.filter(db.func.lower(User.email) == identifier.lower()).first()
            if user is None:
                user = User.query.filter(db.func.lower(User.username) == identifier.lower()).first()
        if user and password_matches(user.password_hash, password):
            clear_login_failures(key)
            login_user(user)
            return redirect(url_for("dashboard"))
        record_login_failure(key)
        if user:
            flash(f"Wrong password for {user.username}. Passwords are case sensitive.", "error")
        else:
            flash("No account with that email or username. Check the spelling, or sign up.", "error")
    return render_template("login.html")


@app.route("/redeem", methods=["GET", "POST"])
def redeem():
    """Public page: anyone can open it; applying a code needs a signed-in account."""
    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Sign in first, then redeem the code on this page.", "error")
            return redirect(url_for("login"))
        code = request.form.get("code", "")
        message, ok = apply_code(current_user, code)
        if ok:
            db.session.commit()
        flash(message, "success" if ok else "error")
        return redirect(url_for("redeem"))
    if not current_user.is_authenticated:
        return render_template("redeem.html", own_code=None, unlimited=False,
                               unlimited_until=None)
    return render_template("redeem.html", own_code=current_user.referral_code,
                           unlimited=current_user.has_unlimited(),
                           unlimited_until=current_user.unlimited_until)


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    history = Scan.query.filter_by(user_id=current_user.id) \
        .order_by(Scan.created_at.desc()).limit(5).all()
    return render_template("dashboard.html", markets=MARKETS, timeframes=TIMEFRAMES,
                           suggested=SUGGESTED_TIMEFRAMES,
                           models=SCAN_MODELS, scanner_model=SCANNER_MODEL,
                           targets=TARGET_OPTIONS, scanner_target=f"{TARGET_R:g}",
                           po3_sessions=PO3_SESSIONS, po3_entry_modes=PO3_ENTRY_MODES,
                           po3_defaults=PO3_DEFAULTS,
                           history=history,
                           is_owner=(Config.ADMIN_EMAIL and
                                     current_user.email.lower() == Config.ADMIN_EMAIL))


@app.route("/pricing")
def pricing():
    return render_template("pricing.html", packages=PACKAGES,
                           bank_name=Config.BANK_NAME, bank_account=Config.BANK_ACCOUNT)


@app.route("/journal")
@login_required
def journal():
    entries = JournalEntry.query.filter_by(user_id=current_user.id) \
        .order_by(JournalEntry.created_at.desc()).limit(50).all()
    scans = Scan.query.filter_by(user_id=current_user.id) \
        .order_by(Scan.created_at.desc()).limit(20).all()
    return render_template("journal.html", entries=entries, scans=scans)


@app.route("/backtest")
@login_required
def backtest():
    runs = BacktestRun.query.filter_by(user_id=current_user.id) \
        .order_by(BacktestRun.created_at.desc()).limit(10).all()
    return render_template("backtest.html", runs=runs)


@app.route("/accuracy")
@login_required
def accuracy():
    entries = JournalEntry.query.filter_by(user_id=current_user.id).all()
    closed = [e for e in entries if e.result in ("win", "loss", "breakeven")]
    wins = sum(1 for e in closed if e.result == "win")
    losses = sum(1 for e in closed if e.result == "loss")
    rrs = [e.scanner_tp and e.scanner_entry and e.scanner_sl and
           abs(e.scanner_tp - e.scanner_entry) / max(abs(e.scanner_entry - e.scanner_sl), 1e-9)
           or None for e in closed]
    rrs = [r for r in rrs if r]
    total_r = sum(e.profit_loss_rands or 0 for e in closed)
    stats = {
        "total": len(closed),
        "wins": wins,
        "losses": losses,
        "win_rate": round(wins / len(closed) * 100, 1) if closed else 0,
        "avg_rr": round(sum(rrs) / len(rrs), 2) if rrs else 0,
        "total_r": round(total_r, 2),
    }

    # Scanner results: every marked scan is worth +RR on a target and -1R on a
    # stop, so expectancy here is in R, not rands.
    scans = Scan.query.filter_by(user_id=current_user.id).all()
    resolved = [s for s in scans if s.outcome in ("tp", "sl")]
    wins = sum(1 for s in resolved if s.outcome == "tp")
    r_total = sum((s.rr_ratio or 1.0) if s.outcome == "tp" else -1.0 for s in resolved)
    scanner = {
        "scans": len(scans),
        "marked": sum(1 for s in scans if s.outcome),
        "resolved": len(resolved),
        "wins": wins,
        "losses": len(resolved) - wins,
        "win_rate": round(wins / len(resolved) * 100, 1) if resolved else 0,
        "expectancy_r": round(r_total / len(resolved), 2) if resolved else 0,
        "total_r": round(r_total, 2),
    }
    by_grade = {}
    for s in scans:
        if not s.grade:
            continue
        row = by_grade.setdefault(s.grade, {"grade": s.grade, "scans": 0,
                                           "tp": 0, "sl": 0, "r": 0.0})
        row["scans"] += 1
        if s.outcome == "tp":
            row["tp"] += 1
            row["r"] += s.rr_ratio or 1.0
        elif s.outcome == "sl":
            row["sl"] += 1
            row["r"] -= 1.0
    grades = []
    for row in sorted(by_grade.values(), key=lambda r: r["grade"]):
        resolved_row = row["tp"] + row["sl"]
        row["win_rate"] = round(row["tp"] / resolved_row * 100, 1) if resolved_row else None
        row["r"] = round(row["r"], 2)
        grades.append(row)
    return render_template("accuracy.html", stats=stats, scanner=scanner, grades=grades)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/faq")
def faq():
    return render_template("faq.html")


@app.route("/admin")
@admin_required
def admin():
    pending = PendingPayment.query.filter_by(status="pending") \
        .order_by(PendingPayment.submitted_at.desc()).all()
    users = User.query.order_by(User.created_at.desc()).all()
    total_scans = Scan.query.filter(Scan.signal.in_(("BUY", "SELL"))).count()
    referrers = User.query.filter(User.referral_credits_earned > 0).all()
    return render_template("admin.html", pending=pending, users=users,
                           total_scans=total_scans, referrers=referrers,
                           bank_name=Config.BANK_NAME, bank_account=Config.BANK_ACCOUNT)


@app.route("/setup-owner", methods=["GET", "POST"])
def setup_owner():
    key = request.args.get("key") or request.form.get("key", "")
    if not Config.OWNER_SETUP_KEY or not hmac.compare_digest(
            key, Config.OWNER_SETUP_KEY):
        return "Not found", 404
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if user:
            user.is_admin = True
            db.session.commit()
            return f"Promoted {email} to admin/owner.", 200
        return "User not found", 404
    # The key stays in the query string and is never echoed back into the markup.
    return '''<form method="post"><input name="key" type="hidden" value="">
    <input name="email" placeholder="email"><button>Promote</button></form>'''


# ---------------- API routes ----------------

@app.route("/api/header", methods=["POST"])
@login_required
def api_header():
    """Read the ticker and timeframe off a screenshot so the chips can follow it."""
    file = request.files.get("image")
    if not file or file.filename == "" or not allowed_file(file.filename):
        return jsonify({"error": "Upload a PNG or JPG screenshot (max 10 MB)."}), 400
    try:
        img = Image.open(file.stream).convert("RGB")
    except Image.DecompressionBombError:
        return jsonify({"error": "That image is too large to scan — use a normal "
                                 "screenshot, not a giant export."}), 400
    except Exception:
        return jsonify({"error": "That file is not a readable image."}), 400
    return jsonify(image_reader.read_chart_header(img, MARKETS))


@app.route("/api/scan/<int:scan_id>/outcome", methods=["POST"])
@login_required
def api_scan_outcome(scan_id):
    """Mark what the trade did: target hit, stopped out, or never taken."""
    scan = db.session.get(Scan, scan_id)
    if scan is None or scan.user_id != current_user.id:
        return jsonify({"error": "Scan not found."}), 404
    outcome = request.form.get("outcome", "")
    if outcome not in OUTCOMES:
        return jsonify({"error": "Mark the trade as TP, SL or cancelled."}), 400
    scan.outcome = outcome
    scan.outcome_at = datetime.now(timezone.utc)
    db.session.commit()
    return jsonify({"ok": True, "id": scan.id, "outcome": outcome})


@app.route("/api/scan", methods=["POST"])
@login_required
def api_scan():
    file = request.files.get("image")
    symbol = request.form.get("symbol", "")
    timeframe = request.form.get("timeframe", "")
    model = request.form.get("model", SCANNER_MODEL)
    if not file or file.filename == "" or not allowed_file(file.filename):
        return jsonify({"error": "Upload a PNG or JPG screenshot (max 10 MB)."}), 400
    if symbol not in MARKETS or timeframe not in TIMEFRAMES:
        return jsonify({"error": "Pick a market and a timeframe first."}), 400
    if model not in dict(SCAN_MODELS):
        return jsonify({"error": "Pick SMC or ICT."}), 400
    target_r = _target_r(request.form.get("target_r") or f"{TARGET_R:g}")
    po3_settings = po3.settings_from_form(request.form)

    ok, err = charge_credits(current_user, 1)
    if not ok:
        return jsonify({"error": err, "redirect": "/pricing"}), 402

    path = save_upload(file, Config.UPLOAD_FOLDER)
    payload, scan, scan_err = run_scanner(path, symbol, timeframe, current_user,
                                          model=model, target_r=target_r,
                                          po3_settings=po3_settings)
    if scan_err:
        if not scans_used_allowed(current_user):
            current_user.credits += 1
            db.session.commit()
        return jsonify({"error": scan_err}), 400
    # A scan is only billed when it produced a tradeable plan; no plan, no charge.
    if payload["entry"] is None and not scans_used_allowed(current_user):
        current_user.credits += 1
    db.session.commit()
    payload["credits"] = current_user.credits
    payload["unlimited"] = scans_used_allowed(current_user)
    return jsonify(payload)


@app.route("/api/scan-all", methods=["POST"])
@login_required
def api_scan_all():
    files = request.files.getlist("images") or ([request.files.get("image")] if request.files.get("image") else [])
    files = [f for f in files if f and f.filename and allowed_file(f.filename)]
    if not files:
        return jsonify({"error": "Upload between 1 and 18 PNG or JPG screenshots."}), 400
    if len(files) > 18:
        return jsonify({"error": "Maximum 18 screenshots per Scan All run."}), 400

    symbol = request.form.get("symbol") or "MULTI"
    if symbol != "MULTI" and symbol not in MARKETS:
        return jsonify({"error": "Pick a symbol from the list."}), 400
    timeframe = request.form.get("timeframe") or ""
    if timeframe not in ("",) + tuple(TIMEFRAMES):
        return jsonify({"error": "Pick a timeframe from the list."}), 400
    model = request.form.get("model", SCANNER_MODEL)
    if model not in dict(SCAN_MODELS):
        return jsonify({"error": "Pick SMC or ICT."}), 400
    target_r = _target_r(request.form.get("target_r") or f"{TARGET_R:g}")
    po3_settings = po3.settings_from_form(request.form)

    ok, err = charge_credits(current_user, 5)
    if not ok:
        return jsonify({"error": err, "redirect": "/pricing"}), 402

    results = []
    for f in files:
        path = save_upload(f, Config.UPLOAD_FOLDER)
        payload, _, _ = run_scanner(path, symbol, timeframe, current_user,
                                    model=model, target_r=target_r,
                                    po3_settings=po3_settings)
        if payload is None:
            results.append({"error": "Image could not be read.", "file": f.filename})
        else:
            results.append(payload)
    db.session.commit()
    return jsonify({"results": results, "charged": 0 if scans_used_allowed(current_user) else 5,
                    "credits": current_user.credits,
                    "unlimited": scans_used_allowed(current_user)})


@app.route("/api/backtest", methods=["POST"])
@login_required
def api_backtest():
    files = request.files.getlist("images")
    files = [f for f in files if f and f.filename and allowed_file(f.filename)]
    if not files:
        return jsonify({"error": "Upload at least one PNG or JPG screenshot."}), 400
    model = request.form.get("model", SCANNER_MODEL)
    if model not in dict(SCAN_MODELS):
        return jsonify({"error": "Pick SMC or ICT."}), 400
    target_r = _target_r(request.form.get("target_r") or f"{TARGET_R:g}")

    ok, err = charge_credits(current_user, 2)
    if not ok:
        return jsonify({"error": err, "redirect": "/pricing"}), 402

    results = []
    unreadable = 0
    for f in files:
        path = save_upload(f, Config.UPLOAD_FOLDER)
        payload, _, _ = run_scanner(path, "BACKTEST", "", current_user,
                                    model=model, target_r=target_r)
        if payload is None:
            unreadable += 1
        else:
            results.append(payload)

    if unreadable == len(files):
        if not scans_used_allowed(current_user):
            current_user.credits += 2
            db.session.commit()
        return jsonify({"error": "No image could be read. Credits refunded."}), 400

    wins = sum(1 for r in results if r["signal"] in ("BUY", "SELL") and (r["rr_ratio"] or 0) >= 1.5)
    losses = sum(1 for r in results if r["signal"] in ("BUY", "SELL") and (r["rr_ratio"] or 0) < 1.5)
    total = wins + losses
    run = BacktestRun(user_id=current_user.id, total_signals=total, wins=wins,
                      losses=losses,
                      win_rate=round(wins / total * 100, 1) if total else 0)
    if unreadable:
        if not scans_used_allowed(current_user):
            current_user.credits += 2  # refunded once for unreadable images
    db.session.add(run)
    db.session.commit()
    return jsonify({"run": {"total_signals": run.total_signals, "wins": run.wins,
                            "losses": run.losses, "win_rate": run.win_rate},
                    "results": results})


@app.route("/api/history")
@login_required
def api_history():
    scans = Scan.query.filter_by(user_id=current_user.id) \
        .order_by(Scan.created_at.desc()).limit(20).all()
    return jsonify({"scans": [{
        "id": s.id, "symbol": s.symbol, "timeframe": s.timeframe, "signal": s.signal,
        "entry": s.entry, "stop_loss": s.stop_loss, "take_profit": s.take_profit,
        "rr_ratio": s.rr_ratio, "confidence": s.confidence,
        "grade": s.grade, "outcome": s.outcome, "model": s.model,
        "short_summary": s.short_summary,
        "annotated_image_url": "/" + s.annotated_image_path if s.annotated_image_path else None,
        "created_at": s.created_at.isoformat(),
    } for s in scans]})


@app.route("/api/pay", methods=["POST"])
@login_required
def api_pay():
    package = request.form.get("package", "")
    pkg = next((p for p in PACKAGES if p["name"] == package), None)
    if pkg is None:
        return jsonify({"error": "Unknown package."}), 400
    proof = request.files.get("proof")
    proof_path = None
    if proof and proof.filename and allowed_file(proof.filename):
        proof_path = save_upload(proof, Config.UPLOAD_FOLDER)
    ref = f"BAI-{uuid.uuid4().hex[:8].upper()}"
    payment = PendingPayment(
        user_id=current_user.id, package=pkg["name"], amount=pkg["price"],
        credits=pkg["credits"], reference=ref, proof_path=proof_path,
    )
    db.session.add(payment)
    db.session.commit()
    return jsonify({"reference": ref, "status": "pending"})


@app.route("/api/journal", methods=["POST"])
@login_required
def api_journal():
    data = request.form
    scan_id = data.get("scan_id") or None
    if scan_id:
        # Only the owner's own scan may be linked; otherwise a crafted id would attach
        # someone else's signal to this journal entry.
        try:
            scan_id = int(scan_id)
        except (TypeError, ValueError):
            scan_id = None
        scan = db.session.get(Scan, scan_id) if scan_id else None
        if scan is None or scan.user_id != current_user.id:
            return jsonify({"error": "Scan not found."}), 404
    if data.get("result") and data["result"] not in ("win", "loss", "breakeven"):
        return jsonify({"error": "A result is a win, a loss or breakeven."}), 400
    entry = JournalEntry(
        user_id=current_user.id,
        scan_id=scan_id,
        symbol=data.get("symbol", ""), timeframe=data.get("timeframe", ""),
        direction=data.get("direction", ""),
        scanner_entry=data.get("scanner_entry") or None,
        scanner_sl=data.get("scanner_sl") or None,
        scanner_tp=data.get("scanner_tp") or None,
        trade_taken=data.get("trade_taken") == "on",
        actual_entry=data.get("actual_entry") or None,
        actual_exit=data.get("actual_exit") or None,
        exit_reason=data.get("exit_reason") or None,
        result=data.get("result") or None,
        profit_loss_rands=data.get("profit_loss_rands") or None,
        account_size=data.get("account_size") or None,
        notes=data.get("notes") or None,
        emotion=data.get("emotion") or None,
    )
    for field in ("scanner_entry", "scanner_sl", "scanner_tp", "actual_entry",
                  "actual_exit", "profit_loss_rands", "account_size"):
        val = getattr(entry, field)
        if val is not None:
            try:
                setattr(entry, field, float(val))
            except (TypeError, ValueError):
                setattr(entry, field, None)
    db.session.add(entry)
    db.session.commit()
    return jsonify({"ok": True, "id": entry.id})


@app.route("/api/admin/payment/<int:pid>/<action>", methods=["POST"])
@admin_required
def admin_payment(pid, action):
    payment = db.session.get(PendingPayment, pid)
    if payment is None or payment.status != "pending":
        return jsonify({"error": "Payment not found or already reviewed."}), 404
    if action not in ("approve", "reject"):
        return jsonify({"error": "Invalid action."}), 400

    payment.status = "approved" if action == "approve" else "rejected"
    payment.reviewed_at = datetime.now(timezone.utc)

    referral_reward_given = False
    if action == "approve" and payment.amount > 0:
        user = db.session.get(User, payment.user_id)
        if user:
            if payment.package == "Unlimited":
                user.unlimited_until = datetime.now(timezone.utc) + timedelta(days=30)
            else:
                user.credits += payment.credits
            # Referral reward: once, on the referred user's first approved purchase
            if user.referred_by and user.referral_credits_earned == 0:
                referrer = User.query.filter_by(referral_code=user.referred_by).first()
                if referrer:
                    referrer.credits += 5
                    referrer.referral_credits_earned += 5
                    user.referral_credits_earned = 0
                    referral_reward_given = True
    db.session.commit()
    return jsonify({"ok": True, "referral_reward": referral_reward_given})


@app.route("/api/admin/user/<int:uid>", methods=["POST"])
@admin_required
def admin_user(uid):
    user = db.session.get(User, uid)
    if user is None:
        return jsonify({"error": "User not found."}), 404
    data = request.form
    action = data.get("action", "")
    try:
        amount = int(float(data.get("credits", 0)))
    except (TypeError, ValueError, OverflowError):
        return jsonify({"error": "Credits must be a number."}), 400
    try:
        days = int(float(data.get("days", 30)))
    except (TypeError, ValueError, OverflowError):
        return jsonify({"error": "Days must be a number."}), 400
    if action == "set_credits":
        user.credits = amount
    elif action == "add_credits":
        user.credits += amount
    elif action == "reset_credits":
        user.credits = 0
    elif action == "toggle_admin":
        user.is_admin = not user.is_admin
    elif action == "set_unlimited":
        user.unlimited_until = datetime.now(timezone.utc) + timedelta(days=days) if days > 0 else None
    else:
        return jsonify({"error": "Invalid action."}), 400
    db.session.commit()
    return jsonify({"ok": True, "credits": user.credits, "is_admin": user.is_admin})


# Position size calculator is client-side (pure arithmetic, no data needed).

# Scheduled housekeeping: expire stale unlimited plans.
scheduler = BackgroundScheduler()


def expire_unlimited():
    with app.app_context():
        now = datetime.now(timezone.utc)
        for u in User.query.filter(User.unlimited_until.isnot(None)).all():
            if u.unlimited_until.tzinfo is None:
                u.unlimited_until = u.unlimited_until.replace(tzinfo=timezone.utc)
            if u.unlimited_until <= now:
                u.unlimited_until = None
        db.session.commit()


scheduler.add_job(expire_unlimited, "interval", hours=1)
scheduler.start()


# API failures must come back as JSON: an HTML error page leaves the scan panel
# showing a bare "Something went wrong".
def _api_error(status, message):
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), status
    return None


@app.errorhandler(413)
def payload_too_large(_e):
    return _api_error(413, "That screenshot is larger than 10 MB. Take a smaller one.") or (
        "<h1>413 Request Entity Too Large</h1>", 413)


@app.errorhandler(500)
def internal_error(e):
    app.logger.exception("Unhandled error on %s", request.path)
    db.session.rollback()
    return _api_error(500, "The scanner could not process that image. Try another screenshot.") or (
        "<h1>500 Internal Server Error</h1>", 500)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
