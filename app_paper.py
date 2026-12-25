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

    logs = run_algo_engine(watchlist, interval)
    st.session_state.last_scan_logs = [f"⚡ Applied & Ran: {strategy_name}"] + logs
    st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
    return logs

def close_trade_by_id(trade_row, interval: str = "5m", reason: str = "MANUAL"):
    """Closes a single OPEN trade using live LTP (fallback to entry_price) and saves P&L."""
    trade_id = int(trade_row["id"])
    sym = trade_row["symbol"]
    df_tmp = fetch_candles(sym, interval)
    curr_px = float(df_tmp["Close"].iloc[-1]) if not df_tmp.empty else float(trade_row["entry_price"])
    pnl = calc_pnl(trade_row["side"], trade_row["entry_price"], curr_px, trade_row["qty"])
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    c.execute(
        "UPDATE trades SET exit_price=?, pnl=?, status='CLOSED', exit_time=? WHERE id=? AND status='OPEN'",
        (curr_px, pnl, now_str, trade_id),
    )
    conn.commit()
    return f"🔴 {reason} EXIT (#{trade_id} {sym} · {trade_row['strategy_name']}): @ ₹{curr_px:.2f} | P&L: ₹{pnl}"

# --- TOP CONTROLS (PERSISTENT WATCHLIST) ---
wl_df = pd.read_sql_query("SELECT * FROM watchlist ORDER BY symbol", conn)
saved_symbols = wl_df["symbol"].tolist()
default_active = wl_df[wl_df["active"] == 1]["symbol"].tolist()

col1, col2, col3 = st.columns([2, 1, 1])
with col1:
    watchlist = st.multiselect(
        "Active Watchlist Stocks / Indices",
        options=saved_symbols,
        default=default_active,
    )
    with st.form("add_watchlist_form", clear_on_submit=True):
        add_c1, add_c2 = st.columns([3, 1])
        new_sym_raw = add_c1.text_input(
            "Add Stock / Index Anytime (Saved in DB)",
            placeholder="e.g. ^NSEI, ^NSEBANK, WIPRO.NS, ADANIENT.NS",
            help="Comma se multiple symbols bhi add kar sakte ho. NSE stocks ke liye .NS aur indices ke liye ^ prefix use karein.",
        )
        if add_c2.form_submit_button("➕ Add"):
            added = add_watchlist_symbols(new_sym_raw)
            if added:
                st.success(f"Added to watchlist: {', '.join(added)}")
                st.rerun()

    with st.expander("⚙️ Manage Saved Watchlist (Remove / Reset)"):
        if saved_symbols:
            rem_sym = st.selectbox("Select Symbol to Remove", saved_symbols, key="rem_wl_sym")
            if st.button("🗑️ Remove Symbol"):
                c.execute("DELETE FROM watchlist WHERE symbol=?", (rem_sym,))
                conn.commit()
                st.warning(f"Removed {rem_sym}")
                st.rerun()
        if st.button("↺ Restore Default NSE Symbols"):
            for sym in DEFAULT_WATCHLIST:
                c.execute("INSERT OR IGNORE INTO watchlist (symbol, active) VALUES (?, 1)", (sym,))
            conn.commit()
            st.rerun()

with col2:
    timeframe = st.selectbox("Candle Timeframe", ["1m", "5m", "15m", "30m", "1h", "1d"], index=1)
with col3:
    st.write("")
    auto_run = st.toggle("🔄 Auto-Run Loop (60s)", value=False)

# --- NON-BLOCKING AUTO-RUN WORKER ---
@st.fragment(run_every=60)
def auto_scan_worker():
    if auto_run:
        st.session_state.last_scan_logs = run_algo_engine(watchlist, timeframe)
        st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
        st.rerun()

auto_scan_worker()

# --- MANUAL SCAN TRIGGER ---
btn_col1, btn_col2 = st.columns([1, 3])
with btn_col1:
    scan_clicked = st.button("▶ Run Algo Scan Now")
with btn_col2:
    if st.session_state.last_scan_time:
        status_badge = "🟢 Auto-Loop ON (60s)" if auto_run else "⏸️ Auto-Loop OFF"
        st.caption(f"🕒 Last Scan: **{st.session_state.last_scan_time}** | {status_badge}")

if scan_clicked:
    with st.spinner("Scanning live market data & checking strategy signals..."):
        st.session_state.last_scan_logs = run_algo_engine(watchlist, timeframe)
        st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
        st.rerun()

