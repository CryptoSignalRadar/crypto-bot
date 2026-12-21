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

PAYOUT_RATE = float(os.environ.get("EVENT_PAYOUT_RATE") or "0.80")
AUDIT_1M_LIMIT = int(os.environ.get("AUDIT_1M_LIMIT") or "4320")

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
        return {"last_report_day": "", "last_closed_count": 0}
    try:
        with open(AUDIT_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("last_report_day", "")
                data.setdefault("last_closed_count", 0)
                return data
    except Exception:
        pass
    return {"last_report_day": "", "last_closed_count": 0}


def normalize_outcome(val):
    s = str(val or "").strip().upper()
    if s in ("WIN", "W"):
        return "W"
    if s in ("LOSS", "L"):
        return "L"
    return None


def fetch_1m_candles(limit=AUDIT_1M_LIMIT):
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
    now_ts = int(time.time())

    for item in signals:
        if not isinstance(item, dict):
            continue
        raw_outcome = item.get("outcome")
        norm = normalize_outcome(raw_outcome)
        if norm in ("W", "L"):
            if raw_outcome != norm:
                item["outcome"] = norm
                updated = True
            if item.get("shadow_inv_win") is None:
                item["shadow_inv_win"] = (norm == "L")
                updated = True
            if not item.get("shadow_inv_direction") and item.get("direction") in ("UP", "DOWN"):
                item["shadow_inv_direction"] = "DOWN" if item["direction"] == "UP" else "UP"
                updated = True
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

        exit_ts = int(item.get("eval_ts") or (sig_ts + horizon_min * 60))
        if now_ts < exit_ts:
            continue

        exit_price = price_at_or_after(df_1m, exit_ts)
        if entry_price is None or exit_price is None or float(entry_price) <= 0:
            continue

        entry_f = float(entry_price)
        if direction == "UP":
            win = exit_price > entry_f
            move_pct = (exit_price - entry_f) / entry_f * 100.0
        else:
            win = exit_price < entry_f
            move_pct = (entry_f - exit_price) / entry_f * 100.0

        item["exit_price"] = round(float(exit_price), 2)
        item["audit_src"] = src_name
        item["move_pct"] = round(float(move_pct), 4)
        item["outcome"] = "W" if win else "L"
        item["shadow_inv_direction"] = "DOWN" if direction == "UP" else "UP"
        item["shadow_inv_win"] = (not win) if exit_price != entry_f else False
        item["settled_ts"] = now_ts
        updated = True

    return signals, updated


def avg_metric(rows, key, fmt="{:.2f}"):
    vals = [float(r[key]) for r in rows if isinstance(r.get(key), (int, float))]
    if not vals:
        return "—"
    return fmt.format(sum(vals) / len(vals))


def calc_ev(wr_frac, payout_rate=PAYOUT_RATE):
    return wr_frac * payout_rate - (1.0 - wr_frac)


def format_group_stats(rows, label):
    if not rows:
        return f"• {label}: сигналов не было"

    win_rows = [r for r in rows if normalize_outcome(r.get("outcome")) == "W"]
    loss_rows = [r for r in rows if normalize_outcome(r.get("outcome")) == "L"]
    wins = len(win_rows)
    losses = len(loss_rows)
    pending = len(rows) - wins - losses
    closed = wins + losses

    wr_frac = (wins / closed) if closed > 0 else None
    wr_txt = f"{wr_frac * 100:.0f}%" if wr_frac is not None else "—"
    ev_txt = f"{calc_ev(wr_frac):+.2f}" if wr_frac is not None else "—"

    inv_closed = [r for r in rows if isinstance(r.get("shadow_inv_win"), bool)]
    if inv_closed:
        inv_wins = sum(1 for r in inv_closed if r.get("shadow_inv_win") is True)
        inv_frac = inv_wins / len(inv_closed)
        inv_txt = f"INV WR {inv_frac * 100:.0f}% (EV {calc_ev(inv_frac):+.2f})"
    else:
        inv_txt = "INV WR —"

    avg_w = avg_metric(win_rows, "conf", "{:.0f}%")
    avg_l = avg_metric(loss_rows, "conf", "{:.0f}%")

    up_w = sum(1 for r in win_rows if r.get("direction") == "UP")
    up_l = sum(1 for r in loss_rows if r.get("direction") == "UP")
    dn_w = sum(1 for r in win_rows if r.get("direction") == "DOWN")
    dn_l = sum(1 for r in loss_rows if r.get("direction") == "DOWN")

    xtf_vals = [r.get("cross_tf_agree") for r in rows if isinstance(r.get("cross_tf_agree"), bool)]
    xtf_txt = f"{(sum(1 for x in xtf_vals if x) / len(xtf_vals) * 100):.0f}%" if xtf_vals else "—"

    extra = f", в ожидании: {pending}" if pending > 0 else ""
    line1 = (
        f"• {label}: {wins}W / {losses}L (WR {wr_txt}, EV {ev_txt}{extra}) | "
        f"conf: W {avg_w} / L {avg_l} | ↗ {up_w}W/{up_l}L, ↘ {dn_w}W/{dn_l}L | "
        f"xTF {xtf_txt} | {inv_txt}"
    )

    if loss_rows:
        l_mom = avg_metric(loss_rows, "mom_pct", "{:+.2f}%")
        l_vol = avg_metric(loss_rows, "vol_ratio", "{:.2f}x")
        l_rsi = avg_metric(loss_rows, "rsi", "{:.1f}")
        l_rng = avg_metric(loss_rows, "rng", "{:.2f}")
        l_body = avg_metric(loss_rows, "body_atr", "{:.2f}")
        l_wick = avg_metric(loss_rows, "wick_against_ratio", "{:.2f}")
        l_spr = avg_metric(loss_rows, "spread_bps", "{:.1f}bps")
        l_streak = avg_metric(loss_rows, "streak_l", "{:.1f}")
        l_move = avg_metric(loss_rows, "move_pct", "{:+.2f}%")
        line2 = (
            f"  └ LOSS ср.: mom {l_mom}, vol {l_vol}, rsi {l_rsi}, rng {l_rng}, "
            f"body {l_body}, wick {l_wick}, spr {l_spr}, streak {l_streak}, ход {l_move}"
        )
        return f"{line1}\n{line2}"

    return line1


def format_session_summary(rows):
    closed = [r for r in rows if normalize_outcome(r.get("outcome")) in ("W", "L")]
    if not closed:
        return "Сессии: —"
    tags = ("asia", "eu", "us", "late_us")
    parts = []
    for tag in tags:
        sub = [r for r in closed if r.get("session_tag") == tag]
        if not sub:
            continue
        w = sum(1 for r in sub if normalize_outcome(r.get("outcome")) == "W")
        parts.append(f"{tag} {w}/{len(sub)}")
    return "Сессии: " + " | ".join(parts) if parts else "Сессии: —"


def build_daily_report(signals, day_str):
    active_signals = [r for r in signals if isinstance(r, dict) and not r.get("filtered_out")]
    day_rows = [r for r in active_signals if r.get("day_utc") == day_str]
    r10 = [r for r in day_rows if r.get("bot") == "10m"]
    r30 = [r for r in day_rows if r.get("bot") == "30m"]

    total_w = sum(1 for r in day_rows if normalize_outcome(r.get("outcome")) == "W")
    total_l = sum(1 for r in day_rows if normalize_outcome(r.get("outcome")) == "L")
    total_closed = total_w + total_l
    total_wr_frac = (total_w / total_closed) if total_closed > 0 else None
    total_wr = f"{total_wr_frac * 100:.0f}%" if total_wr_frac is not None else "—"
    total_ev = f"{calc_ev(total_wr_frac):+.2f}" if total_wr_frac is not None else "—"

    all_closed = [r for r in active_signals if normalize_outcome(r.get("outcome")) in ("W", "L")]
    all_w = sum(1 for r in all_closed if normalize_outcome(r.get("outcome")) == "W")
    all_l = len(all_closed) - all_w
    all_wr_frac = (all_w / len(all_closed)) if all_closed else None
    all_wr = f"{all_wr_frac * 100:.0f}%" if all_wr_frac is not None else "—"
    all_ev = f"{calc_ev(all_wr_frac):+.2f}" if all_wr_frac is not None else "—"

    inv_all = [r for r in all_closed if isinstance(r.get("shadow_inv_win"), bool)]
    if inv_all:
        inv_w = sum(1 for r in inv_all if r.get("shadow_inv_win") is True)
        inv_frac = inv_w / len(inv_all)
        inv_line = f"Теневая инверсия (база): {inv_w}W / {len(inv_all) - inv_w}L (WR {inv_frac * 100:.0f}%, EV {calc_ev(inv_frac):+.2f})"
    else:
        inv_line = "Теневая инверсия (база): —"

    lines = [
        f"📊 Итог за день ({day_str} UTC, payout {PAYOUT_RATE:.2f})",
        f"День: {len(day_rows)} сигн. | Закрыто: {total_w}W / {total_l}L (WR {total_wr}, EV {total_ev})",
        format_group_stats(r10, "10м"),
        format_group_stats(r30, "30м"),
        format_session_summary(day_rows),
        f"Всего закрыто в базе: {len(all_closed)} ({all_w}W / {all_l}L, WR {all_wr}, EV {all_ev})",
        inv_line,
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
    df_1m, src = fetch_1m_candles(limit=AUDIT_1M_LIMIT)
    if df_1m is None:
        print("Failed to load 1m candles for audit.")
        return

    signals, updated = evaluate_signals(signals, df_1m, src)
    if updated:
        save_json(SIGNALS_LOG_FILE, signals)
        print(f"Updated {SIGNALS_LOG_FILE} using {src} 1m candles.")

    closed_count = sum(
        1 for r in signals
        if isinstance(r, dict)
        and not r.get("filtered_out")
        and normalize_outcome(r.get("outcome")) in ("W", "L")
    )

    state = load_state()
    force_send = (os.environ.get("FORCE_SEND_REPORT") or "").strip().lower() in ("1", "true", "yes")
    has_new_closed = closed_count > int(state.get("last_closed_count") or 0)

    if state.get("last_report_day") != day_str or force_send or (updated and has_new_closed):
        report_text = build_daily_report(signals, day_str)
        if send_dm(report_text):
            state["last_report_day"] = day_str
            state["last_closed_count"] = closed_count
            save_json(AUDIT_STATE_FILE, state)
            print("Sent daily audit report to DM.")
    else:
        print(f"Daily report for {day_str} already sent.")


if __name__ == "__main__":
    main()
