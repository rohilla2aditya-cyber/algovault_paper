import streamlit as st
import sqlite3
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime
import hashlib
import random
import re
import plotly.graph_objects as go

# --- PAGE CONFIG ---
st.set_page_config(page_title="AlgoVault Paper Trader", page_icon="logo.svg", layout="wide", initial_sidebar_state="collapsed")

# --- CAPITAL CONFIG ---
INITIAL_CAPITAL = 10_000_000.0  # ₹1 Crore Virtual Capital per user

# --- THEME & LOG STATE ---
if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = True
if "last_scan_logs" not in st.session_state:
    st.session_state.last_scan_logs = []
if "last_scan_time" not in st.session_state:
    st.session_state.last_scan_time = None
if "user_id" not in st.session_state:
    st.session_state.user_id = None
if "user_email" not in st.session_state:
    st.session_state.user_email = None
if "just_registered_username" not in st.session_state:
    st.session_state.just_registered_username = None

STRATEGY_MODES = ["EMA_TREND", "EMA_CROSSOVER", "RSI_REVERSAL", "EMA_200_PULLBACK"]
DEFAULT_WATCHLIST = [
    "HDFCBANK.NS",
    "RELIANCE.NS",
    "TCS.NS",
    "INFY.NS",
    "BTC-USD",
    "ETH-USD",
]

# --- TOP HEADER & THEME TOGGLE ---
head_col1, head_col2 = st.columns([5, 1])
with head_col1:
    st.title("🛡️ AlgoVault — Live Paper Trading Engine")
with head_col2:
    st.write("")
    st.session_state.dark_mode = st.toggle("🌙 Dark Mode", value=st.session_state.dark_mode)

# --- DYNAMIC HIGH-CONTRAST CSS ---
if st.session_state.dark_mode:
    st.markdown("""
    <style>
        .stApp { background-color: #0b0e14; color: #f8fafc; }
        h1, h2, h3, label, p, span { color: #f1f5f9 !important; }
        [data-testid="stMetricValue"] { color: #38bdf8 !important; font-weight: 700 !important; }
        [data-testid="stMetricLabel"] { color: #94a3b8 !important; font-weight: 600 !important; }
        div.stButton > button {
            background-color: #10b981 !important;
            color: #052e16 !important;
            font-weight: 700 !important;
            border: none !important;
            border-radius: 8px !important;
            padding: 0.5rem 1.2rem !important;
        }
        div.stButton > button:hover { background-color: #34d399 !important; }
        [data-testid="stFormSubmitButton"] > button {
            background-color: #3b82f6 !important;
            color: #ffffff !important;
            font-weight: 700 !important;
        }
    </style>
    """, unsafe_allow_html=True)
else:
    st.markdown("""
    <style>
        .stApp { background-color: #f8fafc; color: #0f172a; }
        h1, h2, h3, label, p, span { color: #0f172a !important; }
        [data-testid="stMetricValue"] { color: #0284c7 !important; font-weight: 700 !important; }
        [data-testid="stMetricLabel"] { color: #475569 !important; font-weight: 600 !important; }
        div.stButton > button {
            background-color: #059669 !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            border: none !important;
            border-radius: 8px !important;
            padding: 0.5rem 1.2rem !important;
        }
        div.stButton > button:hover { background-color: #047857 !important; }
        [data-testid="stFormSubmitButton"] > button {
            background-color: #2563eb !important;
            color: #ffffff !important;
            font-weight: 700 !important;
        }
    </style>
    """, unsafe_allow_html=True)

# --- DATABASE SETUP (SQLite - Multi-User Isolated) ---
conn = sqlite3.connect("paper_trading.db", check_same_thread=False)
c = conn.cursor()

c.execute('''CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE,
    username TEXT UNIQUE,
    password_hash TEXT,
    created_at TEXT
)''')

c.execute('''CREATE TABLE IF NOT EXISTS strategies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT DEFAULT 'default',
    name TEXT,
    fast_ema INTEGER,
    slow_ema INTEGER,
    trend_ema INTEGER DEFAULT 200,
    use_rsi INTEGER,
    rsi_min INTEGER,
    sl_pct REAL,
    tp_pct REAL,
    qty REAL,
    active INTEGER DEFAULT 1,
    strategy_type TEXT DEFAULT 'EMA_TREND',
    UNIQUE(user_id, name)
)''')

c.execute('''CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT DEFAULT 'default',
    symbol TEXT,
    strategy_name TEXT,
    side TEXT,
    qty REAL,
    entry_price REAL,
    sl_price REAL,
    tp_price REAL,
    exit_price REAL,
    pnl REAL DEFAULT 0,
    status TEXT,
    entry_time TEXT,
    exit_time TEXT
)''')

c.execute('''CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT DEFAULT 'default',
    symbol TEXT,
    active INTEGER DEFAULT 1,
    UNIQUE(user_id, symbol)
)''')
conn.commit()

# Migrate old tables if user_id column missing
for tbl in ["strategies", "trades", "watchlist"]:
    cols = [row[1] for row in c.execute(f"PRAGMA table_info({tbl})").fetchall()]
    if "user_id" not in cols:
        c.execute(f"ALTER TABLE {tbl} ADD COLUMN user_id TEXT DEFAULT 'default'")
        conn.commit()

# --- AUTH HELPERS ---
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def generate_unique_username(email: str) -> str:
    prefix = email.split("@")[0].lower()
    prefix = re.sub(r"[^a-z0-9]", "", prefix)[:10] or "trader"
    for _ in range(20):
        candidate = f"{prefix}_{random.randint(1000, 9999)}"
        exists = c.execute("SELECT 1 FROM users WHERE username=?", (candidate,)).fetchone()
        if not exists:
            return candidate
    return f"{prefix}_{random.randint(10000, 99999)}"