# --- PORTFOLIO METRICS (WITH LIVE UNREALIZED P&L) ---
all_trades = pd.read_sql_query("SELECT * FROM trades", conn)
closed_df = all_trades[all_trades['status'] == 'CLOSED']
open_df = all_trades[all_trades['status'] == 'OPEN'].copy()
realized_pnl = closed_df['pnl'].sum() if not closed_df.empty else 0.0

unrealized_pnl = 0.0
if not open_df.empty:
    ltp_list = []
    upnl_list = []
    for _, r in open_df.iterrows():
        df_live = fetch_candles(r['symbol'], timeframe)
        curr_ltp = float(df_live['Close'].iloc[-1]) if not df_live.empty else float(r['entry_price'])
        trade_upnl = calc_pnl(r['side'], r['entry_price'], curr_ltp, r['qty'])
        ltp_list.append(round(curr_ltp, 2))
        upnl_list.append(trade_upnl)
    open_df["Live LTP"] = ltp_list
    open_df["Unrealized P&L"] = upnl_list
    unrealized_pnl = sum(upnl_list)

net_pnl = realized_pnl + unrealized_pnl

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Virtual Capital", f"₹{INITIAL_CAPITAL + net_pnl:,.2f}", f"₹{net_pnl:,.2f}")
m2.metric("Realized P&L", f"₹{realized_pnl:,.2f}")
m3.metric("Unrealized P&L", f"₹{unrealized_pnl:,.2f}")
m4.metric("Open Positions", len(open_df))
m5.metric("Closed Trades", len(closed_df))

# --- EXTENDED ANALYTICS (WIN RATE & PROFIT FACTOR) ---
total_closed = len(closed_df)
winning_trades = closed_df[closed_df["pnl"] > 0] if total_closed > 0 else pd.DataFrame()
losing_trades = closed_df[closed_df["pnl"] < 0] if total_closed > 0 else pd.DataFrame()

win_rate = (len(winning_trades) / total_closed * 100) if total_closed > 0 else 0.0
gross_profit = winning_trades["pnl"].sum() if not winning_trades.empty else 0.0
gross_loss = abs(losing_trades["pnl"].sum()) if not losing_trades.empty else 0.0
profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0)
pf_display = f"{profit_factor:.2f}" if profit_factor != float("inf") else "∞"

a_col1, a_col2, a_col3 = st.columns(3)
a_col1.metric("Win Rate", f"{win_rate:.1f}%", f"{len(winning_trades)}W / {len(losing_trades)}L")
a_col2.metric("Profit Factor", pf_display)
a_col3.metric("Gross Profit / Loss", f"₹{gross_profit:,.0f} / ₹{gross_loss:,.0f}")

# --- DISPLAY LATEST SCAN LOGS ---
if st.session_state.last_scan_logs:
    with st.expander("📋 Latest Scan Logs (Live Engine Output)", expanded=True):
        for lg in st.session_state.last_scan_logs:
            st.caption(lg)

# --- LIVE CANDLESTICK & EMA CHART ---
if watchlist:
    chart_sym = st.selectbox("🕯️ Chart Symbol", watchlist, key="main_chart_sym")
    df_chart = fetch_candles(chart_sym, timeframe)
    if not df_chart.empty and len(df_chart) >= 21:
        plot_df = df_chart.copy()
        plot_df["EMA_9"] = plot_df["Close"].ewm(span=9, adjust=False).mean()
        plot_df["EMA_21"] = plot_df["Close"].ewm(span=21, adjust=False).mean()
        plot_df["EMA_200"] = plot_df["Close"].ewm(span=200, adjust=False).mean()

        if "Datetime" in plot_df.columns:
            x_col = "Datetime"
        elif "Date" in plot_df.columns:
            x_col = "Date"
        else:
            x_col = None
        x_vals = plot_df[x_col].tail(80) if x_col else plot_df.tail(80).index
        sub_df = plot_df.tail(80)

        fig = go.Figure()
        fig.add_trace(
            go.Candlestick(
                x=x_vals,
                open=sub_df["Open"],
                high=sub_df["High"],
                low=sub_df["Low"],
                close=sub_df["Close"],
                name="Candles",
            )
        )
        fig.add_trace(go.Scatter(x=x_vals, y=sub_df["EMA_9"], mode="lines", name="EMA_9"))
        fig.add_trace(go.Scatter(x=x_vals, y=sub_df["EMA_21"], mode="lines", name="EMA_21"))
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=sub_df["EMA_200"],
                mode="lines",
                name="EMA_200",
                line=dict(color="orange", width=2),
            )
        )
        fig.update_layout(
            height=420,
            xaxis_rangeslider_visible=False,
            template="plotly_dark" if st.session_state.dark_mode else "plotly_white",
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, use_container_width=True)

