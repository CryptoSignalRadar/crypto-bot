import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

try:
    import fcntl
except Exception:
    fcntl = None

os.environ.setdefault("MPLCONFIGDIR", "/tmp/mplconfig")
logging.getLogger("matplotlib").setLevel(logging.ERROR)

import ccxt
import edge_tts
import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests
import tweepy
from PIL import Image, ImageDraw, ImageFont
from requests.exceptions import ChunkedEncodingError, ConnectionError as ReqConnectionError, Timeout as ReqTimeout

try:
    from gtts import gTTS
except Exception:
    gTTS = None

TELEGRAM_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
CHANNEL_ID = (os.environ.get("CHANNEL_ID") or "").strip()
TG_CHANNEL_URL = (os.environ.get("TG_CHANNEL_URL") or "https://t.me/CryptoSignalRadar2026").strip()

# Личные сообщения (DM) для короткого сигнала: стрелка + % совокупности анализа
DM_CHAT_ID = (os.environ.get("DM_CHAT_ID") or os.environ.get("TIKTOK_DRAFT_CHAT_ID") or "").strip()
ENABLE_PRIVATE_DM_SIGNAL = (os.environ.get("ENABLE_PRIVATE_DM_SIGNAL") or "true").strip().lower() in ("1", "true", "yes", "on")

TIKTOK_DRAFT_CHAT_ID = (os.environ.get("TIKTOK_DRAFT_CHAT_ID") or "").strip()
TIKTOK_ACCESS_TOKEN = (os.environ.get("TIKTOK_ACCESS_TOKEN") or "").strip()
TIKTOK_PUBLISH_MODE = (os.environ.get("TIKTOK_PUBLISH_MODE") or "DRAFT").strip().upper()
TIKTOK_PRIVACY_LEVEL = (os.environ.get("TIKTOK_PRIVACY_LEVEL") or "SELF_ONLY").strip().upper()

BINANCE_REF_LINK = os.environ.get("REFERRAL_LINK") or "https://www.binance.com"
BYBIT_REF_LINK = os.environ.get("BYBIT_REF_LINK") or "https://www.bybit.com"
MEXC_REF_LINK = os.environ.get("MEXC_REF_LINK") or "https://www.mexc.com"
OKX_REF_LINK = os.environ.get("OKX_REF_LINK") or "https://www.okx.com"

# X (Twitter) credentials
X_API_KEY = (os.environ.get("X_API_KEY") or "").strip()
X_API_SECRET = (os.environ.get("X_API_SECRET") or "").strip()
X_ACCESS_TOKEN = (os.environ.get("X_ACCESS_TOKEN") or "").strip()
X_ACCESS_TOKEN_SECRET = (os.environ.get("X_ACCESS_TOKEN_SECRET") or "").strip()
ENABLE_X_AUTO_POST = False

# Часовой пояс брифингов (+2 для EET / Kyiv) и привязка слотов (09:01 / 21:01)
BRIEF_TZ_OFFSET_HOURS = int(os.environ.get("BRIEF_TZ_OFFSET_HOURS") or "2")
MORNING_SLOT_HOUR_LOCAL = int(os.environ.get("MORNING_SLOT_HOUR_LOCAL") or "9")
MORNING_SLOT_MINUTE_LOCAL = int(os.environ.get("MORNING_SLOT_MINUTE_LOCAL") or "1")
EVENING_SLOT_HOUR_LOCAL = int(os.environ.get("EVENING_SLOT_HOUR_LOCAL") or "21")
EVENING_SLOT_MINUTE_LOCAL = int(os.environ.get("EVENING_SLOT_MINUTE_LOCAL") or "1")
SLOT_WINDOW_MINUTES = int(os.environ.get("SLOT_WINDOW_MINUTES") or "10")

# Единая директория состояния (чтобы крон/раннер не терял lock и файлы дедупликации)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BOT_STATE_DIR = (os.environ.get("BOT_STATE_DIR") or _SCRIPT_DIR).strip() or _SCRIPT_DIR


def _state_path(filename):
    if os.path.isabs(filename):
        return filename
    return os.path.join(BOT_STATE_DIR, filename)


# Файлы состояния и lock (разведены с btc_10m_bot.py / btc_30m_bot.py)
BOT_LOCK_FILE = _state_path(".bot_run.lock")
STATE_IO_LOCK_FILE = _state_path(".bot_state_io.lock")
SCHEDULE_SLOTS_STATE_FILE = _state_path(".schedule_slots_state.json")
DIGEST_HISTORY_FILE = _state_path(".digest_history.json")
LAST_DIGEST_SLOT_FILE = _state_path(".last_digest_slot.txt")
SIGNALS_LOG_FILE = _state_path(".bot_signals_log.json")
DAILY_RISK_STATE_FILE = _state_path(".daily_risk_state.json")
SIGNALS_STATE_FILE = _state_path(".active_signals.json")
SENT_EVENTS_STATE_FILE = _state_path(".sent_report_events.json")
OKX_TRADES_AUDIT_FILE = _state_path(".okx_trades_audit.jsonl")

# Цели и защитные лимиты риска
OKX_MAX_DAILY_LOSS_PCT = float(os.environ.get("OKX_MAX_DAILY_LOSS_PCT") or "3.5")
OKX_MAX_CONSECUTIVE_SL = int(float(os.environ.get("OKX_MAX_CONSECUTIVE_SL") or "2"))
MAX_ATR_PCT = float(os.environ.get("MAX_ATR_PCT") or "3.2")
MIN_NET_RR_TP1 = float(os.environ.get("MIN_NET_RR_TP1") or "1.05")
MIN_NET_RR_TP2 = float(os.environ.get("MIN_NET_RR_TP2") or "1.65")

# Фильтры качества для мульти-монетной торговли на OKX
BTC_FILTER_SYMBOL = "BTC/USDT:USDT"
MAX_WICK_AGAINST_RATIO = float(os.environ.get("MAX_WICK_AGAINST_RATIO") or "0.45")
MAX_BTC_IMPULSE_PCT_15M = float(os.environ.get("MAX_BTC_IMPULSE_PCT_15M") or "2.2")
MIN_QUALITY_SCORE = float(os.environ.get("MIN_QUALITY_SCORE") or "4.2")
OKX_MAX_SPREAD_BPS = float(os.environ.get("OKX_MAX_SPREAD_BPS") or "18.0")
SYMBOL_ANY_SL_COOLDOWN_HOURS = float(os.environ.get("SYMBOL_ANY_SL_COOLDOWN_HOURS") or "2.0")
BLOCKED_HOURS_UTC = {
    int(h.strip())
    for h in (os.environ.get("OKX_BLOCKED_HOURS_UTC") or "").split(",")
    if h.strip().isdigit()
}

# OKX live execution settings (реальная торговля включена)
OKX_API_KEY = (os.environ.get("OKX_API_KEY") or "").strip()
OKX_SECRET_KEY = (os.environ.get("OKX_SECRET_KEY") or "").strip()
OKX_PASSPHRASE = (os.environ.get("OKX_PASSPHRASE") or "").strip()
ENABLE_OKX_AUTO_TRADE = (
    (os.environ.get("ENABLE_AUTO_TRADE") or "true")
    .strip()
    .lower()
    in ("1", "true", "yes", "on")
)
ALLOW_SIGNAL_WITHOUT_OKX_FILL = (
    (os.environ.get("ALLOW_SIGNAL_WITHOUT_OKX_FILL") or "false")
    .strip()
    .lower()
    in ("1", "true", "yes", "on")
)
OKX_SINGLE_TARGET_MODE = (
    (os.environ.get("OKX_SINGLE_TARGET_MODE") or "false")
    .strip()
    .lower()
    in ("1", "true", "yes", "on")
)
OKX_BASE_EQUITY_USD = float(os.environ.get("OKX_BASE_EQUITY_USD") or "100.0")
OKX_MARGIN_USD_FALLBACK = float(os.environ.get("OKX_MARGIN_USD") or "10.0")
OKX_LEVERAGE_FALLBACK = int(float(os.environ.get("OKX_LEVERAGE") or "3"))
OKX_MAX_LEVERAGE = int(float(os.environ.get("OKX_MAX_LEVERAGE") or "3"))
OKX_MIN_LEVERAGE = int(float(os.environ.get("OKX_MIN_LEVERAGE") or "1"))
OKX_MIN_MARGIN_PCT = float(os.environ.get("OKX_MIN_MARGIN_PCT") or "0.08")
OKX_MAX_MARGIN_PCT = float(os.environ.get("OKX_MAX_MARGIN_PCT") or "0.22")
OKX_MAX_TOTAL_MARGIN_RATIO = float(os.environ.get("OKX_MAX_TOTAL_MARGIN_RATIO") or "0.25")
OKX_MAX_OPEN_POSITIONS = 0  # новые входы временно отключены
OKX_MAX_SAME_DIR_POSITIONS = int(float(os.environ.get("OKX_MAX_SAME_DIR_POSITIONS") or "1"))
OKX_MAX_RISK_PER_TRADE_PCT = float(os.environ.get("OKX_MAX_RISK_PER_TRADE_PCT") or "1.0")
OKX_MIN_MARGIN_BUFFER_MULT = float(os.environ.get("OKX_MIN_MARGIN_BUFFER_MULT") or "1.25")
OKX_MARGIN_MODE = (os.environ.get("OKX_MARGIN_MODE") or "isolated").strip().lower()
_DEFAULT_MAX_SL_PCT = min(2.0, max(1.0, (100.0 / max(OKX_MAX_LEVERAGE, 1)) * 0.40))
OKX_MAX_SL_PCT = float(os.environ.get("OKX_MAX_SL_PCT") or str(_DEFAULT_MAX_SL_PCT))
OKX_LIQ_BUFFER_MULT = float(os.environ.get("OKX_LIQ_BUFFER_MULT") or "1.10")
OKX_TP1_CLOSE_RATIO = 0.50
OKX_TP2_CLOSE_RATIO = 0.30
OKX_BE_BUFFER_PCT = float(os.environ.get("OKX_BE_BUFFER_PCT") or "0.45")
OKX_TP2_TRAIL_TP1_CUSHION_PCT = float(os.environ.get("OKX_TP2_TRAIL_TP1_CUSHION_PCT") or "0.15")
OKX_FALLBACK_SL_BUFFER_PCT = float(os.environ.get("OKX_FALLBACK_SL_BUFFER_PCT") or "0.60")
OKX_PLACE_EXCHANGE_TP_ORDERS = True
PREVENT_REENTRY_WHILE_OPEN = True
REENTRY_COOLDOWN_HOURS = 8.0
WHIPSAW_SAME_DIR_COOLDOWN_HOURS = float(os.environ.get("WHIPSAW_SAME_DIR_COOLDOWN_HOURS") or "3.0")
UPDATE_DEDUP_COOLDOWN_HOURS = 24.0

# Voiceover settings
TTS_VOICE = "en-US-AndrewNeural"
TTS_RATE = "+4%"
TIKTOK_TTS_VOICE = (os.environ.get("TIKTOK_TTS_VOICE") or "ru-RU-SvetlanaNeural").strip()
TIKTOK_TTS_FALLBACK_VOICE = "ru-RU-DmitryNeural"
TIKTOK_TTS_RATE = (os.environ.get("TIKTOK_TTS_RATE") or "+10%").strip()

TIMEFRAME = "15m"
HTF_TIMEFRAME = "1h"
MIN_24H_VOLUME = 10_000_000
MIN_TP1_PCT = 0.55
FEE_BUFFER_PCT = 0.12
SLIPPAGE_BUFFER_PCT = 0.08

# Параметры отбора кандидатов (не зажаты)
VOLUME_SPIKE_MULT = 1.45
MIN_BODY_RATIO = 0.35
MAX_RSI_LONG = 67.0
MIN_RSI_SHORT = 33.0
REQUIRE_HTF_TREND = True
REQUIRE_ADX_FILTER = True
MIN_ADX = 16.0
MAX_SIGNALS_PER_RUN = 2

ENABLE_SCENARIO_B_WATCH = False
WATCHLIST_24H_MIN_MOVE_PCT = 6.0
WATCHLIST_EARLY_VOL_MULT = 1.8
WATCHLIST_COOLDOWN_HOURS = 8
WATCHLIST_MIN_COINS = 4
WATCHLIST_STATE_FILE = _state_path(".last_24h_watch_ts.txt")

RADAR_SPIKE_MULT = 2.4
RADAR_MIN_COINS = 6
RADAR_MIN_GAP_HOURS = 6.0
RADAR_STATE_FILE = _state_path(".last_radar_ts.txt")

ENABLE_QUIET_CONTENT = False
QUIET_CARD_INTERVAL_HOURS = 4

STRICT_CRYPTO_WHITELIST = False

MAJOR_CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "DOT",
    "SUI", "APT", "NEAR", "FIL", "LTC", "BCH", "ETC", "ATOM", "UNI", "AAVE",
    "ARB", "OP", "INJ", "TIA", "SEI", "RUNE", "FET", "RENDER", "WLD", "PEPE",
    "WIF", "BONK", "SHIB", "TRX", "TON", "HBAR", "ALGO", "SAND", "MANA", "CRV",
    "LDO", "MKR", "COMP", "SNX", "DYDX", "GMX", "PENDLE", "ENA", "JUP", "PYTH",
}

EXCLUDED_BASES = {
    "BE", "DRAM", "MU", "MUU",
    "CL", "NG", "HG", "SI", "GC", "PL", "PA", "ZC", "ZW", "ZS", "KC", "SB", "CC",
    "SOXS", "SOXL", "AAOI", "SNDK", "SKHYNIX", "NBIS", "CBRS",
    "TQQQ", "SQQQ", "SPY", "QQQ", "IWM", "DIA", "USO", "CRWV", "GLD", "SLV", "GDX",
    "EWY", "KORU", "EWZ", "FXI", "INDA", "EWJ", "EWT", "EWG", "EWU", "KWEB",
    "XLF", "XLE", "XLK", "XLV", "XLI", "XLU", "XLY", "XLP", "XLB", "XLRE", "SMH",
    "IBIT", "FBTC", "ETHA", "GBTC", "ETHE", "SPX", "NDX", "DJI", "RUT", "VIX",
    "MINIMAX", "ZHIPU", "ZHONGJI", "MSTU", "GRAM", "GIGGLE",
    "NVDA", "GOOGL", "GOOG", "INTC", "MRVL", "MSTR", "AAPL", "MSFT", "AMZN", "META",
    "TSLA", "AMD", "PLTR", "COIN", "HOOD", "NFLX", "BABA", "CRM", "ORCL", "AVGO", "SMCI",
    "XAU", "XAG", "XPT", "XPD", "GOLD", "SILVER", "COPPER", "WTI", "BRENT", "OIL", "NATGAS",
    "CRCL", "ANTHROPIC", "UNITREE", "LITE", "SPACEX", "SPCX", "OPENAI", "XAI",
    "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD",
    "BTW", "SNXX", "WLFI", "BZ",
}

NON_CRYPTO_PREFIXES = ("XAU", "XAG", "XPT", "XPD", "WTI", "BRENT", "NATGAS")

ENABLE_TIKTOK_REELS = True
ENABLE_TIKTOK_AUTO_POST = True

exchange = ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})


