from __future__ import annotations

import os
import re
import sqlite3
import hashlib
import hmac
import secrets
import smtplib
import ssl
import json
import csv
import io
from email.message import EmailMessage
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any
from io import BytesIO

from google import genai
from dotenv import load_dotenv
from flask import (
    Flask, flash, jsonify, redirect, render_template,
    request, session, url_for, send_file
)
from werkzeug.security import check_password_hash, generate_password_hash


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

DEFAULT_DB_PATH = BASE_DIR / "spendsmart.db"

app = Flask(__name__)

app.config.update(
    SECRET_KEY=os.environ.get(
        "SPENDSMART_SECRET",
        "change-this-local-dev-secret-before-deployment"
    ),
    DATABASE=os.environ.get("SPENDSMART_DB", str(DEFAULT_DB_PATH)),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)

# Gemini configuration
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()


# --------------------------------------------------
# CATEGORIES
# --------------------------------------------------

CATEGORIES = [
    ("food", "Food & Dining", "🍱"),
    ("travel", "Travel", "🚌"),
    ("college", "College", "🎓"),
    ("groceries", "Groceries", "🛒"),
    ("shopping", "Shopping", "🛍️"),
    ("health", "Health", "💊"),
    ("entertainment", "Entertainment", "🎬"),
    ("subscriptions", "Subscriptions", "📱"),
    ("fitness", "Fitness", "🏋️"),
    ("other", "Other", "📦"),
]

CATEGORY_MAP = {
    item[0]: {"name": item[1], "icon": item[2]}
    for item in CATEGORIES
}

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,24}$")


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create tables and safely upgrade older databases."""

    db_path = Path(app.config["DATABASE"])
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            email TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            amount REAL NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL,
            note TEXT DEFAULT '',
            tx_date TEXT NOT NULL
        )
    """)

    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(transactions)").fetchall()
    }

    if "user_id" not in columns:
        conn.execute(
            "ALTER TABLE transactions ADD COLUMN user_id INTEGER REFERENCES users(id)"
        )

    if "custom_name" not in columns:
        conn.execute(
            "ALTER TABLE transactions ADD COLUMN custom_name TEXT NOT NULL DEFAULT ''"
        )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY(user_id, key)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS custom_expense_names (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, normalized_name)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_otps (
            email TEXT PRIMARY KEY COLLATE NOCASE,
            otp_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0
        )
    """)

    # Additive planner tables. Existing records are preserved.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS income_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            amount REAL NOT NULL CHECK(amount > 0),
            source TEXT NOT NULL,
            entry_date TEXT NOT NULL,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS savings_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            target_amount REAL NOT NULL CHECK(target_amount > 0),
            saved_amount REAL NOT NULL DEFAULT 0 CHECK(saved_amount >= 0),
            deadline TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS category_budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            category TEXT NOT NULL,
            month TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            UNIQUE(user_id, category, month)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS bill_reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0 CHECK(amount >= 0),
            due_date TEXT NOT NULL,
            paid INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS semester_settings (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL DEFAULT 'Current semester',
            start_date TEXT NOT NULL DEFAULT '',
            end_date TEXT NOT NULL DEFAULT ''
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS no_spend_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            goal_days INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            due_day INTEGER NOT NULL CHECK(due_day BETWEEN 1 AND 28),
            note TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            last_recorded_month TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_recurring_user_active
        ON recurring_expenses(user_id, active, due_day)
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_income_user_date
        ON income_entries(user_id, entry_date)
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_reminders_user_date
        ON bill_reminders(user_id, due_date)
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_user_date
        ON transactions(user_id, tx_date)
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_transactions_user_category
        ON transactions(user_id, category)
    """)

    conn.commit()
    conn.close()


# --------------------------------------------------
# AUTHENTICATION HELPERS
# --------------------------------------------------

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            if request.path.startswith("/api/"):
                return jsonify(error="Please log in to continue."), 401
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def current_user_id() -> int:
    return int(session["user_id"])


# --------------------------------------------------
# USER REGISTRATION
# --------------------------------------------------

