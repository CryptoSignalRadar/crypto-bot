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

# Сигнал уходит как есть, а позиция на OKX открывается в ОБРАТНУЮ сторону. off = без ордеров, demo = демо-счёт, live = реальные деньги
EVENT_TRADE_MODE = (os.environ.get("EVENT_TRADE_MODE") or "off").strip().lower()
SYMBOL = "BTC/USDT:USDT"
INST_ID = "BTC-USDT-SWAP"
LEVERAGE = 50
MARGIN_PCT = 0.96            # весь депозит; 4% остаётся на комиссию, иначе OKX отклонит ордер
TARGET_PCT = 0.10            # прибыльная сделка: +10% депозита после комиссий
STOP_PCT = 0.10              # убыточная сделка: -10% депозита вместе с комиссиями
FEE_MOVE = 0.001             # комиссии за вход и выход, в долях цены
HOLD_SEC = 30 * 60           # горизонт для статистики сигналов; позиция по времени НЕ закрывается
TP_MOVE = TARGET_PCT / (MARGIN_PCT * LEVERAGE) + FEE_MOVE   # движение цены до тейка
SL_MOVE = STOP_PCT / (MARGIN_PCT * LEVERAGE) - FEE_MOVE     # движение цены до стопа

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


def price_at(ex, ts):
    """Цена в момент ts (секунды): открытие минутной свечи. Биржа отдаёт миллисекунды."""
    minute = int(ts // 60 * 60) * 1000
    for bar in ex.fetch_ohlcv(SYMBOL, "1m", since=minute, limit=2) or []:
        if int(bar[0]) == minute:
            return float(bar[1])
    return None


def settle_pending_30m_outcomes(logs, ex, now_ts, limit=40):
    """Считает новые и заново пересчитывает старые исходы по точному времени."""
    changed, done = False, 0
    for item in logs:
        if done >= limit:
            break
        ts = int(item.get("ts") or 0)
        if item.get("bot") != "30m" or item.get("settle_v") == 2 or ts <= 0 or now_ts < ts + HOLD_SEC + 120:
            continue
        done += 1
        try:
            entry, exit_px = price_at(ex, ts), price_at(ex, ts + HOLD_SEC)
        except Exception as e:
            print(f"[30m] settle error: {e}")
            continue
        if not entry or not exit_px:
            continue
        up = str(item.get("direction") or "UP").upper() == "UP"
        flat = exit_px == entry
        win = exit_px > entry if up else exit_px < entry
        item.update({
            "entry_price": entry, "exit_price": exit_px,
            "move_pct": round((exit_px / entry - 1) * 100.0, 4),
            "outcome": "W" if win else "L",
            "shadow_inv_direction": "DOWN" if up else "UP",
            "shadow_inv_win": (not win) and not flat,
            "is_flat_tie": flat, "settled_ts": now_ts, "settle_v": 2,
        })
        changed = True
    return changed


STOPS_TO_CHECK = (0.10, 0.20, 0.50)     # убыток на стопе (с комиссиями), только для статистики


def first_hit(ex, ts, sign):
    """Обратная позиция: что было раньше, тейк или стоп, для каждого стопа. До 24 часов."""
    moves = {f"{int(x * 100)}": x / (MARGIN_PCT * LEVERAGE) - FEE_MOVE for x in STOPS_TO_CHECK}
    since, end = (ts // 60) * 60000, (ts + 86400) * 1000
    entry, found = None, {}
    while since < end and len(found) < len(moves):
        bars = ex.fetch_ohlcv(SYMBOL, "1m", since=since, limit=100)   # биржа отдаёт частями
        bars = [b for b in bars or [] if b[0] >= since]
        if not bars:
            break
        for bar in bars:
            entry = entry or float(bar[1])
            low, high = float(bar[3]) / entry - 1, float(bar[2]) / entry - 1
            for name, stop in moves.items():
                if name in found:
                    continue
                worst, best = (low, high) if sign == 1 else (-high, -low)
                if worst <= -stop:           # обе цели в одной свече: считаем стоп
                    found[name] = "SL"
                elif best >= TP_MOVE:
                    found[name] = "TP"
        since = int(bars[-1][0]) + 60000
    if entry is None:
        return None
    return {name: found.get(name, "open") for name in moves}


def check_tp_sl(logs, ex, now_ts, limit=40):
    changed, done = False, 0
    for item in logs:
        if done >= limit:
            break
        ts = int(item.get("ts") or 0)
        if item.get("bot") != "30m" or item.get("filtered_out") or item.get("grid") or ts <= 0 or now_ts < ts + 86400:
            continue
        done += 1
        sign = -1 if str(item.get("direction") or "UP").upper() == "UP" else 1
        try:
            result = first_hit(ex, ts, sign)
        except Exception as e:
            print(f"[30m] tp/sl check error: {e}")
            continue
        if result:
            item["grid"] = result
            changed = True
    return changed


def tpsl_line(logs):
    rows = [x for x in logs if x.get("bot") == "30m" and not x.get("filtered_out")]
    done = [x["grid"] for x in rows if x.get("grid")]
    lines = [f"[30m] Тейк +10% против разных стопов: посчитано {len(done)} из {len(rows)}"]
    for stop in STOPS_TO_CHECK:
        res = [g[f"{int(stop * 100)}"] for g in done]
        tp, sl = res.count("TP"), res.count("SL")
        if tp + sl == 0:
            continue
        lines.append(f"[30m]   стоп -{stop:.0%}: тейк {tp / (tp + sl):.1%} (для нуля нужно "
                     f"{stop / (TARGET_PCT + stop):.1%}) | за сделку {(tp * TARGET_PCT - sl * stop) / (tp + sl):+.1%}"
                     f" | не закрылись за сутки: {res.count('open')}")
    return "\n".join(lines)


def stats_line(logs):
    rows = [x for x in logs if x.get("bot") == "30m" and not x.get("filtered_out")]
    good = [x for x in rows if x.get("settle_v") == 2]
    if not good:
        return f"[30m] Пересчитано 0, ждут: {len(rows)}"
    n = len(good)
    wr = sum(x["outcome"] == "W" for x in good) / n
    inv = sum(bool(x.get("shadow_inv_win")) for x in good) / n
    # обратная позиция на фьючерсе с выходом ровно через 30 минут, без тейка и стопа
    moves = [(-1 if str(x.get("direction")).upper() == "UP" else 1) * float(x["move_pct"]) / 100.0 for x in good]
    net = [m - FEE_MOVE for m in moves]
    exposure = MARGIN_PCT * LEVERAGE
    return (f"[30m] Верная статистика: сигналов {n} (ждут {len(rows) - n}) | "
            f"прямое {wr:.1%} | обратное {inv:.1%}\n"
            f"[30m] Выход через 30 мин: движение в нашу сторону в среднем {sum(moves) / n:+.3%}, комиссия {FEE_MOVE:.2%} | "
            f"за сделку {sum(net) / n * exposure:+.1%} депозита при 50x | худшая {min(net) * exposure:+.1%}")


# ---------------------------------------------------------------- торговля на OKX
def trade_client():
    if EVENT_TRADE_MODE not in ("demo", "live"):
        return None
    prefix = "OKX_DEMO_" if EVENT_TRADE_MODE == "demo" else "OKX_"
    keys = [(os.environ.get(prefix + k) or "").strip() for k in ("API_KEY", "SECRET_KEY", "PASSPHRASE")]
    if not all(keys):
        print(f"[30m] Нет ключей {prefix}*, торговля пропущена.")
        return None
    tx = ccxt.okx({"apiKey": keys[0], "secret": keys[1], "password": keys[2],
                   "options": {"defaultType": "swap"}, "enableRateLimit": True})
    if EVENT_TRADE_MODE == "demo":
        tx.set_sandbox_mode(True)
    tx.load_markets()
    return tx


def open_position(tx):
    """Открытая позиция по BTC или None. Ошибка биржи поднимается наверх."""
    for p in tx.fetch_positions([SYMBOL]) or []:
        if p.get("symbol") == SYMBOL and abs(float(p.get("contracts") or 0)) > 0:
            return p
    return None


def pending_algos(tx):
    found = []
    for kind in ("oco", "conditional"):
        res = tx.privateGetTradeOrdersAlgoPending({"ordType": kind, "instId": INST_ID})
        found += (res or {}).get("data") or []
    return found


def cancel_algos(tx):
    items = [{"algoId": x["algoId"], "instId": INST_ID} for x in pending_algos(tx)]
    if items:
        tx.privatePostTradeCancelAlgos(items[:10])


def close_position(tx, direction, contracts):
    side = "sell" if direction == "LONG" else "buy"
    tx.create_order(SYMBOL, "market", side, contracts, None, {"tdMode": "isolated", "reduceOnly": True})
    cancel_algos(tx)


def manage_trade(tx, trade, now_ts):
    pos = trade.get("open")
    if not pos:
        return
    live = open_position(tx)
    if live is None:
        cancel_algos(tx)
        trade["open"] = None
        print("[30m] Позиция закрыта на бирже (тейк или стоп).")
    else:
        print("[30m] Позиция открыта, ждём тейк или стоп.")


def open_trade(tx, direction, trade, now_ts):
    """direction: LONG или SHORT, то есть сторона позиции. True, если вошли."""
    if trade.get("open"):
        return False
    if open_position(tx) is not None:
        print("[30m] По BTC уже есть позиция, вход пропущен.")
        return False
    usdt = tx.fetch_balance({"type": "swap"}).get("USDT") or {}
    free, total = float(usdt.get("free") or 0), float(usdt.get("total") or 0)
    margin = total * MARGIN_PCT
    price = float(tx.fetch_ticker(SYMBOL)["last"])
    size = float(tx.market(SYMBOL).get("contractSize") or 0.01)
    contracts = float(tx.amount_to_precision(SYMBOL, margin * LEVERAGE / (price * size)))
    if contracts <= 0 or free < margin * 1.025:
        print("[30m] Недостаточно средств для входа.")
        return False
    tx.set_leverage(LEVERAGE, symbol=SYMBOL, params={"mgnMode": "isolated"})
    sign = 1 if direction == "LONG" else -1
    tp = tx.price_to_precision(SYMBOL, price * (1 + sign * TP_MOVE))
    sl = tx.price_to_precision(SYMBOL, price * (1 - sign * SL_MOVE))
    # стоп и тейк уходят одним запросом вместе с ордером: позиции без стопа не бывает
    tx.create_order(SYMBOL, "market", "buy" if sign == 1 else "sell", contracts, None, {
        "tdMode": "isolated",
        "attachAlgoOrds": [{"tpTriggerPx": str(tp), "tpOrdPx": "-1", "tpTriggerPxType": "last",
                            "slTriggerPx": str(sl), "slOrdPx": "-1", "slTriggerPxType": "last"}],
    })
    trade["open"] = {"direction": direction, "contracts": contracts, "opened": now_ts}
    time.sleep(2)
    try:
        protected = bool(pending_algos(tx))
    except Exception as e:
        print(f"[30m] Не удалось проверить стоп: {e}")
        protected = False
    if not protected and open_position(tx) is not None:
        close_position(tx, direction, contracts)
        trade["open"] = None
        print("[30m] Стоп не подтверждён, позиция закрыта.")
        return False
    print(f"[30m] {EVENT_TRADE_MODE}: {direction} {contracts} около {price}, TP {tp}, SL {sl}")
    return True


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

    # сначала обслуживаем открытую позицию
    tx = None
    try:
        tx = trade_client()
        if tx is not None:
            state = load_state()
            trade = state.get("trade") or {}
            manage_trade(tx, trade, now_ts)
            state["trade"] = trade
            save_state(state)
    except Exception as e:
        print(f"[30m] Ошибка обслуживания позиции: {e}")
        tx = None

    df_5m, src_5m = fetch_btc_ohlcv("5m", limit=240)
    df_15m, src_15m = fetch_btc_ohlcv("15m", limit=120)
    if df_5m is None or df_15m is None:
        print(f"[{now_utc_str}] Failed to load BTC 30m OHLCV data.")
        return

    with FileLock():
        logs = load_signal_logs()
        history = ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})
        if settle_pending_30m_outcomes(logs, history, now_ts):
            save_signal_logs(logs)
        if check_tp_sl(logs, history, now_ts):
            save_signal_logs(logs)
        print(stats_line(logs))
        print(tpsl_line(logs))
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
    exec_direction = direction         # в Telegram уходит сигнал как есть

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

    state["last_direction"] = exec_direction
    state["last_sent_ts"] = now_ts
    state["last_conf_pct"] = conf_pct
    save_state(state)
    append_signal_log(entry)

    entered = False
    if tx is not None:
        trade = state.get("trade") or {}
        try:
            entered = open_trade(tx, "LONG" if inverted_dir == "UP" else "SHORT", trade, now_ts)
        except Exception as e:
            print(f"[30m] Ошибка входа: {e}")
        state["trade"] = trade
        save_state(state)

    if send_short_dm(exec_direction, conf_pct):
        print(f"[30m] Sent DM signal: 30м {'↗' if exec_direction == 'UP' else '↘'} {conf_pct}%")


if __name__ == "__main__":
    main()