class SingleRunFileLock:
    def __init__(self, path=BOT_LOCK_FILE, stale_sec=900):
        self.path = os.path.abspath(path)
        self.stale_sec = float(stale_sec)
        self.fd = None
        self.acquired = False

    def acquire(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        now_ts = time.time()
        if os.path.exists(self.path):
            try:
                if now_ts - os.path.getmtime(self.path) > self.stale_sec:
                    os.remove(self.path)
            except OSError:
                pass
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
            if fcntl is not None:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(self.fd, 0)
            os.write(self.fd, f"{os.getpid()} {int(now_ts)}\n".encode("utf-8"))
            self.acquired = True
            return True
        except OSError:
            if self.fd is not None:
                try:
                    os.close(self.fd)
                except OSError:
                    pass
                self.fd = None
            return False

    def release(self):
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
        if self.acquired and os.path.exists(self.path):
            try:
                os.remove(self.path)
            except OSError:
                pass
        self.acquired = False


class _StateFileLock:
    def __init__(self, path=STATE_IO_LOCK_FILE, timeout_sec=10.0):
        self.path = os.path.abspath(path)
        self.timeout_sec = float(timeout_sec)
        self.fd = None

    def __enter__(self):
        if fcntl is None:
            return self
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        deadline = time.time() + self.timeout_sec
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    break
                time.sleep(0.05)
        return self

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


def _build_trading_exchange():
    if not ENABLE_OKX_AUTO_TRADE:
        return None
    if not (OKX_API_KEY and OKX_SECRET_KEY and OKX_PASSPHRASE):
        print("OKX auto-trade enabled, but OKX_API_KEY / OKX_SECRET_KEY / OKX_PASSPHRASE are missing.")
        return None
    return ccxt.okx({
        "apiKey": OKX_API_KEY,
        "secret": OKX_SECRET_KEY,
        "password": OKX_PASSPHRASE,
        "options": {"defaultType": "swap"},
        "enableRateLimit": True,
    })


trading_exchange = _build_trading_exchange()


# =====================================================================
# АТОМАРНАЯ ЗАПИСЬ И АУДИТ-ЛОГ
# =====================================================================

def _write_text_atomic(path, content, encoding="utf-8"):
    target = os.path.abspath(str(path))
    parent_dir = os.path.dirname(target) or "."
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding=encoding, dir=parent_dir,
            prefix=f".{os.path.basename(target)}.", suffix=".tmp", delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _write_json_atomic(path, payload):
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def append_okx_audit_event(event_type, payload):
    try:
        os.makedirs(os.path.dirname(OKX_TRADES_AUDIT_FILE) or ".", exist_ok=True)
        rec = {"ts": float(datetime.now(timezone.utc).timestamp()), "event": str(event_type), **(payload or {})}
        with _StateFileLock():
            with open(OKX_TRADES_AUDIT_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Audit log write error: {e}")


# =====================================================================
# ПЕРСИСТЕНТНЫЙ ЛОГ ОПУБЛИКОВАННЫХ СИГНАЛОВ (bot.py)
# =====================================================================

def _record_published_signal_in_log(sig_key, rec):
    if not isinstance(rec, dict) or not rec.get("message_id"):
        return
    with _StateFileLock():
        log_data = load_json_state(SIGNALS_LOG_FILE, {"published_count": 0, "items": {}})
        items = log_data.get("items") if isinstance(log_data.get("items"), dict) else {}
        existing = items.get(sig_key)
        if not isinstance(existing, dict):
            items[sig_key] = {
                "symbol": rec.get("symbol"), "direction": rec.get("direction"),
                "message_id": int(rec["message_id"]), "candle_ts": rec.get("candle_ts"),
                "published_at": float(rec.get("published_at") or datetime.now(timezone.utc).timestamp()),
                "entry": rec.get("entry"), "tp1": rec.get("tp1"), "tp2": rec.get("tp2"), "tp3": rec.get("tp3"),
                "sl": rec.get("sl"), "initial_sl": rec.get("initial_sl", rec.get("sl")),
                "reported": sorted(set(rec.get("reported") or [])),
                "breakeven_active": bool(rec.get("breakeven_active")),
                "closed": bool(rec.get("closed")), "closed_at": rec.get("closed_at"), "last_event": rec.get("last_event"),
            }
            log_data["published_count"] = int(log_data.get("published_count") or 0) + 1
        else:
            existing["reported"] = sorted(set((existing.get("reported") or []) + (rec.get("reported") or [])))
            existing["breakeven_active"] = bool(existing.get("breakeven_active")) or bool(rec.get("breakeven_active"))
            existing["closed"] = bool(existing.get("closed")) or bool(rec.get("closed"))
            if rec.get("closed_at") and not existing.get("closed_at"):
                existing["closed_at"] = rec.get("closed_at")
            if rec.get("last_event"):
                existing["last_event"] = rec.get("last_event")
            items[sig_key] = existing
        log_data["items"] = items
        save_json_state(SIGNALS_LOG_FILE, log_data)


def _sync_signals_log_outcomes(signals_state):
    if not isinstance(signals_state, dict) or not signals_state:
        return
    with _StateFileLock():
        log_data = load_json_state(SIGNALS_LOG_FILE, {"published_count": 0, "items": {}})
        items = log_data.get("items") if isinstance(log_data.get("items"), dict) else {}
        changed = False
        for sig_key, rec in signals_state.items():
            if not isinstance(rec, dict) or not rec.get("message_id"):
                continue
            if sig_key not in items:
                items[sig_key] = {
                    "symbol": rec.get("symbol"), "direction": rec.get("direction"),
                    "message_id": int(rec["message_id"]), "candle_ts": rec.get("candle_ts"),
                    "published_at": float(rec.get("published_at") or _extract_record_published_ts(rec) or 0.0),
                    "entry": rec.get("entry"), "tp1": rec.get("tp1"), "tp2": rec.get("tp2"), "tp3": rec.get("tp3"),
                    "sl": rec.get("sl"), "initial_sl": rec.get("initial_sl", rec.get("sl")),
                    "reported": sorted(set(rec.get("reported") or [])),
                    "breakeven_active": bool(rec.get("breakeven_active")),
                    "closed": bool(rec.get("closed")), "closed_at": rec.get("closed_at"), "last_event": rec.get("last_event"),
                }
                changed = True
            else:
                existing = items[sig_key]
                merged_rep = sorted(set((existing.get("reported") or []) + (rec.get("reported") or [])))
                if merged_rep != (existing.get("reported") or []):
                    existing["reported"] = merged_rep
                    changed = True
                for flag in ("breakeven_active", "closed"):
                    if bool(rec.get(flag)) and not existing.get(flag):
                        existing[flag] = True
                        changed = True
                for field in ("closed_at", "last_event"):
                    if rec.get(field) and rec.get(field) != existing.get(field):
                        existing[field] = rec.get(field)
                        changed = True
        if changed:
            log_data["items"] = items
            log_data["published_count"] = max(int(log_data.get("published_count") or 0), len(items))
            save_json_state(SIGNALS_LOG_FILE, log_data)


# =====================================================================
# КОРОТКИЙ СИГНАЛ В ЛИЧНЫЕ СООБЩЕНИЯ
# =====================================================================

def calc_confluence_pct(cand_or_sig, htf_dir=None):
    direction = str((cand_or_sig or {}).get("direction") or "LONG").upper()
    vol_ratio = max(0.0, float((cand_or_sig or {}).get("vol_ratio") or 1.0))
    adx_raw = (cand_or_sig or {}).get("adx")
    adx_val = float(adx_raw) if pd.notna(adx_raw) else float(MIN_ADX)
    rsi_val = float((cand_or_sig or {}).get("rsi") or 50.0)
    entry = float((cand_or_sig or {}).get("entry") or 0.0)
    tp1 = float((cand_or_sig or {}).get("tp1") or entry)
    sl = float((cand_or_sig or {}).get("sl") or entry)

    vol_pts = min(1.0, max(0.0, (vol_ratio - 1.0) / 3.0)) * 30.0
    adx_pts = min(1.0, max(0.0, (adx_val - 15.0) / 35.0)) * 25.0
    htf_text = str((cand_or_sig or {}).get("htf_text") or "").upper()
    htf_aligned = (
        (htf_dir and str(htf_dir).upper() == direction)
        or (direction == "LONG" and "BULLISH" in htf_text)
        or (direction == "SHORT" and "BEARISH" in htf_text)
    )
    htf_pts = 20.0 if htf_aligned else 8.0
    if direction == "LONG":
        rsi_pts = 15.0 if 50.0 <= rsi_val <= MAX_RSI_LONG else (9.0 if 45.0 <= rsi_val < 50.0 else 4.0)
    else:
        rsi_pts = 15.0 if MIN_RSI_SHORT <= rsi_val <= 50.0 else (9.0 if 50.0 < rsi_val <= 55.0 else 4.0)
    risk, reward = abs(entry - sl), abs(tp1 - entry)
    rr1 = (reward / risk) if risk > 0 else 1.0
    rr_pts = min(10.0, max(0.0, (rr1 / max(float(MIN_NET_RR_TP1), 0.1)) * 7.5))
    return int(round(max(1, min(99, vol_pts + adx_pts + htf_pts + rsi_pts + rr_pts))))


def format_short_dm_signal(direction, confluence_pct):
    arrow = "⬆️" if str(direction or "LONG").upper() == "LONG" else "⬇️"
    return f"{arrow} {int(round(float(confluence_pct or 0)))}%"


def send_private_signal_dm(direction, confluence_pct, chat_id=None):
    if not ENABLE_PRIVATE_DM_SIGNAL:
        return False
    target_chat = str(chat_id or DM_CHAT_ID or "").strip()
    if not TELEGRAM_TOKEN or not target_chat:
        return False
    try:
        resp = http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": target_chat, "text": format_short_dm_signal(direction, confluence_pct), "disable_web_page_preview": True},
            timeout=15,
        )
        return bool(resp.ok)
    except Exception as e:
        print(f"Private DM signal exception: {e}")
        return False


# =====================================================================
# КАНОНИЧЕСКАЯ ПРИВЯЗКА К СЛОТАМ (С ФАЙЛОВОЙ БЛОКИРОВКОЙ)
# =====================================================================

def _brief_local_dt(now_utc=None):
    dt_utc = now_utc or datetime.now(timezone.utc)
    return dt_utc.astimezone(timezone(timedelta(hours=BRIEF_TZ_OFFSET_HOURS)))


def _brief_slot_key(local_dt, slot_type):
    return f"{local_dt.strftime('%Y-%m-%d')}-{slot_type}"


def get_active_schedule_slot(now_utc=None):
    dt_local = _brief_local_dt(now_utc)
    date_local = dt_local.strftime("%Y-%m-%d")
    win = max(1, min(59 - MORNING_SLOT_MINUTE_LOCAL, SLOT_WINDOW_MINUTES))
    if dt_local.hour == MORNING_SLOT_HOUR_LOCAL and MORNING_SLOT_MINUTE_LOCAL <= dt_local.minute <= MORNING_SLOT_MINUTE_LOCAL + win:
        return "morning", f"{date_local}:morning"
    win_e = max(1, min(59 - EVENING_SLOT_MINUTE_LOCAL, SLOT_WINDOW_MINUTES))
    if dt_local.hour == EVENING_SLOT_HOUR_LOCAL and EVENING_SLOT_MINUTE_LOCAL <= dt_local.minute <= EVENING_SLOT_MINUTE_LOCAL + win_e:
        return ("weekly", f"{date_local}:weekly") if dt_local.weekday() == 6 else ("evening", f"{date_local}:evening")
    return None, None


def _is_brief_slot_already_sent_unlocked(slot_type, now_utc=None):
    slot_key = _brief_slot_key(_brief_local_dt(now_utc), slot_type)
    history = load_json_state(DIGEST_HISTORY_FILE, {})
    if isinstance(history.get(slot_key), dict) and history[slot_key].get("sent"):
        return True
    if os.path.exists(LAST_DIGEST_SLOT_FILE):
        try:
            with open(LAST_DIGEST_SLOT_FILE, "r", encoding="utf-8") as f:
                if f.read().strip() == slot_key:
                    return True
        except OSError:
            pass
    return False


def _is_brief_slot_already_sent(slot_type, now_utc=None):
    with _StateFileLock():
        return _is_brief_slot_already_sent_unlocked(slot_type, now_utc=now_utc)


def _mark_brief_slot_sent_unlocked(slot_type, now_utc=None):
    dt_utc = now_utc or datetime.now(timezone.utc)
    slot_key = _brief_slot_key(_brief_local_dt(dt_utc), slot_type)
    history = load_json_state(DIGEST_HISTORY_FILE, {})
    history[slot_key] = {"sent": True, "ts": float(dt_utc.timestamp()), "tz_offset_hours": BRIEF_TZ_OFFSET_HOURS, "run_id": os.environ.get("GITHUB_RUN_ID") or "cron"}
    try:
        _write_json_atomic(DIGEST_HISTORY_FILE, history)
        _write_text_atomic(LAST_DIGEST_SLOT_FILE, slot_key + "\n")
    except Exception as e:
        print(f"Failed to persist digest slot ({slot_key}): {e}")


def _is_schedule_task_claimed(task_key, now_ts):
    with _StateFileLock():
        slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
        entry = slots.get(task_key)
        if isinstance(entry, dict):
            ts_val = float(entry.get("ts") or 0.0)
            status = str(entry.get("status") or "").lower()
            if status == "sent" and (ts_val <= 0 or (now_ts - ts_val) < 22 * 3600):
                return True
            if status == "claimed" and ts_val > 0 and (now_ts - ts_val) < 900:
                return True
        if task_key.endswith(":tg_digest"):
            slot_type = "weekly" if ":weekly:" in task_key else ("morning" if ":morning:" in task_key else ("evening" if ":evening:" in task_key else None))
            if slot_type and _is_brief_slot_already_sent_unlocked(slot_type, datetime.fromtimestamp(now_ts, tz=timezone.utc)):
                return True
        return False


def _claim_schedule_task(task_key, now_ts, meta=None):
    with _StateFileLock():
        slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
        entry = slots.get(task_key)
        if isinstance(entry, dict):
            ts_val = float(entry.get("ts") or 0.0)
            status = str(entry.get("status") or "").lower()
            if status == "sent" and (ts_val <= 0 or (now_ts - ts_val) < 22 * 3600):
                return False
            if status == "claimed" and ts_val > 0 and (now_ts - ts_val) < 900:
                return False
        if task_key.endswith(":tg_digest"):
            slot_type = "weekly" if ":weekly:" in task_key else ("morning" if ":morning:" in task_key else ("evening" if ":evening:" in task_key else None))
            if slot_type and _is_brief_slot_already_sent_unlocked(slot_type, datetime.fromtimestamp(now_ts, tz=timezone.utc)):
                return False
        slots[task_key] = {"status": "claimed", "ts": float(now_ts), "run_id": os.environ.get("GITHUB_RUN_ID") or "cron", "meta": meta or {}}
        cutoff = now_ts - (45 * 86400)
        pruned = {k: v for k, v in slots.items() if isinstance(v, dict) and float(v.get("ts") or now_ts) >= cutoff}
        try:
            _write_json_atomic(SCHEDULE_SLOTS_STATE_FILE, pruned)
        except Exception as e:
            print(f"Failed to persist schedule slot claim ({task_key}): {e}")
        return True


def _finalize_schedule_task(task_key, now_ts, ok=True):
    with _StateFileLock():
        slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
        if ok:
            cur = slots.get(task_key)
            payload = cur if isinstance(cur, dict) else {"ts": float(now_ts), "run_id": os.environ.get("GITHUB_RUN_ID") or "cron"}
            payload["status"] = "sent"
            payload["finished_ts"] = float(now_ts)
            slots[task_key] = payload
            if task_key.endswith(":tg_digest"):
                slot_type = "weekly" if ":weekly:" in task_key else ("morning" if ":morning:" in task_key else ("evening" if ":evening:" in task_key else None))
                if slot_type:
                    _mark_brief_slot_sent_unlocked(slot_type, datetime.fromtimestamp(now_ts, tz=timezone.utc))
        else:
            slots.pop(task_key, None)
        try:
            _write_json_atomic(SCHEDULE_SLOTS_STATE_FILE, slots)
        except Exception:
            pass


# =====================================================================
# ОКХ ИСПОЛНЕНИЕ, БАЛАНС, РИСК-ГОВЕРНОР, СОПРОВОЖДЕНИЕ И СИНХРОНИЗАЦИЯ
# =====================================================================

def _get_free_and_total_usdt_balance(tx):
    bal = tx.fetch_balance({"type": "swap"})
    usdt = bal.get("USDT") or {}
    free_val = usdt.get("free") if usdt.get("free") is not None else (bal.get("free") or {}).get("USDT", 0.0)
    total_val = usdt.get("total") if usdt.get("total") is not None else (bal.get("total") or {}).get("USDT", free_val)
    free_f = float(free_val or 0.0)
    total_f = float(total_val or free_f or 0.0)
    return free_f, max(total_f, free_f)


def _inspect_live_swap_positions(tx):
    info = {"count": 0, "long_count": 0, "short_count": 0, "used_margin_usd": 0.0, "open_symbols": set()}
    if tx is None:
        return info
    for pos in (tx.fetch_positions() or []):
        contracts = abs(float(pos.get("contracts") or 0.0))
        if contracts <= 0:
            continue
        info["count"] += 1
        sym = pos.get("symbol")
        if sym:
            info["open_symbols"].add(str(sym))
        side_raw = str(pos.get("side") or "").lower()
        if side_raw == "long":
            info["long_count"] += 1
        elif side_raw == "short":
            info["short_count"] += 1
        margin_used = 0.0
        for k in ("initialMargin", "collateral", "margin"):
            v = pos.get(k)
            if v is not None and float(v) > 0:
                margin_used = float(v)
                break
        if margin_used <= 0:
            notional = abs(float(pos.get("notional") or 0.0))
            lev = float(pos.get("leverage") or OKX_LEVERAGE_FALLBACK or 1.0)
            if notional > 0 and lev > 0:
                margin_used = notional / lev
        info["used_margin_usd"] += max(0.0, margin_used)
    return info


def fetch_closed_okx_24h_summary(now_ts=None):
    """Подтягивает реальные закрытые позиции/PnL с OKX за 24ч (с fallback на аудит-лог)."""
    ts_now = float(now_ts or datetime.now(timezone.utc).timestamp())
    cutoff_ms = int((ts_now - 24 * 3600) * 1000)
    summary = {"closed_count": 0, "realized_pnl": 0.0, "wins": 0, "losses": 0, "symbols": []}
    tx = trading_exchange
    if tx is not None:
        try:
            if not tx.markets:
                tx.load_markets()
            res = tx.privateGetAccountPositionsHistory({"instType": "SWAP", "limit": "50"})
            rows = (res or {}).get("data") or []
            seen_syms = []
            for r in rows:
                u_time = float(r.get("uTime") or r.get("cTime") or 0.0)
                if u_time < cutoff_ms:
                    continue
                pnl = float(r.get("realizedPnl") or 0.0)
                summary["closed_count"] += 1
                summary["realized_pnl"] += pnl
                if pnl > 0:
                    summary["wins"] += 1
                elif pnl < 0:
                    summary["losses"] += 1
                inst_id = str(r.get("instId") or "")
                if inst_id and inst_id not in seen_syms:
                    seen_syms.append(inst_id)
            summary["symbols"] = seen_syms[:5]
            return summary
        except Exception as e:
            print(f"OKX positions history fetch error: {e}")

    # Fallback на локальный аудит-лог
    if os.path.exists(OKX_TRADES_AUDIT_FILE):
        try:
            cutoff_sec = ts_now - 24 * 3600
            seen_syms = []
            with open(OKX_TRADES_AUDIT_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    if float(rec.get("ts") or 0.0) < cutoff_sec:
                        continue
                    if rec.get("event") == "close":
                        pnl = float(rec.get("realized_pnl") or 0.0)
                        summary["closed_count"] += 1
                        summary["realized_pnl"] += pnl
                        if pnl > 0:
                            summary["wins"] += 1
                        elif pnl < 0:
                            summary["losses"] += 1
                        sym = str(rec.get("symbol") or "")
                        if sym and sym not in seen_syms:
                            seen_syms.append(sym)
            summary["symbols"] = seen_syms[:5]
        except Exception:
            pass
    return summary


def update_and_check_daily_risk_guard(equity_usd, signals_state=None, now_ts=None):
    ts = float(now_ts or datetime.now(timezone.utc).timestamp())
    day_key = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    eq = max(0.0, float(equity_usd or 0.0))
    with _StateFileLock():
        state = load_json_state(DAILY_RISK_STATE_FILE, {})
        day_rec = state.get(day_key)
        if not isinstance(day_rec, dict) or float(day_rec.get("start_equity") or 0.0) <= 0:
            day_rec = {"date": day_key, "start_equity": eq, "peak_equity": eq, "consecutive_sl": 0}
        else:
            day_rec["peak_equity"] = max(float(day_rec.get("peak_equity") or eq), eq)
        day_start_ts = datetime.strptime(day_key, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        today_sl_events, last_win_ts = [], 0.0
        for rec in (signals_state or {}).values():
            if not isinstance(rec, dict):
                continue
            rep = set(rec.get("reported") or [])
            last_ev = rec.get("last_event") if isinstance(rec.get("last_event"), dict) else {}
            ev_ts = float(last_ev.get("ts") or rec.get("closed_at") or rec.get("published_at") or 0.0)
            if "sl" in rep and "tp1" not in rep and "be" not in rep and ev_ts >= day_start_ts:
                today_sl_events.append(ev_ts)
            if ("tp1" in rep or "tp2" in rep or "tp3" in rep) and ev_ts >= day_start_ts:
                last_win_ts = max(last_win_ts, ev_ts)
        streak = sum(1 for t in today_sl_events if t > last_win_ts)
        day_rec["consecutive_sl"] = streak
        state[day_key] = day_rec
        cutoff_day = datetime.fromtimestamp(ts - 14 * 86400, tz=timezone.utc).strftime("%Y-%m-%d")
        _write_json_atomic(DAILY_RISK_STATE_FILE, {k: v for k, v in state.items() if k >= cutoff_day})
    start_eq = float(day_rec.get("start_equity") or eq)
    daily_dd_pct = ((start_eq - eq) / start_eq * 100.0) if start_eq > 0 and eq < start_eq else 0.0
    if daily_dd_pct >= float(OKX_MAX_DAILY_LOSS_PCT):
        return False, f"daily_dd={daily_dd_pct:.2f}% >= {OKX_MAX_DAILY_LOSS_PCT:.2f}%", 0.0
    if streak >= int(OKX_MAX_CONSECUTIVE_SL):
        return False, f"consecutive_sl={streak} >= {OKX_MAX_CONSECUTIVE_SL}", 0.0
    risk_mult = 1.0
    if eq < float(OKX_BASE_EQUITY_USD):
        risk_mult *= 0.80
    if streak >= 1:
        risk_mult *= 0.65
    if daily_dd_pct >= float(OKX_MAX_DAILY_LOSS_PCT) * 0.5:
        risk_mult *= 0.70
    return True, f"ok (daily_dd={daily_dd_pct:.2f}%, sl_streak={streak}, mult={risk_mult:.2f})", risk_mult


def compute_dynamic_sizing(equity_usd, entry_price, sl_price, used_margin_usd=0.0, risk_mult=1.0):
    eq = max(0.0, float(equity_usd or 0.0))
    if eq <= 0:
        return {"equity_usd": 0.0, "leverage": max(1, int(OKX_MIN_LEVERAGE)), "margin_usd": 0.0, "notional_usd": 0.0, "max_risk_usd": 0.0, "sl_dist_pct": 0.0}
    base_eq = max(float(OKX_BASE_EQUITY_USD), 1.0)
    lev = max(int(OKX_MIN_LEVERAGE), min(int(OKX_MAX_LEVERAGE), 2 if eq < base_eq else int(OKX_LEVERAGE_FALLBACK)))
    lev = max(1, lev)
    margin_pct = max(float(OKX_MIN_MARGIN_PCT), min(float(OKX_MAX_MARGIN_PCT), 0.14))
    target_margin = eq * margin_pct * max(0.35, min(1.0, float(risk_mult or 1.0)))
    rem_margin_budget = max(0.0, eq * float(OKX_MAX_TOTAL_MARGIN_RATIO) - float(used_margin_usd or 0.0))
    margin_usd = min(target_margin, rem_margin_budget)
    entry_f, sl_f = float(entry_price or 0.0), float(sl_price or 0.0)
    raw_sl_pct = abs(entry_f - sl_f) / entry_f if entry_f > 0 and sl_f > 0 else 0.015
    total_cost_pct = max(0.004, raw_sl_pct) + ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)
    eff_risk_pct = max(0.25, float(OKX_MAX_RISK_PER_TRADE_PCT) * float(risk_mult or 1.0))
    max_risk_usd = eq * (eff_risk_pct / 100.0)
    final_notional = min(margin_usd * float(lev), max_risk_usd / total_cost_pct)
    return {
        "equity_usd": eq, "leverage": lev, "margin_usd": max(0.0, final_notional / float(lev)),
        "notional_usd": max(0.0, final_notional), "max_risk_usd": max_risk_usd, "sl_dist_pct": total_cost_pct * 100.0,
    }


def _get_live_open_symbols(tx):
    try:
        return _inspect_live_swap_positions(tx)["open_symbols"]
    except Exception:
        return set()


def _fetch_live_position_contracts(tx, symbol, direction=None):
    if tx is None or not symbol:
        return False, 0.0
    try:
        total_contracts = 0.0
        for pos in (tx.fetch_positions([symbol]) or []):
            if str(pos.get("symbol") or "") != str(symbol):
                continue
            contracts = abs(float(pos.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            side_raw = str(pos.get("side") or "").lower()
            pos_dir = "LONG" if side_raw == "long" else ("SHORT" if side_raw == "short" else None)
            if direction and pos_dir and pos_dir != direction:
                continue
            total_contracts += contracts
        return total_contracts > 0, total_contracts
    except Exception as e:
        print(f"OKX live position check error for {symbol}: {e}")
        return True, -1.0


def _list_pending_okx_algos_for_symbol(tx, symbol):
    if tx is None or not symbol:
        return []
    try:
        if not tx.markets:
            tx.load_markets()
        inst_id = (tx.market(symbol) or {}).get("id")
        if not inst_id:
            return []
        found, seen_ids = [], set()
        for ord_type in ("conditional", "oco"):
            try:
                res = tx.privateGetTradeOrdersAlgoPending({"instType": "SWAP", "instId": inst_id, "ordType": ord_type})
                for item in (res or {}).get("data") or []:
                    aid = str(item.get("algoId") or "").strip()
                    if aid and aid not in seen_ids:
                        seen_ids.add(aid)
                        found.append(item)
            except Exception:
                continue
        return found
    except Exception as e:
        print(f"OKX list pending algos error for {symbol}: {e}")
        return []


def _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True, keep_algo_ids=None):
    if tx is None or not symbol:
        return 0
    keep_set = {str(x) for x in (keep_algo_ids or []) if x}
    pending = _list_pending_okx_algos_for_symbol(tx, symbol)
    if not pending:
        return 0
    try:
        inst_id = (tx.market(symbol) or {}).get("id")
    except Exception:
        inst_id = None
    if not inst_id:
        return 0
    to_cancel = []
    for item in pending:
        aid = str(item.get("algoId") or "").strip()
        if not aid or aid in keep_set:
            continue
        has_sl = str(item.get("slTriggerPx") or "").strip() not in ("", "0", "None")
        has_tp = str(item.get("tpTriggerPx") or "").strip() not in ("", "0", "None")
        if (cancel_sl and has_sl) or (cancel_tp and has_tp) or (cancel_sl and cancel_tp):
            to_cancel.append({"algoId": aid, "instId": inst_id})
    cancelled = 0
    for i in range(0, len(to_cancel), 10):
        batch = to_cancel[i : i + 10]
        try:
            tx.privatePostTradeCancelAlgos(batch)
            cancelled += len(batch)
        except Exception:
            for single in batch:
                try:
                    tx.privatePostTradeCancelAlgos([single])
                    cancelled += 1
                except Exception:
                    pass
    return cancelled


def _mark_trade_closed_if_flat(tx, trade_rec, symbol):
    _cancel_order_safe(tx, trade_rec.get("sl_order_id"), symbol)
    trade_rec["sl_order_id"] = None
    _cancel_tp_orders_for_trade(tx, trade_rec, symbol)
    _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)
    trade_rec["remaining_contracts"] = 0.0
    trade_rec["closed_on_okx"] = True
    append_okx_audit_event("close", {"symbol": symbol, "direction": trade_rec.get("direction"), "entry_price": trade_rec.get("entry_price")})
    return trade_rec


def _has_active_okx_trade(rec):
    if not isinstance(rec, dict):
        return False
    tr = rec.get("okx_trade")
    return isinstance(tr, dict) and bool(tr.get("enabled")) and not bool(tr.get("closed_on_okx")) and float(tr.get("remaining_contracts") or 0.0) > 0


def normalize_signal_record(rec, now_ts=None):
    if not isinstance(rec, dict):
        return rec
    ts_now = float(now_ts or datetime.now(timezone.utc).timestamp())
    updated = dict(rec)
    reported = list(updated.get("reported") or [])
    if "be" in reported and "tp1" not in reported:
        reported.append("tp1")
    updated["reported"] = sorted(set(reported))
    reported_set = set(updated["reported"])
    tr = updated.get("okx_trade")
    if isinstance(tr, dict) and tr.get("enabled"):
        tr_copy = dict(tr)
        if float(tr_copy.get("remaining_contracts") or 0.0) <= 0 and not tr_copy.get("closed_on_okx"):
            tr_copy["remaining_contracts"] = 0.0
            tr_copy["closed_on_okx"] = True
            tr_copy["sl_order_id"] = None
        updated["okx_trade"] = tr_copy
        tr = tr_copy
    has_terminal_report = ("tp3" in reported_set) or ("be" in reported_set) or ("sl" in reported_set and "tp1" not in reported_set)
    okx_closed = isinstance(tr, dict) and bool(tr.get("enabled")) and bool(tr.get("closed_on_okx")) and float(tr.get("remaining_contracts") or 0.0) <= 0
    if has_terminal_report or okx_closed:
        updated["closed"] = True
        if not updated.get("closed_at"):
            updated["closed_at"] = ts_now
    else:
        updated.setdefault("closed", False)
    return updated


def _fetch_position_liq_price(tx, symbol):
    if tx is None or not symbol:
        return None
    try:
        for pos in (tx.fetch_positions([symbol]) or []):
            if abs(float(pos.get("contracts") or 0.0)) <= 0:
                continue
            for key in ("liquidationPrice", "liqPx"):
                val = pos.get(key)
                if val is not None and float(val) > 0:
                    return float(val)
            liq_raw = (pos.get("info") or {}).get("liqPx")
            if liq_raw is not None and str(liq_raw).strip() not in ("", "0", "None") and float(liq_raw) > 0:
                return float(liq_raw)
    except Exception:
        pass
    return None


def _clamp_stop_vs_liquidation(tx, symbol, direction, stop_price, entry_price):
    px = float(stop_price)
    entry_f = float(entry_price or 0.0)
    max_pct = max(0.8, float(OKX_MAX_SL_PCT)) / 100.0
    if entry_f > 0:
        px = max(px, entry_f * (1.0 - max_pct)) if direction == "LONG" else min(px, entry_f * (1.0 + max_pct))
    liq_px = _fetch_position_liq_price(tx, symbol)
    if liq_px and liq_px > 0:
        buf = max(1.05, float(OKX_LIQ_BUFFER_MULT))
        if direction == "LONG" and px <= liq_px * buf:
            px = liq_px * buf
        elif direction == "SHORT" and px >= liq_px / buf:
            px = liq_px / buf
    return float(tx.price_to_precision(symbol, max(1e-12, px)))


def has_recent_symbol_sl(signals_state, symbol, now_ts=None):
    ts_now = float(now_ts or datetime.now(timezone.utc).timestamp())
    cooldown_sec = float(SYMBOL_ANY_SL_COOLDOWN_HOURS) * 3600.0
    sym_str = str(symbol or "")
    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict) or str(rec.get("symbol") or "") != sym_str:
            continue
        rep = set(rec.get("reported") or [])
        if "sl" in rep and "tp1" not in rep and "be" not in rep:
            last_ev = rec.get("last_event") if isinstance(rec.get("last_event"), dict) else {}
            ev_ts = float(last_ev.get("ts") or rec.get("closed_at") or rec.get("published_at") or 0.0)
            if ev_ts > 0 and (ts_now - ev_ts) < cooldown_sec:
                return True
    return False


def has_active_position_for_symbol(signals_state, symbol, live_open_symbols=None, sent_events=None, direction=None):
    if not PREVENT_REENTRY_WHILE_OPEN:
        return False
    sym_str, dir_str = str(symbol or ""), str(direction or "").upper()
    if live_open_symbols and sym_str in live_open_symbols:
        return True
    now_ts = datetime.now(timezone.utc).timestamp()
    cooldown_sec = float(REENTRY_COOLDOWN_HOURS) * 3600.0
    whipsaw_sec = float(WHIPSAW_SAME_DIR_COOLDOWN_HOURS) * 3600.0
    for ev_key, ev_ts in (sent_events or {}).items():
        if not isinstance(ev_key, str) or not ev_key.startswith(f"{sym_str}:"):
            continue
        parts = ev_key.split(":")
        ev_tag = parts[-1] if parts else ""
        ev_dir = parts[1].upper() if len(parts) >= 3 else ""
        ts_val = float(ev_ts or 0.0)
        if ts_val <= 0:
            continue
        if ev_tag == "sl" and dir_str and ev_dir == dir_str and (now_ts - ts_val) < whipsaw_sec:
            return True
        if ev_tag in ("be", "tp3") and (now_ts - ts_val) < cooldown_sec:
            return True
    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict) or str(rec.get("symbol") or "") != sym_str:
            continue
        rec_dir = str(rec.get("direction") or "").upper()
        reported = set(rec.get("reported") or [])
        is_closed_rec = bool(rec.get("closed")) or "tp3" in reported or "be" in reported or ("sl" in reported and "tp1" not in reported)
        if is_closed_rec:
            closed_ts = float(rec.get("closed_at") or ((rec.get("last_event") or {}).get("ts") if isinstance(rec.get("last_event"), dict) else 0.0) or rec.get("published_at") or 0.0)
            if closed_ts <= 0:
                continue
            if "sl" in reported and "tp1" not in reported and dir_str and rec_dir == dir_str and (now_ts - closed_ts) < whipsaw_sec:
                return True
            if (now_ts - closed_ts) < cooldown_sec:
                return True
            continue
        if _has_active_okx_trade(rec):
            return True
    return False


