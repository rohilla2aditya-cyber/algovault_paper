import streamlit as st
from supabase import create_client, Client
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime
import hashlib
import random
import re
import plotly.graph_objects as go

# --- PAGE CONFIG ---
st.set_page_config(
    page_title="AlgoVault Paper Engine",
    page_icon="logo.svg",
    layout="wide",
    initial_sidebar_state="collapsed",
)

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
    st.title("🛡️ AlgoVault Paper Engine")
with head_col2:
    st.write("")
    st.session_state.dark_mode = st.toggle("🌙 Dark Mode", value=st.session_state.dark_mode)

# --- DYNAMIC HIGH-CONTRAST CSS ---
if st.session_state.dark_mode:
    st.markdown(
        """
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
    """,
        unsafe_allow_html=True,
    )
else:
    st.markdown(
        """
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
    """,
        unsafe_allow_html=True,
    )


# --- DATABASE SETUP (Supabase - Persistent Multi-User) ---
@st.cache_resource
def get_supabase_client() -> Client:
    url = st.secrets.get("SUPABASE_URL")
    key = st.secrets.get("SUPABASE_KEY")
    if not url or not key:
        st.error("Missing SUPABASE_URL or SUPABASE_KEY in Streamlit Secrets.")
        st.stop()
    return create_client(url, key)


supabase: Client = get_supabase_client()


def rows_to_df(rows, columns):
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows)


# --- AUTH HELPERS ---
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def generate_unique_username(email: str) -> str:
    prefix = email.split("@")[0].lower()
    prefix = re.sub(r"[^a-z0-9]", "", prefix)[:10] or "trader"
    for _ in range(20):
        candidate = f"{prefix}_{random.randint(1000, 9999)}"
        res = supabase.table("users").select("id").eq("username", candidate).limit(1).execute()
        if not res.data:
            return candidate
    return f"{prefix}_{random.randint(10000, 99999)}"


def seed_new_user_data(username: str):
    try:
        strat_res = supabase.table("strategies").select("id").eq("user_id", username).limit(1).execute()
        if not strat_res.data:
            supabase.table("strategies").upsert(
                {
                    "user_id": username,
                    "name": "EMA_9_21_Trend",
                    "fast_ema": 9,
                    "slow_ema": 21,
                    "trend_ema": 200,
                    "use_rsi": 1,
                    "rsi_min": 55,
                    "sl_pct": 0.5,
                    "tp_pct": 1.5,
                    "qty": 10,
                    "active": 1,
                    "strategy_type": "EMA_TREND",
                },
                on_conflict="user_id,name",
            ).execute()

        wl_res = supabase.table("watchlist").select("id").eq("user_id", username).limit(1).execute()
        if not wl_res.data:
            payload = [{"user_id": username, "symbol": sym, "active": 1} for sym in DEFAULT_WATCHLIST]
            supabase.table("watchlist").upsert(payload, on_conflict="user_id,symbol").execute()
    except Exception as e:
        st.warning(f"Could not seed default data: {e}")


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
                    res = (
                        supabase.table("users")
                        .select("username, email, password_hash")
                        .or_(f"username.eq.{clean_id},email.eq.{clean_id}")
                        .limit(1)
                        .execute()
                    )
                    row = res.data[0] if res.data else None
                    if row and row.get("password_hash") == hash_password(login_pw):
                        st.session_state.user_id = row["username"]
                        st.session_state.user_email = row["email"]
                        st.session_state.just_registered_username = None
                        seed_new_user_data(row["username"])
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
                exists_res = (
                    supabase.table("users")
                    .select("id")
                    .or_(f"username.eq.{clean_user},email.eq.{clean_mail}")
                    .limit(1)
                    .execute()
                )
                if exists_res.data:
                    st.error("Username or email already exists. Please log in instead.")
                else:
                    try:
                        supabase.table("users").insert(
                            {
                                "username": clean_user,
                                "email": clean_mail,
                                "password_hash": hash_password(new_pw),
                                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            }
                        ).execute()
                        seed_new_user_data(clean_user)
                        st.session_state.user_id = clean_user
                        st.session_state.user_email = clean_mail
                        st.session_state.just_registered_username = clean_user
                        st.success("Account created! Loading AlgoVault...")
                        st.rerun()
                    except Exception:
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
    res = (
        supabase.table("trades")
        .select("pnl, entry_price, qty")
        .eq("user_id", USER_ID)
        .eq("strategy_name", strategy_name)
        .eq("status", "CLOSED")
        .execute()
    )
    rows = res.data or []
    total_pnl = sum(float(r.get("pnl") or 0.0) for r in rows)
    turnover = sum(abs(float(r.get("entry_price") or 0.0) * float(r.get("qty") or 0.0)) for r in rows)
    closed_count = len(rows)
    base_capital = turnover if turnover > 0 else fallback_capital
    pnl_pct = (total_pnl / base_capital) * 100.0 if base_capital > 0 else 0.0
    return round(total_pnl, 2), round(pnl_pct, 2), closed_count


