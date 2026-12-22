import json
import os
import time
from datetime import datetime, timezone

try:
    import fcntl
except Exception:
    fcntl = None

import ccxt
import pandas as pd
import requests

TELEGRAM_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
DM_CHAT_ID = (
    os.environ.get("DM_CHAT_ID")
    or os.environ.get("TIKTOK_DRAFT_CHAT_ID")
    or ""
).strip()

MIN_CONFIDENCE_PCT = float(os.environ.get("MIN_CONFIDENCE_PCT") or "62.0")
MIN_VOL_RATIO = float(os.environ.get("MIN_VOL_RATIO") or "0.95")
MAX_VOL_RATIO = float(os.environ.get("MAX_VOL_RATIO") or "1.95")
MIN_MOM_15M_PCT = float(os.environ.get("MIN_MOM_15M_PCT") or "0.08")
MAX_MOM_15M_PCT = float(os.environ.get("MAX_MOM_15M_PCT") or "0.55")
MAX_BODY_ATR = float(os.environ.get("MAX_BODY_ATR") or "1.90")
MAX_WICK_AGAINST = float(os.environ.get("MAX_WICK_AGAINST") or "0.55")
MIN_DOWN_RNG = float(os.environ.get("MIN_DOWN_RNG") or "0.18")
MAX_UP_RNG_OVERHEAT = float(os.environ.get("MAX_UP_RNG_OVERHEAT") or "0.88")
MAX_UP_RSI_OVERHEAT = float(os.environ.get("MAX_UP_RSI_OVERHEAT") or "68.0")
COOLDOWN_SEC = int(float(os.environ.get("BTC_30M_COOLDOWN_MIN") or "25") * 60)
SHADOW_INVERT_MODE = (os.environ.get("SHADOW_INVERT_MODE") or "true").strip().lower() in ("1", "true", "yes", "on")
SHADOW_LOG_ONLY = (os.environ.get("SHADOW_LOG_ONLY") or "false").strip().lower() in ("1", "true", "yes", "on")
APPLY_SHADOW_INVERT_TO_DM = (
    (os.environ.get("APPLY_SHADOW_INVERT_TO_DM") or "false").strip().lower() in ("1", "true", "yes", "on")
)
PAYOUT_RATE = float(os.environ.get("EVENT_PAYOUT_RATE") or "0.80")
MAX_LOG_ENTRIES = int(os.environ.get("MAX_LOG_ENTRIES") or "5000")

STATE_FILE = ".btc_30m_state.json"
OTHER_TF_STATE_FILE = ".btc_10m_state.json"
SIGNALS_LOG_FILE = ".signals_log.json"
LOG_LOCK_FILE = ".signals_log.lock"


class FileLock:
    def __init__(self, path=LOG_LOCK_FILE, timeout_sec=10.0):
        self.path = path
        self.timeout_sec = timeout_sec
        self.fd = None

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)) or ".", exist_ok=True)
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        if fcntl is None:
            return self
        deadline = time.time() + self.timeout_sec
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() >= deadline:
                    return self
                time.sleep(0.05)

    def __exit__(self, exc_type, exc, tb):
        if self.fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


def _write_json_atomic(path, payload):
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = f"{abs_path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, abs_path)


def load_json_dict(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_state():
    return load_json_dict(STATE_FILE)


def save_state(state):
    _write_json_atomic(STATE_FILE, state)


def load_signal_logs():
    if not os.path.exists(SIGNALS_LOG_FILE):
        return []
    try:
        with open(SIGNALS_LOG_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict)]
            if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
                return [v for v in raw["items"].values() if isinstance(v, dict)]
            return []
    except Exception:
        return []


def save_signal_logs(logs):
    trimmed = logs[-MAX_LOG_ENTRIES:] if len(logs) > MAX_LOG_ENTRIES else logs
    _write_json_atomic(SIGNALS_LOG_FILE, trimmed)


def append_signal_log(entry):
    with FileLock():
        logs = load_signal_logs()
        key = (
            str(entry.get("bot") or ""),
            int(entry.get("ts") or 0),
            str(entry.get("direction") or ""),
            bool(entry.get("filtered_out")),
        )
        for existing in logs[-200:]:
            ex_key = (
                str(existing.get("bot") or ""),
                int(existing.get("ts") or 0),
                str(existing.get("direction") or ""),
                bool(existing.get("filtered_out")),
            )
            if ex_key == key:
                return
        logs.append(entry)
        save_signal_logs(logs)