def calc_signal_quality_score(sig):
    vol_ratio = max(0.0, float(sig.get("vol_ratio") or 1.0))
    adx_val = float(sig.get("adx")) if pd.notna(sig.get("adx")) else float(MIN_ADX)
    rsi_val = float(sig.get("rsi") or 50.0)
    entry, tp1 = float(sig.get("entry") or 0.0), float(sig.get("tp1") or 0.0)
    tp1_pct = abs((tp1 - entry) / entry) * 100.0 if entry > 0 else 0.0
    return min(vol_ratio, 6.0) * 1.45 + min(max(adx_val, 0.0), 60.0) * 0.10 + min(tp1_pct, 4.0) * 0.70 - max(0.0, abs(rsi_val - 55.0) - 10.0) * 0.08


def _ensure_margin_and_leverage(tx, symbol, leverage=OKX_LEVERAGE_FALLBACK, margin_mode=OKX_MARGIN_MODE):
    try:
        tx.set_leverage(leverage, symbol=symbol, params={"mgnMode": margin_mode})
        return True
    except Exception as e:
        print(f"OKX leverage error for {symbol}: {e}")
        return False


def calc_fee_protected_be_price(entry_price, direction, buffer_pct=OKX_BE_BUFFER_PCT):
    entry_f = float(entry_price)
    buf = max(0.0, float(buffer_pct)) / 100.0
    return entry_f * (1.0 + buf) if direction == "LONG" else max(1e-12, entry_f * (1.0 - buf))