def create_user(
    full_name: str,
    username: str,
    email: str,
    password: str
) -> tuple[bool, str]:

    full_name = " ".join(full_name.split())
    username = username.strip().lower()
    email = email.strip().lower()

    if len(full_name) < 2:
        return False, "Please enter your full name."

    if not USERNAME_RE.fullmatch(username):
        return False, (
            "Username must be 3–24 characters and use "
            "letters, numbers, dots, underscores or hyphens."
        )

    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return False, "Please enter a valid email address."

    if len(password) < 8:
        return False, "Password must contain at least 8 characters."

    conn = get_db()

    existing_user_count = conn.execute(
        "SELECT COUNT(*) AS count FROM users"
    ).fetchone()["count"]

    try:
        cur = conn.execute("""
            INSERT INTO users
            (full_name, username, email, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            full_name,
            username,
            email,
            generate_password_hash(password),
            datetime.now().isoformat(timespec="seconds")
        ))

        uid = int(cur.lastrowid)

        if existing_user_count == 0:
            legacy_budget = conn.execute(
                "SELECT value FROM settings WHERE key='budget'"
            ).fetchone()

            budget_value = legacy_budget["value"] if legacy_budget else "10000"

            conn.execute(
                "UPDATE transactions SET user_id=? WHERE user_id IS NULL",
                (uid,)
            )
        else:
            budget_value = "10000"

        conn.execute(
            "INSERT INTO user_settings(user_id,key,value) VALUES(?,?,?)",
            (uid, "monthly_budget", budget_value)
        )

        conn.commit()

    except sqlite3.IntegrityError:
        conn.rollback()
        conn.close()
        return False, (
            "That username or email is already registered. "
            "Try logging in instead."
        )

    conn.close()
    return True, "Account created. You can now sign in."


# --------------------------------------------------
# PASSWORD RESET - EMAIL OTP
# --------------------------------------------------

def hash_reset_otp(email: str, otp: str) -> str:
    message = f"{email.lower()}:{otp}".encode("utf-8")
    return hmac.new(
        app.config["SECRET_KEY"].encode("utf-8"),
        message,
        hashlib.sha256
    ).hexdigest()


def send_reset_email(email: str, otp: str) -> None:
    username = os.getenv("MAIL_USERNAME", "").strip()
    password = os.getenv("MAIL_PASSWORD", "").strip()
    server = os.getenv("MAIL_SERVER", "smtp.gmail.com").strip()

    try:
        port = int(os.getenv("MAIL_PORT", "465"))
    except ValueError:
        raise RuntimeError("MAIL_PORT must be 465.")

    if not username or not password:
        raise RuntimeError("MAIL_USERNAME or MAIL_PASSWORD is missing in .env")

    message = EmailMessage()
    message["Subject"] = "Your SpendSmart Password Reset OTP"
    message["From"] = username
    message["To"] = email

    message.set_content(f"""Hello,

You requested a password reset for your SpendSmart account.

Your six-digit verification code is:

{otp}

This OTP expires in 5 minutes.
You have a maximum of 5 verification attempts.

If you did not request this password reset, please ignore this email.

Thank you,
SpendSmart Team
""")

    context = ssl.create_default_context()

    with smtplib.SMTP_SSL(server, port, context=context, timeout=30) as smtp:
        smtp.ehlo()
        smtp.login(username, password)
        smtp.send_message(message)

    app.logger.info("Password reset email sent successfully.")


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if session.get("user_id"):
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()

        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            flash("Please enter a valid email address.", "error")
            return render_template("forgot_password.html")

        conn = get_db()
        user = conn.execute(
            "SELECT id FROM users WHERE email=?",
            (email,)
        ).fetchone()

        generic_message = (
            "If an account exists for that email, "
            "a verification code will be sent shortly."
        )

        if user:
            now = datetime.now()

            existing = conn.execute(
                "SELECT created_at FROM password_reset_otps WHERE email=?",
                (email,)
            ).fetchone()

            if existing:
                try:
                    previous = datetime.fromisoformat(existing["created_at"])
                    if now - previous < timedelta(seconds=60):
                        conn.close()
                        flash(
                            "Please wait one minute before requesting another code.",
                            "error"
                        )
                        return render_template("forgot_password.html")
                except ValueError:
                    pass

            otp = f"{secrets.randbelow(1000000):06d}"
            otp_hash = hash_reset_otp(email, otp)
            expires = (now + timedelta(minutes=5)).isoformat()

            conn.execute("""
                INSERT INTO password_reset_otps
                (email, otp_hash, expires_at, attempts, created_at, verified)
                VALUES (?, ?, ?, 0, ?, 0)
                ON CONFLICT(email) DO UPDATE SET
                    otp_hash=excluded.otp_hash,
                    expires_at=excluded.expires_at,
                    attempts=0,
                    created_at=excluded.created_at,
                    verified=0
            """, (email, otp_hash, expires, now.isoformat()))

            conn.commit()
            conn.close()

            try:
                send_reset_email(email, otp)
            except Exception:
                app.logger.exception("Could not send password reset email")
                cleanup_conn = get_db()
                cleanup_conn.execute(
                    "DELETE FROM password_reset_otps WHERE email=?",
                    (email,)
                )
                cleanup_conn.commit()
                cleanup_conn.close()

                flash(
                    "We couldn't send the email right now. "
                    "Please check your email configuration and try again.",
                    "error"
                )
                return render_template("forgot_password.html")

            session.pop("reset_verified", None)
            session["reset_email"] = email
            flash(generic_message, "success")
            return redirect(url_for("verify_otp"))

        conn.close()
        flash(generic_message, "success")

    return render_template("forgot_password.html")


@app.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():
    if session.get("user_id"):
        return redirect(url_for("index"))

    email = session.get("reset_email")
    if not email:
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        otp = request.form.get("otp", "").strip()

        if not re.fullmatch(r"\d{6}", otp):
            flash("Enter the six-digit OTP.", "error")
            return render_template("verify_otp.html", email=email)

        conn = get_db()
        record = conn.execute(
            "SELECT * FROM password_reset_otps WHERE email=?",
            (email,)
        ).fetchone()

        if not record:
            conn.close()
            flash("Please request a new OTP.", "error")
            return redirect(url_for("forgot_password"))

        try:
            expiry = datetime.fromisoformat(record["expires_at"])
        except ValueError:
            expiry = datetime.min

        if datetime.now() > expiry:
            conn.execute(
                "DELETE FROM password_reset_otps WHERE email=?",
                (email,)
            )
            conn.commit()
            conn.close()
            session.pop("reset_email", None)
            session.pop("reset_verified", None)
            flash("Your OTP has expired. Please request a new one.", "error")
            return redirect(url_for("forgot_password"))

        if record["attempts"] >= 5:
            conn.close()
            flash("Too many incorrect attempts. Request a new OTP.", "error")
            return redirect(url_for("forgot_password"))

        submitted_hash = hash_reset_otp(email, otp)

        if not hmac.compare_digest(submitted_hash, record["otp_hash"]):
            conn.execute("""
                UPDATE password_reset_otps
                SET attempts=attempts+1 WHERE email=?
            """, (email,))
            conn.commit()
            conn.close()
            flash("Incorrect OTP. Please try again.", "error")
            return render_template("verify_otp.html", email=email)

        conn.execute(
            "UPDATE password_reset_otps SET verified=1 WHERE email=?",
            (email,)
        )
        conn.commit()
        conn.close()

        session["reset_verified"] = True
        return redirect(url_for("reset_password"))

    return render_template("verify_otp.html", email=email)


@app.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if session.get("user_id"):
        return redirect(url_for("index"))

    email = session.get("reset_email")
    if not email or not session.get("reset_verified"):
        return redirect(url_for("forgot_password"))

    conn = get_db()
    record = conn.execute(
        "SELECT * FROM password_reset_otps WHERE email=?",
        (email,)
    ).fetchone()

    if not record:
        conn.close()
        session.pop("reset_email", None)
        session.pop("reset_verified", None)
        flash("Please request a new OTP.", "error")
        return redirect(url_for("forgot_password"))

    try:
        expiry = datetime.fromisoformat(record["expires_at"])
    except ValueError:
        expiry = datetime.min

    if not record["verified"] or datetime.now() > expiry:
        conn.execute(
            "DELETE FROM password_reset_otps WHERE email=?",
            (email,)
        )
        conn.commit()
        conn.close()
        session.pop("reset_email", None)
        session.pop("reset_verified", None)
        flash("Your reset session expired. Please request a new OTP.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if len(password) < 8:
            conn.close()
            flash("Password must contain at least 8 characters.", "error")
            return render_template("reset_password.html")

        if password != confirm:
            conn.close()
            flash("Passwords do not match.", "error")
            return render_template("reset_password.html")

        conn.execute(
            "UPDATE users SET password_hash=? WHERE email=?",
            (generate_password_hash(password), email)
        )
        conn.execute(
            "DELETE FROM password_reset_otps WHERE email=?",
            (email,)
        )
        conn.commit()
        conn.close()

        session.pop("reset_email", None)
        session.pop("reset_verified", None)
        flash("Password changed successfully. Please sign in.", "success")
        return redirect(url_for("login"))

    conn.close()
    return render_template("reset_password.html")


# --------------------------------------------------
# BUDGET HELPERS
# --------------------------------------------------

def get_budget(conn: sqlite3.Connection, uid: int) -> float:
    row = conn.execute("""
        SELECT value FROM user_settings
        WHERE user_id=? AND key='monthly_budget'
    """, (uid,)).fetchone()
    return float(row["value"]) if row else 10000.0


def month_bounds(reference: date) -> tuple[date, date]:
    start = reference.replace(day=1)

    if reference.month == 12:
        end = date(reference.year + 1, 1, 1)
    else:
        end = date(reference.year, reference.month + 1, 1)

    return start, end


# --------------------------------------------------
# TRANSACTION HELPERS
# --------------------------------------------------

def serialize_transaction(row: sqlite3.Row) -> dict[str, Any]:
    category = CATEGORY_MAP.get(row["category"], CATEGORY_MAP["other"])
    custom_name = row["custom_name"] or ""

    return {
        "id": row["id"],
        "amount": round(float(row["amount"]), 2),
        "category": row["category"],
        "category_name": category["name"],
        "icon": category["icon"],
        "custom_name": custom_name,
        "display_name": (
            custom_name
            if row["category"] == "other" and custom_name
            else category["name"]
        ),
        "note": row["note"] or "",
        "tx_date": row["tx_date"],
    }


# --------------------------------------------------
# DASHBOARD SUMMARY
# --------------------------------------------------

def build_summary(uid: int) -> dict[str, Any]:
    conn = get_db()
    today = date.today()
    start, end = month_bounds(today)
    budget_value = get_budget(conn, uid)

    month_rows = conn.execute("""
        SELECT * FROM transactions
        WHERE user_id=? AND tx_date>=? AND tx_date<?
        ORDER BY tx_date DESC,id DESC
    """, (uid, start.isoformat(), end.isoformat())).fetchall()

    recent_rows = conn.execute("""
        SELECT * FROM transactions
        WHERE user_id=?
        ORDER BY tx_date DESC,id DESC LIMIT 10
    """, (uid,)).fetchall()

    trend_rows = conn.execute("""
        SELECT tx_date, SUM(amount) AS total
        FROM transactions
        WHERE user_id=? AND tx_date>=? AND tx_date<=?
        GROUP BY tx_date
    """, (
        uid,
        (today - timedelta(days=13)).isoformat(),
        today.isoformat()
    )).fetchall()

    trend_map = {row["tx_date"]: float(row["total"]) for row in trend_rows}
    trend = []

    for offset in range(13, -1, -1):
        day = today - timedelta(days=offset)
        trend.append({
            "label": day.strftime("%d %b"),
            "amount": round(trend_map.get(day.isoformat(), 0), 2)
        })

    spent = sum(float(row["amount"]) for row in month_rows)
    remaining = budget_value - spent
    spent_pct = spent / budget_value * 100 if budget_value else 0

    category_totals = []
    for key, name, icon in CATEGORIES:
        total = sum(
            float(row["amount"])
            for row in month_rows
            if row["category"] == key
        )
        category_totals.append({
            "id": key,
            "name": name,
            "icon": icon,
            "amount": round(total, 2)
        })

    category_totals.sort(key=lambda item: item["amount"], reverse=True)

    top_category = next(
        (item for item in category_totals if item["amount"] > 0),
        None
    )

    recent = [serialize_transaction(row) for row in recent_rows]

    # Financial health score: budget discipline (40), savings habit (30),
    # savings-goal progress (20), and setup/tracking habits (10).
    monthly_income = float(conn.execute("""
        SELECT COALESCE(SUM(amount),0) AS total
        FROM income_entries
        WHERE user_id=? AND substr(entry_date,1,7)=?
    """, (uid, today.strftime("%Y-%m"))).fetchone()["total"])

    if budget_value <= 0:
        budget_score = 20.0
    elif spent_pct <= 70:
        budget_score = 40.0
    elif spent_pct <= 90:
        budget_score = 32.0
    elif spent_pct <= 100:
        budget_score = 24.0
    elif spent_pct <= 120:
        budget_score = 10.0
    else:
        budget_score = 0.0

    if monthly_income > 0:
        savings_rate = max(0.0, (monthly_income - spent) / monthly_income)
        savings_score = min(30.0, savings_rate / 0.20 * 30.0)
    else:
        savings_rate = None
        savings_score = 15.0

    goal_rows = conn.execute("""
        SELECT target_amount,saved_amount
        FROM savings_goals WHERE user_id=?
    """, (uid,)).fetchall()

    if goal_rows:
        average_goal_progress = sum(
            min(1.0, float(row["saved_amount"]) / float(row["target_amount"]))
            for row in goal_rows if float(row["target_amount"]) > 0
        ) / len(goal_rows)
        goals_score = average_goal_progress * 20.0
    else:
        average_goal_progress = None
        goals_score = 10.0

    tracking_score = (
        10.0 if monthly_income > 0 and budget_value > 0
        else 6.0 if monthly_income > 0 or budget_value > 0
        else 3.0
    )
    health_breakdown = {
        "budget_discipline": round(budget_score, 1),
        "savings_habit": round(savings_score, 1),
        "savings_goals": round(goals_score, 1),
        "tracking_habits": round(tracking_score, 1),
        "monthly_income": round(monthly_income, 2),
        "savings_rate": round(savings_rate * 100, 1) if savings_rate is not None else None,
        "average_goal_progress": round(average_goal_progress * 100, 1) if average_goal_progress is not None else None,
    }
    health = max(0, min(100, round(
        budget_score + savings_score + goals_score + tracking_score
    )))

    conn.close()

    return {
        "budget": round(budget_value, 2),
        "spent": round(spent, 2),
        "remaining": round(remaining, 2),
        "spent_pct": round(spent_pct, 1),
        "health": health,
        "health_breakdown": health_breakdown,
        "monthly_income": round(monthly_income, 2),
        "transaction_count": len(month_rows),
        "top_category": top_category,
        "by_category": category_totals,
        "trend": trend,
        "recent": recent,
    }


# --------------------------------------------------
# TRANSACTION HISTORY
# --------------------------------------------------

def history_query(
    uid: int,
    period: str,
    day_value: str,
    month_value: str,
    year_value: str
) -> dict[str, Any]:

    today = date.today()
    clauses = ["user_id=?"]
    params: list[Any] = [uid]
    label = "All time"

    if period == "day":
        try:
            selected = date.fromisoformat(day_value)
        except ValueError:
            selected = today

        clauses.append("tx_date=?")
        params.append(selected.isoformat())
        label = selected.strftime("%d %B %Y")

    elif period == "month":
        try:
            selected = date.fromisoformat(month_value + "-01")
        except ValueError:
            selected = today.replace(day=1)

        start, end = month_bounds(selected)
        clauses.extend(["tx_date>=?", "tx_date<?"])
        params.extend([start.isoformat(), end.isoformat()])
        label = selected.strftime("%B %Y")

    elif period == "year":
        try:
            selected_year = int(year_value)
            if selected_year < 1900 or selected_year > 2200:
                raise ValueError
        except (TypeError, ValueError):
            selected_year = today.year

        clauses.extend(["tx_date>=?", "tx_date<?"])
        params.extend([
            f"{selected_year:04d}-01-01",
            f"{selected_year + 1:04d}-01-01"
        ])
        label = str(selected_year)

    else:
        period = "all"

    conn = get_db()
    rows = conn.execute(f"""
        SELECT * FROM transactions
        WHERE {' AND '.join(clauses)}
        ORDER BY tx_date DESC,id DESC
    """, params).fetchall()

    transactions = [serialize_transaction(row) for row in rows]
    total = sum(item["amount"] for item in transactions)
    grouped: dict[str, dict[str, Any]] = {}

    for item in transactions:
        key = item["category"]
        if key not in grouped:
            grouped[key] = {
                "id": key,
                "name": item["category_name"],
                "icon": item["icon"],
                "amount": 0.0
            }
        grouped[key]["amount"] += item["amount"]

    by_category = sorted(
        grouped.values(),
        key=lambda item: item["amount"],
        reverse=True
    )

    for item in by_category:
        item["amount"] = round(item["amount"], 2)

    conn.close()

    return {
        "period": period,
        "label": label,
        "total": round(total, 2),
        "count": len(transactions),
        "transactions": transactions,
        "by_category": by_category,
    }


# --------------------------------------------------
# MAIN PAGE
# --------------------------------------------------

@app.route("/")
def index():
    if not session.get("user_id"):
        return redirect(url_for("login"))

    return render_template(
        "index.html",
        full_name=session.get("full_name", "Student"),
        username=session.get("username", "student")
    )


# --------------------------------------------------
# REGISTER
# --------------------------------------------------

@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("index"))

    if request.method == "POST":
        ok, message = create_user(
            request.form.get("full_name", ""),
            request.form.get("username", ""),
            request.form.get("email", ""),
            request.form.get("password", "")
        )

        if ok:
            flash(message, "success")
            return redirect(url_for("login"))

        flash(message, "error")

    return render_template("auth.html", mode="register")


# --------------------------------------------------
# LOGIN
# --------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("index"))

    if request.method == "POST":
        identity = request.form.get("identity", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE username=? OR email=?",
            (identity, identity)
        ).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["full_name"] = user["full_name"]
            session["username"] = user["username"]
            return redirect(url_for("index"))

        flash("Incorrect username/email or password.", "error")

    return render_template("auth.html", mode="login")


# --------------------------------------------------
# LOGOUT
# --------------------------------------------------

@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("login"))


# --------------------------------------------------
# API: DASHBOARD SUMMARY
# --------------------------------------------------

@app.get("/api/summary")
@login_required
def api_summary():
    return jsonify(build_summary(current_user_id()))


# --------------------------------------------------
# API: CUSTOM EXPENSE NAMES
# --------------------------------------------------

@app.get("/api/custom-names")
@login_required
def api_custom_names():
    conn = get_db()
    rows = conn.execute("""
        SELECT name FROM custom_expense_names
        WHERE user_id=?
        ORDER BY name COLLATE NOCASE
    """, (current_user_id(),)).fetchall()
    conn.close()
    return jsonify(names=[row["name"] for row in rows])


# --------------------------------------------------
# API: TRANSACTIONS
# --------------------------------------------------

@app.route("/api/transactions", methods=["GET", "POST"])
@login_required
def api_transactions():
    uid = current_user_id()

    if request.method == "GET":
        return jsonify(history_query(
            uid,
            request.args.get("period", "all"),
            request.args.get("date", date.today().isoformat()),
            request.args.get("month", date.today().strftime("%Y-%m")),
            request.args.get("year", str(date.today().year))
        ))

    payload = request.get_json(silent=True) or {}

    try:
        amount = float(payload.get("amount", 0))
    except (TypeError, ValueError):
        amount = 0

    category = str(payload.get("category", "other"))
    note = str(payload.get("note", "")).strip()[:120]
    tx_date = str(payload.get("date", date.today().isoformat()))
    custom_name = str(payload.get("other_name", "")).strip()[:60]

    valid_categories = {item[0] for item in CATEGORIES}

    if amount <= 0:
        return jsonify(error="Enter an amount greater than 0."), 400

    if category not in valid_categories:
        return jsonify(error="Choose a valid category."), 400

    try:
        date.fromisoformat(tx_date)
    except ValueError:
        return jsonify(error="Choose a valid transaction date."), 400

    if category == "other" and not custom_name:
        return jsonify(error="Enter the name of this Other expense."), 400

    if category != "other":
        custom_name = ""

    conn = get_db()

    if custom_name:
        normalized = " ".join(custom_name.casefold().split())
        conn.execute("""
            INSERT OR IGNORE INTO custom_expense_names
            (user_id,name,normalized_name,created_at)
            VALUES(?,?,?,?)
        """, (
            uid,
            custom_name,
            normalized,
            datetime.now().isoformat(timespec="seconds")
        ))

    conn.execute("""
        INSERT INTO transactions
        (user_id,amount,category,note,tx_date,custom_name)
        VALUES(?,?,?,?,?,?)
    """, (uid, amount, category, note, tx_date, custom_name))

    conn.commit()
    conn.close()

    return jsonify(ok=True, summary=build_summary(uid))


# --------------------------------------------------
# API: DELETE TRANSACTION
# --------------------------------------------------

@app.delete("/api/transactions/<int:tx_id>")
@login_required
def delete_transaction(tx_id: int):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM transactions WHERE id=? AND user_id=?",
        (tx_id, current_user_id())
    )
    conn.commit()
    conn.close()

    if cur.rowcount == 0:
        return jsonify(error="Transaction not found."), 404

    return jsonify(ok=True, summary=build_summary(current_user_id()))


# --------------------------------------------------
# API: UPDATE BUDGET
# --------------------------------------------------

@app.post("/api/budget")
@login_required
def api_budget():
    payload = request.get_json(silent=True) or {}

    try:
        value = float(payload.get("budget", -1))
    except (TypeError, ValueError):
        value = -1

    if value < 0:
        return jsonify(error="Budget must be zero or more."), 400

    conn = get_db()
    conn.execute("""
        INSERT INTO user_settings(user_id,key,value)
        VALUES(?,?,?)
        ON CONFLICT(user_id,key)
        DO UPDATE SET value=excluded.value
    """, (current_user_id(), "monthly_budget", str(value)))
    conn.commit()
    conn.close()

    return jsonify(ok=True, summary=build_summary(current_user_id()))


# --------------------------------------------------
# API: LOAD DEMO DATA
# --------------------------------------------------

@app.post("/api/demo")
@login_required
def api_demo():
    uid = current_user_id()
    conn = get_db()

    existing = conn.execute(
        "SELECT COUNT(*) AS count FROM transactions WHERE user_id=?",
        (uid,)
    ).fetchone()["count"]

    if existing:
        conn.close()
        return jsonify(error=(
            "You already have transactions. "
            "Delete your entries first to load demo data."
        )), 400

    today = date.today()
    sample_by_month = [
        ("food", 145, "Canteen lunch", ""),
        ("travel", 65, "Bus fare", ""),
        ("college", 380, "Project materials", ""),
        ("other", 90, "Printing & Photocopy", ""),
    ]

    for months_ago in range(11, -1, -1):
        month_index = today.year * 12 + today.month - 1 - months_ago
        year = month_index // 12
        month = month_index % 12 + 1
        day_one = date(year, month, 1)

        for index, (category, amount, note, _) in enumerate(sample_by_month):
            day_num = [3, 8, 14, 21][index]
            max_day = (month_bounds(day_one)[1] - timedelta(days=1)).day
            tx_day = min(day_num, max_day)
            tx_date = date(year, month, tx_day)

            if tx_date > today:
                continue

            custom_name = note if category == "other" else ""

            if custom_name:
                normalized = " ".join(custom_name.casefold().split())
                conn.execute("""
                    INSERT OR IGNORE INTO custom_expense_names
                    (user_id,name,normalized_name,created_at)
                    VALUES(?,?,?,?)
                """, (
                    uid, custom_name, normalized,
                    datetime.now().isoformat(timespec="seconds")
                ))

            conn.execute("""
                INSERT INTO transactions
                (user_id,amount,category,note,tx_date,custom_name)
                VALUES(?,?,?,?,?,?)
            """, (
                uid,
                amount + ((months_ago * 17) % 100),
                category,
                "Sample student expense" if category != "other" else "College printout",
                tx_date.isoformat(),
                custom_name
            ))

    conn.execute("""
        INSERT INTO user_settings(user_id,key,value)
        VALUES(?,?,?)
        ON CONFLICT(user_id,key)
        DO UPDATE SET value=excluded.value
    """, (uid, "monthly_budget", "10000"))

    conn.commit()
    conn.close()

    return jsonify(ok=True, summary=build_summary(uid))


# --------------------------------------------------
# API: RESET USER DATA
# --------------------------------------------------

@app.post("/api/reset")
@login_required
def api_reset():
    uid = current_user_id()
    conn = get_db()

    conn.execute("DELETE FROM transactions WHERE user_id=?", (uid,))
    conn.execute("DELETE FROM custom_expense_names WHERE user_id=?", (uid,))

    conn.execute("""
        INSERT INTO user_settings(user_id,key,value)
        VALUES(?,?,?)
        ON CONFLICT(user_id,key)
        DO UPDATE SET value=excluded.value
    """, (uid, "monthly_budget", "10000"))

    conn.commit()
    conn.close()

    return jsonify(ok=True, summary=build_summary(uid))


# --------------------------------------------------
# STUDENT FINANCE PLANNER HELPERS
# --------------------------------------------------

def _planner_json_error(message, status=400):
    return jsonify(ok=False, error=message), status


def _valid_date(value):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _setting(uid, key, default=""):
    conn = get_db()
    row = conn.execute(
        "SELECT value FROM user_settings WHERE user_id=? AND key=?",
        (uid, key)
    ).fetchone()
    conn.close()
    return row["value"] if row else default


def _save_setting(uid, key, value):
    conn = get_db()
    conn.execute("""
        INSERT INTO user_settings(user_id,key,value) VALUES(?,?,?)
        ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value
    """, (uid, key, str(value)))
    conn.commit()
    conn.close()


# --------------------------------------------------
# API: PLANNER DASHBOARD
# --------------------------------------------------

@app.get("/api/planner")
@login_required
def api_planner():
    uid = current_user_id()
    today = date.today()
    month = today.strftime("%Y-%m")
    budget_month = request.args.get("budget_month", month)

    if not re.fullmatch(r"\d{4}-\d{2}", budget_month):
        budget_month = month

    conn = get_db()

    incomes = conn.execute("""
        SELECT id,amount,source,entry_date,note
        FROM income_entries
        WHERE user_id=? AND substr(entry_date,1,7)=?
        ORDER BY entry_date DESC,id DESC
    """, (uid, month)).fetchall()

    goals = conn.execute("""
        SELECT id,name,target_amount,saved_amount,deadline
        FROM savings_goals WHERE user_id=? ORDER BY id DESC
    """, (uid,)).fetchall()

    budgets = conn.execute("""
        SELECT category,amount FROM category_budgets
        WHERE user_id=? AND month=? ORDER BY category
    """, (uid, budget_month)).fetchall()

    reminders = conn.execute("""
        SELECT id,title,amount,due_date,paid FROM bill_reminders
        WHERE user_id=? ORDER BY paid ASC,due_date ASC LIMIT 30
    """, (uid,)).fetchall()

    expense_rows = conn.execute("""
        SELECT category,COALESCE(SUM(amount),0) AS total
        FROM transactions
        WHERE user_id=? AND substr(tx_date,1,7)=?
        GROUP BY category
    """, (uid, month)).fetchall()

    budget_expense_rows = conn.execute("""
        SELECT category,COALESCE(SUM(amount),0) AS total
        FROM transactions
        WHERE user_id=? AND substr(tx_date,1,7)=?
        GROUP BY category
    """, (uid, budget_month)).fetchall()

    semester = conn.execute(
        "SELECT name,start_date,end_date FROM semester_settings WHERE user_id=?",
        (uid,)
    ).fetchone()

    active_challenge = conn.execute("""
        SELECT id,start_date,end_date,goal_days
        FROM no_spend_challenges
        WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1
    """, (uid,)).fetchone()

    today_spent = conn.execute("""
        SELECT COALESCE(SUM(amount),0) AS n
        FROM transactions WHERE user_id=? AND tx_date=?
    """, (uid, today.isoformat())).fetchone()["n"]

    recurring_rows = conn.execute("""
        SELECT id,title,category,amount,due_day,note,active,last_recorded_month
        FROM recurring_expenses
        WHERE user_id=? ORDER BY active DESC,due_day ASC,id DESC
    """, (uid,)).fetchall()

    conn.close()

    income_total = sum(float(x["amount"]) for x in incomes)
    expense_map = {r["category"]: float(r["total"]) for r in expense_rows}
    budget_expense_map = {
        r["category"]: float(r["total"]) for r in budget_expense_rows
    }

    needs_categories = {"food", "travel", "college", "groceries", "health"}
    wants_categories = {
        "shopping", "entertainment", "subscriptions", "fitness", "other"
    }

    needs = sum(v for k, v in expense_map.items() if k in needs_categories)
    wants = sum(v for k, v in expense_map.items() if k in wants_categories)
    total_spent = needs + wants
    saved = max(0, income_total - total_spent)

    semester_data = None
    if semester and semester["start_date"] and semester["end_date"]:
        conn = get_db()
        row = conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS spent,COUNT(*) AS count
            FROM transactions
            WHERE user_id=? AND tx_date BETWEEN ? AND ?
        """, (uid, semester["start_date"], semester["end_date"])).fetchone()
        conn.close()

        semester_data = {
            "name": semester["name"],
            "start_date": semester["start_date"],
            "end_date": semester["end_date"],
            "spent": float(row["spent"]),
            "count": int(row["count"])
        }

    challenge_data = None
    if active_challenge:
        start = _valid_date(active_challenge["start_date"])
        end = _valid_date(active_challenge["end_date"])

        if start and end:
            effective_end = min(today, end)

            if effective_end >= start:
                conn = get_db()
                spent_days = conn.execute("""
                    SELECT COUNT(DISTINCT tx_date) AS n
                    FROM transactions
                    WHERE user_id=? AND tx_date BETWEEN ? AND ?
                """, (uid, start.isoformat(), effective_end.isoformat())).fetchone()["n"]
                conn.close()

                elapsed = (effective_end - start).days + 1
                challenge_data = {
                    "id": active_challenge["id"],
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "goal_days": int(active_challenge["goal_days"]),
                    "elapsed_days": elapsed,
                    "no_spend_days": max(0, elapsed - int(spent_days)),
                    "days_with_spending": int(spent_days)
                }

    return jsonify(
        ok=True,
        month=month,
        incomes=[dict(x) for x in incomes],
        income_total=income_total,
        goals=[dict(x) for x in goals],
        category_budgets=[dict(x) for x in budgets],
        category_spending=expense_map,
        category_budget_spending=budget_expense_map,
        budget_month=budget_month,
        reminders=[dict(x) for x in reminders],
        recurring_expenses=[
            {
                **dict(x),
                "recorded_this_month": x["last_recorded_month"] == month
            }
            for x in recurring_rows
        ],
        daily_limit=float(_setting(uid, "daily_limit", "0") or 0),
        today_spent=float(today_spent),
        semester=semester_data,
        fifty_rule={
            "income": income_total,
            "needs": needs,
            "wants": wants,
            "saved": saved,
            "needs_target": income_total * .5,
            "wants_target": income_total * .3,
            "savings_target": income_total * .2,
            "needs_percent": needs / income_total * 100 if income_total else 0,
            "wants_percent": wants / income_total * 100 if income_total else 0,
            "saved_percent": saved / income_total * 100 if income_total else 0
        },
        challenge=challenge_data
    )


