import secrets
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()


def _utcnow():
    return datetime.now(timezone.utc)


def _gen_referral_code():
    return secrets.token_hex(4).upper()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    credits = db.Column(db.Integer, default=0, nullable=False)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    unlimited_until = db.Column(db.DateTime, nullable=True)
    referral_code = db.Column(db.String(8), unique=True, nullable=False, default=_gen_referral_code)
    referred_by = db.Column(db.String(8), nullable=True)
    referral_credits_earned = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)

    scans = db.relationship("Scan", backref="user", lazy=True)
    payments = db.relationship("PendingPayment", backref="user", lazy=True)
    journal = db.relationship("JournalEntry", backref="user", lazy=True)
    backtests = db.relationship("BacktestRun", backref="user", lazy=True)

    def has_unlimited(self):
        if self.unlimited_until is None:
            return False
        until = self.unlimited_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        return until > datetime.now(timezone.utc)


class Scan(db.Model):
    __tablename__ = "scans"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    symbol = db.Column(db.String(32), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    # "smc" or "ict": which price-action model produced the plan
    model = db.Column(db.String(8), nullable=True)
    signal = db.Column(db.String(16), nullable=False)
    entry = db.Column(db.Float, nullable=True)
    stop_loss = db.Column(db.Float, nullable=True)
    take_profit = db.Column(db.Float, nullable=True)
    rr_ratio = db.Column(db.Float, nullable=True)
    confidence = db.Column(db.Integer, nullable=True)
    grade = db.Column(db.String(4), nullable=True)
    # tp / sl / cancelled once the person marks what the trade did
    outcome = db.Column(db.String(16), nullable=True)
    outcome_at = db.Column(db.DateTime, nullable=True)
    reasoning = db.Column(db.Text, nullable=True)
    short_summary = db.Column(db.Text, nullable=True)
    original_image_path = db.Column(db.String(255), nullable=False)
    annotated_image_path = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)


class PendingPayment(db.Model):
    __tablename__ = "pending_payments"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    package = db.Column(db.String(32), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    credits = db.Column(db.Integer, nullable=False)
    reference = db.Column(db.String(32), nullable=False)
    proof_path = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(16), default="pending", nullable=False)
    submitted_at = db.Column(db.DateTime, default=_utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime, nullable=True)


class BacktestRun(db.Model):
    __tablename__ = "backtest_runs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    total_signals = db.Column(db.Integer, nullable=False)
    wins = db.Column(db.Integer, nullable=False)
    losses = db.Column(db.Integer, nullable=False)
    win_rate = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)


class JournalEntry(db.Model):
    __tablename__ = "journal_entries"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id"), nullable=True)
    symbol = db.Column(db.String(32), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    direction = db.Column(db.String(16), nullable=False)
    scanner_entry = db.Column(db.Float, nullable=True)
    scanner_sl = db.Column(db.Float, nullable=True)
    scanner_tp = db.Column(db.Float, nullable=True)
    trade_taken = db.Column(db.Boolean, default=False, nullable=False)
    actual_entry = db.Column(db.Float, nullable=True)
    actual_exit = db.Column(db.Float, nullable=True)
    exit_reason = db.Column(db.String(64), nullable=True)
    result = db.Column(db.String(16), nullable=True)
    profit_loss_rands = db.Column(db.Float, nullable=True)
    account_size = db.Column(db.Float, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    emotion = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)