def calc_tp2_trail_stop_price(tp1_price, direction, cushion_pct=OKX_TP2_TRAIL_TP1_CUSHION_PCT):
    tp1_f = float(tp1_price)
    pad = max(0.0, float(cushion_pct)) / 100.0
    return tp1_f * (1.0 - pad) if direction == "LONG" else tp1_f * (1.0 + pad)


def _fetch_current_mark_or_last_price(tx, symbol, fallback_price=None):
    try:
        tkr = tx.fetch_ticker(symbol) or {}
        for key in ("mark", "last", "close", "bid", "ask"):
            val = tkr.get(key)
            if val is not None and float(val) > 0:
                return float(val)
    except Exception:
        pass
    return float(fallback_price) if fallback_price and float(fallback_price) > 0 else None


def _sanitize_stop_price_for_market(tx, symbol, direction, stop_price, ref_price, buf_pct=OKX_FALLBACK_SL_BUFFER_PCT):
    px = float(stop_price)
    if ref_price is None or float(ref_price) <= 0:
        return float(tx.price_to_precision(symbol, max(1e-12, px)))
    cur, pad = float(ref_price), max(0.002, float(buf_pct) / 100.0)
    if direction == "LONG" and px >= cur * 0.999:
        px = cur * (1.0 - pad)
    elif direction != "LONG" and px <= cur * 1.001:
        px = cur * (1.0 + pad)
    return float(tx.price_to_precision(symbol, max(1e-12, px)))


def _send_sl_order_attempt(tx, symbol, direction, amount, stop_price):
    close_side = "sell" if direction == "LONG" else "buy"
    trig_px = float(tx.price_to_precision(symbol, float(stop_price)))
    amt_str = tx.amount_to_precision(symbol, float(amount))
    inst_id = tx.market(symbol).get("id")
    if inst_id:
        algo_params = {
            "instId": inst_id, "tdMode": OKX_MARGIN_MODE, "side": close_side, "ordType": "conditional",
            "sz": str(amt_str), "reduceOnly": True, "slTriggerPx": str(trig_px), "slTriggerPxType": "mark", "slOrdPx": "-1",
        }
        if OKX_MARGIN_MODE == "isolated":
            algo_params["posSide"] = "net"
        res = tx.privatePostTradeOrderAlgo(algo_params)
        first = ((res or {}).get("data") or [{}])[0]
        if str(first.get("sCode") or "0") == "0" and first.get("algoId"):
            return str(first["algoId"])
        raise RuntimeError(f"OKX SL algo rejected: {res}")
    order = tx.create_order(symbol, "market", close_side, float(amt_str), None, {"tdMode": OKX_MARGIN_MODE, "reduceOnly": True, "stopLoss": {"triggerPrice": trig_px}})
    return (order or {}).get("id")


def _place_stop_loss_order(tx, symbol, direction, amount, stop_price, is_breakeven=False, ref_price=None):
    has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
    if live_qty >= 0 and not has_live:
        return None
    effective_amt = min(float(amount), live_qty) if live_qty > 0 else float(amount)
    if effective_amt <= 0:
        return None
    cur_px = _fetch_current_mark_or_last_price(tx, symbol, fallback_price=ref_price)
    safe_stop = _sanitize_stop_price_for_market(tx, symbol, direction, stop_price, cur_px)
    if not is_breakeven:
        safe_stop = _sanitize_stop_price_for_market(tx, symbol, direction, _clamp_stop_vs_liquidation(tx, symbol, direction, safe_stop, ref_price or cur_px or safe_stop), cur_px)
    # сначала ставим новый стоп и только после этого отменяем старый
    try:
        new_id = _send_sl_order_attempt(tx, symbol, direction, effective_amt, safe_stop)
    except Exception:
        retry_px = _sanitize_stop_price_for_market(tx, symbol, direction, safe_stop, cur_px or stop_price, buf_pct=max(1.2, float(OKX_FALLBACK_SL_BUFFER_PCT) * 2.0))
        try:
            new_id = _send_sl_order_attempt(tx, symbol, direction, effective_amt, retry_px)
        except Exception as e2:
            print(f"OKX SL retry failed for {symbol}: {e2}")
            return None
    if new_id:
        _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=False, keep_algo_ids=[new_id])
    return new_id


def _place_tp_conditional_order(tx, symbol, direction, amount, tp_price, label="TP"):
    if not OKX_PLACE_EXCHANGE_TP_ORDERS or not amount or float(amount) <= 0 or not tp_price or float(tp_price) <= 0:
        return None
    close_side = "sell" if direction == "LONG" else "buy"
    px_str = tx.price_to_precision(symbol, float(tp_price))
    amt_str = tx.amount_to_precision(symbol, float(amount))
    if float(amt_str) <= 0:
        return None
    inst_id = tx.market(symbol).get("id")
    if not inst_id:
        return None
    algo_params = {
        "instId": inst_id, "tdMode": OKX_MARGIN_MODE, "side": close_side, "ordType": "conditional",
        "sz": str(amt_str), "reduceOnly": True, "tpTriggerPx": str(float(px_str)), "tpTriggerPxType": "mark", "tpOrdPx": "-1",
    }
    if OKX_MARGIN_MODE == "isolated":
        algo_params["posSide"] = "net"
    try:
        res = tx.privatePostTradeOrderAlgo(algo_params)
        first = ((res or {}).get("data") or [{}])[0]
        if str(first.get("sCode") or "0") == "0" and first.get("algoId"):
            return str(first["algoId"])
    except Exception as e:
        print(f"OKX {label} order error for {symbol}: {e}")
    return None


def _cancel_order_safe(tx, order_id, symbol):
    if not order_id:
        return
    try:
        tx.privatePostTradeCancelAlgos([{"algoId": str(order_id), "instId": tx.market(symbol).get("id")}])
        return
    except Exception:
        pass
    try:
        tx.cancel_order(str(order_id), symbol=symbol, params={"ordType": "conditional"})
    except Exception:
        pass


def _cancel_tp_orders_for_trade(tx, trade_rec, symbol, keys=("tp1_order_id", "tp2_order_id", "tp3_order_id")):
    for k in keys:
        if trade_rec.get(k):
            _cancel_order_safe(tx, trade_rec[k], symbol)
            trade_rec[k] = None


def _place_initial_tp_orders_for_trade(tx, symbol, direction, total_contracts, tp1, tp2, tp3):
    order_ids = {"tp1_order_id": None, "tp2_order_id": None, "tp3_order_id": None}
    if not OKX_PLACE_EXCHANGE_TP_ORDERS or float(total_contracts) <= 0:
        return order_ids
    _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=False, cancel_tp=True)
    if OKX_SINGLE_TARGET_MODE:
        qty_all = float(tx.amount_to_precision(symbol, float(total_contracts)))
        if qty_all > 0 and tp2 and float(tp2) > 0:
            order_ids["tp2_order_id"] = _place_tp_conditional_order(tx, symbol, direction, qty_all, tp2, label="TP_SINGLE")
        return order_ids
    qty1 = float(tx.amount_to_precision(symbol, float(total_contracts) * OKX_TP1_CLOSE_RATIO))
    qty2 = float(tx.amount_to_precision(symbol, float(total_contracts) * OKX_TP2_CLOSE_RATIO))
    rem_for_tp3 = max(0.0, float(tx.amount_to_precision(symbol, max(0.0, float(total_contracts) - qty1 - qty2))))
    if qty1 > 0 and tp1 > 0:
        order_ids["tp1_order_id"] = _place_tp_conditional_order(tx, symbol, direction, qty1, tp1, label="TP1")
    if qty2 > 0 and tp2 > 0:
        order_ids["tp2_order_id"] = _place_tp_conditional_order(tx, symbol, direction, qty2, tp2, label="TP2")
    if rem_for_tp3 > 0 and tp3 > 0:
        order_ids["tp3_order_id"] = _place_tp_conditional_order(tx, symbol, direction, rem_for_tp3, tp3, label="TP3")
    return order_ids


def _emergency_close_unprotected_position(tx, symbol, direction, amount):
    try:
        qty = float(tx.amount_to_precision(symbol, float(amount)))
        if qty <= 0:
            return False
        close_side = "sell" if direction == "LONG" else "buy"
        tx.create_order(symbol, "market", close_side, qty, None, {"tdMode": OKX_MARGIN_MODE, "reduceOnly": True})
        return True
    except Exception:
        return False


def _okx_algo_filled(tx, algo_id):
    """True, если биржевой тейк с этим algoId действительно сработал."""
    try:
        res = tx.privateGetTradeOrderAlgo({"algoId": str(algo_id)})
        data = (res or {}).get("data") or [{}]
        return str(data[0].get("state") or "") in ("effective", "partially_effective")
    except Exception as e:
        print(f"OKX algo status error for {algo_id}: {e}")
        return False


def _fetch_fill_price(tx, symbol, order_id):
    """Реальная средняя цена исполнения ордера или None."""
    for _ in range(3):
        try:
            avg = float((tx.fetch_order(order_id, symbol) or {}).get("average") or 0.0)
            if avg > 0:
                return avg
        except Exception as e:
            print(f"OKX fill price error for {symbol}: {e}")
        time.sleep(1.0)
    return None


