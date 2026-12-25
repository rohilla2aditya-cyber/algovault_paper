import streamlit as st
import sqlite3
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime
import plotly.graph_objects as go

# --- PAGE CONFIG ---
st.set_page_config(page_title="AlgoVault Paper Trader", page_icon="logo.svg", layout="wide", initial_sidebar_state="collapsed")

# --- CAPITAL CONFIG ---
INITIAL_CAPITAL = 10_000_000.0  # ₹1 Crore Virtual Capital

# --- THEME & LOG STATE ---
if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = True
if "last_scan_logs" not in st.session_state:
    st.session_state.last_scan_logs = []
if "last_scan_time" not in st.session_state:
    st.session_state.last_scan_time = None

STRATEGY_MODES = ["EMA_TREND", "EMA_CROSSOVER", "RSI_REVERSAL", "EMA_200_PULLBACK"]
DEFAULT_WATCHLIST = [
    "HDFCBANK.NS",
    "RELIANCE.NS",
    "TCS.NS",
    "INFY.NS",
    "ICICIBANK.NS",
    "SBIN.NS",
    "TATAMOTORS.NS",
]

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
    trend_ema INTEGER DEFAULT 200,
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

c.execute('''CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT UNIQUE,
    active INTEGER DEFAULT 1
)''')
conn.commit()

cols = [row[1] for row in c.execute("PRAGMA table_info(strategies)").fetchall()]
if "strategy_type" not in cols:
    c.execute("ALTER TABLE strategies ADD COLUMN strategy_type TEXT DEFAULT 'EMA_TREND'")
    conn.commit()
if "trend_ema" not in cols:
    c.execute("ALTER TABLE strategies ADD COLUMN trend_ema INTEGER DEFAULT 200")
    conn.commit()

c.execute("SELECT COUNT(*) FROM strategies")
if c.fetchone()[0] == 0:
    c.execute(
        "INSERT INTO strategies (name, fast_ema, slow_ema, trend_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active, strategy_type) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("EMA_9_21_Trend", 9, 21, 200, 1, 55, 0.5, 1.5, 10, 1, "EMA_TREND"),
    )
    conn.commit()

c.execute("SELECT COUNT(*) FROM watchlist")
if c.fetchone()[0] == 0:
    for sym in DEFAULT_WATCHLIST:
        c.execute("INSERT OR IGNORE INTO watchlist (symbol, active) VALUES (?, 1)", (sym,))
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

def get_strategy_pnl_stats(strategy_name: str, fallback_capital: float = INITIAL_CAPITAL):
    """Returns (total_closed_pnl, return_pct, closed_trade_count) for a strategy."""
    row = c.execute(
        """
        SELECT
            COALESCE(SUM(pnl), 0.0),
            COALESCE(SUM(ABS(entry_price * qty)), 0.0),
            COUNT(*)
        FROM trades
        WHERE strategy_name = ? AND status = 'CLOSED'
        """,
        (strategy_name,),
    ).fetchone()
    total_pnl = float(row[0] or 0.0)
    turnover = float(row[1] or 0.0)
    closed_count = int(row[2] or 0)
    base_capital = turnover if turnover > 0 else fallback_capital
    pnl_pct = (total_pnl / base_capital) * 100.0 if base_capital > 0 else 0.0
    return round(total_pnl, 2), round(pnl_pct, 2), closed_count

def rename_strategy(old_name: str, new_name: str):
    """Renames a strategy and keeps closed/open trade history linked."""
    clean_new = (new_name or "").strip()
    if not clean_new:
        return False, "Strategy name khali nahi ho sakta."
    if clean_new == old_name:
        return False, "Naya naam purane naam se alag hona chahiye."

    exists = c.execute("SELECT 1 FROM strategies WHERE name = ?", (clean_new,)).fetchone()
    if exists:
        return False, f"'{clean_new}' naam ki strategy pehle se maujood hai."

    c.execute("UPDATE strategies SET name = ? WHERE name = ?", (clean_new, old_name))
    c.execute("UPDATE trades SET strategy_name = ? WHERE strategy_name = ?", (clean_new, old_name))
    conn.commit()
    return True, f"Renamed '{old_name}' → '{clean_new}' (history synced)."