# --------------------------------------------------
# API: INCOME TRACKER
# --------------------------------------------------

@app.post("/api/incomes")
@login_required
def api_add_income():
    data = request.get_json(silent=True) or {}

    try:
        amount = float(data.get("amount", 0))
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid income amount.")

    source = str(data.get("source", "")).strip()[:80]
    entry_date = str(data.get("date", ""))
    note = str(data.get("note", "")).strip()[:160]

    if (
        amount <= 0 or amount > 100000000
        or not source or not _valid_date(entry_date)
    ):
        return _planner_json_error(
            "Enter a valid amount, income source and date."
        )

    conn = get_db()
    conn.execute("""
        INSERT INTO income_entries
        (user_id,amount,source,entry_date,note,created_at)
        VALUES(?,?,?,?,?,?)
    """, (
        current_user_id(), amount, source, entry_date, note,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.delete("/api/incomes/<int:item_id>")
@login_required
def api_delete_income(item_id):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM income_entries WHERE id=? AND user_id=?",
        (item_id, current_user_id())
    )
    conn.commit()
    conn.close()

    if not cur.rowcount:
        return _planner_json_error("Income entry not found.", 404)

    return jsonify(ok=True)


# --------------------------------------------------
# API: SAVINGS GOALS
# --------------------------------------------------

@app.post("/api/goals")
@login_required
def api_add_goal():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()[:80]
    deadline = str(data.get("deadline", "")).strip()

    try:
        target = float(data.get("target_amount", 0))
        saved = float(data.get("saved_amount", 0) or 0)
    except (TypeError, ValueError):
        return _planner_json_error("Enter valid goal amounts.")

    if (
        not name or target <= 0 or saved < 0 or saved > target
        or (deadline and not _valid_date(deadline))
    ):
        return _planner_json_error(
            "Check the goal name, amounts and deadline."
        )

    conn = get_db()
    conn.execute("""
        INSERT INTO savings_goals
        (user_id,name,target_amount,saved_amount,deadline,created_at)
        VALUES(?,?,?,?,?,?)
    """, (
        current_user_id(), name, target, saved, deadline,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.patch("/api/goals/<int:item_id>")
@login_required
def api_update_goal(item_id):
    data = request.get_json(silent=True) or {}

    try:
        saved = float(data.get("saved_amount", -1))
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid saved amount.")

    conn = get_db()
    row = conn.execute(
        "SELECT target_amount FROM savings_goals WHERE id=? AND user_id=?",
        (item_id, current_user_id())
    ).fetchone()

    if not row:
        conn.close()
        return _planner_json_error("Savings goal not found.", 404)

    if saved < 0 or saved > float(row["target_amount"]):
        conn.close()
        return _planner_json_error(
            "Saved amount must be between zero and the target."
        )

    conn.execute(
        "UPDATE savings_goals SET saved_amount=? WHERE id=? AND user_id=?",
        (saved, item_id, current_user_id())
    )
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.delete("/api/goals/<int:item_id>")
@login_required
def api_delete_goal(item_id):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM savings_goals WHERE id=? AND user_id=?",
        (item_id, current_user_id())
    )
    conn.commit()
    conn.close()

    if not cur.rowcount:
        return _planner_json_error("Savings goal not found.", 404)

    return jsonify(ok=True)


# --------------------------------------------------
# API: CATEGORY-WISE BUDGET
# --------------------------------------------------

@app.post("/api/category-budgets")
@login_required
def api_save_category_budget():
    data = request.get_json(silent=True) or {}
    category = str(data.get("category", ""))
    month = str(data.get("month", date.today().strftime("%Y-%m")))

    try:
        amount = float(data.get("amount", 0))
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid budget amount.")

    valid_categories = {c[0] for c in CATEGORIES}

    if (
        category not in valid_categories
        or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month)
        or amount <= 0
    ):
        return _planner_json_error(
            "Choose a valid category, month and positive budget."
        )

    conn = get_db()
    conn.execute("""
        INSERT INTO category_budgets(user_id,category,month,amount)
        VALUES(?,?,?,?)
        ON CONFLICT(user_id,category,month)
        DO UPDATE SET amount=excluded.amount
    """, (current_user_id(), category, month, amount))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


# --------------------------------------------------
# API: BILL REMINDERS
# --------------------------------------------------

@app.post("/api/bill-reminders")
@login_required
def api_add_reminder():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:100]
    due = str(data.get("due_date", ""))

    try:
        amount = float(data.get("amount", 0) or 0)
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid bill amount.")

    if not title or not _valid_date(due) or amount < 0:
        return _planner_json_error(
            "Enter a reminder title, valid due date and amount."
        )

    conn = get_db()
    conn.execute("""
        INSERT INTO bill_reminders
        (user_id,title,amount,due_date,created_at)
        VALUES(?,?,?,?,?)
    """, (
        current_user_id(), title, amount, due,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.patch("/api/bill-reminders/<int:item_id>")
@login_required
def api_toggle_reminder(item_id):
    data = request.get_json(silent=True) or {}
    paid = 1 if data.get("paid") else 0

    conn = get_db()
    cur = conn.execute(
        "UPDATE bill_reminders SET paid=? WHERE id=? AND user_id=?",
        (paid, item_id, current_user_id())
    )
    conn.commit()
    conn.close()

    if not cur.rowcount:
        return _planner_json_error("Reminder not found.", 404)

    return jsonify(ok=True)


@app.delete("/api/bill-reminders/<int:item_id>")
@login_required
def api_delete_reminder(item_id):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM bill_reminders WHERE id=? AND user_id=?",
        (item_id, current_user_id())
    )
    conn.commit()
    conn.close()

    if not cur.rowcount:
        return _planner_json_error("Reminder not found.", 404)

    return jsonify(ok=True)


# --------------------------------------------------
# API: DAILY LIMIT AND SEMESTER SETTINGS
# --------------------------------------------------

@app.post("/api/planner/settings")
@login_required
def api_planner_settings():
    data = request.get_json(silent=True) or {}

    try:
        daily_limit = float(data.get("daily_limit", 0))
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid daily spending limit.")

    if daily_limit < 0 or daily_limit > 100000000:
        return _planner_json_error("Daily limit cannot be negative.")

    name = str(
        data.get("semester_name", "Current semester")
    ).strip()[:80] or "Current semester"

    start = str(data.get("semester_start", ""))
    end = str(data.get("semester_end", ""))

    # Validate all values BEFORE saving any setting.
    if (
        bool(start) != bool(end)
        or (
            start and (
                not _valid_date(start)
                or not _valid_date(end)
                or start > end
            )
        )
    ):
        return _planner_json_error(
            "Choose a valid semester start and end date."
        )

    uid = current_user_id()
    conn = get_db()

    conn.execute("""
        INSERT INTO user_settings(user_id,key,value)
        VALUES(?,?,?)
        ON CONFLICT(user_id,key)
        DO UPDATE SET value=excluded.value
    """, (uid, "daily_limit", str(daily_limit)))

    conn.execute("""
        INSERT INTO semester_settings(user_id,name,start_date,end_date)
        VALUES(?,?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET
            name=excluded.name,
            start_date=excluded.start_date,
            end_date=excluded.end_date
    """, (uid, name, start, end))

    conn.commit()
    conn.close()
    return jsonify(ok=True)


# --------------------------------------------------
# API: NO-SPEND CHALLENGE
# --------------------------------------------------

@app.post("/api/no-spend-challenge")
@login_required
def api_start_challenge():
    data = request.get_json(silent=True) or {}
    start = str(data.get("start_date", date.today().isoformat()))
    end = str(data.get("end_date", ""))

    try:
        goal_days = int(data.get("goal_days", 0))
    except (TypeError, ValueError):
        return _planner_json_error(
            "Enter a valid number of challenge days."
        )

    if (
        not _valid_date(start) or not _valid_date(end)
        or start > end or not 1 <= goal_days <= 366
    ):
        return _planner_json_error(
            "Choose valid challenge dates and a goal from 1 to 366 days."
        )

    conn = get_db()
    conn.execute(
        "UPDATE no_spend_challenges SET active=0 WHERE user_id=?",
        (current_user_id(),)
    )
    conn.execute("""
        INSERT INTO no_spend_challenges
        (user_id,start_date,end_date,goal_days,created_at,active)
        VALUES(?,?,?,?,?,1)
    """, (
        current_user_id(), start, end, goal_days,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


# --------------------------------------------------
# RECURRING EXPENSES
# --------------------------------------------------

@app.post("/api/recurring")
@login_required
def api_add_recurring():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:100]
    category = str(data.get("category", "other")).strip()
    note = str(data.get("note", "")).strip()[:120]
    valid_categories = {item[0] for item in CATEGORIES}

    try:
        amount = float(data.get("amount", 0))
        due_day = int(data.get("due_day", 1))
    except (TypeError, ValueError):
        return _planner_json_error("Enter a valid amount and due day.")

    if (
        not title or category not in valid_categories
        or amount <= 0 or amount > 100000000
        or not 1 <= due_day <= 28
    ):
        return _planner_json_error(
            "Enter a title, valid category, positive amount and due day from 1 to 28."
        )

    conn = get_db()
    conn.execute("""
        INSERT INTO recurring_expenses
        (user_id,title,category,amount,due_day,note,created_at)
        VALUES(?,?,?,?,?,?,?)
    """, (
        current_user_id(), title, category, amount, due_day, note,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.patch("/api/recurring/<int:item_id>")
@login_required
def api_toggle_recurring(item_id):
    data = request.get_json(silent=True) or {}
    active = 1 if data.get("active") else 0
    conn = get_db()
    cur = conn.execute("""
        UPDATE recurring_expenses SET active=?
        WHERE id=? AND user_id=?
    """, (active, item_id, current_user_id()))
    conn.commit()
    conn.close()
    if not cur.rowcount:
        return _planner_json_error("Recurring expense not found.", 404)
    return jsonify(ok=True)


@app.delete("/api/recurring/<int:item_id>")
@login_required
def api_delete_recurring(item_id):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM recurring_expenses WHERE id=? AND user_id=?",
        (item_id, current_user_id())
    )
    conn.commit()
    conn.close()
    if not cur.rowcount:
        return _planner_json_error("Recurring expense not found.", 404)
    return jsonify(ok=True)


@app.post("/api/recurring/<int:item_id>/record")
@login_required
def api_record_recurring(item_id):
    uid = current_user_id()
    month = date.today().strftime("%Y-%m")
    today = date.today().isoformat()
    conn = get_db()
    item = conn.execute("""
        SELECT * FROM recurring_expenses
        WHERE id=? AND user_id=? AND active=1
    """, (item_id, uid)).fetchone()

    if not item:
        conn.close()
        return _planner_json_error("Active recurring expense not found.", 404)

    if item["last_recorded_month"] == month:
        conn.close()
        return _planner_json_error(
            "This recurring expense has already been recorded for this month."
        )

    custom_name = item["title"] if item["category"] == "other" else ""
    if custom_name:
        normalized = " ".join(custom_name.casefold().split())
        conn.execute("""
            INSERT OR IGNORE INTO custom_expense_names
            (user_id,name,normalized_name,created_at)
            VALUES(?,?,?,?)
        """, (
            uid, custom_name, normalized,
            datetime.now().isoformat(timespec="seconds")
        ))
    recurring_note = (
        f"Recurring payment: {item['title']}"
        + (f" · {item['note']}" if item["note"] else "")
    )[:120]
    conn.execute("""
        INSERT INTO transactions
        (user_id,amount,category,note,tx_date,custom_name)
        VALUES(?,?,?,?,?,?)
    """, (
        uid, float(item["amount"]), item["category"],
        recurring_note, today, custom_name
    ))
    conn.execute("""
        UPDATE recurring_expenses SET last_recorded_month=?
        WHERE id=? AND user_id=?
    """, (month, item_id, uid))
    conn.commit()
    conn.close()
    return jsonify(ok=True, summary=build_summary(uid))


# --------------------------------------------------
# SMART IN-APP AND BROWSER NOTIFICATIONS
# --------------------------------------------------

@app.get("/api/notifications")
@login_required
def api_notifications():
    uid = current_user_id()
    today = date.today()
    month = today.strftime("%Y-%m")
    notices = []
    conn = get_db()

    try:
        budget = get_budget(conn, uid)
        spent = float(conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS total FROM transactions
            WHERE user_id=? AND substr(tx_date,1,7)=?
        """, (uid, month)).fetchone()["total"])

        if budget > 0 and spent / budget >= 0.8:
            pct = round(spent / budget * 100)
            notices.append({
                "id": f"budget-{month}", "type": "budget",
                "level": "warning" if spent <= budget else "danger",
                "title": "Monthly budget alert",
                "message": f"You have used {pct}% of your monthly budget.",
                "date": today.isoformat()
            })

        daily_limit_row = conn.execute("""
            SELECT value FROM user_settings
            WHERE user_id=? AND key='daily_limit'
        """, (uid,)).fetchone()
        daily_limit = float(daily_limit_row["value"]) if daily_limit_row else 0
        today_spent = float(conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS total FROM transactions
            WHERE user_id=? AND tx_date=?
        """, (uid, today.isoformat())).fetchone()["total"])
        if daily_limit > 0 and today_spent > daily_limit:
            notices.append({
                "id": f"daily-{today.isoformat()}", "type": "daily",
                "level": "danger", "title": "Daily limit exceeded",
                "message": f"Today's spending is ₹{today_spent - daily_limit:,.2f} above your daily limit.",
                "date": today.isoformat()
            })

        reminders = conn.execute("""
            SELECT id,title,amount,due_date FROM bill_reminders
            WHERE user_id=? AND paid=0 ORDER BY due_date LIMIT 50
        """, (uid,)).fetchall()
        for row in reminders:
            due = _valid_date(row["due_date"])
            if not due:
                continue
            days_left = (due - today).days
            if -365 <= days_left <= 7:
                status = "overdue" if days_left < 0 else "due soon"
                notices.append({
                    "id": f"bill-{row['id']}", "type": "bill",
                    "level": "danger" if days_left < 0 else "warning",
                    "title": f"Bill {status}: {row['title']}",
                    "message": (
                        f"₹{float(row['amount']):,.2f} · "
                        + ("Overdue by " + str(abs(days_left)) + " day(s)." if days_left < 0
                           else "Due today." if days_left == 0
                           else "Due in " + str(days_left) + " day(s).")
                    ),
                    "date": row["due_date"]
                })

        recurring = conn.execute("""
            SELECT id,title,amount,due_day,last_recorded_month
            FROM recurring_expenses
            WHERE user_id=? AND active=1
        """, (uid,)).fetchall()
        for row in recurring:
            if row["last_recorded_month"] == month:
                continue
            due = date(today.year, today.month, int(row["due_day"]))
            days_left = (due - today).days
            if -30 <= days_left <= 7:
                notices.append({
                    "id": f"recurring-{row['id']}-{month}", "type": "recurring",
                    "level": "warning" if days_left >= 0 else "danger",
                    "title": f"Recurring payment: {row['title']}",
                    "message": (
                        f"₹{float(row['amount']):,.2f} · "
                        + ("Due today." if days_left == 0
                           else "Due in " + str(days_left) + " day(s)." if days_left > 0
                           else "Not recorded this month; scheduled day has passed.")
                    ),
                    "date": due.isoformat()
                })

        category_rows = conn.execute("""
            SELECT category,amount FROM category_budgets
            WHERE user_id=? AND month=?
        """, (uid, month)).fetchall()
        category_names = {item[0]: item[1] for item in CATEGORIES}
        for row in category_rows:
            category_spent = float(conn.execute("""
                SELECT COALESCE(SUM(amount),0) AS total FROM transactions
                WHERE user_id=? AND category=? AND substr(tx_date,1,7)=?
            """, (uid, row["category"], month)).fetchone()["total"])
            ratio = category_spent / float(row["amount"]) if row["amount"] else 0
            if ratio >= 0.8:
                notices.append({
                    "id": f"category-{row['category']}-{month}",
                    "type": "category", "level": "danger" if ratio > 1 else "warning",
                    "title": f"{category_names.get(row['category'], row['category'])} budget alert",
                    "message": f"You have used {round(ratio * 100)}% of this category's monthly limit.",
                    "date": today.isoformat()
                })

        goals = conn.execute("""
            SELECT id,name,target_amount,saved_amount FROM savings_goals
            WHERE user_id=?
        """, (uid,)).fetchall()
        for goal in goals:
            target = float(goal["target_amount"])
            saved = float(goal["saved_amount"])
            if target > 0 and saved >= target:
                notices.append({
                    "id": f"goal-{goal['id']}", "type": "goal",
                    "level": "success", "title": f"Goal achieved: {goal['name']}",
                    "message": "Congratulations! You reached your savings target.",
                    "date": today.isoformat()
                })
    finally:
        conn.close()

    notices.sort(key=lambda item: (
        {"danger": 0, "warning": 1, "success": 2}.get(item["level"], 3),
        item["date"]
    ))
    return jsonify(ok=True, notifications=notices[:30])


# --------------------------------------------------
# SMART CSV / EXCEL EXPENSE IMPORT
# --------------------------------------------------

def _normalize_import_header(value):
    """Convert column headings to a common format."""
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _parse_import_date(value):
    """Accept common date formats and Excel date values."""

    if isinstance(value, datetime):
        return value.date().isoformat()

    if isinstance(value, date):
        return value.isoformat()

    if isinstance(value, (int, float)):
        try:
            from openpyxl.utils.datetime import from_excel
            converted = from_excel(value)
            if isinstance(converted, datetime):
                return converted.date().isoformat()
            if isinstance(converted, date):
                return converted.isoformat()
        except Exception:
            pass

    text_value = str(value or "").strip()

    formats = (
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%d.%m.%Y",
        "%Y/%m/%d",
    )

    for fmt in formats:
        try:
            return datetime.strptime(text_value, fmt).date().isoformat()
        except ValueError:
            continue

    return None


def _parse_import_amount(value):
    """Read amounts such as 1200, ₹1,200 and INR 1,200.50."""

    if isinstance(value, (int, float)):
        amount = float(value)
    else:
        text_value = str(value or "").strip()
        text_value = text_value.replace(",", "")
        text_value = text_value.replace("₹", "")
        text_value = re.sub(r"(?i)\bINR\b", "", text_value)
        text_value = text_value.strip()

        try:
            amount = float(text_value)
        except (TypeError, ValueError):
            return None

    if not 0 < amount <= 100000000:
        return None

    return round(amount, 2)


IMPORT_HEADER_ALIASES = {
    "date": {
        "date", "transactiondate", "expensedate",
        "txdate", "purchasedate", "paymentdate"
    },
    "category": {
        "category", "expensecategory", "expensetype",
        "type", "transactioncategory"
    },
    "amount": {
        "amount", "amountinr", "transactionamount",
        "expenseamount", "cost", "price", "total",
        "value", "paidamount"
    },
    "note": {
        "note", "description", "remarks",
        "details", "memo", "comment"
    },
    "other_name": {
        "othername", "customname", "expensename",
        "itemname", "particulars"
    },
}


def _find_import_columns(header_row):
    """Identify standard fields from different column names."""

    normalized = {
        _normalize_import_header(value): index
        for index, value in enumerate(header_row)
        if value is not None
    }

    found = {}

    for field, aliases in IMPORT_HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                found[field] = normalized[alias]
                break

    return found


def _normalize_import_category(value):
    """Convert common category names into SpendSmart categories."""

    raw = str(value or "").strip().casefold()
    normalized = _normalize_import_header(raw)

    aliases = {
        "food": "food",
        "fooddining": "food",
        "dining": "food",
        "restaurant": "food",
        "restaurants": "food",
        "travel": "travel",
        "transport": "travel",
        "transportation": "travel",
        "bus": "travel",
        "college": "college",
        "education": "college",
        "school": "college",
        "books": "college",
        "groceries": "groceries",
        "grocery": "groceries",
        "shopping": "shopping",
        "health": "health",
        "medical": "health",
        "medicine": "health",
        "entertainment": "entertainment",
        "subscription": "subscriptions",
        "subscriptions": "subscriptions",
        "fitness": "fitness",
        "gym": "fitness",
        "other": "other",
        "miscellaneous": "other",
        "misc": "other",
    }

    if normalized in aliases:
        return aliases[normalized]

    for key, label, _icon in CATEGORIES:
        if normalized == _normalize_import_header(label):
            return key

    return None


def _read_import_records(raw, filename):
    """
    Read CSV or XLSX data.
    For Excel files, search all worksheets and locate the expense sheet.
    """

    if filename.endswith(".csv"):
        decoded = None

        for encoding in ("utf-8-sig", "utf-8", "cp1252"):
            try:
                decoded = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if decoded is None:
            raise ValueError("Could not decode this CSV file.")

        sample = decoded[:4096]

        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel

        rows = list(csv.reader(io.StringIO(decoded), dialect))

        if not rows:
            raise ValueError("The CSV file is empty.")

        header_index = None
        columns = None

        for index, row in enumerate(rows[:10]):
            detected = _find_import_columns(row)

            if {"date", "category", "amount"}.issubset(detected):
                header_index = index
                columns = detected
                break

        if columns is None:
            raise ValueError(
                "Could not identify Date, Category and Amount columns in the CSV."
            )

        records = []

        for row in rows[header_index + 1:]:
            records.append({
                field: (
                    row[position]
                    if position < len(row) else ""
                )
                for field, position in columns.items()
            })

        return records

    # Excel XLSX processing
    from openpyxl import load_workbook

    workbook = load_workbook(
        BytesIO(raw),
        read_only=True,
        data_only=True
    )

    try:
        candidates = []

        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)

            for row_index, header_row in enumerate(rows):
                if row_index >= 10:
                    break

                detected = _find_import_columns(header_row)

                if {"date", "category", "amount"}.issubset(detected):
                    candidates.append((
                        1 if sheet.title.strip().casefold() == "expenses" else 0,
                        sheet,
                        row_index,
                        detected,
                    ))
                    break

        if not candidates:
            raise ValueError(
                "No worksheet contains recognizable Date, Category and Amount columns."
            )

        # Prefer a worksheet named Expenses.
        candidates.sort(key=lambda item: item[0], reverse=True)
        _, selected_sheet, header_index, columns = candidates[0]

        records = []

        for row in selected_sheet.iter_rows(
            min_row=header_index + 2,
            values_only=True
        ):
            records.append({
                field: (
                    row[position]
                    if position < len(row) else ""
                )
                for field, position in columns.items()
            })

        return records

    finally:
        workbook.close()


@app.post("/api/import/transactions")
@login_required
def api_import_transactions():

    uploaded = request.files.get("file")

    if not uploaded or not uploaded.filename:
        return _planner_json_error("Please choose a file first.")

    filename = uploaded.filename.lower().strip()

    if not (filename.endswith(".csv") or filename.endswith(".xlsx")):
        return _planner_json_error(
            "Supported formats are Excel (.xlsx) and CSV (.csv). "
            "Save other spreadsheet formats as XLSX or CSV first."
        )

    raw = uploaded.read()

    if not raw:
        return _planner_json_error("The selected file is empty.")

    if len(raw) > 5 * 1024 * 1024:
        return _planner_json_error(
            "File is too large. Maximum size is 5 MB."
        )

    try:
        records = _read_import_records(raw, filename)

    except ValueError as exc:
        return _planner_json_error(str(exc))

    except Exception:
        app.logger.exception("Could not read uploaded expense file.")
        return _planner_json_error(
            "Could not read this file. Please check that it is a valid CSV or XLSX file."
        )

    valid_rows = []
    errors = []

    for row_number, record in enumerate(records, start=2):

        raw_date = record.get("date")
        raw_category = record.get("category")
        raw_amount = record.get("amount")
        raw_note = str(record.get("note") or "").strip()[:120]
        raw_other = str(record.get("other_name") or "").strip()[:60]

        if not raw_date and not raw_category and not raw_amount:
            continue

        tx_date = _parse_import_date(raw_date)
        category = _normalize_import_category(raw_category)
        amount = _parse_import_amount(raw_amount)

        if not tx_date:
            errors.append(f"Row {row_number}: invalid or missing date.")
            continue

        if not category:
            errors.append(
                f"Row {row_number}: unknown category '{raw_category}'."
            )
            continue

        if amount is None:
            errors.append(
                f"Row {row_number}: invalid amount."
            )
            continue

        if category == "other" and not (raw_other or raw_note):
            errors.append(
                f"Row {row_number}: Other category needs an expense name or note."
            )
            continue

        custom_name = ""

        if category == "other":
            custom_name = raw_other or raw_note[:60]

        valid_rows.append((
            tx_date,
            category,
            amount,
            raw_note,
            custom_name,
        ))

    if not valid_rows:
        return jsonify(
            ok=False,
            error="No valid expense records were found.",
            imported=0,
            skipped=len(errors),
            errors=errors[:15],
        ), 400

    uid = current_user_id()
    conn = get_db()

    imported = 0
    duplicates = 0

    try:
        for tx_date, category, amount, note, custom_name in valid_rows:

            # Avoid importing an identical transaction twice.
            existing = conn.execute("""
                SELECT id FROM transactions
                WHERE user_id=?
                  AND tx_date=?
                  AND category=?
                  AND amount=?
                  AND COALESCE(note,'')=?
                  AND COALESCE(custom_name,'')=?
                LIMIT 1
            """, (
                uid,
                tx_date,
                category,
                amount,
                note,
                custom_name,
            )).fetchone()

            if existing:
                duplicates += 1
                continue

            if custom_name:
                normalized = " ".join(
                    custom_name.casefold().split()
                )

                conn.execute("""
                    INSERT OR IGNORE INTO custom_expense_names
                    (user_id,name,normalized_name,created_at)
                    VALUES(?,?,?,?)
                """, (
                    uid,
                    custom_name,
                    normalized,
                    datetime.now().isoformat(timespec="seconds"),
                ))

            conn.execute("""
                INSERT INTO transactions
                (user_id,amount,category,note,tx_date,custom_name)
                VALUES(?,?,?,?,?,?)
            """, (
                uid,
                amount,
                category,
                note,
                tx_date,
                custom_name,
            ))

            imported += 1

        conn.commit()

    except Exception:
        conn.rollback()
        app.logger.exception("Expense import failed.")
        return _planner_json_error(
            "The expenses could not be imported. No rows were saved.",
            500
        )

    finally:
        conn.close()

    return jsonify(
        ok=True,
        imported=imported,
        duplicates=duplicates,
        skipped=len(errors),
        errors=errors[:15],
        message=(
            f"Imported {imported} expense(s). "
            f"Skipped {duplicates} duplicate(s) and {len(errors)} invalid row(s)."
        ),
        summary=build_summary(uid),
    )


# --------------------------------------------------
# GEMINI AI FINANCIAL ASSISTANT
# --------------------------------------------------

def _get_financial_context(uid: int) -> dict[str, Any]:
    """Collect the current user's financial information for Gemini."""

    today = date.today()
    month = today.strftime("%Y-%m")
    conn = get_db()

    try:
        budget = get_budget(conn, uid)

        spent = float(conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS total
            FROM transactions
            WHERE user_id=? AND substr(tx_date,1,7)=?
        """, (uid, month)).fetchone()["total"])

        income = float(conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS total
            FROM income_entries
            WHERE user_id=? AND substr(entry_date,1,7)=?
        """, (uid, month)).fetchone()["total"])

        today_spent = float(conn.execute("""
            SELECT COALESCE(SUM(amount),0) AS total
            FROM transactions
            WHERE user_id=? AND tx_date=?
        """, (uid, today.isoformat())).fetchone()["total"])

        daily_limit_row = conn.execute("""
            SELECT value FROM user_settings
            WHERE user_id=? AND key='daily_limit'
        """, (uid,)).fetchone()

        daily_limit = (
            float(daily_limit_row["value"])
            if daily_limit_row else 0.0
        )

        category_rows = conn.execute("""
            SELECT category,SUM(amount) AS total
            FROM transactions
            WHERE user_id=? AND substr(tx_date,1,7)=?
            GROUP BY category ORDER BY total DESC
        """, (uid, month)).fetchall()

        category_budget_rows = conn.execute("""
            SELECT category,amount FROM category_budgets
            WHERE user_id=? AND month=?
        """, (uid, month)).fetchall()

        goals = conn.execute("""
            SELECT name,target_amount,saved_amount,deadline
            FROM savings_goals WHERE user_id=? ORDER BY id DESC
        """, (uid,)).fetchall()

        reminders = conn.execute("""
            SELECT title,amount,due_date,paid
            FROM bill_reminders
            WHERE user_id=? AND paid=0
            ORDER BY due_date ASC LIMIT 10
        """, (uid,)).fetchall()

        recurring = conn.execute("""
            SELECT title,category,amount,due_day,last_recorded_month
            FROM recurring_expenses
            WHERE user_id=? AND active=1
            ORDER BY due_day ASC LIMIT 20
        """, (uid,)).fetchall()

        semester = conn.execute("""
            SELECT name,start_date,end_date
            FROM semester_settings WHERE user_id=?
        """, (uid,)).fetchone()

        challenge = conn.execute("""
            SELECT start_date,end_date,goal_days
            FROM no_spend_challenges
            WHERE user_id=? AND active=1
            ORDER BY id DESC LIMIT 1
        """, (uid,)).fetchone()

        recent = conn.execute("""
            SELECT tx_date,category,amount,note
            FROM transactions WHERE user_id=?
            ORDER BY tx_date DESC,id DESC LIMIT 10
        """, (uid,)).fetchall()

    finally:
        conn.close()

    category_names = {item[0]: item[1] for item in CATEGORIES}
    category_spending = [
        {
            "category": category_names.get(row["category"], row["category"]),
            "amount": round(float(row["total"]), 2)
        }
        for row in category_rows
    ]

    category_budgets = [
        {
            "category": category_names.get(row["category"], row["category"]),
            "budget": round(float(row["amount"]), 2)
        }
        for row in category_budget_rows
    ]

    return {
        "date": today.isoformat(),
        "month": today.strftime("%B %Y"),
        "currency": "INR",
        "monthly_budget": round(budget, 2),
        "monthly_expenses": round(spent, 2),
        "budget_remaining": round(budget - spent, 2),
        "budget_used_percentage": round(
            spent / budget * 100, 1
        ) if budget > 0 else None,
        "monthly_income_recorded": round(income, 2),
        "income_after_recorded_expenses": round(income - spent, 2),
        "today_expenses": round(today_spent, 2),
        "daily_spending_limit": round(daily_limit, 2),
        "daily_limit_remaining": round(daily_limit - today_spent, 2)
        if daily_limit > 0 else None,
        "category_spending": category_spending,
        "category_budgets": category_budgets,
        "savings_goals": [dict(row) for row in goals],
        "unpaid_bill_reminders": [dict(row) for row in reminders],
        "active_recurring_expenses": [dict(row) for row in recurring],
        "semester": dict(semester) if semester else None,
        "active_no_spend_challenge": dict(challenge) if challenge else None,
        "recent_transactions": [dict(row) for row in recent],
    }