def monitor_and_manage_okx_positions(signals_state, sent_events, tickers=None):
    if not isinstance(signals_state, dict) or not signals_state:
        return False
    changed = False
    now_ts = datetime.now(timezone.utc).timestamp()
    tx = trading_exchange

    for sig_key, rec in list(signals_state.items()):
        if not isinstance(rec, dict) or rec.get("closed"):
            continue
        sym = str(rec.get("symbol") or "").upper()
        direction = str(rec.get("direction") or "LONG").upper()
        entry, tp1, tp2, tp3, sl = float(rec.get("entry") or 0.0), float(rec.get("tp1") or 0.0), float(rec.get("tp2") or 0.0), float(rec.get("tp3") or 0.0), float(rec.get("sl") or 0.0)
        msg_id = rec.get("message_id")
        reported = set(rec.get("reported") or [])

        cur_px = None
        tkr = (tickers or {}).get(sym) or {}
        for k in ("mark", "last", "close"):
            if tkr.get(k) is not None and float(tkr.get(k)) > 0:
                cur_px = float(tkr.get(k))
                break
        if cur_px is None and tx is not None:
            cur_px = _fetch_current_mark_or_last_price(tx, sym, fallback_price=entry)

        tr = rec.get("okx_trade") if isinstance(rec.get("okx_trade"), dict) else None
        has_live, live_qty = (False, 0.0)
        if tx is not None and tr and tr.get("enabled") and not tr.get("closed_on_okx"):
            has_live, live_qty = _fetch_live_position_contracts(tx, sym, direction=direction)
            if live_qty >= 0:
                tr["remaining_contracts"] = live_qty

        live_trade = bool(tx is not None and tr and tr.get("enabled") and not tr.get("closed_on_okx"))

        tp1_hit = ("tp1" in reported) or (cur_px is not None and tp1 > 0 and ((direction == "LONG" and cur_px >= tp1) or (direction == "SHORT" and cur_px <= tp1)))
        tp2_hit = ("tp2" in reported) or (cur_px is not None and tp2 > 0 and ((direction == "LONG" and cur_px >= tp2) or (direction == "SHORT" and cur_px <= tp2)))
        tp3_hit = ("tp3" in reported) or (cur_px is not None and tp3 > 0 and ((direction == "LONG" and cur_px >= tp3) or (direction == "SHORT" and cur_px <= tp3)))
        # если на бирже есть тейк-ордер, верим только его статусу, а не текущей цене
        if live_trade:
            if tr.get("tp1_order_id") and "tp1" not in reported:
                tp1_hit = _okx_algo_filled(tx, tr["tp1_order_id"])
            if tr.get("tp2_order_id") and "tp2" not in reported:
                tp2_hit = _okx_algo_filled(tx, tr["tp2_order_id"])
            if tr.get("tp3_order_id") and "tp3" not in reported:
                tp3_hit = _okx_algo_filled(tx, tr["tp3_order_id"])
            if live_qty != 0:
                tp3_hit = False

        new_tp1 = tp1_hit and "tp1" not in reported
        new_tp2 = tp2_hit and "tp2" not in reported
        if new_tp1:
            reported.add("tp1")
            rec["breakeven_active"] = True
            rec["last_event"] = {"event": "tp1", "ts": now_ts}
            changed = True
        if new_tp2:
            reported.add("tp2")
            rec["last_event"] = {"event": "tp2", "ts": now_ts}
            changed = True

        # перенос стопа повторяется на каждом запуске, пока не получится
        stop_moved = False
        if tx is not None and tr and has_live and live_qty > 0 and "tp1" in reported and "tp3" not in reported:
            if "tp2" in reported and tp1 > 0:
                want_px = calc_tp2_trail_stop_price(tp1, direction)
            else:
                want_px = calc_fee_protected_be_price(entry, direction)
            if tr.get("be_stop_price") != want_px:
                new_sl_id = _place_stop_loss_order(tx, sym, direction, live_qty, want_px, is_breakeven=True, ref_price=cur_px or entry)
                if new_sl_id:
                    tr["sl_order_id"] = new_sl_id
                    tr["be_stop_price"] = want_px
                    changed = True
            stop_moved = tr.get("be_stop_price") == want_px

        if new_tp1:
            ev_key = f"{sym}:{direction}:tp1"
            if ev_key not in sent_events:
                note = " — стоп в БУ" if stop_moved else ""
                post_channel_message(f"🎯 <b>TP1</b> #{sym.split('/')[0]} ({direction}) @ <code>{fmt_price(tp1)}</code>{note}", reply_to_message_id=msg_id)
                sent_events[ev_key] = now_ts

        if new_tp2:
            ev_key = f"{sym}:{direction}:tp2"
            if ev_key not in sent_events:
                note = " — трейлинг к TP1" if stop_moved else ""
                post_channel_message(f"🚀 <b>TP2</b> #{sym.split('/')[0]} ({direction}) @ <code>{fmt_price(tp2)}</code>{note}", reply_to_message_id=msg_id)
                sent_events[ev_key] = now_ts

        if tp3_hit and "tp3" not in reported:
            reported.add("tp3")
            ev_key = f"{sym}:{direction}:tp3"
            if ev_key not in sent_events:
                post_channel_message(f"🏆 <b>TP3</b> #{sym.split('/')[0]} ({direction}) @ <code>{fmt_price(tp3)}</code> — цель закрыта", reply_to_message_id=msg_id)
                sent_events[ev_key] = now_ts
            rec["last_event"] = {"event": "tp3", "ts": now_ts}
            rec["closed"] = True
            rec["closed_at"] = now_ts
            if tx is not None and tr:
                tr = _mark_trade_closed_if_flat(tx, tr, sym)
            changed = True

        if not rec.get("closed"):
            sl_hit = False
            if tx is not None and tr and tr.get("enabled") and not tr.get("closed_on_okx") and live_qty == 0:
                sl_hit = True
                tr = _mark_trade_closed_if_flat(tx, tr, sym)
            elif not live_trade and cur_px is not None and sl > 0:
                sl_hit = (direction == "LONG" and cur_px <= sl) or (direction == "SHORT" and cur_px >= sl)
            if sl_hit:
                if tr and tr.get("enabled"):
                    ev_tag = "be" if tr.get("be_stop_price") else "sl"
                else:
                    ev_tag = "be" if ("tp1" in reported or rec.get("breakeven_active")) else "sl"
                reported.add(ev_tag)
                ev_key = f"{sym}:{direction}:{ev_tag}"
                if ev_key not in sent_events:
                    lbl = "🛡️ <b>BE</b> — закрыто в безубытке" if ev_tag == "be" else "🛑 <b>SL</b> — стоп сработал"
                    post_channel_message(f"{lbl} #{sym.split('/')[0]} ({direction})", reply_to_message_id=msg_id)
                    sent_events[ev_key] = now_ts
                rec["last_event"] = {"event": ev_tag, "ts": now_ts}
                rec["closed"] = True
                rec["closed_at"] = now_ts
                changed = True

        rec["reported"] = sorted(set(reported))
        if tr is not None:
            rec["okx_trade"] = tr
        signals_state[sig_key] = normalize_signal_record(rec, now_ts=now_ts)

    return changed


def sanitize_loaded_signals_state(signals_state, now_ts, sent_events=None):
    if not isinstance(signals_state, dict):
        return False
    changed = False
    for k, rec in list(signals_state.items()):
        if not isinstance(rec, dict):
            continue
        norm = normalize_signal_record(rec, now_ts=now_ts)
        rec_ts = float(norm.get("published_at") or (float(norm.get("candle_ts") or 0.0) / 1000.0) or 0.0)
        if not norm.get("closed") and (not _has_active_okx_trade(norm)) and rec_ts > 0 and (now_ts - rec_ts) > 48.0 * 3600.0:
            norm["closed"] = True
            norm.setdefault("closed_at", now_ts)
        if norm != rec:
            signals_state[k] = norm
            changed = True
    return changed


def sync_live_okx_positions_with_state(signals_state, sent_events=None):
    tx = trading_exchange
    if tx is None or not isinstance(signals_state, dict):
        return False
    try:
        if not tx.markets:
            tx.load_markets()
        positions = tx.fetch_positions() or []
    except Exception as e:
        print(f"OKX live positions sync error: {e}")
        return False
    changed = False
    now_ts = int(datetime.now(timezone.utc).timestamp())
    live_pairs = {}
    for pos in positions:
        contracts = abs(float(pos.get("contracts") or 0.0))
        if contracts <= 0:
            continue
        symbol = pos.get("symbol")
        if not symbol or not is_valid_crypto_perp(symbol, tx.markets.get(symbol), require_major=False):
            continue
        side_raw = str(pos.get("side") or "").lower()
        direction = "LONG" if side_raw == "long" else ("SHORT" if side_raw == "short" else None)
        entry_px = float(pos.get("entryPrice") or 0.0)
        lev_px = int(float(pos.get("leverage") or OKX_LEVERAGE_FALLBACK))
        live_pairs[(symbol, direction)] = (contracts, entry_px, lev_px)
    for k, rec in list(signals_state.items()):
        if not isinstance(rec, dict) or rec.get("closed"):
            continue
        tr = rec.get("okx_trade")
        if not isinstance(tr, dict) or not tr.get("enabled") or tr.get("closed_on_okx"):
            continue
        sym, dir_rec = rec.get("symbol"), str(rec.get("direction") or "").upper() or None
        if (sym, dir_rec) not in live_pairs and (sym, None) not in live_pairs:
            closed_tr = _mark_trade_closed_if_flat(tx, dict(tr), sym)
            signals_state[k] = normalize_signal_record({**rec, "okx_trade": closed_tr, "closed": True, "closed_at": float(now_ts)}, now_ts=now_ts)
            changed = True
    return changed


def execute_okx_entry_for_signal(sig, markets=None, signals_state=None):
    tx = trading_exchange
    if tx is None:
        return None
    symbol, direction = sig["symbol"], sig["direction"]
    entry, sl = float(sig["entry"]), float(sig["sl"])
    tp1, tp2, tp3 = float(sig.get("tp1") or 0.0), float(sig.get("tp2") or 0.0), float(sig.get("tp3") or 0.0)
    if not is_valid_crypto_perp(symbol, (markets or {}).get(symbol), require_major=False):
        return None
    try:
        if not tx.markets:
            tx.load_markets()
        if symbol not in tx.markets:
            return None
        has_live_already, _ = _fetch_live_position_contracts(tx, symbol)
        if has_live_already:
            return None
        free_usdt, total_usdt = _get_free_and_total_usdt_balance(tx)
        allowed, guard_reason, risk_mult = update_and_check_daily_risk_guard(equity_usd=total_usdt, signals_state=signals_state)
        if not allowed:
            print(f"OKX circuit breaker blocked {symbol}: {guard_reason}")
            return None
        pos_info = _inspect_live_swap_positions(tx)
        if pos_info["count"] >= int(OKX_MAX_OPEN_POSITIONS):
            return None
        same_dir_cnt = pos_info["long_count"] if direction == "LONG" else pos_info["short_count"]
        if same_dir_cnt >= int(OKX_MAX_SAME_DIR_POSITIONS):
            return None
        sizing = compute_dynamic_sizing(total_usdt, entry, sl, pos_info["used_margin_usd"], risk_mult)
        margin_usd, leverage = float(sizing["margin_usd"]), int(sizing["leverage"])
        if margin_usd <= 0 or sizing["notional_usd"] <= 0 or free_usdt < margin_usd * max(1.0, float(OKX_MIN_MARGIN_BUFFER_MULT)):
            return None
        if not _ensure_margin_and_leverage(tx, symbol, leverage=leverage, margin_mode=OKX_MARGIN_MODE):
            return None
        market = tx.market(symbol)
        contract_size = float(market.get("contractSize") or 1.0)
        contracts = float(tx.amount_to_precision(symbol, float(sizing["notional_usd"]) / max(entry * contract_size, 1e-12)))
        if contracts <= 0:
            return None
        _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)
        order = tx.create_order(symbol, "market", "buy" if direction == "LONG" else "sell", contracts, None, {"tdMode": OKX_MARGIN_MODE})
        avg_px = float((order or {}).get("average") or (order or {}).get("price") or entry)
        filled_amt = float((order or {}).get("filled") or contracts) or contracts
        fill_px = _fetch_fill_price(tx, symbol, (order or {}).get("id"))
        if fill_px:
            avg_px = fill_px
            # сдвигаем уровни на разницу между сигнальной и реальной ценой
            shift = fill_px - entry
            sl, tp1, tp2, tp3 = sl + shift, tp1 + shift, tp2 + shift, tp3 + shift
            sig.update({"entry": fill_px, "sl": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3})
        safe_entry_sl = _clamp_stop_vs_liquidation(tx, symbol, direction, sl, avg_px)
        sl_order_id = _place_stop_loss_order(tx, symbol, direction, filled_amt, safe_entry_sl, is_breakeven=False, ref_price=avg_px)
        if not sl_order_id:
            _emergency_close_unprotected_position(tx, symbol, direction, filled_amt)
            return None
        try:
            tp_orders = _place_initial_tp_orders_for_trade(tx, symbol, direction, filled_amt, tp1, tp2, tp3)
        except Exception as e:
            print(f"OKX TP placement error for {symbol}: {e}")
            tp_orders = {}
        trade_rec = {
            "enabled": True, "symbol": symbol, "direction": direction, "margin_usd": margin_usd, "leverage": leverage,
            "entry_order_id": (order or {}).get("id"), "entry_price": avg_px, "sl_price": safe_entry_sl,
            "initial_contracts": filled_amt, "remaining_contracts": filled_amt, "sl_order_id": sl_order_id,
            "tp1_order_id": tp_orders.get("tp1_order_id"), "tp2_order_id": tp_orders.get("tp2_order_id"), "tp3_order_id": tp_orders.get("tp3_order_id"),
            "be_stop_price": None, "tp1_taken": False, "tp2_taken": False, "closed_on_okx": False,
        }
        append_okx_audit_event("open", {"symbol": symbol, "direction": direction, "entry_price": avg_px, "contracts": filled_amt, "leverage": leverage, "margin_usd": margin_usd})
        return trade_rec
    except Exception as e:
        print(f"OKX entry execution failed for {symbol}: {e}")
        return None


# =====================================================================
# СЕТЕВЫЕ ХЕЛПЕРЫ, ФОРМАТИРОВАНИЕ И ИНДИКАТОРЫ
# =====================================================================

def http_request_with_retry(method, url, *, max_attempts=4, base_delay=1.2, timeout=20, file_factory=None, **kwargs):
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        req_kwargs = dict(kwargs)
        opened_files = []
        try:
            if file_factory is not None:
                files_map = file_factory()
                opened_files = [v for v in files_map.values() if hasattr(v, "read") and hasattr(v, "close")]
                req_kwargs["files"] = files_map
            resp = requests.request(method, url, timeout=timeout, **req_kwargs)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < max_attempts:
                    time.sleep(base_delay * (2 ** (attempt - 1)))
                    continue
            return resp
        except (ReqConnectionError, ChunkedEncodingError, ReqTimeout, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(base_delay * (2 ** (attempt - 1)))
                continue
            raise
        finally:
            for f_obj in opened_files:
                try:
                    f_obj.close()
                except Exception:
                    pass
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Request failed: {url}")


def load_json_state(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        if not raw.strip():
            return default
        data = json.loads(raw)
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def save_json_state(path, data):
    try:
        if path == SIGNALS_STATE_FILE and isinstance(data, dict):
            now_ts = datetime.now(timezone.utc).timestamp()
            data = {k: (normalize_signal_record(v, now_ts=now_ts) if isinstance(v, dict) else v) for k, v in data.items()}
        with _StateFileLock():
            _write_json_atomic(path, data)
    except Exception as e:
        print(f"Failed to save state {path}: {e}")


def fmt_price(val):
    v = float(val)
    if abs(v) >= 10:
        formatted = f"{v:.2f}"
    elif abs(v) >= 1:
        formatted = f"{v:.3f}"
    elif abs(v) >= 0.01:
        formatted = f"{v:.4f}"
    else:
        formatted = f"{v:.6f}"
    return formatted.rstrip("0").rstrip(".") if "." in formatted else formatted


def clean_url(raw_url):
    if not raw_url:
        return None
    u = str(raw_url).strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        parsed = urlparse(u)
        return u if parsed.scheme in ("http", "https") and parsed.netloc else None
    except ValueError:
        return None


def calc_levels(entry, atr, direction):
    entry_f, atr_f = float(entry), float(atr)
    total_fee_mult = 1.0 + ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)
    max_sl_dist = entry_f * (max(0.8, float(OKX_MAX_SL_PCT)) / 100.0)
    sl_dist = min(atr_f * 1.35, max_sl_dist) if max_sl_dist > 0 else atr_f * 1.35
    if direction == "LONG":
        return round(entry_f - sl_dist, 6), round(entry_f + atr_f * 1.65 * total_fee_mult, 6), round(entry_f + atr_f * 2.85 * total_fee_mult, 6), round(entry_f + atr_f * 4.20 * total_fee_mult, 6)
    return round(entry_f + sl_dist, 6), round(entry_f - atr_f * 1.65 * total_fee_mult, 6), round(entry_f - atr_f * 2.85 * total_fee_mult, 6), round(entry_f - atr_f * 4.20 * total_fee_mult, 6)


def calc_pct_change(entry, target):
    return ((target - entry) / entry) * 100 if entry else 0.0


def has_valid_tp1_distance(entry, tp1):
    return bool(entry and entry > 0 and abs((tp1 - entry) / entry) * 100 >= MIN_TP1_PCT)


def calc_rr(entry, sl, target):
    risk = abs(entry - sl)
    if risk <= 0:
        return 0.0
    fee_cost = abs(entry) * ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)
    return max(0.0, abs(target - entry) - fee_cost) / risk


def enrich_indicators(df):
    out = df.copy()
    out["vol_ma20"] = out["volume"].rolling(20).mean()
    out["rsi"] = ta.rsi(out["close"], length=14)
    out["atr"] = ta.atr(out["high"], out["low"], out["close"], length=14)
    adx_df = ta.adx(out["high"], out["low"], out["close"], length=14)
    adx_col = next((c for c in adx_df.columns if c.startswith("ADX_")), None) if adx_df is not None and not adx_df.empty else None
    out["adx"] = adx_df[adx_col] if adx_col else pd.NA
    return out