def add_watchlist_symbols(raw_text: str):
    parts = [x.strip().upper() for x in raw_text.split(",")]
    added = []
    for sym in parts:
        if not sym:
            continue
        c.execute("INSERT OR IGNORE INTO watchlist (symbol, active) VALUES (?, 1)", (sym,))
        c.execute("UPDATE watchlist SET active=1 WHERE symbol=?", (sym,))
        added.append(sym)
    conn.commit()
    return added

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
    df = df.reset_index()
    return df

def check_strategy_signal(df, strat):
    stype = strat.get("strategy_type") or "EMA_TREND"
    trend_period = int(strat.get("trend_ema") or 200)

    df = df.copy()
    df["fast"] = df["Close"].ewm(span=int(strat["fast_ema"]), adjust=False).mean()
    df["slow"] = df["Close"].ewm(span=int(strat["slow_ema"]), adjust=False).mean()
    df["trend"] = df["Close"].ewm(span=trend_period, adjust=False).mean()
    df["rsi"] = compute_rsi(df["Close"])

    # Closed candles (-2 = last completed candle, -3 = previous completed candle)
    prev_fast, curr_fast = float(df["fast"].iloc[-3]), float(df["fast"].iloc[-2])
    prev_slow, curr_slow = float(df["slow"].iloc[-3]), float(df["slow"].iloc[-2])
    curr_trend = float(df["trend"].iloc[-2])
    prev_rsi, curr_rsi = float(df["rsi"].iloc[-3]), float(df["rsi"].iloc[-2])
    curr_open = float(df["Open"].iloc[-2])
    curr_close = float(df["Close"].iloc[-2])

    rsi_min = float(strat["rsi_min"])
    rsi_max_short = 100.0 - rsi_min

    use_rsi = int(strat["use_rsi"]) == 1
    buy_rsi_ok = (curr_rsi >= rsi_min) if use_rsi else True
    sell_rsi_ok = (curr_rsi <= rsi_max_short) if use_rsi else True

    signal_side = None
    if stype == "RSI_REVERSAL":
        if (prev_rsi < rsi_min) and (curr_rsi >= rsi_min):
            signal_side = "BUY"
        elif (prev_rsi > rsi_max_short) and (curr_rsi <= rsi_max_short):
            signal_side = "SELL"
    elif stype == "EMA_TREND":
        if (curr_close > curr_fast) and (curr_fast > curr_slow) and buy_rsi_ok:
            signal_side = "BUY"
        elif (curr_close < curr_fast) and (curr_fast < curr_slow) and sell_rsi_ok:
            signal_side = "SELL"
    elif stype == "EMA_200_PULLBACK":
        if len(df) >= max(trend_period, 15):
            recent = df.iloc[-12:-2]
            away_pct = 0.005
            near_pct = 0.002

            was_far_above = ((recent["High"] - recent["trend"]) / recent["trend"]).max() > away_pct
            was_far_below = ((recent["trend"] - recent["Low"]) / recent["trend"]).max() > away_pct
            dist_pct = abs(curr_close - curr_trend) / curr_trend

            if was_far_above and (dist_pct <= near_pct) and (curr_close >= curr_trend) and (curr_close > curr_open) and buy_rsi_ok:
                signal_side = "BUY"
            elif was_far_below and (dist_pct <= near_pct) and (curr_close <= curr_trend) and (curr_close < curr_open) and sell_rsi_ok:
                signal_side = "SELL"
    else:  # EMA_CROSSOVER
        bull_cross = (prev_fast <= prev_slow) and (curr_fast > curr_slow)
        bear_cross = (prev_fast >= prev_slow) and (curr_fast < curr_slow)
        if bull_cross and buy_rsi_ok:
            signal_side = "BUY"
        elif bear_cross and sell_rsi_ok:
            signal_side = "SELL"

    debug_info = (
        f"Close: {curr_close:.2f} | Fast: {curr_fast:.2f} | Slow: {curr_slow:.2f} | "
        f"EMA_{trend_period}: {curr_trend:.2f} | RSI: {curr_rsi:.1f}"
    )
    return signal_side, debug_info