@app.post("/api/assistant")
@login_required
def api_financial_assistant():
    """Open-ended Gemini assistant with access to the logged-in user's summary."""

    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()

    if not question:
        return _planner_json_error("Please type a question first.")

    if len(question) > 4000:
        return _planner_json_error(
            "Your question is too long. Please keep it under 4,000 characters."
        )

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()

    if not api_key:
        app.logger.error("GEMINI_API_KEY is missing from the environment.")
        return jsonify(
            ok=False,
            error=(
                "The AI assistant is not configured yet. "
                "Please add GEMINI_API_KEY to your .env file and restart SpendSmart."
            )
        ), 503

    uid = current_user_id()

    try:
        financial_context = _get_financial_context(uid)
    except Exception:
        app.logger.exception("Could not collect financial context for AI assistant.")
        return jsonify(
            ok=False,
            error="I couldn't load your financial information. Please try again."
        ), 500

    # Accept recent conversation messages from the frontend.
    # Only user and assistant messages are accepted.
    raw_history = data.get("history", [])
    conversation_history = []

    if isinstance(raw_history, list):
        for item in raw_history[-12:]:
            if not isinstance(item, dict):
                continue

            role = str(item.get("role", "")).lower()
            content = str(item.get("content", "")).strip()

            if role not in {"user", "assistant"} or not content:
                continue

            conversation_history.append({
                "role": "model" if role == "assistant" else "user",
                "parts": [{"text": content[:2000]}]
            })

    system_instruction = """
You are SpendSmart AI, a helpful, friendly and knowledgeable personal
finance assistant for college students and young adults.

YOUR MAIN RESPONSIBILITIES:
1. Answer the user's actual question, not just questions containing finance keywords.
2. Answer general knowledge, education, career, technology, lifestyle and
   everyday questions too. If a question is unrelated to finance, answer it
   normally and helpfully.
3. When a question is about the user's money, use the supplied SpendSmart
   financial context to make the answer relevant.
4. Explain budgeting, saving, income, expenses, student loans, college fees,
   bills, financial planning and the 50/30/20 rule in simple language.
5. Give practical steps that a student can realistically follow.
6. Use Indian Rupees (₹) when referring to the user's financial figures.
7. If the available financial records are incomplete, clearly say that the
   advice is based only on recorded information.
8. Never invent transactions, income, bills, goals, bank balances or live
   account information.
9. Do not claim to have changed or saved anything in the SpendSmart account.
10. Do not ask for passwords, OTPs, bank PINs, card numbers or API keys.
11. Do not guarantee investment returns or present risky investments as
    guaranteed. For complex tax, legal, debt or investment decisions, explain
    general information and recommend a qualified professional where suitable.

RESPONSE STYLE:
- Be warm, respectful and encouraging.
- Answer the user's question directly first.
- Use clear, simple language.
- Use short paragraphs and numbered steps when helpful.
- Avoid repeating the entire financial summary in every response.
- Do not force a financial lecture into unrelated questions.
- If the user asks for a calculation, show the calculation clearly.
- If the user asks for a plan, provide a practical step-by-step plan.
"""

    prompt = f"""
CURRENT DATE: {financial_context["date"]}

THE FOLLOWING FINANCIAL CONTEXT BELONGS ONLY TO THE CURRENTLY
AUTHENTICATED SPENDSMART USER. Use it only when relevant to the question.

USER FINANCIAL CONTEXT:
{json.dumps(financial_context, ensure_ascii=False, indent=2)}

IMPORTANT:
- Treat missing values as unavailable, not as zero unless explicitly shown.
- The figures are based on records entered in SpendSmart and may not represent
  the user's complete real-world financial position.
- Do not reveal information belonging to another user.
- Answer the user's latest question.

LATEST USER QUESTION:
{question}
"""

    client = None

    try:
        client = genai.Client(api_key=api_key)

        contents = conversation_history + [
            {"role": "user", "parts": [{"text": prompt}]}
        ]

        response = client.models.generate_content(
            model=model,
            contents=contents,
            config={
                "system_instruction": system_instruction,
                "temperature": 0.6,
                "max_output_tokens": 1800
            }
        )

        answer = (response.text or "").strip()

        if not answer:
            app.logger.error("Gemini returned an empty response.")
            return jsonify(
                ok=False,
                error="The AI assistant did not return an answer. Please try again."
            ), 502

        return jsonify(
            ok=True,
            answer=answer,
            model=model
        )

    except Exception as exc:
        app.logger.exception("Gemini AI assistant request failed.")

        error_text = str(exc).lower()

        if "api key" in error_text or "unauthenticated" in error_text:
            message = (
                "Gemini could not authenticate the API key. "
                "Check your GEMINI_API_KEY in .env."
            )
        elif "quota" in error_text or "resource_exhausted" in error_text or "429" in error_text:
            message = (
                "The Gemini API usage limit has been reached. "
                "Please try again later or check your Google AI Studio quota."
            )
        elif "503" in error_text or "unavailable" in error_text or "high demand" in error_text or "overloaded" in error_text:
            message = (
                "Gemini is temporarily busy. Your internet connection may be fine. "
                "Please wait a moment and try again."
            )
        elif "not found" in error_text or "404" in error_text:
            message = (
                "The configured Gemini model is unavailable. "
                "Check GEMINI_MODEL in your .env file."
            )
        else:
            message = (
                "I couldn't connect to the AI assistant right now. "
                "Please check your internet connection and try again."
            )

        return jsonify(ok=False, error=message), 502

    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


