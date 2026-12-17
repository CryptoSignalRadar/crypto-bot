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

MIN_CONFIDENCE_PCT = float(os.environ.get("MIN_CONFIDENCE_PCT") or "72.0")
MIN_VOL_RATIO = float(os.environ.get("MIN_VOL_RATIO") or "1.15")
MAX_VOL_RATIO = float(os.environ.get("MAX_VOL_RATIO") or "2.15")
MIN_MOM_3M_PCT = float(os.environ.get("MIN_MOM_3M_PCT") or "0.08")
MAX_MOM_3M_PCT = float(os.environ.get("MAX_MOM_3M_PCT") or "0.28")
MAX_BODY_ATR = float(os.environ.get("MAX_BODY_ATR") or "1.65")
COOLDOWN_SEC = int(float(os.environ.get("BTC_10M_COOLDOWN_MIN") or "10") * 60)
STATE_FILE = ".btc_10m_state.json"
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


def calc_rsi(series, length=7):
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


def fetch_btc_ohlcv(timeframe, limit=80):
    clients = [
        ("mexc", ccxt.mexc({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("okx", ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("binance", ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})),
    ]
    for name, ex in clients:
        try:
            ohlcv = ex.fetch_ohlcv("BTC/USDT:USDT", timeframe=timeframe, limit=limit)
            if ohlcv and len(ohlcv) >= 25:
                df = pd.DataFrame(
                    ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]
                )
                return df, name
        except Exception as e:
            print(f"[{name}] fetch_ohlcv({timeframe}) error: {e}")
    return None, None


def compute_10m_bias_and_confidence(df_1m, df_5m):
    d1 = df_1m.copy()
    d1["ema7"] = d1["close"].ewm(span=7, adjust=False).mean()
    d1["ema21"] = d1["close"].ewm(span=21, adjust=False).mean()
    d1["vol_ma20"] = d1["volume"].rolling(20).mean()
    d1["rsi7"] = calc_rsi(d1["close"], length=7)
    d1["atr14"] = calc_atr(d1, length=14)

    d5 = df_5m.copy()
    d5["ema9"] = d5["close"].ewm(span=9, adjust=False).mean()
    d5["ema21"] = d5["close"].ewm(span=21, adjust=False).mean()

    r1 = d1.iloc[-2]
    r1_prev = d1.iloc[-3]
    r5 = d5.iloc[-2]

    close_1m = float(r1["close"])
    open_1m = float(r1["open"])
    ema7_1m = float(r1["ema7"])
    ema21_1m = float(r1["ema21"])
    vol_ma = float(r1["vol_ma20"]) if pd.notna(r1["vol_ma20"]) and float(r1["vol_ma20"]) > 0 else 1.0
    vol_ratio = float(r1["volume"]) / vol_ma
    rsi7 = float(r1["rsi7"]) if pd.notna(r1["rsi7"]) else 50.0
    atr14 = float(r1["atr14"]) if pd.notna(r1["atr14"]) else 0.0
    atr_pct = (atr14 / close_1m * 100.0) if atr14 > 0 and close_1m > 0 else 0.0
    body_atr_ratio = (abs(close_1m - open_1m) / atr14) if atr14 > 0 else 0.0

    c_prev3 = float(d1.iloc[-4]["close"])
    mom_3m_pct = ((close_1m - c_prev3) / c_prev3 * 100.0) if c_prev3 > 0 else 0.0

    last_candle_bull = close_1m > open_1m and close_1m > float(r1_prev["close"])
    last_candle_bear = close_1m < open_1m and close_1m < float(r1_prev["close"])

    recent_12 = d1.iloc[-13:-1]
    hi_12 = float(recent_12["high"].max())
    lo_12 = float(recent_12["low"].min())
    range_12 = max(1e-9, hi_12 - lo_12)
    pos_in_range = (close_1m - lo_12) / range_12

    up_score = 0.0
    down_score = 0.0

    # 1. Тренд на 1m (до 25 баллов)
    if close_1m > ema7_1m > ema21_1m and last_candle_bull:
        up_score += 25.0
    elif close_1m > ema21_1m and last_candle_bull:
        up_score += 14.0

    if close_1m < ema7_1m < ema21_1m and last_candle_bear:
        down_score += 25.0
    elif close_1m < ema21_1m and last_candle_bear:
        down_score += 14.0

    # 2. Подтверждение на 5m (до 25 баллов)
    close_5m = float(r5["close"])
    ema9_5m = float(r5["ema9"])
    ema21_5m = float(r5["ema21"])
    if close_5m > ema9_5m and ema9_5m >= ema21_5m:
        up_score += 25.0
    elif close_5m > ema21_5m:
        up_score += 12.0

    if close_5m < ema9_5m and ema9_5m <= ema21_5m:
        down_score += 25.0
    elif close_5m < ema21_5m:
        down_score += 12.0

    # 3. Умеренный импульс 3m: пик около 0.18-0.22%, выше 0.28% — перегрев (до 20 баллов)
    abs_mom = abs(mom_3m_pct)
    if abs_mom <= MAX_MOM_3M_PCT:
        mom_pts = min(20.0, (abs_mom / 0.20) * 20.0)
    else:
        mom_pts = max(0.0, 20.0 - ((abs_mom - MAX_MOM_3M_PCT) / 0.15) * 20.0)

    if mom_3m_pct > 0:
        up_score += mom_pts
    elif mom_3m_pct < 0:
        down_score += mom_pts

    # 4. Здоровый объём на 1m без кульминационного всплеска (до 20 баллов)
    if 1.0 <= vol_ratio <= MAX_VOL_RATIO:
        vol_pts = min(20.0, ((vol_ratio - 1.0) / 0.9) * 20.0)
    else:
        vol_pts = 0.0

    if mom_3m_pct > 0:
        up_score += vol_pts
    elif mom_3m_pct < 0:
        down_score += vol_pts

    # 5. RSI(7) в рабочей зоне импульса без перегрева (до 10 баллов)
    if 54.0 <= rsi7 <= 68.0:
        up_score += 10.0
    if 32.0 <= rsi7 <= 46.0:
        down_score += 10.0

    if pos_in_range > 0.90:
        up_score *= 0.80
    if pos_in_range < 0.10:
        down_score *= 0.80

    if atr_pct < 0.04:
        up_score *= 0.80
        down_score *= 0.80

    direction = "UP" if up_score >= down_score else "DOWN"
    conf_pct = int(round(max(1.0, min(99.0, up_score if direction == "UP" else down_score))))
    return direction, conf_pct, {
        "mom_3m_pct": mom_3m_pct,
        "vol_ratio": vol_ratio,
        "rsi7": rsi7,
        "atr_pct": atr_pct,
        "pos_in_range": pos_in_range,
        "body_atr_ratio": body_atr_ratio,
    }


def send_short_dm(direction, conf_pct):
    if not TELEGRAM_TOKEN or not DM_CHAT_ID:
        print("Missing TELEGRAM_TOKEN or DM_CHAT_ID.")
        return False
    arrow = "↗" if direction == "UP" else "↘"
    text = f"10м {arrow} {conf_pct}%"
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

    df_1m, src_1m = fetch_btc_ohlcv("1m", limit=80)
    df_5m, src_5m = fetch_btc_ohlcv("5m", limit=80)
    if df_1m is None or df_5m is None:
        print(f"[{now_utc}] Failed to load BTC OHLCV data.")
        return

    direction, conf_pct, metrics = compute_10m_bias_and_confidence(df_1m, df_5m)
    print(
        f"[{now_utc}] [10m] src=({src_1m}/{src_5m}) bias={direction} conf={conf_pct}% "
        f"mom3m={metrics['mom_3m_pct']:+.2f}% vol={metrics['vol_ratio']:.2f}x "
        f"rsi7={metrics['rsi7']:.1f} rng={metrics['pos_in_range']:.2f} "
        f"body_atr={metrics['body_atr_ratio']:.2f}"
    )

    if metrics["vol_ratio"] < MIN_VOL_RATIO:
        print(f"[10m] Low volume ({metrics['vol_ratio']:.2f}x < {MIN_VOL_RATIO:.2f}x), no DM sent.")
        return

    if metrics["vol_ratio"] > MAX_VOL_RATIO:
        print(f"[10m] Climax volume spike ({metrics['vol_ratio']:.2f}x > {MAX_VOL_RATIO:.2f}x), no DM sent.")
        return

    if abs(metrics["mom_3m_pct"]) < MIN_MOM_3M_PCT:
        print(f"[10m] Weak 3m momentum ({metrics['mom_3m_pct']:+.2f}% < {MIN_MOM_3M_PCT:.2f}%), no DM sent.")
        return

    if abs(metrics["mom_3m_pct"]) > MAX_MOM_3M_PCT:
        print(f"[10m] Overextended 3m move ({metrics['mom_3m_pct']:+.2f}% > {MAX_MOM_3M_PCT:.2f}%), no DM sent.")
        return

    if metrics["body_atr_ratio"] > MAX_BODY_ATR:
        print(f"[10m] Exhaustion candle (body/ATR={metrics['body_atr_ratio']:.2f} > {MAX_BODY_ATR:.2f}), no DM sent.")
        return

    if conf_pct < MIN_CONFIDENCE_PCT:
        print(f"[10m] Below threshold ({conf_pct}% < {MIN_CONFIDENCE_PCT:.0f}%), no DM sent.")
        return

    state = load_state()
    last_dir = state.get("last_direction")
    last_ts = int(state.get("last_sent_ts") or 0)

    if direction == last_dir and (now_ts - last_ts) < COOLDOWN_SEC:
        rem = COOLDOWN_SEC - (now_ts - last_ts)
        print(f"[10m] Cooldown active for {direction} ({rem}s left), skipping duplicate.")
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
            "src": f"{src_1m}/{src_5m}",
            "bot": "10m",
            "horizon_min": 10,
            "direction": direction,
            "conf": conf_pct,
            "mom_pct": round(float(metrics["mom_3m_pct"]), 4),
            "vol_ratio": round(float(metrics["vol_ratio"]), 4),
            "rsi": round(float(metrics["rsi7"]), 2),
            "rng": round(float(metrics["pos_in_range"]), 4),
            "body_atr": round(float(metrics["body_atr_ratio"]), 4),
            "atr_pct": round(float(metrics["atr_pct"]), 4),
            "outcome": None,
        })
        print(f"[10m] Sent DM signal: 10м {'↗' if direction == 'UP' else '↘'} {conf_pct}%")


if __name__ == "__main__":
    main()