def normalize_outcome(val):
    s = str(val or "").strip().upper()
    if s in ("W", "WIN"):
        return "W"
    if s in ("L", "LOSS"):
        return "L"
    return None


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


def get_session_tag(hour_utc):
    if 0 <= hour_utc < 8:
        return "asia"
    if 8 <= hour_utc < 13:
        return "eu"
    if 13 <= hour_utc < 21:
        return "us"
    return "late_us"


def get_cross_tf_agree(direction, now_ts):
    other = load_json_dict(OTHER_TF_STATE_FILE)
    other_dir = other.get("last_direction")
    other_ts = int(other.get("last_sent_ts") or 0)
    if other_dir not in ("UP", "DOWN") or other_ts <= 0:
        return None
    if abs(now_ts - other_ts) > 3600:
        return None
    return other_dir == direction


def build_clients():
    return [
        ("mexc", ccxt.mexc({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("okx", ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})),
        ("binance", ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})),
    ]


def fetch_btc_ohlcv(timeframe, limit=180):
    for name, ex in build_clients():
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


def fetch_spread_bps(preferred_src=None):
    clients = build_clients()
    if preferred_src:
        clients.sort(key=lambda c: 0 if c[0] == preferred_src else 1)
    for name, ex in clients:
        try:
            t = ex.fetch_ticker("BTC/USDT:USDT")
            bid = t.get("bid")
            ask = t.get("ask")
            if bid and ask and float(bid) > 0 and float(ask) >= float(bid):
                mid = (float(bid) + float(ask)) / 2.0
                return round(((float(ask) - float(bid)) / mid) * 10000.0, 2)
        except Exception:
            continue
    return None


def get_30m_loss_streak(logs):
    streak = 0
    rows = [
        item for item in logs
        if isinstance(item, dict)
        and item.get("bot") == "30m"
        and not item.get("filtered_out")
    ]
    rows.sort(key=lambda x: int(x.get("ts") or 0))
    for item in reversed(rows):
        norm = normalize_outcome(item.get("outcome"))
        if norm is None:
            continue
        if norm == "L":
            streak += 1
        else:
            break
    return streak


def settle_pending_30m_outcomes(logs, df_5m, now_ts):
    if not logs or df_5m is None or df_5m.empty:
        return False
    changed = False
    ts_series = df_5m["timestamp"].astype(int).tolist()
    close_series = df_5m["close"].astype(float).tolist()
    price_by_ts = dict(zip(ts_series, close_series))
    latest_ts = int(ts_series[-1])
    latest_px = float(close_series[-1])

    for item in logs:
        if not isinstance(item, dict) or item.get("bot") != "30m":
            continue
        norm = normalize_outcome(item.get("outcome"))
        if norm is not None:
            if item.get("outcome") != norm:
                item["outcome"] = norm
                changed = True
            continue
        eval_ts = int(item.get("eval_ts") or (int(item.get("ts") or 0) + 1800))
        if now_ts < eval_ts:
            continue
        entry_px = float(item.get("entry_price") or 0.0)
        if entry_px <= 0:
            continue

        exit_px = None
        for offset in range(0, 301, 10):
            cand = price_by_ts.get(eval_ts - offset)
            if cand is not None:
                exit_px = float(cand)
                break
        if exit_px is None and latest_ts >= eval_ts and (now_ts - latest_ts) <= 300:
            exit_px = latest_px
        if exit_px is None:
            continue

        direction = str(item.get("direction") or "UP").upper()
        is_flat = exit_px == entry_px
        win = (direction == "UP" and exit_px > entry_px) or (direction == "DOWN" and exit_px < entry_px)
        item["exit_price"] = round(exit_px, 2)
        item["move_pct"] = round(((exit_px - entry_px) / entry_px) * 100.0, 4)
        item["outcome"] = "W" if win else "L"
        item["shadow_inv_direction"] = "DOWN" if direction == "UP" else "UP"
        item["shadow_inv_win"] = False if is_flat else (not win)
        item["is_flat_tie"] = is_flat
        item["settled_ts"] = now_ts
        changed = True

    return changed