def seed_new_user_data(username: str):
    try:
        c.execute("SELECT COUNT(*) FROM strategies WHERE user_id=?", (username,))
        if c.fetchone()[0] == 0:
            c.execute(
                """INSERT OR IGNORE INTO strategies
                   (user_id, name, fast_ema, slow_ema, trend_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active, strategy_type)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (username, "EMA_9_21_Trend", 9, 21, 200, 1, 55, 0.5, 1.5, 10, 1, "EMA_TREND"),
            )
        c.execute("SELECT COUNT(*) FROM watchlist WHERE user_id=?", (username,))
        if c.fetchone()[0] == 0:
            for sym in DEFAULT_WATCHLIST:
                c.execute("INSERT OR IGNORE INTO watchlist (user_id, symbol, active) VALUES (?, ?, 1)", (username, sym))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()

# --- AUTHENTICATION GATE ---
if not st.session_state.user_id:
    st.subheader("🔐 Sign Up or Log In to Access AlgoVault")
    st.caption("Every account receives an isolated ₹1,00,00,000 (₹1 Cr) Virtual Capital, private Watchlist, and persistent Trade History.")

    if st.session_state.just_registered_username:
        st.success(
            f"Account created successfully! Your assigned Username is: **`{st.session_state.just_registered_username}`**. "
            "Please save it — you can use this username to log in anytime."
        )

    auth_tab1, auth_tab2 = st.tabs(["🔑 Log In (Username / Email)", "✨ Sign Up (Create Account)"])

    with auth_tab1:
        with st.form("login_form"):
            identifier = st.text_input("Username or Email", placeholder="Enter your username or registered email")
            login_pw = st.text_input("Password", type="password", placeholder="Enter your password")
            submit_login = st.form_submit_button("🚀 Log In to Paper Trading Engine")
            if submit_login:
                clean_id = identifier.strip().lower()
                if not clean_id or not login_pw:
                    st.error("Please enter both your username/email and password.")
                else:
                    row = c.execute(
                        "SELECT username, email, password_hash FROM users WHERE username = ? OR email = ?",
                        (clean_id, clean_id),
                    ).fetchone()
                    if row and row[2] == hash_password(login_pw):
                        st.session_state.user_id = row[0]
                        st.session_state.user_email = row[1]
                        st.session_state.just_registered_username = None
                        seed_new_user_data(row[0])
                        st.rerun()
                    else:
                        st.error("Invalid username/email or password. If you are new, please switch to the Sign Up tab.")

    with auth_tab2:
        new_username = st.text_input("Choose Username", placeholder="e.g. aditya_trader", key="signup_user")
        new_email = st.text_input("Email Address", placeholder="you@example.com", key="signup_email")
        new_pw = st.text_input("Create Password", type="password", key="signup_pw")
        new_pw2 = st.text_input("Confirm Password", type="password", key="signup_pw2")
        submit_signup = st.button("✨ Create Account", use_container_width=True)

        if submit_signup:
            clean_user = new_username.strip().lower()
            clean_mail = new_email.strip().lower()
            if not clean_user or not clean_mail or not new_pw:
                st.error("Please fill in username, email, and password.")
            elif new_pw != new_pw2:
                st.error("Passwords do not match.")
            else:
                exists = c.execute(
                    "SELECT 1 FROM users WHERE username = ? OR email = ?",
                    (clean_user, clean_mail),
                ).fetchone()
                if exists:
                    st.error("Username or email already exists. Please log in instead.")
                else:
                    try:
                        c.execute(
                            "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                            (clean_user, clean_mail, hash_password(new_pw), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                        )
                        conn.commit()
                        seed_new_user_data(clean_user)
                        st.session_state.user_id = clean_user
                        st.session_state.user_email = clean_mail
                        st.session_state.just_registered_username = clean_user
                        st.success("Account created! Loading AlgoVault...")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        st.error("Could not create account due to duplicate details.")
    st.stop()

USER_ID = st.session_state.user_id
_, u_col2 = st.columns([5, 1])
with u_col2:
    if st.button("🚪 Log Out", use_container_width=True):
        st.session_state.user_id = None
        st.session_state.user_email = None
        st.session_state.last_scan_logs = []
        st.rerun()

# --- HELPER FUNCTIONS ---
def compute_rsi(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def calc_pnl(side, entry_px, exit_px, qty):
    if str(side).upper() == "SELL":
        return round((float(entry_px) - float(exit_px)) * float(qty), 2)
    return round((float(exit_px) - float(entry_px)) * float(qty), 2)

def get_strategy_pnl_stats(strategy_name: str, fallback_capital: float = INITIAL_CAPITAL):
    row = c.execute(
        """
        SELECT COALESCE(SUM(pnl), 0.0), COALESCE(SUM(ABS(entry_price * qty)), 0.0), COUNT(*)
        FROM trades WHERE user_id = ? AND strategy_name = ? AND status = 'CLOSED'
        """,
        (USER_ID, strategy_name),
    ).fetchone()
    total_pnl = float(row[0] or 0.0)
    turnover = float(row[1] or 0.0)
    closed_count = int(row[2] or 0)
    base_capital = turnover if turnover > 0 else fallback_capital
    pnl_pct = (total_pnl / base_capital) * 100.0 if base_capital > 0 else 0.0
    return