tab1, tab2, tab3 = st.tabs(["📂 Open Positions", "🧠 Strategy Vault", "📜 Trade History"])

with tab1:
    if open_df.empty:
        st.info("there are no open trades right now. The engine will automatically enter a position as soon as it receives a signal.")
    else:
        st.dataframe(open_df, use_container_width=True)

        st.markdown("#### 🎯 Square-Off Selected Trade or Exit All")
        trade_options = {
            f"#{int(r['id'])} | {r['symbol']} | {r['side']} | Qty {int(r['qty'])} | {r['strategy_name']} (uP&L: ₹{r.get('Unrealized P&L', 0):,.2f})": r
            for _, r in open_df.iterrows()
        }
        selected_label = st.selectbox("Select Open Trade / Stock to Square-Off", list(trade_options.keys()), key="sq_off_sel")

        sq_col1, sq_col2 = st.columns([2, 1.4])
        with sq_col1:
            if st.button("🔴 Square-Off Selected Trade", use_container_width=True):
                row = trade_options[selected_label]
                log_msg = close_trade_by_id(row, interval=timeframe, reason="MANUAL SQUARE-OFF")
                st.session_state.last_scan_logs = [log_msg] + st.session_state.last_scan_logs
                st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
                st.success(log_msg)
                st.rerun()
        with sq_col2:
            if st.button("🚨 Exit All Open Trades", use_container_width=True):
                exit_logs = []
                for _, row in open_df.iterrows():
                    exit_logs.append(close_trade_by_id(row, interval=timeframe, reason="EXIT ALL"))
                st.session_state.last_scan_logs = exit_logs + st.session_state.last_scan_logs
                st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
                st.warning(f"Closed {len(exit_logs)} open trade(s).")
                st.rerun()