def compute_30m_bias_and_confidence(df_5m, df_15m, streak_l=0):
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
    high_5m = float(r5["high"])
    low_5m = float(r5["low"])
    ema9_5m = float(r5["ema9"])
    ema21_5m = float(r5["ema21"])
    ema50_5m = float(r5["ema50"])

    vol_ma = float(r5["vol_ma20"]) if pd.notna(r5["vol_ma20"]) and float(r5["vol_ma20"]) > 0 else 1.0
    vol_ratio = float(r5["volume"]) / vol_ma
    rsi14 = float(r5["rsi14"]) if pd.notna(r5["rsi14"]) else 50.0
    atr14 = float(r5["atr14"]) if pd.notna(r5["atr14"]) else 0.0
    atr_pct = (atr14 / close_5m * 100.0) if atr14 > 0 and close_5m > 0 else 0.0
    rng_5m = max(1e-9, high_5m - low_5m)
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

    close_15m = float(r15["close"])
    ema9_15m = float(r15["ema9"])
    ema21_15m = float(r15["ema21"])
    if close_15m > ema9_15m and ema9_15m >= ema21_15m:
        htf_dir = "UP"
    elif close_15m < ema9_15m and ema9_15m <= ema21_15m:
        htf_dir = "DOWN"
    else:
        htf_dir = "FLAT"

    up_score = 0.0
    down_score = 0.0

    if close_5m > ema9_5m > ema21_5m > ema50_5m and bull_5m:
        up_score += 24.0
    elif close_5m > ema21_5m and bull_5m:
        up_score += 13.0

    if close_5m < ema9_5m < ema21_5m < ema50_5m and bear_5m:
        down_score += 24.0
    elif close_5m < ema21_5m and bear_5m:
        down_score += 13.0

    if htf_dir == "UP":
        up_score += 24.0
    elif close_15m > ema21_15m:
        up_score += 12.0

    if htf_dir == "DOWN":
        down_score += 24.0
    elif close_15m < ema21_15m:
        down_score += 12.0

    abs_mom = abs(mom_15m_pct)
    if abs_mom <= MAX_MOM_15M_PCT:
        mom_pts = min(20.0, (abs_mom / 0.35) * 20.0)
    else:
        mom_pts = max(0.0, 20.0 - ((abs_mom - MAX_MOM_15M_PCT) / 0.20) * 20.0)
    if mom_15m_pct > 0:
        up_score += mom_pts
    elif mom_15m_pct < 0:
        down_score += mom_pts

    if 0.85 <= vol_ratio <= MAX_VOL_RATIO:
        vol_pts = min(18.0, (max(0.0, vol_ratio - 0.85) / 1.0) * 18.0)
    else:
        vol_pts = 0.0
    if mom_15m_pct > 0:
        up_score += vol_pts
    elif mom_15m_pct < 0:
        down_score += vol_pts

    if 50.0 <= rsi14 <= 68.0:
        up_score += 14.0
    if 32.0 <= rsi14 <= 50.0:
        down_score += 14.0

    direction = "UP" if up_score >= down_score else "DOWN"
    raw_score = up_score if direction == "UP" else down_score

    if direction == "UP":
        wick_against = (high_5m - max(open_5m, close_5m)) / rng_5m
        wick_for = (min(open_5m, close_5m) - low_5m) / rng_5m
        dist_to_ext_atr = ((hi_30m - close_5m) / atr14) if atr14 > 0 else 0.0
    else:
        wick_against = (min(open_5m, close_5m) - low_5m) / rng_5m
        wick_for = (high_5m - max(open_5m, close_5m)) / rng_5m
        dist_to_ext_atr = ((close_5m - lo_30m) / atr14) if atr14 > 0 else 0.0

    wick_against = max(0.0, min(1.0, wick_against))
    wick_for = max(0.0, min(1.0, wick_for))

    if direction == "UP" and (pos_in_30m > 0.88 or rsi14 > 70.0):
        raw_score *= 0.82
    if direction == "DOWN" and pos_in_30m < 0.18:
        raw_score *= 0.82
    if atr_pct < 0.08:
        raw_score *= 0.86
    if wick_against > MAX_WICK_AGAINST:
        raw_score *= 0.86

    if streak_l >= 3:
        raw_score *= 0.88
    elif streak_l == 2:
        raw_score *= 0.94

    alignment_bonus = 1.0 if htf_dir == direction else 0.90
    conf_pct = int(round(max(1.0, min(92.0, raw_score * alignment_bonus))))

    return direction, conf_pct, {
        "entry_price": close_5m,
        "mom_15m_pct": mom_15m_pct,
        "vol_ratio": vol_ratio,
        "rsi14": rsi14,
        "atr_pct": atr_pct,
        "pos_in_30m": pos_in_30m,
        "body_atr_ratio": body_atr_ratio,
        "wick_against_ratio": wick_against,
        "wick_for_ratio": wick_for,
        "dist_to_ext_atr": dist_to_ext_atr,
        "htf_dir": htf_dir,
    }


