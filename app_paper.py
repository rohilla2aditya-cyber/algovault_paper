import streamlit as st
import sqlite3
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime
import plotly.graph_objects as go

# --- PAGE CONFIG ---
st.set_page_config(page_title="AlgoVault Paper Trader", page_icon="logo.svg", layout="wide", initial_sidebar_state="collapsed")

# --- THEME & LOG STATE ---
if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = True
if "last_scan_logs" not in st.session_state:
    st.session_state.last_scan_logs = []
if "last_scan_time" not in st.session_state:
    st.session_state.last_scan_time = None

# Top Header & Theme Toggle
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

# --- DATABASE SETUP (SQLite) ---
conn = sqlite3.connect("paper_trading.db", check_same_thread=False)
c = conn.cursor()

c.execute('''CREATE TABLE IF NOT EXISTS strategies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE,
    fast_ema INTEGER,
    slow_ema INTEGER,
    use_rsi INTEGER,
    rsi_min INTEGER,
    sl_pct REAL,
    tp_pct REAL,
    qty INTEGER,
    active INTEGER DEFAULT 1,
    strategy_type TEXT DEFAULT 'EMA_TREND'
)''')

c.execute('''CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT,
    strategy_name TEXT,
    side TEXT,
    qty INTEGER,
    entry_price REAL,
    sl_price REAL,
    tp_price REAL,
    exit_price REAL,
    pnl REAL DEFAULT 0,
    status TEXT,
    entry_time TEXT,
    exit_time TEXT
)''')
conn.commit()

cols = [row[1] for row in c.execute("PRAGMA table_info(strategies)").fetchall()]
if "strategy_type" not in cols:
    c.execute("ALTER TABLE strategies ADD COLUMN strategy_type TEXT DEFAULT 'EMA_TREND'")
    conn.commit()

c.execute("SELECT COUNT(*) FROM strategies")
if c.fetchone()[0] == 0:
    c.execute(
        "INSERT INTO strategies (name, fast_ema, slow_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active, strategy_type) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("EMA_9_21_Trend", 9, 21, 1, 55, 0.5, 1.5, 10, 1, "EMA_TREND"),
    )
    conn.commit()

# --- HELPER FUNCTIONS ---
def compute_rsi(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def calc_pnl(side, entry_px, exit_px, qty):
    if str(side).upper() == "SELL":
        return round((float(entry_px) - float(exit_px)) * int(qty), 2)
    return round((float(exit_px) - float(entry_px)) * int(qty), 2)

def fetch_candles(symbol, interval="5m"):
    if interval == "1m":
        period = "5d"
    elif interval in ["5m", "15m", "30m"]:
        period = "10d"
    elif interval in ["1h", "60m"]:
        period = "1mo"
    else:
        period = "1y"

    df = yf.download(symbol, period=period, interval=interval, progress=False)
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