def rename_strategy(old_name: str, new_name: str):
    clean_new = (new_name or "").strip()
    if not clean_new:
        return False, "Strategy name cannot be empty."
    if clean_new == old_name:
        return False, "The new name must be different from the current name."
    exists = (
        supabase.table("strategies")
        .select("id")
        .eq("user_id", USER_ID)
        .eq("name", clean_new)
        .limit(1)
        .execute()
    )
    if exists.data:
        return False, f"A strategy named '{clean_new}' already exists."
    supabase.table("strategies").update({"name": clean_new}).eq("user_id", USER_ID).eq("name", old_name).execute()
    supabase.table("trades").update({"strategy_name": clean_new}).eq("user_id", USER_ID).eq("strategy_name", old_name).execute()
    return True, f"Renamed '{old_name}' → '{clean_new}'."


def add_watchlist_symbols(raw_text: str):
    parts = [x.strip().upper() for x in raw_text.split(",")]
    added = []
    payload = []
    for sym in parts:
        if not sym:
            continue
        payload.append({"user_id": USER_ID, "symbol": sym, "active": 1})
        added.append(sym)
    if payload:
        supabase.table("watchlist").upsert(payload, on_conflict="user_id,symbol").execute()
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
            was_far_above = ((recent["High"] - recent["trend"]) / recent["trend"]).max() > 0.005
            was_far_below = ((recent["trend"] - recent["Low"]) / recent["trend"]).max() > 0.005
            dist_pct = abs(curr_close - curr_trend) / curr_trend
            if was_far_above and (dist_pct <= 0.002) and (curr_close >= curr_trend) and (curr_close > curr_open) and buy_rsi_ok:
                signal_side = "BUY"
            elif was_far_below and (dist_pct <= 0.002) and (curr_close <= curr_trend) and (curr_close < curr_open) and sell_rsi_ok:
                signal_side = "SELL"
    else:
        bull_cross = (prev_fast <= prev_slow) and (curr_fast > curr_slow)
        bear_cross = (prev_fast >= prev_slow) and (curr_fast < curr_slow)
        if bull_cross and buy_rsi_ok:
            signal_side = "BUY"
        elif bear_cross and sell_rsi_ok:
            signal_side = "SELL"

    debug_info = f"Close: {curr_close:.2f} | Fast: {curr_fast:.2f} | Slow: {curr_slow:.2f} | RSI: {curr_rsi:.1f}"
    return signal_side, debug_info


