import asyncio
import json
import os
import sqlite3
import time
import requests
import websockets
from dotenv import load_dotenv

load_dotenv()

GAMMA_API = "https://gamma-api.polymarket.com/markets"
WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
DB_PATH = "state.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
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
    c.execute("""
        CREATE TABLE IF NOT EXISTS bot_control (
            id INTEGER PRIMARY KEY,
            is_running INTEGER DEFAULT 1,
            min_edge_pct REAL DEFAULT 1.5,
            paper_balance REAL DEFAULT 1000.0
        )
    """)
    c.execute("INSERT OR IGNORE INTO bot_control (id, is_running, min_edge_pct, paper_balance) VALUES (1, 1, 1.5, 1000.0)")
    conn.commit()
    conn.close()

def send_telegram_alert(message: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    base = "https://" + "api." + "telegram.org" + "/bot"
    url = f"{base}{TG_TOKEN.strip()}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID.strip(), "text": message, "parse_mode": "Markdown"}, timeout=5)
    except Exception as e:
        print(f"Telegram alert error: {e}")

def get_active_markets(limit=40):
    params = {"active": "true", "closed": "false", "limit": limit, "order": "volume24hr", "ascending": "false"}
    resp = requests.get(GAMMA_API, params=params, timeout=10).json()
    market_map = {}
    asset_ids = []
    for m in resp:
        raw_tokens = m.get("clobTokenIds", "[]")
        tokens = json.loads(raw_tokens) if isinstance(raw_tokens, str) else raw_tokens
        if len(tokens) == 2:
            yes_id, no_id = tokens[0], tokens[1]
            market_map[yes_id] = {"question": m["question"], "side": "YES", "pair_id": no_id}
            market_map[no_id] = {"question": m["question"], "side": "NO", "pair_id": yes_id}
            asset_ids.extend([yes_id, no_id])
    return market_map, asset_ids

async def stream_polymarket():
    init_db()
    market_map, asset_ids = get_active_markets(limit=40)
    best_asks = {}
    last_alert_time = {}

    print(f"Connected: Streaming {len(market_map)//2} Polymarket order books via WebSocket ($0 Paper Mode)...")

    async with websockets.connect(WS_URL, ping_interval=20) as ws:
        await ws.send(json.dumps({"assets_ids": asset_ids, "type": "market"}))

        while True:
            conn = sqlite3.connect(DB_PATH)
            is_running, min_edge, paper_bal = conn.execute(
                "SELECT is_running, min_edge_pct, paper_balance FROM bot_control WHERE id=1"
            ).fetchone()
            conn.close()

            if not is_running:
                await asyncio.sleep(2)
                continue

            raw = await ws.recv()
            events = json.loads(raw)
            if not isinstance(events, list):
                events = [events]

            for ev in events:
                if ev.get("event_type") == "book":
                    asset_id = ev.get("asset_id")
                    asks = ev.get("asks", [])
                    if asks and asset_id in market_map:
                        top_ask = asks[0]
                        best_asks[asset_id] = (float(top_ask["price"]), float(top_ask.get("size", 0)))
                        info = market_map[asset_id]
                        pair_id = info["pair_id"]

                        if pair_id in best_asks:
                            yes_price, yes_size = best_asks[asset_id] if info["side"] == "YES" else best_asks[pair_id]
                            no_price, no_size = best_asks[pair_id] if info["side"] == "YES" else best_asks[asset_id]
                            combined = round(yes_price + no_price, 4)

                            if combined < 1.0 and min(yes_size, no_size) >= 10:
                                edge_pct = round(((1.0 - combined) / combined) * 100, 2)
                                if edge_pct >= min_edge:
                                    now = time.time()
                                    if now - last_alert_time.get(info["question"], 0) > 60:
                                        last_alert_time[info["question"]] = now
                                        stake = min(paper_bal * 0.10, min(yes_size, no_size) * combined)
                                        sim_profit = round(stake * (edge_pct / 100.0), 2)
                                        new_bal = round(paper_bal + sim_profit, 2)

                                        conn = sqlite3.connect(DB_PATH)
                                        conn.execute("UPDATE bot_control SET paper_balance=? WHERE id=1", (new_bal,))
                                        conn.execute(
                                            """INSERT INTO opportunities 
                                               (timestamp, question, yes_ask, no_ask, combined_cost, edge_pct, sim_profit_usd, sim_balance_usd) 
                                               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                                            (now, info["question"], yes_price, no_price, combined, edge_pct, sim_profit, new_bal)
                                        )
                                        conn.commit()
                                        conn.close()

                                        alert_txt = (
                                            f"🚨 *Polymarket Split Arb ({edge_pct}%)*\n"
                                            f"*Market:* {info['question']}\n"
                                            f"*YES Ask:* ${yes_price:.3f} | *NO Ask:* ${no_price:.3f}\n"
                                            f"*Combined Cost:* ${combined:.3f} → Redeem $1.00\n"
                                            f"*Sim Profit:* +${sim_profit:.2f} (Paper Bal: ${new_bal:.2f})"
                                        )
                                        print(alert_txt)
                                        send_telegram_alert(alert_txt)

if __name__ == "__main__":
    asyncio.run(stream_polymarket())