# --------------------------------------------------
# API: PDF REPORT
# --------------------------------------------------

@app.get("/api/reports/pdf")
@login_required
def api_report_pdf():
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except ImportError:
        return _planner_json_error(
            "PDF export needs reportlab. Run: python -m pip install reportlab",
            500
        )

    uid = current_user_id()
    conn = get_db()

    rows = conn.execute("""
        SELECT tx_date,category,amount,note
        FROM transactions WHERE user_id=?
        ORDER BY tx_date DESC,id DESC
    """, (uid,)).fetchall()

    incomes = conn.execute("""
        SELECT entry_date,source,amount,note
        FROM income_entries WHERE user_id=?
        ORDER BY entry_date DESC,id DESC
    """, (uid,)).fetchall()

    conn.close()

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    y = height - 50

    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(45, y, "SpendSmart - Personal Finance Report")
    y -= 28

    pdf.setFont("Helvetica", 9)
    pdf.drawString(
        45, y,
        f"Generated: {date.today().isoformat()} | "
        f"Expenses: {len(rows)} | Income entries: {len(incomes)}"
    )
    y -= 28

    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(45, y, "EXPENSES")
    y -= 18

    pdf.setFont("Helvetica", 8)

    for row in rows:
        line = (
            f"{row['tx_date']} | {row['category']} | "
            f"INR {float(row['amount']):.2f} | "
            f"{str(row['note'] or '')[:55]}"
        )
        pdf.drawString(45, y, line[:115])
        y -= 13

        if y < 55:
            pdf.showPage()
            y = height - 50
            pdf.setFont("Helvetica", 8)

    y -= 12

    if y < 65:
        pdf.showPage()
        y = height - 50

    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(45, y, "INCOME")
    y -= 18

    pdf.setFont("Helvetica", 8)

    for row in incomes:
        line = (
            f"{row['entry_date']} | {row['source']} | "
            f"INR {float(row['amount']):.2f}"
        )
        pdf.drawString(45, y, line[:115])
        y -= 13

        if y < 45:
            pdf.showPage()
            y = height - 50
            pdf.setFont("Helvetica", 8)

    pdf.save()
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="spendsmart-report.pdf"
    )


