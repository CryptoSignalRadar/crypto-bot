import json
import os
import time
from datetime import datetime, timezone

import ccxt
import pandas as pd
import requests

TELEGRAM_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
DM_CHAT_ID = (
    os.environ.get("DM_CHAT_ID")
    or os.environ.get("TIKTOK_DRAFT_CHAT_ID")
    or ""
).strip()

SIGNALS_LOG_FILE = ".signals_log.json"
AUDIT_STATE_FILE = ".daily_audit_state.json"


def load_json_list(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_json(path, payload):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_state():
    if not os.path.exists(AUDIT_STATE_FILE):
        return {"last_report_day": ""}
    try:
        with open(AUDIT_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {"last_report_day": ""}
    except Exception:
        return {"last_report_day": ""}


def fetch_1m_candles(limit=1500):
    clients = [
        ("mexc", ccxt.mexc({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("okx", ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("binance", ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})),
    ]
    for name, ex in clients:
        try:
            ohlcv = ex.fetch_ohlcv("BTC/USDT:USDT", timeframe="1m", limit=limit)
            if ohlcv and len(ohlcv) >= 60:
                df = pd.DataFrame(
                    ohlcv, columns=["timestamp_ms", "open", "high", "low", "close", "volume"]
                )
                df["ts"] = (df["timestamp_ms"] // 1000).astype(int)
                return df, name
        except Exception as e:
            print(f"[{name}] fetch 1m error: {e}")
    return None, None


def price_at_or_after(df, target_ts):
    sub = df[df["ts"] >= target_ts]
    if sub.empty:
        return None
    row = sub.iloc[0]
    return float(row["close"])


def evaluate_signals(signals, df_1m, src_name):
    updated = False
    for item in signals:
        if item.get("outcome") in ("WIN", "LOSS"):
            continue
        sig_ts = int(item.get("ts") or 0)
        horizon_min = int(item.get("horizon_min") or (30 if item.get("bot") == "30m" else 10))
        direction = item.get("direction")
        if sig_ts <= 0 or direction not in ("UP", "DOWN"):
            continue

        entry_price = item.get("entry_price")
        if entry_price is None:
            entry_price = price_at_or_after(df_1m, sig_ts)
            if entry_price is not None:
                item["entry_price"] = entry_price
                updated = True

        exit_ts = sig_ts + horizon_min * 60
        now_ts = int(time.time())
        if now_ts < exit_ts:
            continue

        exit_price = price_at_or_after(df_1m, exit_ts)
        if entry_price is None or exit_price is None or entry_price <= 0:
            continue

        if direction == "UP":
            win = exit_price > entry_price
            move_pct = (exit_price - entry_price) / entry_price * 100.0
        else:
            win = exit_price < entry_price
            move_pct = (entry_price - exit_price) / entry_price * 100.0

        item["exit_price"] = exit_price
        item["audit_src"] = src_name
        item["move_pct"] = round(float(move_pct), 4)
        item["outcome"] = "WIN" if win else "LOSS"
        updated = True

    return signals, updated


def avg_metric(rows, key, fmt="{:.2f}"):
    vals = [float(r[key]) for r in rows if isinstance(r.get(key), (int, float))]
    if not vals:
        return "—"
    return fmt.format(sum(vals) / len(vals))


def format_group_stats(rows, label):
    if not rows:
        return f"• {label}: сигналов не было"
    wins = sum(1 for r in rows if r.get("outcome") == "WIN")
    losses = sum(1 for r in rows if r.get("outcome") == "LOSS")
    pending = len(rows) - wins - losses
    closed = wins + losses
    wr = f"{(wins / closed * 100):.0f}%" if closed > 0 else "—"

    win_rows = [r for r in rows if r.get("outcome") == "WIN"]
    loss_rows = [r for r in rows if r.get("outcome") == "LOSS"]

    avg_w = avg_metric(win_rows, "conf", "{:.0f}%")
    avg_l = avg_metric(loss_rows, "conf", "{:.0f}%")

    up_w = sum(1 for r in win_rows if r.get("direction") == "UP")
    up_l = sum(1 for r in loss_rows if r.get("direction") == "UP")
    dn_w = sum(1 for r in win_rows if r.get("direction") == "DOWN")
    dn_l = sum(1 for r in loss_rows if r.get("direction") == "DOWN")

    extra = f", в ожидании: {pending}" if pending > 0 else ""
    line1 = f"• {label}: {wins}W / {losses}L (WR {wr}{extra}) | conf: W {avg_w} / L {avg_l} | ↗ {up_w}W/{up_l}L, ↘ {dn_w}W/{dn_l}L"

    if loss_rows:
        l_mom = avg_metric(loss_rows, "mom_pct", "{:+.2f}%")
        l_vol = avg_metric(loss_rows, "vol_ratio", "{:.2f}x")
        l_rsi = avg_metric(loss_rows, "rsi", "{:.1f}")
        l_rng = avg_metric(loss_rows, "rng", "{:.2f}")
        l_body = avg_metric(loss_rows, "body_atr", "{:.2f}")
        l_move = avg_metric(loss_rows, "move_pct", "{:+.2f}%")
        line2 = f"  └ LOSS ср.: mom {l_mom}, vol {l_vol}, rsi {l_rsi}, rng {l_rng}, body {l_body}, ход {l_move}"
        return f"{line1}\n{line2}"

    return line1


def build_daily_report(signals, day_str):
    day_rows = [r for r in signals if r.get("day_utc") == day_str]
    r10 = [r for r in day_rows if r.get("bot") == "10m"]
    r30 = [r for r in day_rows if r.get("bot") == "30m"]

    total_w = sum(1 for r in day_rows if r.get("outcome") == "WIN")
    total_l = sum(1 for r in day_rows if r.get("outcome") == "LOSS")
    total_closed = total_w + total_l
    total_wr = f"{(total_w / total_closed * 100):.0f}%" if total_closed > 0 else "—"

    all_closed = [r for r in signals if r.get("outcome") in ("WIN", "LOSS")]
    all_w = sum(1 for r in all_closed if r.get("outcome") == "WIN")
    all_l = len(all_closed) - all_w
    all_wr = f"{(all_w / len(all_closed) * 100):.0f}%" if all_closed else "—"

    lines = [
        f"📊 Итог за день ({day_str} UTC)",
        f"День: {len(day_rows)} сигн. | Закрыто: {total_w}W / {total_l}L (WR {total_wr})",
        format_group_stats(r10, "10м"),
        format_group_stats(r30, "30м"),
        f"Всего закрыто в базе: {len(all_closed)} ({all_w}W / {all_l}L, WR {all_wr})",
    ]

    if len(all_closed) > 0 and len(all_closed) % 10 == 0:
        lines.append(f"🎯 Рубеж {len(all_closed)} закрытых сделок — пора сверить метрики и собрать черновик правок.")

    return "\n".join(lines)


def send_dm(text):
    if not TELEGRAM_TOKEN or not DM_CHAT_ID:
        print("Missing TELEGRAM_TOKEN or DM_CHAT_ID.")
        return False
    resp = requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={
            "chat_id": DM_CHAT_ID,
            "text": text,
            "disable_web_page_preview": True,
        },
        timeout=15,
    )
    if not resp.ok:
        print(f"Telegram sendMessage failed: {resp.status_code} {resp.text}")
        return False
    return True


def main():
    now_dt = datetime.now(timezone.utc)
    day_str = now_dt.strftime("%Y-%m-%d")

    signals = load_json_list(SIGNALS_LOG_FILE)
    df_1m, src = fetch_1m_candles(limit=1500)
    if df_1m is None:
        print("Failed to load 1m candles for audit.")
        return

    signals, updated = evaluate_signals(signals, df_1m, src)
    if updated:
        save_json(SIGNALS_LOG_FILE, signals)
        print(f"Updated {SIGNALS_LOG_FILE} using {src} 1m candles.")

    state = load_state()
    force_send = (os.environ.get("FORCE_SEND_REPORT") or "").strip().lower() in ("1", "true", "yes")
    if state.get("last_report_day") != day_str or force_send:
        report_text = build_daily_report(signals, day_str)
        if send_dm(report_text):
            state["last_report_day"] = day_str
            save_json(AUDIT_STATE_FILE, state)
            print("Sent daily audit report to DM.")
    else:
        print(f"Daily report for {day_str} already sent.")


if __name__ == "__main__":
    main()
