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

MIN_CONFIDENCE_PCT = float(os.environ.get("MIN_CONFIDENCE_PCT") or "74.0")
MIN_VOL_RATIO = float(os.environ.get("MIN_VOL_RATIO") or "1.10")
MAX_VOL_RATIO = float(os.environ.get("MAX_VOL_RATIO") or "2.15")
MIN_MOM_15M_PCT = float(os.environ.get("MIN_MOM_15M_PCT") or "0.15")
MAX_MOM_15M_PCT = float(os.environ.get("MAX_MOM_15M_PCT") or "0.45")
MAX_BODY_ATR = float(os.environ.get("MAX_BODY_ATR") or "1.65")
COOLDOWN_SEC = int(float(os.environ.get("BTC_30M_COOLDOWN_MIN") or "25") * 60)
STATE_FILE = ".btc_30m_state.json"
SIGNALS_LOG_FILE = ".signals_log.json"


def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    tmp = f"{STATE_FILE}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


def append_signal_log(entry):
    logs = []
    if os.path.exists(SIGNALS_LOG_FILE):
        try:
            with open(SIGNALS_LOG_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, list):
                    logs = raw
        except Exception:
            logs = []
    logs.append(entry)
    tmp = f"{SIGNALS_LOG_FILE}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(logs, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SIGNALS_LOG_FILE)


def calc_rsi(series, length=14):
    delta = series.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / length, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / length, adjust=False).mean()
    rs = gain / loss.replace(0.0, float("nan"))
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def calc_atr(df, length=14):
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()


