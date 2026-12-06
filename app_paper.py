
import streamlit as st
import sqlite3
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime
import time
import plotly.graph_objects as go
                name="EMA_21",
            )
        )
        fig.update_layout(
            height=420,
            xaxis_rangeslider_visible=False,
            template="plotly_dark" if st.session_state.dark_mode else "plotly_white",
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, use_container_width=True)
# --- PAGE CONFIG ---
st.set_page_config(page_title="AlgoVault Paper Trader", page_icon="logo.svg", layout="wide", initial_sidebar_state="collapsed")

# --- THEME STATE ---
if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = True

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
    active INTEGER DEFAULT 1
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

c.execute("SELECT COUNT(*) FROM strategies")
if c.fetchone()[0] == 0:
    c.execute("INSERT INTO strategies (name, fast_ema, slow_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active) VALUES (?,?,?,?,?,?,?,?,?)",
              ("EMA_9_21_Momentum", 9, 21, 1, 55, 0.5, 1.5, 10, 1))
    conn.commit()

# --- HELPER FUNCTIONS ---
def compute_rsi(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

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
    # Ensure strategy_type column exists even on older DB
cols = [row[1] for row in c.execute("PRAGMA table_info(strategies)").fetchall()]
if "strategy_type" not in cols:
    c.execute("ALTER TABLE strategies ADD COLUMN strategy_type TEXT DEFAULT 'EMA_CROSSOVER'")
    conn.commit()


def check_strategy_signal(df, strat):
    stype = strat.get("strategy_type") or "EMA_CROSSOVER"
    df = df.copy()
    df["fast"] = df["Close"].ewm(span=int(strat["fast_ema"]), adjust=False).mean()
    df["slow"] = df["Close"].ewm(span=int(strat["slow_ema"]), adjust=False).mean()
    df["rsi"] = compute_rsi(df["Close"])

    prev_fast, curr_fast = df["fast"].iloc[-2], df["fast"].iloc[-1]
    prev_slow, curr_slow = df["slow"].iloc[-2], df["slow"].iloc[-1]
    prev_rsi, curr_rsi = df["rsi"].iloc[-2], df["rsi"].iloc[-1]
    curr_close = float(df["Close"].iloc[-1])

    rsi_ok = (curr_rsi >= strat["rsi_min"]) if strat["use_rsi"] == 1 else True

    if stype == "RSI_REVERSAL":
        return (prev_rsi < strat["rsi_min"]) and (curr_rsi >= strat["rsi_min"])
    elif stype == "EMA_TREND":
        return (curr_close > curr_fast) and (curr_fast > curr_slow) and rsi_ok
    else:
        crossover = (prev_fast <= prev_slow) and (curr_fast > curr_slow)
        return crossover and rsi_ok
def run_algo_engine(watchlist, interval):
    strategies = pd.read_sql_query("SELECT * FROM strategies WHERE active=1", conn)
    open_trades = pd.read_sql_query("SELECT * FROM trades WHERE status='OPEN'", conn)
    logs = []

    for sym in watchlist:
        df = fetch_candles(sym, interval)
        if len(df) < 30:
            continue

        ltp = float(df['Close'].iloc[-1])
        high_curr = float(df['High'].iloc[-1])
        low_curr = float(df['Low'].iloc[-1])

        # 1. CHECK EXIT FOR OPEN TRADES
        sym_open = open_trades[open_trades['symbol'] == sym]
        for _, trade in sym_open.iterrows():
            exit_reason = None
            exit_px = ltp

            if low_curr <= trade['sl_price']:
                exit_reason = "SL HIT"
                exit_px = trade['sl_price']
            elif high_curr >= trade['tp_price']:
                exit_reason = "TARGET HIT"
                exit_px = trade['tp_price']

            if exit_reason:
                pnl = round((exit_px - trade['entry_price']) * trade['qty'], 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                c.execute("UPDATE trades SET exit_price=?, pnl=?, status='CLOSED', exit_time=? WHERE id=?",
                          (exit_px, pnl, now_str, trade['id']))
                conn.commit()
                logs.append(f"🔴 EXIT ({exit_reason}): {sym} @ ₹{exit_px:.2f} | P&L: ₹{pnl}")

        # 2. CHECK ENTRY FOR EACH ACTIVE STRATEGY
        for _, strat in strategies.iterrows():
            already_open = not open_trades[(open_trades['symbol'] == sym) & (open_trades['strategy_name'] == strat['name'])].empty
            if already_open:
                continue

            df['fast'] = df['Close'].ewm(span=int(strat['fast_ema']), adjust=False).mean()
            df['slow'] = df['Close'].ewm(span=int(strat['slow_ema']), adjust=False).mean()
            df['rsi'] = compute_rsi(df['Close'])

            prev_fast, curr_fast = df['fast'].iloc[-2], df['fast'].iloc[-1]
            prev_slow, curr_slow = df['slow'].iloc[-2], df['slow'].iloc[-1]
            curr_rsi = df['rsi'].iloc[-1]

            crossover = (prev_fast <= prev_slow) and (curr_fast > curr_slow)
            rsi_ok = (curr_rsi >= strat['rsi_min']) if strat['use_rsi'] == 1 else True

            if crossover and rsi_ok:
                sl_px = round(ltp * (1 - strat['sl_pct'] / 100), 2)
                tp_px = round(ltp * (1 + strat['tp_pct'] / 100), 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                c.execute('''INSERT INTO trades (symbol, strategy_name, side, qty, entry_price, sl_price, tp_price, status, entry_time)
                             VALUES (?,?,?,?,?,?,?,?,?)''',
                          (sym, strat['name'], "BUY", int(strat['qty']), ltp, sl_px, tp_px, "OPEN", now_str))
                conn.commit()
                logs.append(f"🟢 AUTO BUY: {sym} ({strat['name']}) @ ₹{ltp:.2f} | SL: ₹{sl_px} | TP: ₹{tp_px}")

    return logs

# --- TOP CONTROLS ---
col1, col2, col3 = st.columns([2, 1, 1])
with col1:
        watchlist = st.multiselect(
            "Active Watchlist Stocks",
            ["HDFCBANK.NS", "RELIANCE.NS", "TCS.NS", "INFY.NS", "ICICIBANK.NS", "SBIN.NS", "TATAMOTORS.NS"],
            default=["HDFCBANK.NS", "RELIANCE.NS", "TCS.NS"],
        )
        custom_raw = st.text_input(
            "Add Custom Stock / Index",
            placeholder="e.g. ^NSEI, ^NSEBANK, WIPRO.NS",
            help="NSE stocks ke liye .NS aur indices ke liye ^ prefix use karein.",
        )
        custom_symbols = [
            sym.strip().upper()
            for sym in custom_raw.split(",")
            if sym.strip()
        ]
        watchlist = list(dict.fromkeys(list(watchlist) + custom_symbols))
with col2:
    timeframe = st.selectbox("Candle Timeframe", ["1m", "5m", "15m", "30m", "1h", "1d"], index=1)
with col3:
    st.write("")
    auto_run = st.toggle("🔄 Auto-Run Loop (60s)", value=False)

# --- PORTFOLIO METRICS ---
all_trades = pd.read_sql_query("SELECT * FROM trades", conn)
closed_df = all_trades[all_trades['status'] == 'CLOSED']
open_df = all_trades[all_trades['status'] == 'OPEN']
realized_pnl = closed_df['pnl'].sum() if not closed_df.empty else 0.0

m1, m2, m3, m4 = st.columns(4)
m1.metric("Virtual Capital", f"₹{100000 + realized_pnl:,.2f}", f"₹{realized_pnl:,.2f}")
m2.metric("Realized P&L", f"₹{realized_pnl:,.2f}")
m3.metric("Open Positions", len(open_df))
m4.metric("Total Closed Trades", len(closed_df))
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
# --- MANUAL SCAN BUTTON ---
if st.button("▶ Run Algo Scan Now") or auto_run:
    with st.spinner("Scanning live market data & checking strategy signals..."):
        scan_logs = run_algo_engine(watchlist, timeframe)
        if scan_logs:
            for lg in scan_logs:
                st.toast(lg)
                st.info(lg)
        else:
            st.caption(f"Last scanned at {datetime.now().strftime('%H:%M:%S')} — No new entry/exit triggers.")
# --- LIVE PRICE & EMA CHART ---
if watchlist:
    chart_sym = st.selectbox("📈 Chart Symbol", watchlist, key="main_chart_sym")
    df_chart = fetch_candles(chart_sym, timeframe)
    if not df_chart.empty and len(df_chart) >= 21:
        plot_df = df_chart.copy()
        plot_df["EMA_9"] = plot_df["Close"].ewm(span=9, adjust=False).mean()
        plot_df["EMA_21"] = plot_df["Close"].ewm(span=21, adjust=False).mean()
        if "Datetime" in plot_df.columns:
            plot_df = plot_df.set_index("Datetime")
        elif "Date" in plot_df.columns:
            plot_df = plot_df.set_index("Date")
        st.line_chart(plot_df[["Close", "EMA_9", "EMA_21"]].tail(80))
import plotly.graph_objects as go
# --- LIVE CANDLESTICK & EMA CHART ---
if watchlist:
    chart_sym = st.selectbox("🕯️ Chart Symbol", watchlist, key="main_chart_sym")
    df_chart = fetch_candles(chart_sym, timeframe)
    if not df_chart.empty and len(df_chart) >= 21:
        plot_df = df_chart.copy()
        plot_df["EMA_9"] = plot_df["Close"].ewm(span=9, adjust=False).mean()
        plot_df["EMA_21"] = plot_df["Close"].ewm(span=21, adjust=False).mean()

        x_col = "Datetime" if "Datetime" in plot_df.columns else ("Date" if "Date" in plot_df.columns else None)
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
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=sub_df["EMA_9"],
                mode="lines",
                name="EMA_9",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=sub_df["EMA_21"],
                mode="lines",
                fig.update_layout(
            height=420,
            xaxis_rangeslider_visible=False,
            template="plotly_dark" if st.session_state.dark_mode else "plotly_white",
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, use_container_width=True)
st.divider()
# --- TABS ---
tab1, tab2, tab3 = st.tabs(["📊 Open Positions", "🧠 Strategy Vault", "📜 Closed Tradebook"])

with tab1:
    if open_df.empty:
        st.info("Abhi koi open trade nahi hai. Engine signal milte hi auto-entry lega.")
    else:
        st.dataframe(open_df, use_container_width=True)
        exit_id = st.number_input("Manual Square-Off Trade ID", min_value=1, step=1)
        if st.button("Force Close Trade"):
            row = open_df[open_df['id'] == exit_id]
            if not row.empty:
                sym = row.iloc[0]['symbol']
                df_tmp = fetch_candles(sym, timeframe)
                curr_px = float(df_tmp['Close'].iloc[-1])
                pnl = round((curr_px - row.iloc[0]['entry_price']) * row.iloc[0]['qty'], 2)
                c.execute("UPDATE trades SET exit_price=?, pnl=?, status='CLOSED', exit_time=? WHERE id=?",
                          (curr_px, pnl, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), exit_id))
                conn.commit()
                st.rerun()

with tab2:
    st.subheader("Saved Strategies")
    strat_df = pd.read_sql_query("SELECT * FROM strategies", conn)
    st.dataframe(strat_df, use_container_width=True)

    with st.form("new_strat_form"):
        st.write("➕ Add New Strategy to Vault")
        c1, c2, c3, c4 = st.columns(4)
        s_name = c1.text_input("Strategy Name", "EMA_5_13_Scalp")
        f_ema = c2.number_input("Fast EMA", 2, 100, 5)
        s_ema = c3.number_input("Slow EMA", 5, 200, 13)
        qty = c4.number_input("Quantity", 1, 1000, 10)

        c5, c6, c7, c8 = st.columns(4)
        use_rsi = c5.checkbox("Use RSI Filter", True)
        rsi_min = c6.number_input("Min RSI", 10, 90, 50)
        sl_pct = c7.number_input("Stop-Loss (%)", 0.1, 10.0, 0.5)
        tp_pct = c8.number_input("Target (%)", 0.1, 20.0, 1.5)

        if st.form_submit_button("Save Strategy"):
            try:
                c.execute("INSERT INTO strategies (name, fast_ema, slow_ema, use_rsi, rsi_min, sl_pct, tp_pct, qty, active) VALUES (?,?,?,?,?,?,?,?,1)",
                          (s_name, f_ema, s_ema, int(use_rsi), rsi_min, sl_pct, tp_pct, qty))
                conn.commit()
                st.success(f"Strategy '{s_name}' saved!")
                st.rerun()
            except Exception as e:
                st.error(f"Error: {e}")

with tab3:
    if closed_df.empty:
        st.info("Abhi tak koi trade close nahi hua hai.")
    else:
        st.dataframe(closed_df, use_container_width=True)

if auto_run:
    time.sleep(60)
    st.rerun()