def run_algo_engine(watchlist, interval):
    strategies = pd.read_sql_query("SELECT * FROM strategies WHERE active=1", conn)
    open_trades = pd.read_sql_query("SELECT * FROM trades WHERE status='OPEN'", conn)
    logs = []

    if strategies.empty:
        logs.append("⚠️ Koi bhi active strategy nahi hai! Strategy Vault mein jaakar strategy add karein.")
        return logs
    if not watchlist:
        logs.append("⚠️ Watchlist khali hai! Kam se kam 1 stock ya index select/add karein.")
        return logs

    for sym in watchlist:
        df = fetch_candles(sym, interval)
        if len(df) < 30:
            logs.append(f"⚠️ {sym}: Enough candle data nahi mila ({len(df)} candles).")
            continue

        ltp = float(df['Close'].iloc[-1])
        high_curr = float(df['High'].iloc[-1])
        low_curr = float(df['Low'].iloc[-1])

        # 1. CHECK EXIT FOR OPEN TRADES (BUY & SELL)
        sym_open = open_trades[open_trades['symbol'] == sym]
        for _, trade in sym_open.iterrows():
            side = str(trade['side']).upper()
            exit_reason = None
            exit_px = ltp

            if side == "SELL":
                if high_curr >= trade['sl_price']:
                    exit_reason = "SL HIT"
                    exit_px = trade['sl_price']
                elif low_curr <= trade['tp_price']:
                    exit_reason = "TARGET HIT"
                    exit_px = trade['tp_price']
            else:  # BUY
                if low_curr <= trade['sl_price']:
                    exit_reason = "SL HIT"
                    exit_px = trade['sl_price']
                elif high_curr >= trade['tp_price']:
                    exit_reason = "TARGET HIT"
                    exit_px = trade['tp_price']

            if exit_reason:
                pnl = calc_pnl(side, trade['entry_price'], exit_px, trade['qty'])
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                c.execute(
                    "UPDATE trades SET exit_price=?, pnl=?, status='CLOSED', exit_time=? WHERE id=?",
                    (exit_px, pnl, now_str, trade['id']),
                )
                conn.commit()
                logs.append(f"🔴 EXIT ({side} {exit_reason}): {sym} @ ₹{exit_px:.2f} | P&L: ₹{pnl}")

        # 2. CHECK ENTRY FOR EACH ACTIVE STRATEGY (BUY OR SELL)
        for _, strat in strategies.iterrows():
            already_open = not open_trades[
                (open_trades['symbol'] == sym) & (open_trades['strategy_name'] == strat['name'])
            ].empty
            if already_open:
                logs.append(f"⏳ {sym} ({strat['name']}): Already ek position OPEN hai.")
                continue

            signal_side, debug_info = check_strategy_signal(df, strat)
            if signal_side == "BUY":
                sl_px = round(ltp * (1 - strat['sl_pct'] / 100), 2)
                tp_px = round(ltp * (1 + strat['tp_pct'] / 100), 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                c.execute(
                    '''INSERT INTO trades (symbol, strategy_name, side, qty, entry_price, sl_price, tp_price, status, entry_time)
                       VALUES (?,?,?,?,?,?,?,?,?)''',
                    (sym, strat['name'], "BUY", int(strat['qty']), ltp, sl_px, tp_px, "OPEN", now_str),
                )
                conn.commit()
                logs.append(f"🟢 AUTO BUY: {sym} ({strat['name']}) @ ₹{ltp:.2f} | SL: ₹{sl_px} | TP: ₹{tp_px}")
            elif signal_side == "SELL":
                sl_px = round(ltp * (1 + strat['sl_pct'] / 100), 2)
                tp_px = round(ltp * (1 - strat['tp_pct'] / 100), 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                c.execute(
                    '''INSERT INTO trades (symbol, strategy_name, side, qty, entry_price, sl_price, tp_price, status, entry_time)
                       VALUES (?,?,?,?,?,?,?,?,?)''',
                    (sym, strat['name'], "SELL", int(strat['qty']), ltp, sl_px, tp_px, "OPEN", now_str),
                )
                conn.commit()
                logs.append(f"🟠 AUTO SELL: {sym} ({strat['name']}) @ ₹{ltp:.2f} | SL: ₹{sl_px} | TP: ₹{tp_px}")
            else:
                logs.append(f"⚪ SKIP: {sym} [{strat['name']} - {strat.get('strategy_type', 'EMA_TREND')}] -> {debug_info}")

    return logs

def apply_and_run_strategy(strategy_name: str, watchlist: list, interval: str, exclusive: bool = True):
    """Activates the selected strategy (optionally pausing others) and runs the algo engine immediately."""
    if exclusive:
        c.execute("UPDATE strategies SET active = 0")
    c.execute("UPDATE strategies SET active = 1 WHERE name = ?", (strategy_name,))
    conn.commit()

    logs = run_algo_engine