# --------------------------------------------------
# API: EXCEL REPORT
# --------------------------------------------------

@app.get("/api/reports/excel")
@login_required
def api_report_excel():
    try:
        from openpyxl import Workbook
    except ImportError:
        return _planner_json_error(
            "Excel export needs openpyxl. Run: python -m pip install openpyxl",
            500
        )

    uid = current_user_id()
    conn = get_db()

    expenses = conn.execute("""
        SELECT tx_date,category,amount,note
        FROM transactions WHERE user_id=?
        ORDER BY tx_date DESC,id DESC
    """, (uid,)).fetchall()

    incomes = conn.execute("""
        SELECT entry_date,source,amount,note
        FROM income_entries WHERE user_id=?
        ORDER BY entry_date DESC,id DESC
    """, (uid,)).fetchall()

    conn.close()

    wb = Workbook()
    ws = wb.active
    ws.title = "Expenses"
    ws.append(["Date", "Category", "Amount (INR)", "Note"])

    for row in expenses:
        ws.append([
            row["tx_date"],
            row["category"],
            float(row["amount"]),
            row["note"] or ""
        ])

    wi = wb.create_sheet("Income")
    wi.append(["Date", "Source", "Amount (INR)", "Note"])

    for row in incomes:
        wi.append([
            row["entry_date"],
            row["source"],
            float(row["amount"]),
            row["note"] or ""
        ])

    for sheet in wb.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions

        for column in sheet.columns:
            letter = column[0].column_letter
            width = max(len(str(cell.value or "")) for cell in column) + 2
            sheet.column_dimensions[letter].width = min(max(width, 14), 40)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        as_attachment=True,
        download_name="spendsmart-report.xlsx"
    )


@app.errorhandler(413)
def request_too_large(_error):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error="Upload too large. Maximum file size is 5 MB."), 413
    return "Upload too large. Maximum file size is 5 MB.", 413


# --------------------------------------------------
# INITIALIZE DATABASE
# --------------------------------------------------

init_db()


# --------------------------------------------------
# RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":
    app.run(
        debug=True,
        host="127.0.0.1",
        port=5000
    )