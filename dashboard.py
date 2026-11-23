import os
import sqlite3
import time
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
DB_PATH = "state.db"
ADMIN_PASS = os.getenv("ADMIN_PASSWORD", "pro123")
WHOP_URL = os.getenv("WHOP_CHECKOUT_URL", "https://whop.com")

st.set_page_config(page_title="Polymarket CLOB Arbitrage Engine", layout="wide")

st.sidebar.title("⚡ CLOB WebSocket Engine")
mode = st.sidebar.radio("View Mode", ["Public Preview (5m Delay)", "Pro / Admin Live"])

is_pro = False
if mode == "Pro / Admin Live":
    pwd = st.sidebar.text_input("Pro Access Key", type="password")
    if pwd == ADMIN_PASS:
        is_pro = True
        st.sidebar.success("Pro Live Mode Unlocked")
    else:
        st.sidebar.warning("Showing delayed Public Preview.")

conn = sqlite3.connect(DB_PATH)
conn.execute("""
    CREATE TABLE IF NOT EXISTS opportunities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp REAL,
        question TEXT,
        yes_ask REAL,
        no_ask REAL,
        combined_cost REAL,
        edge_pct REAL,
        sim_profit_usd REAL,
        sim_balance_usd REAL
    )
""")
conn.execute("""
    CREATE TABLE IF NOT EXISTS bot_control (
        id INTEGER PRIMARY KEY,
        is_running INTEGER DEFAULT 1,
        min_edge_pct REAL DEFAULT 1.5,
        paper_balance REAL DEFAULT 1000.0
    )
""")
conn.execute("INSERT OR IGNORE INTO bot_control (id, is_running, min_edge_pct, paper_balance) VALUES (1, 1, 1.5, 1000.0)")
conn.commit()

if is_pro:
    st.sidebar.subheader("Engine Controls")
    row = conn.execute("SELECT is_running, min_edge_pct, paper_balance FROM bot_control WHERE id=1").fetchone()
    if row:
        running = st.sidebar.toggle("WebSocket Scanner Active", value=bool(row[0]))
        min_edge = st.sidebar.slider("Min Edge Threshold (%)", 0.5, 10.0, float(row[1]), 0.5)
        conn.execute("UPDATE bot_control SET is_running=?, min_edge_pct=? WHERE id=1", (int(running), min_edge))
        conn.commit()

st.title("📊 Polymarket Real-Time CLOB Arbitrage Telemetry")
if not is_pro:
    st.info(f"👀 **Public Demo Mode:** Data is delayed by 5 minutes. **[Upgrade on Whop for Instant <100ms Telegram Alerts & Live Access]({WHOP_URL})** | Need a custom bot built? DM on X or hire via Upwork.")

df = pd.read_sql_query("SELECT * FROM opportunities ORDER BY timestamp DESC LIMIT 250", conn)
conn.close()

if not df.empty:
    if not is_pro:
        df = df[df["timestamp"] <= (time.time() - 300)]

    if not df.empty:
        df["Time"] = pd.to_datetime(df["timestamp"], unit="s").dt.strftime("%Y-%m-%d %H:%M:%S")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Arbs Detected", len(df))
        c2.metric("Avg Risk-Free Edge", f"{df['edge_pct'].mean():.2f}%")
        c3.metric("Simulated Net Profit", f"+${df['sim_profit_usd'].sum():.2f}")
        c4.metric("Paper Bankroll ($1k Start)", f"${df['sim_balance_usd'].iloc[0]:.2f}")

        st.subheader("Simulated Paper-Trading Compounding Curve")
        chart_df = df.sort_values("timestamp")[["Time", "sim_balance_usd"]].set_index("Time")
        st.line_chart(chart_df)

        st.subheader("Live Order-Book Split Arbitrage Log")
        st.dataframe(
            df[["Time", "question", "yes_ask", "no_ask", "combined_cost", "edge_pct", "sim_profit_usd"]],
            use_container_width=True
        )
    else:
        st.warning("Opportunities logged recently—waiting 5 minutes for Public Preview window.")
else:
    st.warning("WebSocket engine is listening. Waiting for the first <$1.00 spread to log...")