def evaluate_row_filters(row, drop_stats=None, vol_mult=VOLUME_SPIKE_MULT, min_adx=MIN_ADX, require_adx=REQUIRE_ADX_FILTER, min_body=MIN_BODY_RATIO):
    vol_ma, atr, rsi_val, close_f = row["vol_ma20"], row["atr"], row["rsi"], float(row["close"])
    if pd.isna(vol_ma) or pd.isna(atr) or pd.isna(rsi_val) or float(vol_ma) <= 0 or close_f <= 0:
        return None
    if (float(atr) / close_f) * 100.0 > float(MAX_ATR_PCT):
        return None
    adx_val = row.get("adx", pd.NA)
    if require_adx and pd.notna(adx_val) and float(adx_val) < min_adx:
        return None
    if float(row["volume"]) / float(vol_ma) < vol_mult:
        return None
    candle_range = float(row["high"]) - float(row["low"])
    if candle_range <= 0 or abs(close_f - float(row["open"])) / candle_range < min_body:
        return None
    rsi_f = float(rsi_val)
    if row["close"] > row["open"] and 45.0 < rsi_f < MAX_RSI_LONG:
        return "LONG"
    if row["close"] < row["open"] and MIN_RSI_SHORT < rsi_f < 55.0:
        return "SHORT"
    return None


def passes_candle_quality(row, direction):
    o, h, l, c = float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"])
    rng = h - l
    if rng <= 0 or c <= 0:
        return False
    if abs(c - o) / rng < MIN_BODY_RATIO:
        return False
    wick_against = ((h - max(o, c)) / rng) if direction == "LONG" else ((min(o, c) - l) / rng)
    return wick_against <= MAX_WICK_AGAINST_RATIO


def get_spread_bps(symbol, tickers=None):
    t = (tickers or {}).get(symbol) or {}
    bid, ask = t.get("bid"), t.get("ask")
    if bid and ask and float(bid) > 0 and float(ask) >= float(bid):
        mid = (float(bid) + float(ask)) / 2.0
        return ((float(ask) - float(bid)) / mid) * 10000.0
    return None


def is_trading_hour_allowed(now_utc=None):
    dt = now_utc or datetime.now(timezone.utc)
    return dt.hour not in BLOCKED_HOURS_UTC


def fetch_btc_regime_explicit():
    try:
        ohlcv = exchange.fetch_ohlcv(BTC_FILTER_SYMBOL, timeframe=TIMEFRAME, limit=30)
        if not ohlcv or len(ohlcv) < 10:
            return "NEUTRAL", 0.0
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        prev_close, last_close = float(df["close"].iloc[-3]), float(df["close"].iloc[-2])
        if prev_close <= 0:
            return "NEUTRAL", 0.0
        move_pct = ((last_close - prev_close) / prev_close) * 100.0
        if move_pct >= MAX_BTC_IMPULSE_PCT_15M:
            return "BTC_PUMP", move_pct
        if move_pct <= -MAX_BTC_IMPULSE_PCT_15M:
            return "BTC_DUMP", move_pct
        return "NEUTRAL", move_pct
    except Exception:
        return "NEUTRAL", 0.0


def is_btc_regime_compatible(direction, btc_regime):
    if direction == "LONG" and btc_regime == "BTC_DUMP":
        return False
    if direction == "SHORT" and btc_regime == "BTC_PUMP":
        return False
    return True


def get_htf_trend_state(symbol, cache=None):
    if cache is not None and symbol in cache:
        return cache[symbol]
    try:
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe=HTF_TIMEFRAME, limit=60)
        if len(ohlcv_1h) < 52:
            res = (None, "1H Context: insufficient data")
        else:
            df_1h = pd.DataFrame(ohlcv_1h, columns=["timestamp", "open", "high", "low", "close", "volume"])
            ema20 = df_1h["close"].ewm(span=20, adjust=False).mean().iloc[-2]
            ema50 = df_1h["close"].ewm(span=50, adjust=False).mean().iloc[-2]
            if ema20 > ema50 * 1.001:
                res = ("LONG", "1H Trend: Bullish (LONG)")
            elif ema20 < ema50 * 0.999:
                res = ("SHORT", "1H Trend: Bearish (SHORT)")
            else:
                res = ("FLAT", "1H Trend: Range / Chop")
    except Exception:
        res = (None, "1H Context: unavailable")
    if cache is not None:
        cache[symbol] = res
    return res


def is_valid_crypto_perp(symbol, market=None, require_major=False):
    if not symbol or not str(symbol).endswith("/USDT:USDT"):
        return False
    base = str(symbol).split("/")[0].upper()
    if not re.fullmatch(r"[A-Z0-9]{2,12}", base) or base in EXCLUDED_BASES or any(base.startswith(p) for p in NON_CRYPTO_PREFIXES):
        return False
    if (STRICT_CRYPTO_WHITELIST or require_major) and base not in MAJOR_CRYPTO_BASES:
        return False
    if market is not None and (market.get("active") is False or market.get("linear") is False):
        return False
    return True


def get_binance_coins():
    try:
        data = http_request_with_retry("GET", "https://data-api.binance.vision/api/v3/exchangeInfo", timeout=12).json()
        return {s["baseAsset"].upper() for s in data.get("symbols", []) if s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"}
    except Exception:
        return set()


def get_bybit_coins(binance_coins):
    return set(binance_coins)


def get_mexc_coins():
    try:
        mexc = ccxt.mexc({"options": {"defaultType": "swap"}})
        markets = mexc.load_markets()
        return {m["base"].upper() for m in markets.values() if m.get("quote") == "USDT" and m.get("active")}
    except Exception:
        return set()


def build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins, okx_coins=None, rotation_idx=0):
    sym_u = str(clean_symbol or "").upper()
    candidates = []
    if sym_u in (bybit_coins or set()) and clean_url(BYBIT_REF_LINK):
        candidates.append((f"🟡 {sym_u} on Bybit", clean_url(BYBIT_REF_LINK)))
    if sym_u in (binance_coins or set()) and clean_url(BINANCE_REF_LINK):
        candidates.append((f"⚡ {sym_u} on Binance", clean_url(BINANCE_REF_LINK)))
    if sym_u in (mexc_coins or set()) and clean_url(MEXC_REF_LINK):
        candidates.append((f"🔵 {sym_u} on MEXC", clean_url(MEXC_REF_LINK)))
    if (okx_coins is None or sym_u in okx_coins) and clean_url(OKX_REF_LINK):
        candidates.append((f"🔥 {sym_u} on OKX", clean_url(OKX_REF_LINK)))
    if not candidates:
        return None
    shift = (int(rotation_idx or 0) + int(hashlib.md5(sym_u.encode("utf-8")).hexdigest()[:8], 16)) % len(candidates)
    ordered = candidates[shift:] + candidates[:shift]
    return {"inline_keyboard": [[{"text": label, "url": url} for label, url in ordered[:2]]]}


def estimate_usdt_volume(ticker_entry, market_entry=None):
    last_px = float(ticker_entry.get("last") or 0)
    base_vol = float(ticker_entry.get("baseVolume") or 0)
    quote_vol = float(ticker_entry.get("quoteVolume") or 0)
    contract_size = float((market_entry or {}).get("contractSize") or 1.0)
    if base_vol > 0 and last_px > 0:
        return base_vol * last_px
    if quote_vol > 0 and contract_size > 1.0 and last_px > 0:
        return quote_vol * contract_size * last_px
    return quote_vol


def get_top_symbols(tickers, markets=None):
    markets = markets or {}
    return [s for s, d in (tickers or {}).items() if is_valid_crypto_perp(s, markets.get(s)) and estimate_usdt_volume(d, markets.get(s)) >= MIN_24H_VOLUME]


# =====================================================================
# ГРАФИКИ И ОЗВУЧКА
# =====================================================================

def generate_chart(df, symbol, entry, tp1, tp2, tp3, sl, filename="chart.png", breakeven_active=False, initial_sl=None):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")
    line_vals = [entry, tp1, tp2, tp3, float(initial_sl if breakeven_active and initial_sl is not None else sl)]
    line_cols = ["#2962FF", "#00C853", "#00A844", "#007E33", "#FF1744"]
    fig, _ = mpf.plot(plot_df, type="candle", volume=True, style="charles", title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})", hlines=dict(hlines=line_vals, colors=line_cols, linestyle="--", linewidths=1.15), returnfig=True, figsize=(9.6, 5.4))
    try:
        fig.savefig(filename, dpi=150, bbox_inches="tight")
    finally:
        plt.close(fig)


def generate_clean_price_chart(df, symbol, filename="recap_market_chart.png"):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")
    fig, _ = mpf.plot(plot_df, type="candle", volume=True, style="charles", title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})", returnfig=True, figsize=(9, 5.0))
    try:
        fig.savefig(filename, dpi=150, bbox_inches="tight")
    finally:
        plt.close(fig)


def load_font(size, bold=False):
    paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if bold else ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def strip_html_tags(raw_html):
    return re.sub(r"</?(b|i|code)>", "", str(raw_html))


def wrap_text_lines(draw, text, font, max_width):
    lines = []
    for paragraph in str(text).split("\n"):
        cur = ""
        for w in paragraph.split(" "):
            trial = f"{cur} {w}".strip()
            if draw.textbbox((0, 0), trial, font=font)[2] <= max_width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return "\n".join(lines)