def fetch_btc_ohlcv(timeframe, limit=120):
    clients = [
        ("mexc", ccxt.mexc({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("okx", ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("binance", ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})),
    ]
    for name, ex in clients:
        try:
            ohlcv = ex.fetch_ohlcv("BTC/USDT:USDT", timeframe=timeframe, limit=limit)
            if ohlcv and len(ohlcv) >= 35:
                df = pd.DataFrame(
                    ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]
                )
                return df, name
        except Exception as e:
            print(f"[{name}] fetch_ohlcv({timeframe}) error: {e}")
    return None, None


def compute_30m_bias_and_confidence(df_5m, df_15m):
    d5 = df_5m.copy()
    d5["ema9"] = d5["close"].ewm(span=9, adjust=False).mean()
    d5["ema21"] = d5["close"].ewm(span=21, adjust=False).mean()
    d5["ema50"] = d5["close"].ewm(span=50, adjust=False).mean()
    d5["vol_ma20"] = d5["volume"].rolling(20).mean()
    d5["rsi14"] = calc_rsi(d5["close"], length=14)
    d5["atr14"] = calc_atr(d5, length=14)

    d15 = df_15m.copy()
    d15["ema9"] = d15["close"].ewm(span=9, adjust=False).mean()
    d15["ema21"] = d15["close"].ewm(span=21, adjust=False).mean()

    r5 = d5.iloc[-2]
    r5_prev = d5.iloc[-3]
    r15 = d15.iloc[-2]

    close_5m = float(r5["close"])
    open_5m = float(r5["open"])
    ema9_5m = float(r5["ema9"])
    ema21_5m = float(r5["ema21"])
    ema50_5m = float(r5["ema50"])

    vol_ma = float(r5["vol_ma20"]) if pd.notna(r5["vol_ma20"]) and float(r5["vol_ma20"]) > 0 else 1.0
    vol_ratio = float(r5["volume"]) / vol_ma
    rsi14 = float(r5["rsi14"]) if pd.notna(r5["rsi14"]) else 50.0
    atr14 = float(r5["atr14"]) if pd.notna(r5["atr14"]) else 0.0
    atr_pct = (atr14 / close_5m * 100.0) if atr14 > 0 and close_5m > 0 else 0.0
    body_atr_ratio = (abs(close_5m - open_5m) / atr14) if atr14 > 0 else 0.0

    c_15m_ago = float(d5.iloc[-4]["close"])
    mom_15m_pct = ((close_5m - c_15m_ago) / c_15m_ago * 100.0) if c_15m_ago > 0 else 0.0

    bull_5m = close_5m > open_5m and close_5m > float(r5_prev["close"])
    bear_5m = close_5m < open_5m and close_5m < float(r5_prev["close"])

    recent_30m = d5.iloc[-7:-1]
    hi_30m = float(recent_30m["high"].max())
    lo_30m = float(recent_30m["low"].min())
    range_30m = max(1e-9, hi_30m - lo_30m)
    pos_in_30m = (close_5m - lo_30m) / range_30m

    up_score = 0.0
    down_score = 0.0

    # 1. Структура тренда на 5m (до 25 баллов)
    if close_5m > ema9_5m > ema21_5m > ema50_5m and bull_5m:
        up_score += 25.0
    elif close_5m > ema21_5m and bull_5m:
        up_score += 14.0

    if close_5m < ema9_5m < ema21_5m < ema50_5m and bear_5m:
        down_score += 25.0
    elif close_5m < ema21_5m and bear_5m:
        down_score += 14.0

    # 2. Старший контекст 15m (до 25 баллов)
    close_15m = float(r15["close"])
    ema9_15m = float(r15["ema9"])
    ema21_15m = float(r15["ema21"])
    if close_15m > ema9_15m and ema9_15m >= ema21_15m:
        up_score += 25.0
    elif close_15m > ema21_5m:
        up_score += 13.0

    if close_15m < ema9_15m and ema9_15m <= ema21_15m:
        down_score += 25.0
    elif close_15m < ema21_15m:
        down_score += 13.0

    # 3. Умеренный импульс за 15 минут: пик около 0.25-0.35%, выше 0.45% — перегрев (до 20 баллов)
    abs_mom = abs(mom_15m_pct)
    if abs_mom <= MAX_MOM_15M_PCT:
        mom_pts = min(20.0, (abs_mom / 0.35) * 20.0)
    else:
        mom_pts = max(0.0, 20.0 - ((abs_mom - MAX_MOM_15M_PCT) / 0.20) * 20.0)

    if mom_15m_pct > 0:
        up_score += mom_pts
    elif mom_15m_pct < 0:
        down_score += mom_pts

    # 4. Здоровый объём на 5m без кульминационного выброса (до 20 баллов)
    if 1.0 <= vol_ratio <= MAX_VOL_RATIO:
        vol_pts = min(20.0, ((vol_ratio - 1.0) / 0.9) * 20.0)
    else:
        vol_pts = 0.0

    if mom_15m_pct > 0:
        up_score += vol_pts
    elif mom_15m_pct < 0:
        down_score += vol_pts

    # 5. RSI(14) в рабочей зоне без перекупленности/перепроданности (до 10 баллов)
    if 52.0 <= rsi14 <= 66.0:
        up_score += 10.0
    if 34.0 <= rsi14 <= 48.0:
        down_score += 10.0

    if pos_in_30m > 0.88:
        up_score *= 0.80
    if pos_in_30m < 0.12:
        down_score *= 0.80

    if atr_pct < 0.08:
        up_score *= 0.82
        down_score *= 0.82

    direction = "UP" if up_score >= down_score else "DOWN"
    conf_pct = int(round(max(1.0, min(99.0, up_score if direction == "UP" else down_score))))
    return direction, conf_pct, {
        "mom_15m_pct": mom_15m_pct,
        "vol_ratio": vol_ratio,
        "rsi14": rsi14,
        "atr_pct": atr_pct,
        "pos_in_30m": pos_in_30m,
        "body_atr_ratio": body_atr_ratio,
    }


def send_short_dm(direction, conf_pct):
    if not TELEGRAM_TOKEN or not DM_CHAT_ID:
        print("Missing TELEGRAM_TOKEN or DM_CHAT_ID.")
        return False
    arrow = "↗" if direction == "UP" else "↘"
    text = f"30м {arrow} {conf_pct}%"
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
        print(f"Telegram DM error: {resp.status_code} {resp.text}")
        return False
    return True


def main():
    now_ts = int(time.time())
    dt_utc = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    now_utc = dt_utc.strftime("%Y-%m-%d %H:%M:%S UTC")

    df_5m, src_5m = fetch_btc_ohlcv("5m", limit=120)
    df_15m, src_15m = fetch_btc_ohlcv("15m", limit=120)
    if df_5m is None or df_15m is None:
        print(f"[{now_utc}] Failed to load BTC 30m OHLCV data.")
        return

    direction, conf_pct, metrics = compute_30m_bias_and_confidence(df_5m, df_15m)
    print(
        f"[{now_utc}] [30m] src=({src_5m}/{src_15m}) bias={direction} conf={conf_pct}% "
        f"mom15m={metrics['mom_15m_pct']:+.2f}% vol={metrics['vol_ratio']:.2f}x "
        f"rsi14={metrics['rsi14']:.1f} rng30={metrics['pos_in_30m']:.2f} "
        f"body_atr={metrics['body_atr_ratio']:.2f}"
    )

    if metrics["vol_ratio"] < MIN_VOL_RATIO:
        print(f"[30m] Low volume ({metrics['vol_ratio']:.2f}x < {MIN_VOL_RATIO:.2f}x), no DM sent.")
        return

    if metrics["vol_ratio"] > MAX_VOL_RATIO:
        print(f"[30m] Climax volume spike ({metrics['vol_ratio']:.2f}x > {MAX_VOL_RATIO:.2f}x), no DM sent.")
        return

    if abs(metrics["mom_15m_pct"]) < MIN_MOM_15M_PCT:
        print(f"[30m] Weak 15m momentum ({metrics['mom_15m_pct']:+.2f}% < {MIN_MOM_15M_PCT:.2f}%), no DM sent.")
        return

    if abs(metrics["mom_15m_pct"]) > MAX_MOM_15M_PCT:
        print(f"[30m] Overextended 15m move ({metrics['mom_15m_pct']:+.2f}% > {MAX_MOM_15M_PCT:.2f}%), no DM sent.")
        return

    if metrics["body_atr_ratio"] > MAX_BODY_ATR:
        print(f"[30m] Exhaustion candle (body/ATR={metrics['body_atr_ratio']:.2f} > {MAX_BODY_ATR:.2f}), no DM sent.")
        return

    if conf_pct < MIN_CONFIDENCE_PCT:
        print(f"[30m] Below threshold ({conf_pct}% < {MIN_CONFIDENCE_PCT:.0f}%), no DM sent.")
        return

    state = load_state()
    last_dir = state.get("last_direction")
    last_ts = int(state.get("last_sent_ts") or 0)

    if direction == last_dir and (now_ts - last_ts) < COOLDOWN_SEC:
        rem = COOLDOWN_SEC - (now_ts - last_ts)
        print(f"[30m] Cooldown active for {direction} ({rem}s left), skipping duplicate.")
        return

    if send_short_dm(direction, conf_pct):
        state["last_direction"] = direction
        state["last_sent_ts"] = now_ts
        state["last_conf_pct"] = conf_pct
        save_state(state)
        append_signal_log({
            "ts": now_ts,
            "day_utc": dt_utc.strftime("%Y-%m-%d"),
            "hour_utc": int(dt_utc.strftime("%H")),
            "src": f"{src_5m}/{src_15m}",
            "bot": "30m",
            "horizon_min": 30,
            "direction": direction,
            "conf": conf_pct,
            "mom_pct": round(float(metrics["mom_15m_pct"]), 4),
            "vol_ratio": round(float(metrics["vol_ratio"]), 4),
            "rsi": round(float(metrics["rsi14"]), 2),
            "rng": round(float(metrics["pos_in_30m"]), 4),
            "body_atr": round(float(metrics["body_atr_ratio"]), 4),
            "atr_pct": round(float(metrics["atr_pct"]), 4),
            "outcome": None,
        })
        print(f"[30m] Sent DM signal: 30м {'↗' if direction == 'UP' else '↘'} {conf_pct}%")


if __name__ == "__main__":
    main()