with tab2:
    st.subheader("Saved Strategies (Closed P&L Badges & 1-Click Run)")
    strat_df = pd.read_sql_query("SELECT * FROM strategies", conn)

    if not strat_df.empty:
        exclusive_apply = st.toggle(
            "Exclusive Apply (Pause other strategies on 1-click run)",
            value=True,
            key="exclusive_apply_toggle",
        )

        pnl_cols, pct_cols, cnt_cols = [], [], []
        for _, srow in strat_df.iterrows():
            s_name = srow["name"]
            s_pnl, s_pct, s_cnt = get_strategy_pnl_stats(s_name)
            pnl_cols.append(s_pnl)
            pct_cols.append(s_pct)
            cnt_cols.append(s_cnt)

            badge_color = "#16a34a" if s_pnl >= 0 else "#dc2626"
            badge_bg = "rgba(22, 163, 74, 0.14)" if s_pnl >= 0 else "rgba(220, 38, 38, 0.14)"
            sign = "+" if s_pnl > 0 else ""
            active_tag = "ACTIVE" if int(srow.get("active", 1)) == 1 else "PAUSED"

            row_c1, row_c2 = st.columns([5, 1.4])
            with row_c1:
                st.markdown(
                    f"""
                    <div style="display:flex; justify-content:space-between; align-items:center;
                                padding:10px 14px; margin-bottom:8px; border-radius:10px;
                                border:1px solid rgba(148,163,184,0.28); background:rgba(15,23,42,0.35);">
                        <div>
                            <strong style="font-size:15px;">{s_name}</strong>
                            <span style="margin-left:8px; font-size:12px; opacity:0.75;">
                                [{srow.get('strategy_type', 'EMA_TREND')} · {active_tag} · {s_cnt} closed]
                            </span>
                        </div>
                        <span style="color:{badge_color}; background:{badge_bg}; padding:4px 10px;
                                    border-radius:999px; font-weight:700; font-size:13px;">
                            {sign}₹{s_pnl:,.2f} ({sign}{s_pct:.2f}%)
                        </span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with row_c2:
                st.write("")
                if st.button("⚡ Apply & Run", key=f"apply_run_{srow['id']}", use_container_width=True):
                    with st.spinner(f"Applying '{s_name}' & scanning..."):
                        apply_and_run_strategy(s_name, watchlist, timeframe, exclusive=exclusive_apply)
                    st.rerun()

        strat_display_df = strat_df.copy()
        strat_display_df["closed_pnl_inr"] = pnl_cols
        strat_display_df["closed_return_pct"] = pct_cols
        strat_display_df["closed_trades"] = cnt_cols
        st.dataframe(strat_display_df, use_container_width=True)

        # Manage / Rename / Update Mode / Delete
        st.markdown("#### ✏️ Edit, Rename or Delete Strategy")
        strat_names = strat_df["name"].tolist()
        sel_strat = st.selectbox("Select Strategy to Update/Rename/Delete", strat_names, key="sel_strat_manage")

        # Rename Row
        r_col1, r_col2 = st.columns([3, 1])
        new_strat_name = r_col1.text_input("New Strategy Name", value=sel_strat, key=f"rename_input_{sel_strat}")
        with r_col2:
            st.write("")
            st.write("")
            if st.button("✏️ Rename Strategy", use_container_width=True):
                ok, msg = rename_strategy(sel_strat, new_strat_name)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        m_col1, m_col2, m_col3 = st.columns([2, 2, 1])
        current_mode = strat_df.loc[strat_df["name"] == sel_strat, "strategy_type"].iloc[0]
        default_idx = STRATEGY_MODES.index(current_mode) if current_mode in STRATEGY_MODES else 0
        new_mode = m_col1.selectbox("Change Mode", STRATEGY_MODES, index=default_idx, key="upd_mode")
        with m_col2:
            st.write("")
            st.write("")
            if st.button("Update Mode", use_container_width=True):
                c.execute("UPDATE strategies SET strategy_type=? WHERE name=?", (new_mode, sel_strat))
                conn.commit()
                st.success(f"Updated '{sel_strat}' to {new_mode}!")
                st.rerun()
        with m_col3:
            st.write("")
            st.write("")
            if st.button("🗑️ Delete Strategy", use_container_width=True):
                c.execute("DELETE FROM strategies WHERE name=?", (sel_strat,))
                conn.commit()
                st.warning(f"Deleted '{sel_strat}'!")
                st.rerun()
    else:
        st.info("No strategies saved yet.")

    with st.form("new_strat_form"):
        st.write("➕ Add New Strategy to Vault")
        c1, c2, c3, c4, c5 = st.columns(5)
        s_name = c1.text_input("Strategy Name", "EMA_200_Pullback")
        s_type = c2.selectbox("Strategy Type", STRATEGY_MODES, index=3)
        f_ema = c3.number_input("Fast EMA", 2, 100, 9)
        s_ema = c4.number_input("Slow EMA", 5, 200, 21)
        t_ema = c5.number_input("3rd EMA (Trend)", 20, 500, 200)

        c6, c7, c8, c9, c10 = st.columns(5)
        qty = c6.number_input("Quantity", 1, 1000, 10)
        use_rsi = c7.checkbox("Use RSI Filter", False)
        rsi_min = c8.number_input("Min RSI", 10, 90, 50)
        sl_pct = c9.number_input("Stop-Loss (%)", 0.1, 10.0, 0.5)
        tp_pct = c10.number_input("Target (%)", 0.1, 20.0, 1.5)

        b_col1, b_col2 = st.columns(2)
        save_only = b_col1.form_submit_button("Save Strategy")
        save_and_run = b_col2.form_submit_button("⚡ Save, Apply & Run")

        if save_only or save_and_run:
            try:
                c.execute(
                    "INSERT INTO strategies (name, fast_ema, slow_ema, trend_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active, strategy_type) VALUES (?,?,?,?,?,?,?,?,?,1,?)",
                    (s_name, f_ema, s_ema, t_ema, int(use_rsi), rsi_min, sl_pct, tp_pct, qty, s_type),
                )
                conn.commit()
                if save_and_run:
                    apply_and_run_strategy(s_name, watchlist, timeframe, exclusive=True)
                    st.success(f"Saved, applied & ran '{s_name}'!")
                else:
                    st.success(f"Strategy '{s_name}' ({s_type}) saved!")
                st.rerun()
            except Exception as e:
                st.error(f"Error: {e}")

with tab3:
    if closed_df.empty:
        st.info("currently any trade not closed .")
    else:
        st.dataframe(closed_df, use_container_width=True)