def _format_voiceover_for_tts(raw_text):
    txt = str(raw_text or "").replace("+", " плюс ").replace("-", " минус ")
    txt = re.sub(r"\bTP1\b", "первая цель", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bBE\b", "безубыток", txt)
    txt = re.sub(r"\bSL\b", "стоп", txt)
    return re.sub(r"\s+", " ", txt).strip()


async def _synthesize_tts_async(text, audio_path, voice, rate):
    await edge_tts.Communicate(text=text, voice=voice, rate=rate).save(audio_path)


def get_media_duration(media_path, default_dur=6.0):
    try:
        res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", media_path], capture_output=True, text=True)
        if res.returncode == 0 and res.stdout.strip():
            return max(1.0, float(res.stdout.strip()))
    except Exception:
        pass
    return default_dur


def generate_voiceover_audio(narration_text, audio_path="voiceover.mp3", voice=None, rate=None):
    spoken_text = _format_voiceover_for_tts(narration_text)
    if not spoken_text:
        return False
    primary_voice = (voice or TIKTOK_TTS_VOICE).strip()
    use_rate = (rate or TIKTOK_TTS_RATE).strip()
    for v_name in (primary_voice, TIKTOK_TTS_FALLBACK_VOICE):
        try:
            if os.path.exists(audio_path):
                os.remove(audio_path)
            asyncio.run(_synthesize_tts_async(spoken_text, audio_path, v_name, use_rate))
            if os.path.exists(audio_path) and os.path.getsize(audio_path) > 0:
                return True
        except Exception:
            continue
    if gTTS is not None:
        try:
            gTTS(text=spoken_text, lang="ru", slow=False).save(audio_path)
            return os.path.exists(audio_path) and os.path.getsize(audio_path) > 0
        except Exception:
            pass
    return False


# =====================================================================
# X И TIKTOK
# =====================================================================

def _fit_tweet_280(body_lines, footer_text):
    footer = (footer_text or "").strip()
    max_body = 280 - len(footer) - (2 if footer else 0)
    kept = []
    for line in body_lines:
        clean_line = re.sub(r"\s+", " ", str(line or "")).strip()
        if clean_line and len("\n".join(kept + [clean_line])) <= max_body:
            kept.append(clean_line)
    body = "\n".join(kept).strip()
    return f"{body}\n\n{footer}".strip() if footer else body


def dispatch_x_draft_to_telegram(tweet_text, context_label="DAILY 24H RECAP"):
    if not TIKTOK_DRAFT_CHAT_ID:
        return False
    r = http_request_with_retry(
        "POST",
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TIKTOK_DRAFT_CHAT_ID, "text": f"𝕏 <b>{context_label}</b>\n\n<code>{tweet_text}</code>", "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=20,
    )
    return bool(r.ok)


def _has_meaningful_recap_reason(summary, scanned_cache=None):
    total = int((summary or {}).get("total") or 0)
    okx_closed = int((summary or {}).get("okx_closed_24h") or 0)
    events = sum(int((summary or {}).get(k) or 0) for k in ("tp1", "tp2", "tp3", "be", "sl"))
    btc_chg = abs(float((summary or {}).get("btc_chg") or 0.0))
    eth_chg = abs(float((summary or {}).get("eth_chg") or 0.0))
    max_vol = max([float(x.get("vol_ratio") or 0.0) for x in (scanned_cache or []) if isinstance(x, dict)] or [0.0])
    return total > 0 or okx_closed > 0 or events > 0 or btc_chg >= 2.0 or eth_chg >= 2.5 or max_vol >= 2.5


def build_x_daily_recap_tweet(tickers, signals_state, scanned_cache=None, summary=None):
    summary = summary or collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
    btc_chg, eth_chg = float(summary.get("btc_chg") or 0.0), float(summary.get("eth_chg") or 0.0)
    top_deals = summary.get("top_deals") or []
    deals_str = ", ".join(f"${d['sym']} {d['pct']:+.1f}%" for d in top_deals[:3])
    tg_link = clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026"
    lines = [f"📊 24h Recap: BTC {btc_chg:+.1f}% | ETH {eth_chg:+.1f}%"]
    if deals_str:
        lines.append(f"Top: {deals_str}")
    if int(summary.get("total") or 0) > 0:
        lines.append(f"Sig {summary['total']}: TP1 {summary['tp1']} · BE {summary['be']} · SL {summary['sl']}")
    lines.append(f"Live: {tg_link}")
    return _fit_tweet_280(lines, "#Crypto #Trading")


def maybe_publish_daily_x_recap(tickers, signals_state, scanned_cache=None, slot_id=None, summary=None):
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_id is None:
        slot_type, slot_id = get_active_schedule_slot(now_utc)
        if slot_type not in ("evening", "weekly"):
            return False
    task_key = f"{slot_id}:x_recap"
    if _is_schedule_task_claimed(task_key, now_ts):
        return False
    summary = summary or collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
    if not _has_meaningful_recap_reason(summary, scanned_cache=scanned_cache):
        return False
    if not _claim_schedule_task(task_key, now_ts):
        return False
    tweet_text = build_x_daily_recap_tweet(tickers, signals_state, scanned_cache=scanned_cache, summary=summary)
    sent_ok = dispatch_x_draft_to_telegram(tweet_text)
    if ENABLE_X_AUTO_POST and X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET:
        try:
            client = tweepy.Client(consumer_key=X_API_KEY, consumer_secret=X_API_SECRET, access_token=X_ACCESS_TOKEN, access_token_secret=X_ACCESS_TOKEN_SECRET)
            client.create_tweet(text=tweet_text)
            _finalize_schedule_task(task_key, now_ts, ok=True)
            return True
        except Exception as e:
            print(f"X publish error: {e}")
    _finalize_schedule_task(task_key, now_ts, ok=sent_ok)
    return sent_ok


def sanitize_canvas_text(raw_text):
    txt = re.sub(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\u200d\ufe0f]", "", strip_html_tags(raw_text))
    return re.sub(r"\s+", " ", txt).strip()


def draw_recap_frame(width, height, step_idx, kicker, big_stat, headline, bullets, is_bull=True, progress=0.5, chart_img=None):
    bg = (9, 12, 20)
    accent = (16, 224, 140) if is_bull else (255, 78, 104)
    fg = (248, 250, 252)
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    bar_w = (width - 88) // 3
    for i in range(3):
        draw.rounded_rectangle([44 + i * (bar_w + 10), 40, 44 + (i + 1) * bar_w, 52], radius=5, fill=accent if i <= step_idx else (45, 56, 80))
    draw.text((44, 82), sanitize_canvas_text(kicker).upper(), fill=accent, font=load_font(28, bold=True))
    draw.text((44, 130), sanitize_canvas_text(big_stat), fill=fg, font=load_font(86, bold=True))
    draw.text((44, 240), wrap_text_lines(draw, sanitize_canvas_text(headline), load_font(44, bold=True), width - 88), fill=fg, font=load_font(44, bold=True))
    y = 390
    if chart_img is not None:
        c_w = width - 88
        c_h = min(620, int(chart_img.height * (c_w / chart_img.width)))
        zoom = 1.0 + 0.05 * progress
        crop_w, crop_h = max(1, int(chart_img.width / zoom)), max(1, int(chart_img.height / zoom))
        cropped = chart_img.crop(((chart_img.width - crop_w) // 2, (chart_img.height - crop_h) // 2, (chart_img.width + crop_w) // 2, (chart_img.height + crop_h) // 2)).resize((c_w, c_h), Image.Resampling.LANCZOS)
        img.paste(cropped, (44, y))
        y += c_h + 40
    for b in (bullets or [])[:3]:
        draw.text((44, y), f"▸ {sanitize_canvas_text(b)}", fill=fg, font=load_font(38, bold=True))
        y += 72
    return img


def render_tiktok_video_isolated(slides_spec, video_path="tiktok_reel.mp4", chart_path=None):
    fps, cut_dur = 30, 0.06
    tmp_dir = tempfile.mkdtemp(prefix="tt_fast_")
    chart_img = Image.open(chart_path).convert("RGB") if chart_path and os.path.exists(chart_path) else None
    try:
        video_segs, audio_files, durations = [], [], []
        for idx, spec in enumerate(slides_spec[:3]):
            raw_mp3 = os.path.join(tmp_dir, f"vo_{idx + 1}.mp3")
            has_vo = generate_voiceover_audio(spec.get("voiceover", ""), raw_mp3, rate=TIKTOK_TTS_RATE)
            seg_dur = round(max(6.5, min(9.8, (get_media_duration(raw_mp3) if has_vo else 7.5) + 0.3)), 2)
            if has_vo:
                audio_files.append(raw_mp3)
            f_dir = os.path.join(tmp_dir, f"s_{idx}")
            os.makedirs(f_dir, exist_ok=True)
            n_frames = max(12, int(round(seg_dur * 15)))
            for i in range(n_frames):
                frame = draw_recap_frame(1080, 1920, idx, spec["kicker"], spec["big_stat"], spec["headline"], spec.get("bullets", []), spec.get("is_bull", True), i / max(1, n_frames - 1), chart_img if spec.get("show_chart") else None)
                frame.save(os.path.join(f_dir, f"f_{i:04d}.png"))
            seg_mp4 = os.path.join(tmp_dir, f"v_{idx}.mp4")
            subprocess.run(["ffmpeg", "-y", "-framerate", "15", "-i", os.path.join(f_dir, "f_%04d.png"), "-vf", f"fps={fps},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-t", str(seg_dur), seg_mp4], capture_output=True, text=True)
            video_segs.append(seg_mp4)
            durations.append(seg_dur)
        d0, d1, d2 = durations
        off1, off2 = round(d0 - cut_dur, 3), round(d0 + d1 - 2 * cut_dur, 3)
        total_dur = round(d0 + d1 + d2 - 2 * cut_dur, 3)
        cmd = ["ffmpeg", "-y", "-i", video_segs[0], "-i", video_segs[1], "-i", video_segs[2]]
        if len(audio_files) == 3:
            concat_txt = os.path.join(tmp_dir, "a.txt")
            _write_text_atomic(concat_txt, "".join(f"file '{af}'\n" for af in audio_files))
            merged_audio = os.path.join(tmp_dir, "m.mp3")
            subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", merged_audio], capture_output=True, text=True)
            cmd += ["-i", merged_audio, "-filter_complex", f"[0:v][1:v]xfade=transition=fade:duration={cut_dur}:offset={off1}[v01];[v01][2:v]xfade=transition=fade:duration={cut_dur}:offset={off2},format=yuv420p[v]", "-map", "[v]", "-map", "3:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-t", str(total_dur), video_path]
        else:
            cmd += ["-filter_complex", f"[0:v][1:v]xfade=transition=fade:duration={cut_dur}:offset={off1}[v01];[v01][2:v]xfade=transition=fade:duration={cut_dur}:offset={off2},format=yuv420p[v]", "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-t", str(total_dur), video_path]
        res = subprocess.run(cmd, capture_output=True, text=True)
        return res.returncode == 0 and os.path.exists(video_path) and os.path.getsize(video_path) > 0
    finally:
        if chart_img:
            chart_img.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


# =====================================================================
# ЕДИНАЯ СТАТИСТИКА И ОТЧЁТЫ В TELEGRAM (С УЧЁТОМ OKX)
# =====================================================================

def _extract_record_event_ts(rec):
    last_ev = rec.get("last_event") if isinstance(rec.get("last_event"), dict) else {}
    return float(last_ev.get("ts") or rec.get("closed_at") or 0.0)


def _extract_record_published_ts(rec):
    if rec.get("published_at") and float(rec["published_at"]) > 0:
        return float(rec["published_at"])
    if rec.get("candle_ts") and float(rec["candle_ts"]) > 0:
        return float(rec["candle_ts"]) / 1000.0
    return 0.0


def _collect_window_signal_records(signals_state, window_hours=None, now_ts=None):
    ts_now = float(now_ts or datetime.now(timezone.utc).timestamp())
    cutoff_ts = (ts_now - float(window_hours) * 3600.0) if window_hours else None
    merged = {}
    log_raw = load_json_state(SIGNALS_LOG_FILE, {"items": {}})
    if isinstance(log_raw, dict):
        for k, v in (log_raw.get("items") or {}).items():
            if isinstance(v, dict):
                merged[k] = dict(v)
    for k, v in (signals_state or {}).items():
        if isinstance(v, dict):
            base = merged.get(k) or {}
            combined = {**base, **v}
            combined["reported"] = sorted(set((base.get("reported") or []) + (v.get("reported") or [])))
            merged[k] = combined
    pub_recs, ev_recs, seen = [], [], set()
    for rec in merged.values():
        if not isinstance(rec, dict) or not rec.get("message_id"):
            continue
        sym = str(rec.get("symbol") or "").upper()
        if not is_valid_crypto_perp(sym):
            continue
        uid = f"{sym}:{str(rec.get('direction') or '').upper()}:{int(rec['message_id'])}"
        if uid in seen:
            continue
        seen.add(uid)
        pub_ts, ev_ts = _extract_record_published_ts(rec), _extract_record_event_ts(rec)
        if cutoff_ts is None or (pub_ts > 0 and cutoff_ts <= pub_ts <= ts_now + 3600):
            pub_recs.append((pub_ts, rec))
        if cutoff_ts is None or (ev_ts > 0 and cutoff_ts <= ev_ts <= ts_now + 3600):
            ev_recs.append((ev_ts or pub_ts, rec))
    return [r for _, r in sorted(pub_recs, reverse=True)], [r for _, r in sorted(ev_recs, reverse=True)]


def collect_published_signal_stats(signals_state, window_hours=None):
    pub_recs, _ = _collect_window_signal_records(signals_state, window_hours=window_hours)
    total = tp1 = tp2 = tp3 = be = sl = 0
    for rec in pub_recs:
        total += 1
        rep = set(rec.get("reported") or [])
        has_tp1 = ("tp1" in rep) or bool(rec.get("breakeven_active")) or ("be" in rep)
        if has_tp1:
            tp1 += 1
        if "tp2" in rep:
            tp2 += 1
        if "tp3" in rep:
            tp3 += 1
        if "be" in rep:
            be += 1
        if "sl" in rep and not has_tp1 and "be" not in rep:
            sl += 1
    return {"total": total, "tp1": tp1, "tp2": tp2, "tp3": tp3, "be": be, "sl": sl}


def _calc_honest_deal_move_pct(rec):
    entry = float(rec.get("entry") or 0.0)
    if entry <= 0:
        return None, "OPEN"
    rep = set(rec.get("reported") or [])
    has_tp1 = "tp1" in rep or bool(rec.get("breakeven_active")) or "be" in rep
    init_sl = float(rec.get("initial_sl") if rec.get("initial_sl") is not None else (rec.get("sl") or 0.0))
    if "sl" in rep and not has_tp1 and "be" not in rep:
        return -abs((init_sl - entry) / entry) * 100.0 if init_sl > 0 else -1.5, "SL"
    tp1_pct = abs((float(rec.get("tp1") or entry) - entry) / entry) * 100.0
    if "tp3" in rep:
        return tp1_pct * 1.6, "TP3"
    if "tp2" in rep:
        return tp1_pct * 1.1, "TP2"
    if "be" in rep:
        return tp1_pct * 0.5 + float(OKX_BE_BUFFER_PCT) * 0.5, "BE"
    return (tp1_pct * 0.5, "TP1") if has_tp1 else (None, "OPEN")


def collect_24h_honest_deal_summary(signals_state, scanned_cache=None, tickers=None):
    pub_24h, _ = _collect_window_signal_records(signals_state, window_hours=24)
    stats_24h = collect_published_signal_stats(signals_state, window_hours=24)
    okx_24h = fetch_closed_okx_24h_summary()
    open_cnt = sum(1 for r in pub_24h if not bool(r.get("closed")))
    top_deals, net_sum = [], 0.0
    for rec in pub_24h:
        pct, stage = _calc_honest_deal_move_pct(rec)
        if pct is not None:
            net_sum += pct
            top_deals.append({"sym": str(rec.get("symbol") or "").split("/")[0].upper(), "dir": rec.get("direction", "LONG"), "pct": pct, "stage": stage, "rec": rec})
    top_deals.sort(key=lambda x: x["pct"], reverse=True)
    vol_spikes = sorted([(str(x["symbol"]).split("/")[0].upper(), float(x.get("vol_ratio") or 0.0)) for x in (scanned_cache or []) if isinstance(x, dict) and x.get("symbol")], key=lambda x: x[1], reverse=True)
    max_vol_str = f"${vol_spikes[0][0]} x{vol_spikes[0][1]:.1f}" if vol_spikes else "x1.5+"
    btc_chg = float(((tickers or {}).get("BTC/USDT:USDT") or {}).get("percentage") or 0.0)
    eth_chg = float(((tickers or {}).get("ETH/USDT:USDT") or {}).get("percentage") or 0.0)
    chart_file = _state_path("tt_recap_chart.png")
    chart_built = False
    cache_by_sym = {str(x["symbol"]): x["df"] for x in (scanned_cache or []) if isinstance(x, dict) and x.get("symbol") and x.get("df") is not None}
    if cache_by_sym:
        pick_sym = top_deals[0]["rec"]["symbol"] if top_deals and top_deals[0]["rec"].get("symbol") in cache_by_sym else next(iter(cache_by_sym.keys()))
        generate_clean_price_chart(cache_by_sym[pick_sym], pick_sym, filename=chart_file)
        chart_built = os.path.exists(chart_file)
    return {
        **stats_24h, "open": open_cnt, "net_pct_sum": net_sum, "top_deals": top_deals[:3],
        "btc_chg": btc_chg, "eth_chg": eth_chg, "max_vol_str": max_vol_str,
        "chart_path": chart_file if chart_built else None,
        "okx_closed_24h": int(okx_24h.get("closed_count") or 0),
        "okx_pnl_24h": float(okx_24h.get("realized_pnl") or 0.0),
        "okx_wins_24h": int(okx_24h.get("wins") or 0),
        "okx_losses_24h": int(okx_24h.get("losses") or 0),
    }


def generate_daily_deals_recap_reel(summary, scanned_cache=None):
    if not _has_meaningful_recap_reason(summary, scanned_cache=scanned_cache):
        return False
    btc_chg, eth_chg = float(summary.get("btc_chg") or 0.0), float(summary.get("eth_chg") or 0.0)
    total, tp1, be, sl = int(summary.get("total") or 0), int(summary.get("tp1") or 0), int(summary.get("be") or 0), int(summary.get("sl") or 0)
    top_deals = summary.get("top_deals") or []
    tg_short = (clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026").replace("https://", "")
    slides = [
        {"kicker": "РЫНОК 24Ч", "big_stat": f"BTC {btc_chg:+.1f}%", "headline": f"ETH {eth_chg:+.1f}% • {summary.get('max_vol_str', '')}", "bullets": ["Фильтр 1H + ADX", "Только импульс"], "voiceover": f"Биткоин {btc_chg:+.1f}%, эфир {eth_chg:+.1f}%. Пик объёма {summary.get('max_vol_str', '')}.", "is_bull": (btc_chg + eth_chg) >= 0},
        {"kicker": "СЕТАПЫ", "big_stat": f"{summary.get('net_pct_sum', 0.0):+.1f}%", "headline": "Отработка уровней", "bullets": [f"${d['sym']} {d['pct']:+.1f}% ({d['stage']})" for d in top_deals] or ["Ждём чистый вход"], "voiceover": (f"Лучший ход: {top_deals[0]['sym']} {top_deals[0]['pct']:+.1f}%." if top_deals else "Рынок в отборе, без лишних входов."), "show_chart": bool(summary.get("chart_path")), "is_bull": float(summary.get("net_pct_sum") or 0.0) >= 0},
        {"kicker": "ИТОГ", "big_stat": f"{total} SIG", "headline": f"TP1 {tp1} · BE {be} · SL {sl}", "bullets": [f"Канал: {tg_short}", "Стоп в БУ после TP1"], "voiceover": f"За сутки {total} сигналов, стопов {sl}. Все апдейты в Telegram.", "is_bull": sl == 0},
    ]
    video_path, caption_path = _state_path("tiktok_reel.mp4"), _state_path("tiktok_caption.txt")
    try:
        if not render_tiktok_video_isolated(slides, video_path=video_path, chart_path=summary.get("chart_path")):
            return False
        _write_text_atomic(caption_path, f"24ч: BTC {btc_chg:+.1f}% | {tg_short} #крипта #трейдинг"[:150])
        if not publish_to_tiktok(video_path, caption_path):
            return dispatch_tiktok_draft(video_path, caption_path)
        return True
    finally:
        for p in (video_path, caption_path, summary.get("chart_path")):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def publish_to_tiktok(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    if not ENABLE_TIKTOK_AUTO_POST or not TIKTOK_ACCESS_TOKEN or not os.path.exists(video_path):
        return False
    title_text = open(caption_path, encoding="utf-8").read().strip()[:150]
    file_size = os.path.getsize(video_path)
    headers = {"Authorization": f"Bearer {TIKTOK_ACCESS_TOKEN}", "Content-Type": "application/json; charset=UTF-8"}
    endpoint = "https://open.tiktokapis.com/v2/post/publish/video/init/" if TIKTOK_PUBLISH_MODE == "DIRECT" else "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
    payload = {"source_info": {"source": "FILE_UPLOAD", "video_size": file_size, "chunk_size": file_size, "total_chunk_count": 1}}
    if TIKTOK_PUBLISH_MODE == "DIRECT":
        payload["post_info"] = {"title": title_text, "privacy_level": TIKTOK_PRIVACY_LEVEL, "disable_duet": False, "disable_comment": False, "disable_stitch": False}
    try:
        init_resp = http_request_with_retry("POST", endpoint, headers=headers, json=payload, timeout=30)
        upload_url = (init_resp.json() or {}).get("data", {}).get("upload_url")
        if not init_resp.ok or not upload_url:
            return False
        up_resp = http_request_with_retry("PUT", upload_url, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{file_size - 1}/{file_size}"}, data=open(video_path, "rb").read(), timeout=90)
        return bool(up_resp.ok)
    except Exception:
        return False


def dispatch_tiktok_draft(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    if not TIKTOK_DRAFT_CHAT_ID:
        return True
    cap = open(caption_path, encoding="utf-8").read()
    r = http_request_with_retry("POST", f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo", data={"chat_id": TIKTOK_DRAFT_CHAT_ID, "caption": f"🎬 <b>TIKTOK DRAFT</b>\n<code>{cap}</code>", "parse_mode": "HTML"}, file_factory=lambda: {"video": open(video_path, "rb")}, timeout=45)
    return bool(r.ok)


def maybe_generate_tiktok_reels(symbols, candidate_signals=None, scanned_cache=None, signals_state=None, tickers=None, slot_id=None, summary=None):
    if not ENABLE_TIKTOK_REELS:
        return 0
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_id is None:
        slot_type, slot_id = get_active_schedule_slot(now_utc)
        if slot_type not in ("evening", "weekly"):
            return 0
    task_key = f"{slot_id}:tiktok_recap"
    if _is_schedule_task_claimed(task_key, now_ts):
        return 0
    summary = summary or collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
    if not _has_meaningful_recap_reason(summary, scanned_cache=scanned_cache):
        return 0
    if not _claim_schedule_task(task_key, now_ts):
        return 0
    ok = generate_daily_deals_recap_reel(summary, scanned_cache=scanned_cache)
    _finalize_schedule_task(task_key, now_ts, ok=ok)
    return 1 if ok else 0


# =====================================================================
# TELEGRAM СИГНАЛЫ, ОТЧЁТЫ И ДАЙДЖЕСТЫ
# =====================================================================

def post_channel_message(text, reply_to_message_id=None):
    body = {"chat_id": CHANNEL_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_to_message_id:
        body["reply_to_message_id"] = int(reply_to_message_id)
        body["allow_sending_without_reply"] = True
    try:
        return http_request_with_retry("POST", f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=body, timeout=20)
    except Exception as e:
        class _ErrResp:
            ok, status_code, text = False, 599, str(e)
        return _ErrResp()


def send_telegram_signal(symbol, direction, entry, tp1, tp2, tp3, sl, vol_ratio, rsi_val, adx_val, htf_text, binance_coins, bybit_coins, mexc_coins, okx_coins=None, rotation_idx=0, exec_meta=None, chart_path="chart.png"):
    clean_symbol = symbol.split("/")[0].upper()
    emoji = "🟢" if direction == "LONG" else "🔴"
    exec_line = f"⚙️ <b>OKX:</b> {int(exec_meta['leverage'])}x | <code>${float(exec_meta['margin_usd']):.2f}</code>\n" if isinstance(exec_meta, dict) and exec_meta.get("leverage") else ""
    caption = (
        f"{emoji} <b>#{clean_symbol} ({direction})</b>\n"
        f"🧭 <i>{htf_text}</i>\n{exec_line}"
        f"📊 Vol <b>x{vol_ratio:.1f}</b> | RSI <b>{rsi_val:.1f}</b> | ADX <b>{float(adx_val):.1f}</b>\n"
        f"💰 Entry <code>{fmt_price(entry)}</code>\n"
        f"🎯 TP1 <code>{fmt_price(tp1)}</code> (<code>{calc_pct_change(entry, tp1):+.2f}%</code>)\n"
        f"🎯 TP2 <code>{fmt_price(tp2)}</code> (<code>{calc_pct_change(entry, tp2):+.2f}%</code>)\n"
        f"🎯 TP3 <code>{fmt_price(tp3)}</code> (<code>{calc_pct_change(entry, tp3):+.2f}%</code>)\n"
        f"🔴 SL <code>{fmt_price(sl)}</code> (<code>{calc_pct_change(entry, sl):+.2f}%</code>)"
    )
    payload = {"chat_id": CHANNEL_ID, "caption": caption, "parse_mode": "HTML"}
    markup = build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins, okx_coins=okx_coins, rotation_idx=rotation_idx)
    if markup:
        payload["reply_markup"] = json.dumps(markup)
    r = http_request_with_retry("POST", f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto", data=payload, file_factory=lambda: {"photo": open(chart_path, "rb")}, timeout=25)
    if not r.ok:
        return None
    msg_id = ((r.json() or {}).get("result") or {}).get("message_id")
    return int(msg_id) if msg_id is not None else None


def _format_compact_tail_stats(s_7d, s_30d):
    parts = []
    if s_7d["total"] > 0:
        parts.append(f"7d: {s_7d['total']} (TP1 {s_7d['tp1']} · BE {s_7d['be']} · SL {s_7d['sl']})")
    if s_30d["total"] > 0:
        parts.append(f"30d: {s_30d['total']} (TP1 {s_30d['tp1']} · BE {s_30d['be']} · SL {s_30d['sl']})")
    return f"\n<code>{' | '.join(parts)}</code>" if parts else ""


def send_scheduled_digests(tickers, signals_state=None, slot_type=None, slot_id=None):
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_type is None or slot_id is None:
        slot_type, slot_id = get_active_schedule_slot(now_utc)
    if slot_type not in ("morning", "evening", "weekly"):
        return False, False
    task_key = f"{slot_id}:tg_digest"
    if _is_brief_slot_already_sent(slot_type, now_utc) or _is_schedule_task_claimed(task_key, now_ts):
        return False, False
    if not _claim_schedule_task(task_key, now_ts, meta={"slot_type": slot_type}):
        return False, False

    btc = (tickers or {}).get("BTC/USDT:USDT", {})
    eth = (tickers or {}).get("ETH/USDT:USDT", {})
    btc_price, btc_chg = float(btc.get("last") or 0), float(btc.get("percentage") or 0)
    eth_price, eth_chg = float(eth.get("last") or 0), float(eth.get("percentage") or 0)
    s_24h = collect_published_signal_stats(signals_state or {}, window_hours=24)
    s_7d = collect_published_signal_stats(signals_state or {}, window_hours=24 * 7)
    s_30d = collect_published_signal_stats(signals_state or {}, window_hours=24 * 30)
    okx_24h = fetch_closed_okx_24h_summary(now_ts=now_ts)

    dt_local = _brief_local_dt(now_utc)
    tz_sign = "+" if BRIEF_TZ_OFFSET_HOURS >= 0 else ""
    header = f"{'🗓️ WEEKLY' if slot_type == 'weekly' else ('🌆 WRAP' if slot_type == 'evening' else '☀️ BRIEF')} ({dt_local.strftime('%Y-%m-%d %H:%M')} UTC{tz_sign}{BRIEF_TZ_OFFSET_HOURS})"
    sig_block = (
        f"🎯 <b>24h ({s_24h['total']} sig):</b> TP1 {s_24h['tp1']} · TP2 {s_24h['tp2']} · TP3 {s_24h['tp3']} · BE {s_24h['be']} · SL {s_24h['sl']}{_format_compact_tail_stats(s_7d, s_30d)}"
        if s_24h["total"] > 0 else f"🎯 <b>24h:</b> 0 sig{_format_compact_tail_stats(s_7d, s_30d)}"
    )
    okx_line = ""
    if int(okx_24h.get("closed_count") or 0) > 0:
        pnl_v = float(okx_24h.get("realized_pnl") or 0.0)
        okx_line = f"\n🏦 <b>OKX 24h:</b> {okx_24h['closed_count']} closed (W {okx_24h['wins']} / L {okx_24h['losses']}) | PnL <code>{pnl_v:+.2f} USDT</code>"
    text = f"<b>{header}</b>\n\n₿ BTC <code>${fmt_price(btc_price)}</code> ({btc_chg:+.2f}%)\nΞ ETH <code>${fmt_price(eth_price)}</code> ({eth_chg:+.2f}%)\n\n{sig_block}{okx_line}"
    r = post_channel_message(text)
    _finalize_schedule_task(task_key, now_ts, ok=bool(r.ok))
    return bool(r.ok), False


def run_scheduled_slot_tasks(tickers, symbols, signals_state, scanned_cache=None, candidate_signals=None):
    now_utc = datetime.now(timezone.utc)
    slot_type, slot_id = get_active_schedule_slot(now_utc)
    if not slot_type or not slot_id:
        return False, 0, 0
    digest_sent, _ = send_scheduled_digests(tickers, signals_state=signals_state, slot_type=slot_type, slot_id=slot_id)
    x_posts_sent = tt_reels_sent = 0
    if slot_type in ("evening", "weekly"):
        summary = collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
        if maybe_publish_daily_x_recap(tickers, signals_state, scanned_cache=scanned_cache, slot_id=slot_id, summary=summary):
            x_posts_sent = 1
        tt_reels_sent = maybe_generate_tiktok_reels(symbols, candidate_signals=candidate_signals, scanned_cache=scanned_cache, signals_state=signals_state, tickers=tickers, slot_id=slot_id, summary=summary)
    return digest_sent, x_posts_sent, tt_reels_sent


def analyze_symbol(df, symbol, htf_cache=None, drop_stats=None):
    if len(df) < 25:
        return None
    last = df.iloc[-2]
    direction = evaluate_row_filters(last, drop_stats=drop_stats)
    if not direction or not passes_candle_quality(last, direction):
        return None
    htf_dir, htf_text = get_htf_trend_state(symbol, cache=htf_cache)
    if REQUIRE_HTF_TREND and htf_dir != direction:
        return None
    entry, atr = float(last["close"]), float(last["atr"])
    sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
    if not has_valid_tp1_distance(entry, tp1):
        return None
    if calc_rr(entry, sl, tp1) < float(MIN_NET_RR_TP1) or calc_rr(entry, sl, tp2) < float(MIN_NET_RR_TP2):
        return None
    cand = {
        "symbol": symbol, "df": df, "direction": direction, "candle_ts": int(last["timestamp"]),
        "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3,
        "vol_ratio": float(last["volume"]) / float(last["vol_ma20"]),
        "rsi": float(last["rsi"]), "adx": last.get("adx", pd.NA), "htf_text": htf_text,
    }
    cand["quality_score"] = calc_signal_quality_score(cand)
    if cand["quality_score"] < float(MIN_QUALITY_SCORE):
        return None
    cand["confluence_pct"] = calc_confluence_pct(cand, htf_dir=htf_dir)
    return cand


def main():
    if not TELEGRAM_TOKEN or not CHANNEL_ID:
        print("TELEGRAM_TOKEN or CHANNEL_ID missing.")
        return

    lock = SingleRunFileLock()
    if not lock.acquire():
        print("Another bot.py instance is already running; exiting.")
        return

    try:
        now_utc = datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        signals_state = load_json_state(SIGNALS_STATE_FILE, {})
        sent_events = load_json_state(SENT_EVENTS_STATE_FILE, {})

        state_changed = sanitize_loaded_signals_state(signals_state, now_ts, sent_events=sent_events)

        markets = exchange.load_markets() or {}
        tickers = exchange.fetch_tickers() or {}
        symbols = get_top_symbols(tickers, markets=markets)

        if monitor_and_manage_okx_positions(signals_state, sent_events, tickers=tickers) or state_changed:
            save_json_state(SIGNALS_STATE_FILE, signals_state)
            save_json_state(SENT_EVENTS_STATE_FILE, sent_events)
        _sync_signals_log_outcomes(signals_state)

        live_open_symbols = _get_live_open_symbols(trading_exchange) if trading_exchange is not None else set()
        attempted_symbols_this_run = set()

        binance_coins = get_binance_coins()
        bybit_coins = get_bybit_coins(binance_coins)
        mexc_coins = get_mexc_coins()
        okx_coins = {s.split("/")[0].upper() for s in symbols if "/USDT:USDT" in s}

        candidate_signals, scanned_cache, htf_cache = [], [], {}
        for sym in symbols:
            try:
                ohlcv = exchange.fetch_ohlcv(sym, timeframe=TIMEFRAME, limit=120)
                if not ohlcv or len(ohlcv) < 25:
                    continue
                df = enrich_indicators(pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]))
                last = df.iloc[-2]
                vol_ma = last["vol_ma20"]
                vol_ratio = float(last["volume"]) / float(vol_ma) if pd.notna(vol_ma) and float(vol_ma) > 0 else 0.0
                scanned_cache.append({"symbol": sym, "df": df, "vol_ratio": vol_ratio})
                cand = analyze_symbol(df, sym, htf_cache=htf_cache)
                if cand:
                    candidate_signals.append(cand)
            except Exception as e:
                print(f"Scan error for {sym}: {e}")

        btc_regime, btc_move = fetch_btc_regime_explicit()
        hour_allowed = is_trading_hour_allowed(now_utc)
        print(f"BTC regime: {btc_regime} ({btc_move:+.2f}%) | hour_allowed={hour_allowed} | scanned={len(scanned_cache)} | state_dir={BOT_STATE_DIR}")

        candidate_signals.sort(key=calc_signal_quality_score, reverse=True)
        signals_sent = 0
        if hour_allowed:
            for cand in candidate_signals:
                if signals_sent >= MAX_SIGNALS_PER_RUN:
                    break
                sym, direction = cand["symbol"], cand["direction"]
                if sym in attempted_symbols_this_run:
                    continue
                if not is_btc_regime_compatible(direction, btc_regime):
                    print(f"Skipping {sym} ({direction}): incompatible with {btc_regime}.")
                    continue
                if has_recent_symbol_sl(signals_state, sym, now_ts):
                    print(f"Skipping {sym}: recent SL cooldown active.")
                    continue
                spr = get_spread_bps(sym, tickers=tickers)
                if spr is not None and spr > float(OKX_MAX_SPREAD_BPS):
                    print(f"Skipping {sym}: spread {spr:.2f} bps > {OKX_MAX_SPREAD_BPS:.2f}.")
                    continue
                sig_key = f"{sym}:{direction}:{cand['candle_ts']}"
                if sig_key in signals_state or has_active_position_for_symbol(signals_state, sym, live_open_symbols, sent_events, direction):
                    continue

                attempted_symbols_this_run.add(sym)

                # 1) Сначала исполняем ордер на OKX
                okx_trade = execute_okx_entry_for_signal(cand, markets=markets, signals_state=signals_state)
                if trading_exchange is not None and not okx_trade and not ALLOW_SIGNAL_WITHOUT_OKX_FILL:
                    print(f"Skipping TG/DM for {sym}: OKX entry not filled.")
                    continue

                # сохраняем открытую позицию до графика и Telegram
                if okx_trade:
                    signals_state[sig_key] = {
                        "symbol": sym, "direction": direction, "candle_ts": cand["candle_ts"], "published_at": now_ts,
                        "entry": cand["entry"], "sl": cand["sl"], "tp1": cand["tp1"], "tp2": cand["tp2"], "tp3": cand["tp3"],
                        "reported": [], "okx_trade": okx_trade,
                    }
                    save_json_state(SIGNALS_STATE_FILE, signals_state)

                exec_meta = {"leverage": okx_trade["leverage"], "margin_usd": okx_trade["margin_usd"]} if isinstance(okx_trade, dict) else None
                chart_file = _state_path("chart.png")
                generate_chart(cand["df"], sym, cand["entry"], cand["tp1"], cand["tp2"], cand["tp3"], cand["sl"], filename=chart_file)

                # 2) Только после подтверждённого входа шлём сигнал в канал и DM
                msg_id = send_telegram_signal(
                    sym, direction, cand["entry"], cand["tp1"], cand["tp2"], cand["tp3"], cand["sl"],
                    cand["vol_ratio"], cand["rsi"], cand["adx"], cand["htf_text"],
                    binance_coins, bybit_coins, mexc_coins, okx_coins=okx_coins, rotation_idx=signals_sent, exec_meta=exec_meta, chart_path=chart_file,
                )
                if msg_id is not None:
                    confluence_pct = int(cand.get("confluence_pct") or calc_confluence_pct(cand))
                    send_private_signal_dm(direction, confluence_pct)
                    rec_now = normalize_signal_record({
                        "symbol": sym, "direction": direction, "candle_ts": cand["candle_ts"],
                        "published_at": float(datetime.now(timezone.utc).timestamp()),
                        "entry": cand["entry"], "sl": cand["sl"], "tp1": cand["tp1"], "tp2": cand["tp2"], "tp3": cand["tp3"],
                        "message_id": int(msg_id), "reported": [], "okx_trade": okx_trade,
                    }, now_ts=now_ts)
                    signals_state[sig_key] = rec_now
                    _record_published_signal_in_log(sig_key, rec_now)
                    live_open_symbols.add(sym)
                    signals_sent += 1
                    save_json_state(SIGNALS_STATE_FILE, signals_state)
                    save_json_state(SENT_EVENTS_STATE_FILE, sent_events)

        run_scheduled_slot_tasks(tickers, symbols, signals_state, scanned_cache=scanned_cache, candidate_signals=candidate_signals)
    finally:
        lock.release()


if __name__ == "__main__":
    main()