def check_overnight_exit(df, trade):
    side = str(trade["side"]).upper()
    sl_px = float(trade["sl_price"])
    tp_px = float(trade["tp_price"])
    time_col = "Datetime" if "Datetime" in df.columns else ("Date" if "Date" in df.columns else None)

    check_df = df.copy()
    if time_col and trade.get("entry_time"):
        try:
            entry_dt = pd.to_datetime(trade["entry_time"])
            ts = pd.to_datetime(check_df[time_col])
            if ts.dt.tz is not None:
                entry_dt = entry_dt.tz_localize(ts.dt.tz) if entry_dt.tzinfo is None else entry_dt.tz_convert(ts.dt.tz)
            after_entry = check_df[ts >= entry_dt]
            if not after_entry.empty:
                check_df = after_entry
        except Exception:
            pass

    for _, row in check_df.iterrows():
        hi = float(row["High"])
        lo = float(row["Low"])
        if side == "SELL":
            if hi >= sl_px:
                return "SL HIT", sl_px
            if lo <= tp_px:
                return "TARGET HIT", tp_px
        else:
            if lo <= sl_px:
                return "SL HIT", sl_px
            if hi >= tp_px:
                return "TARGET HIT", tp_px
    return None, None


def run_algo_engine(watchlist, interval):
    strat_rows = supabase.table("strategies").select("*").eq("user_id", USER_ID).eq("active", 1).execute().data or []
    open_rows = supabase.table("trades").select("*").eq("user_id", USER_ID).eq("status", "OPEN").execute().data or []

    strategies = pd.DataFrame(strat_rows)
    open_trades = pd.DataFrame(open_rows)
    logs = []

    if strategies.empty:
        logs.append("⚠️ No active strategies found. Please add or activate a strategy in the Strategy Vault.")
        return logs
    if not watchlist:
        logs.append("⚠️ Watchlist is empty. Please add at least one stock or crypto symbol.")
        return logs

    for sym in watchlist:
        df = fetch_candles(sym, interval)
        if len(df) < 30:
            logs.append(f"⚠️ {sym}: Not enough candle data available ({len(df)} candles).")
            continue
        ltp = float(df["Close"].iloc[-1])

        sym_open = open_trades[open_trades["symbol"] == sym] if not open_trades.empty else pd.DataFrame()
        for _, trade in sym_open.iterrows():
            exit_reason, exit_px = check_overnight_exit(df, trade)
            if exit_reason:
                pnl = calc_pnl(trade["side"], trade["entry_price"], exit_px, trade["qty"])
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                supabase.table("trades").update(
                    {"exit_price": exit_px, "pnl": pnl, "status": "CLOSED", "exit_time": now_str}
                ).eq("id", int(trade["id"])).eq("user_id", USER_ID).execute()
                logs.append(f"🔴 EXIT ({trade['side']} {exit_reason}): {sym} @ ₹{exit_px:.2f} | P&L: ₹{pnl}")

        for _, strat in strategies.iterrows():
            already_open = (
                not open_trades.empty
                and not open_trades[
                    (open_trades["symbol"] == sym) & (open_trades["strategy_name"] == strat["name"])
                ].empty
            )
            if already_open:
                logs.append(f"⏳ {sym} ({strat['name']}): Position is OPEN (holding until TP, SL, or manual exit).")
                continue

            signal_side, debug_info = check_strategy_signal(df, strat)
            if signal_side == "BUY":
                sl_px = round(ltp * (1 - strat["sl_pct"] / 100), 2)
                tp_px = round(ltp * (1 + strat["tp_pct"] / 100), 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                supabase.table("trades").insert(
                    {
                        "user_id": USER_ID,
                        "symbol": sym,
                        "strategy_name": strat["name"],
                        "side": "BUY",
                        "qty": float(strat["qty"]),
                        "entry_price": ltp,
                        "sl_price": sl_px,
                        "tp_price": tp_px,
                        "exit_price": None,
                        "pnl": 0.0,
                        "status": "OPEN",
                        "entry_time": now_str,
                        "exit_time": None,
                    }
                ).execute()
                logs.append(f"🟢 AUTO BUY: {sym} ({strat['name']}) @ ₹{ltp:.2f} | SL: ₹{sl_px} | TP: ₹{tp_px}")
            elif signal_side == "SELL":
                sl_px = round(ltp * (1 + strat["sl_pct"] / 100), 2)
                tp_px = round(ltp * (1 - strat["tp_pct"] / 100), 2)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                supabase.table("trades").insert(
                    {
                        "user_id": USER_ID,
                        "symbol": sym,
                        "strategy_name": strat["name"],
                        "side": "SELL",
                        "qty": float(strat["qty"]),
                        "entry_price": ltp,
                        "sl_price": sl_px,
                        "tp_price": tp_px,
                        "exit_price": None,
                        "pnl": 0.0,
                        "status": "OPEN",
                        "entry_time": now_str,
                        "exit_time": None,
                    }
                ).execute()
                logs.append(f"🟠 AUTO SELL: {sym} ({strat['name']}) @ ₹{ltp:.2f} | SL: ₹{sl_px} | TP: ₹{tp_px}")
            else:
                logs.append(f"⚪ SKIP: {sym} [{strat['name']}] -> {debug_info}")

    return logs


def apply_and_run_strategy(strategy_name: str, watchlist: list, interval: str, exclusive: bool = True):
    if exclusive:
        supabase.table("strategies").update({"active": 0}).eq("user_id", USER_ID).execute()
    supabase.table("strategies").update({"active": 1}).eq("user_id", USER_ID).eq("name", strategy_name).execute()
    logs = run_algo_engine(watchlist, interval)
    st.session_state.last_scan_logs = [f"⚡ Applied & Ran: {strategy_name}"] + logs
    st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
    return logs


def close_trade_by_id(trade_row, interval: str = "5m", reason: str = "MANUAL"):
    trade_id = int(trade_row["id"])
    sym = trade_row["symbol"]
    df_tmp = fetch_candles(sym, interval)
    curr_px = float(df_tmp["Close"].iloc[-1]) if not df_tmp.empty else float(trade_row["entry_price"])
    pnl = calc_pnl(trade_row["side"], trade_row["entry_price"], curr_px, trade_row["qty"])
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    supabase.table("trades").update(
        {"exit_price": curr_px, "pnl": pnl, "status": "CLOSED", "exit_time": now_str}
    ).eq("id", trade_id).eq("user_id", USER_ID).eq("status", "OPEN").execute()
    return f"🔴 {reason} EXIT (#{trade_id} {sym}): @ ₹{curr_px:.2f} | P&L: ₹{pnl}"


# --- TOP CONTROLS ---
wl_rows = supabase.table("watchlist").select("*").eq("user_id", USER_ID).order("symbol").execute().data or []
wl_df = rows_to_df(wl_rows, ["id", "user_id", "symbol", "active"])
saved_symbols = wl_df["symbol"].tolist() if not wl_df.empty else []
default_active = wl_df[wl_df["active"] == 1]["symbol"].tolist() if not wl_df.empty else []

col1, col2, col3 = st.columns([2, 1, 1])
with col1:
    watchlist = st.multiselect(
        "Active Watchlist Stocks / Crypto",
        options=saved_symbols,
        default=default_active,
        key="active_watchlist_ms",
    )
    with st.form("add_watchlist_form", clear_on_submit=True):
        add_c1, add_c2 = st.columns([3, 1])
        new_sym_raw = add_c1.text_input("Add Stock / Crypto", placeholder="e.g. BTC-USD, ETH-USD, WIPRO.NS, ^NSEI")
        if add_c2.form_submit_button("➕ Add"):
            added = add_watchlist_symbols(new_sym_raw)
            if added:
                st.success(f"Added: {', '.join(added)}")
                st.rerun()
            else:
                st.warning("Please enter a valid symbol (e.g. BTC-USD, RELIANCE.NS).")
with col2:
    timeframe = st.selectbox("Candle Timeframe", ["1m", "5m", "15m", "30m", "1h", "1d"], index=1)
with col3:
    st.write("")
    auto_run = st.toggle("🔄 Auto-Run Loop (60s)", value=False)


@st.fragment(run_every=60)
def auto_scan_worker():
    if auto_run:
        st.session_state.last_scan_logs = run_algo_engine(watchlist, timeframe)
        st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
        st.rerun()


auto_scan_worker()

btn_col1, btn_col2 = st.columns([1, 3])
with btn_col1:
    scan_clicked = st.button("▶ Run Algo Scan Now")
with btn_col2:
    if st.session_state.last_scan_time:
        st.caption(f"🕒 Last Scan: **{st.session_state.last_scan_time}**")

if scan_clicked:
    with st.spinner("Scanning live market data & checking overnight SL/TP..."):
        st.session_state.last_scan_logs = run_algo_engine(watchlist, timeframe)
        st.session_state.last_scan_time = datetime.now().strftime("%H:%M:%S")
        st.rerun()

# --- PORTFOLIO METRICS ---
trade_rows = supabase.table("trades").select("*").eq("user_id", USER_ID).execute().data or []
all_trades = rows_to_df(
    trade_rows,
    [
        "id",
        "user_id",
        "symbol",
        "strategy_name",
        "side",
        "qty",
        "entry_price",
        "sl_price",
        "tp_price",
        "exit_price",
        "pnl",
        "status",
        "entry_time",
        "exit_time",
    ],
)
closed_df = all_trades[all_trades["status"] == "CLOSED"] if not all_trades.empty else pd.DataFrame()
open_df = all_trades[all_trades["status"] == "OPEN"].copy() if not all_trades.empty else pd.DataFrame()
realized_pnl = float(closed_df["pnl"].sum()) if not closed_df.empty else 0.0

unrealized_pnl = 0.0
if not open_df.empty:
    ltp_list, upnl_list = [], []
    for _, r in open_df.iterrows():
        df_live = fetch_candles(r["symbol"], timeframe)
        curr_ltp = float(df_live["Close"].iloc[-1]) if not df_live.empty else float(r["entry_price"])
        upnl = calc_pnl(r["side"], r["entry_price"], curr_ltp, r["qty"])
        ltp_list.append(round(curr_ltp, 2))
        upnl_list.append(upnl)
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

if st.session_state.last_scan_logs:
    with st.expander("📋 Latest Scan Logs", expanded=True):
        for lg in st.session_state.last_scan_logs:
            st.caption(lg)

tab1, tab2, tab3 = st.tabs(["📂 Open Positions", "🧠 Strategy Vault", "📜 Trade History"])

with tab1:
    if open_df.empty:
        st.info("No open trades right now.")
    else:
        st.dataframe(open_df, use_container_width=True)
        trade_options = {
            f"#{int(r['id'])} | {r['symbol']} | {r['side']} | Qty {r['qty']} | {r['strategy_name']}": r
            for _, r in open_df.iterrows()
        }
        selected_label = st.selectbox("Select Trade to Square-Off", list(trade_options.keys()), key="sq_off_sel")
        c_sq1, c_sq2 = st.columns(2)
        with c_sq1:
            if st.button("🔴 Square-Off Selected Trade", use_container_width=True):
                msg = close_trade_by_id(trade_options[selected_label], interval=timeframe, reason="MANUAL SQUARE-OFF")
                st.success(msg)
                st.rerun()
        with c_sq2:
            if st.button("🚨 Exit All Open Trades", use_container_width=True):
                for _, row in open_df.iterrows():
                    close_trade_by_id(row, interval=timeframe, reason="EXIT ALL")
                st.rerun()

with tab2:
    strat_rows = (
        supabase.table("strategies").select("*").eq("user_id", USER_ID).order("id", desc=True).execute().data or []
    )
    strat_df = rows_to_df(
        strat_rows,
        [
            "id",
            "user_id",
            "name",
            "fast_ema",
            "slow_ema",
            "trend_ema",
            "use_rsi",
            "rsi_min",
            "sl_pct",
            "tp_pct",
            "qty",
            "active",
            "strategy_type",
        ],
    )
    if not strat_df.empty:
        st.dataframe(strat_df, use_container_width=True)

        st.markdown("#### ⚡ Quick Apply & Run Saved Strategy")
        strat_names = strat_df["name"].tolist()
        q_col1, q_col2, q_col3, q_col4 = st.columns([2, 1, 1, 1])
        selected_strat = q_col1.selectbox("Select Strategy", strat_names, key="quick_strat_sel")
        exclusive_mode = q_col2.checkbox("Only this active", value=True, key="exclusive_strat_chk")

        if q_col3.button("⚡ Apply & Run", use_container_width=True):
            with st.spinner(f"Applying '{selected_strat}' and scanning..."):
                apply_and_run_strategy(selected_strat, watchlist, timeframe, exclusive=exclusive_mode)
            st.rerun()

        if q_col4.button("🗑️ Delete", use_container_width=True):
            supabase.table("strategies").delete().eq("user_id", USER_ID).eq("name", selected_strat).execute()
            st.success(f"Deleted '{selected_strat}'.")
            st.rerun()

        with st.expander("✏️ Rename Selected Strategy"):
            new_s_name = st.text_input("New Strategy Name", value=selected_strat, key="rename_strat_input")
            if st.button("Save New Name", key="rename_strat_btn"):
                ok, msg = rename_strategy(selected_strat, new_s_name)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with st.form("new_strat_form"):
        st.write("➕ Add New Strategy")
        c1, c2, c3, c4, c5 = st.columns(5)
        s_name = c1.text_input("Strategy Name", "Crypto_EMA_9_21")
        s_type = c2.selectbox("Strategy Type", STRATEGY_MODES, index=0)
        f_ema = c3.number_input("Fast EMA", 2, 100, 9)
        s_ema = c4.number_input("Slow EMA", 5, 200, 21)
        t_ema = c5.number_input("3rd EMA (Trend)", 20, 500, 200)
        c6, c7, c8, c9, c10 = st.columns(5)
        qty = c6.number_input("Quantity", 0.001, 1000.0, 1.0)
        use_rsi = c7.checkbox("Use RSI Filter", False)
        rsi_min = c8.number_input("Min RSI", 10, 90, 50)
        sl_pct = c9.number_input("Stop-Loss (%)", 0.1, 20.0, 1.0)
        tp_pct = c10.number_input("Target (%)", 0.1, 50.0, 2.5)
        apply_immediately = st.checkbox("Apply & Run immediately after saving", value=True)
        if st.form_submit_button("⚡ Save Strategy"):
            clean_name = s_name.strip()
            if not clean_name:
                st.error("Strategy Name cannot be empty.")
            else:
                dup = (
                    supabase.table("strategies")
                    .select("id")
                    .eq("user_id", USER_ID)
                    .eq("name", clean_name)
                    .limit(1)
                    .execute()
                )
                if dup.data:
                    st.error(f"Strategy '{clean_name}' already exists. Use a different name or Rename it.")
                else:
                    supabase.table("strategies").insert(
                        {
                            "user_id": USER_ID,
                            "name": clean_name,
                            "fast_ema": int(f_ema),
                            "slow_ema": int(s_ema),
                            "trend_ema": int(t_ema),
                            "use_rsi": int(use_rsi),
                            "rsi_min": int(rsi_min),
                            "sl_pct": float(sl_pct),
                            "tp_pct": float(tp_pct),
                            "qty": float(qty),
                            "active": 1,
                            "strategy_type": s_type,
                        }
                    ).execute()
                    if apply_immediately:
                        apply_and_run_strategy(clean_name, watchlist, timeframe, exclusive=True)
                    st.success(f"Saved '{clean_name}'!")
                    st.rerun()

with tab3:
    if closed_df.empty:
        st.info("No closed trades yet.")
    else:
        st.dataframe(closed_df, use_container_width=True)