def send_short_dm(direction, conf_pct):
    if not TELEGRAM_TOKEN or not DM_CHAT_ID:
        print("Missing TELEGRAM_TOKEN or DM_CHAT_ID.")
        return False
    arrow = "↗" if direction == "UP" else "↘"
    text = f"30м {arrow} {conf_pct}%"
    for attempt in range(1, 4):
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json={
                    "chat_id": DM_CHAT_ID,
                    "text": text,
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            if resp.ok:
                return True
            if resp.status_code != 429 and resp.status_code < 500:
                print(f"Telegram DM error: {resp.status_code} {resp.text}")
                return False
        except Exception as e:
            if attempt == 3:
                print(f"Telegram DM exception: {e}")
                return False
        time.sleep(0.8 * attempt)
    return False


def main():
    now_ts = int(time.time())
    dt_utc = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    now_utc_str = dt_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    hour_utc = int(dt_utc.strftime("%H"))
    session_tag = get_session_tag(hour_utc)

    df_5m, src_5m = fetch_btc_ohlcv("5m", limit=240)
    df_15m, src_15m = fetch_btc_ohlcv("15m", limit=120)
    if df_5m is None or df_15m is None:
        print(f"[{now_utc_str}] Failed to load BTC 30m OHLCV data.")
        return

    with FileLock():
        logs = load_signal_logs()
        if settle_pending_30m_outcomes(logs, df_5m, now_ts):
            save_signal_logs(logs)
        streak_l = get_30m_loss_streak(logs)

    direction, conf_pct, metrics = compute_30m_bias_and_confidence(df_5m, df_15m, streak_l=streak_l)
    cross_tf_agree = get_cross_tf_agree(direction, now_ts)
    spread_bps = fetch_spread_bps(preferred_src=src_5m)

    print(
        f"[{now_utc_str}] [30m] src=({src_5m}/{src_15m}) sess={session_tag} htf={metrics['htf_dir']} "
        f"xTF={cross_tf_agree} spr={spread_bps} streakL={streak_l} bias={direction} conf={conf_pct}% "
        f"mom15m={metrics['mom_15m_pct']:+.2f}% vol={metrics['vol_ratio']:.2f}x rsi14={metrics['rsi14']:.1f} "
        f"rng30={metrics['pos_in_30m']:.2f} body_atr={metrics['body_atr_ratio']:.2f} "
        f"wick_ag={metrics['wick_against_ratio']:.2f} wick_for={metrics['wick_for_ratio']:.2f} "
        f"dist_ext={metrics['dist_to_ext_atr']:.2f}"
    )

    reject_reasons = []
    if metrics["vol_ratio"] < MIN_VOL_RATIO:
        reject_reasons.append(f"low_vol({metrics['vol_ratio']:.2f}<{MIN_VOL_RATIO:.2f})")
    if metrics["vol_ratio"] > MAX_VOL_RATIO:
        reject_reasons.append(f"climax_vol({metrics['vol_ratio']:.2f}>{MAX_VOL_RATIO:.2f})")
    if abs(metrics["mom_15m_pct"]) < MIN_MOM_15M_PCT:
        reject_reasons.append(f"weak_mom({metrics['mom_15m_pct']:+.2f}<{MIN_MOM_15M_PCT:.2f})")
    if abs(metrics["mom_15m_pct"]) > MAX_MOM_15M_PCT:
        reject_reasons.append(f"overext_mom({metrics['mom_15m_pct']:+.2f}>{MAX_MOM_15M_PCT:.2f})")
    if metrics["body_atr_ratio"] > MAX_BODY_ATR:
        reject_reasons.append(f"body_atr({metrics['body_atr_ratio']:.2f}>{MAX_BODY_ATR:.2f})")
    if metrics["wick_against_ratio"] > MAX_WICK_AGAINST:
        reject_reasons.append(f"wick_ag({metrics['wick_against_ratio']:.2f}>{MAX_WICK_AGAINST:.2f})")
    if direction == "DOWN" and metrics["pos_in_30m"] < MIN_DOWN_RNG:
        reject_reasons.append(f"down_rng({metrics['pos_in_30m']:.2f}<{MIN_DOWN_RNG:.2f})")
    if direction == "UP" and metrics["pos_in_30m"] > MAX_UP_RNG_OVERHEAT and metrics["rsi14"] > MAX_UP_RSI_OVERHEAT:
        reject_reasons.append(f"up_overheat(rng={metrics['pos_in_30m']:.2f},rsi={metrics['rsi14']:.1f})")
    if conf_pct < MIN_CONFIDENCE_PCT:
        reject_reasons.append(f"low_conf({conf_pct}<{MIN_CONFIDENCE_PCT:.0f})")

    inverted_dir = "DOWN" if direction == "UP" else "UP"
    exec_direction = inverted_dir if (SHADOW_INVERT_MODE and APPLY_SHADOW_INVERT_TO_DM) else direction

    state = load_state()
    last_dir = state.get("last_direction")
    last_ts = int(state.get("last_sent_ts") or 0)
    in_cooldown = exec_direction == last_dir and (now_ts - last_ts) < COOLDOWN_SEC

    entry = {
        "ts": now_ts,
        "eval_ts": now_ts + 1800,
        "day_utc": dt_utc.strftime("%Y-%m-%d"),
        "hour_utc": hour_utc,
        "session_tag": session_tag,
        "src": f"{src_5m}/{src_15m}",
        "bot": "30m",
        "horizon_min": 30,
        "direction": direction,
        "exec_direction": exec_direction,
        "shadow_inv_direction": inverted_dir,
        "entry_price": round(float(metrics["entry_price"]), 2),
        "conf": conf_pct,
        "mom_pct": round(float(metrics["mom_15m_pct"]), 4),
        "vol_ratio": round(float(metrics["vol_ratio"]), 4),
        "rsi": round(float(metrics["rsi14"]), 2),
        "rng": round(float(metrics["pos_in_30m"]), 4),
        "body_atr": round(float(metrics["body_atr_ratio"]), 4),
        "wick_against_ratio": round(float(metrics["wick_against_ratio"]), 4),
        "wick_for_ratio": round(float(metrics["wick_for_ratio"]), 4),
        "dist_to_ext_atr": round(float(metrics["dist_to_ext_atr"]), 4),
        "spread_bps": spread_bps,
        "cross_tf_agree": cross_tf_agree,
        "atr_pct": round(float(metrics["atr_pct"]), 4),
        "htf_dir": metrics["htf_dir"],
        "streak_l": streak_l,
        "payout_rate": PAYOUT_RATE,
        "shadow_invert_enabled": SHADOW_INVERT_MODE,
        "filtered_out": bool(reject_reasons),
        "reject_reasons": reject_reasons,
        "outcome": None,
        "shadow_inv_win": None,
    }

    if reject_reasons:
        print(f"[30m] Filtered ({', '.join(reject_reasons)}), no DM sent.")
        if SHADOW_LOG_ONLY:
            append_signal_log(entry)
            print("[30m] Logged filtered shadow sample.")
        return

    if in_cooldown:
        rem = COOLDOWN_SEC - (now_ts - last_ts)
        print(f"[30m] Cooldown active for {exec_direction} ({rem}s left), skipping duplicate.")
        return

    if send_short_dm(exec_direction, conf_pct):
        state["last_direction"] = exec_direction
        state["last_sent_ts"] = now_ts
        state["last_conf_pct"] = conf_pct
        save_state(state)
        append_signal_log(entry)
        print(f"[30m] Sent DM signal: 30м {'↗' if exec_direction == 'UP' else '↘'} {conf_pct}%")


if __name__ == "__main__":
    main()
