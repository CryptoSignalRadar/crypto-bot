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
from datetime import datetime, timezone
from urllib.parse import urlparse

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
X_VIDEO_MIN_PROFIT_PCT = 3.5

# Strict scheduled UTC slots (single source of truth for Morning & Evening runs)
MORNING_SLOT_HOUR_UTC = int(os.environ.get("MORNING_SLOT_HOUR_UTC") or "8")
MORNING_SLOT_MAX_MINUTE_UTC = int(os.environ.get("MORNING_SLOT_MAX_MINUTE_UTC") or "29")
EVENING_SLOT_HOUR_UTC = int(os.environ.get("EVENING_SLOT_HOUR_UTC") or "19")
EVENING_SLOT_MAX_MINUTE_UTC = int(os.environ.get("EVENING_SLOT_MAX_MINUTE_UTC") or "29")

# Legacy aliases kept for compatibility
SOCIAL_DAILY_WINDOW_START_UTC = EVENING_SLOT_HOUR_UTC
SOCIAL_DAILY_WINDOW_END_UTC = EVENING_SLOT_HOUR_UTC
X_DAILY_POST_STATE_FILE = ".last_x_daily_post_date.txt"

# Unified idempotent slot registry (commit this file in GitHub Actions workflow alongside .active_signals.json)
SCHEDULE_SLOTS_STATE_FILE = ".schedule_slots_state.json"
DAILY_RISK_STATE_FILE = ".daily_risk_state.json"

# Capital growth target & risk guardrails
TARGET_EQUITY_USD = float(os.environ.get("TARGET_EQUITY_USD") or "150000.0")
OKX_MAX_DAILY_LOSS_PCT = float(os.environ.get("OKX_MAX_DAILY_LOSS_PCT") or "3.5")
OKX_MAX_CONSECUTIVE_SL = int(float(os.environ.get("OKX_MAX_CONSECUTIVE_SL") or "2"))
MAX_ATR_PCT = float(os.environ.get("MAX_ATR_PCT") or "2.6")
MIN_NET_RR_TP1 = float(os.environ.get("MIN_NET_RR_TP1") or "1.25")
MIN_NET_RR_TP2 = float(os.environ.get("MIN_NET_RR_TP2") or "2.2")

# OKX live execution settings — conservative capital-growth & anti-liquidation guardrails
OKX_API_KEY = (os.environ.get("OKX_API_KEY") or "").strip()
OKX_SECRET_KEY = (os.environ.get("OKX_SECRET_KEY") or "").strip()
OKX_PASSPHRASE = (os.environ.get("OKX_PASSPHRASE") or "").strip()
OKX_AUTO_TRADE_DEFAULT = True
ENABLE_OKX_AUTO_TRADE = (
    (os.environ.get("ENABLE_AUTO_TRADE") or ("true" if OKX_AUTO_TRADE_DEFAULT else "false"))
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
OKX_MAX_OPEN_POSITIONS = int(float(os.environ.get("OKX_MAX_OPEN_POSITIONS") or "2"))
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
REENTRY_COOLDOWN_HOURS = 12.0
REENTRY_LOOKBACK_HOURS = float(os.environ.get("REENTRY_LOOKBACK_HOURS") or "24.0")
UPDATE_DEDUP_COOLDOWN_HOURS = 24.0

# Voiceover settings
TTS_VOICE = "en-US-AndrewNeural"
TTS_RATE = "-4%"
TIKTOK_TTS_VOICE = (os.environ.get("TIKTOK_TTS_VOICE") or "ru-RU-SvetlanaNeural").strip()
TIKTOK_TTS_FALLBACK_VOICE = "ru-RU-DmitryNeural"
TIKTOK_TTS_RATE = (os.environ.get("TIKTOK_TTS_RATE") or "-2%").strip()

TIMEFRAME = "15m"
HTF_TIMEFRAME = "1h"
MIN_24H_VOLUME = 15_000_000
MIN_TP1_PCT = 0.75
FEE_BUFFER_PCT = 0.12
SLIPPAGE_BUFFER_PCT = 0.08

VOLUME_SPIKE_MULT = 1.95
MIN_BODY_RATIO = 0.45
MAX_RSI_LONG = 63.0
MIN_RSI_SHORT = 37.0
REQUIRE_HTF_TREND = True
REQUIRE_ADX_FILTER = True
MIN_ADX = 23.0
MAX_SIGNALS_PER_RUN = 1

ENABLE_SCENARIO_B_WATCH = False
WATCHLIST_24H_MIN_MOVE_PCT = 6.0
WATCHLIST_EARLY_VOL_MULT = 1.8
WATCHLIST_EARLY_ADX = 18.0
WATCHLIST_COOLDOWN_HOURS = 8
WATCHLIST_MIN_COINS = 4
WATCHLIST_STATE_FILE = ".last_24h_watch_ts.txt"

ENABLE_24H_BACKTEST_LOG = False
BACKTEST_24H_STATE_FILE = ".last_24h_backtest_date.txt"

RADAR_SPIKE_MULT = 2.6
RADAR_MIN_COINS = 8
RADAR_COOLDOWN_HOURS = 6
RADAR_MIN_GAP_HOURS = 6.0
RADAR_STATE_FILE = ".last_radar_ts.txt"
RADAR_SLOT_STATE_FILE = ".last_radar_slot.txt"

LOOKBACK_24H_BARS = 96
LOOKBACK_7D_BARS = 672
LOOKBACK_30D_BARS = 2880

ENABLE_QUIET_CONTENT = False
QUIET_CARD_INTERVAL_HOURS = 4

DIGEST_STATE_FILE = ".last_digest_slot.txt"
DIGEST_HISTORY_FILE = ".digest_history.json"
SIGNALS_STATE_FILE = ".active_signals.json"
SENT_EVENTS_STATE_FILE = ".sent_report_events.json"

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

# TikTok reels settings — bound strictly to Evening slot
ENABLE_TIKTOK_REELS = True
ENABLE_TIKTOK_AUTO_POST = True
TIKTOK_DAILY_RECAP_START_HOUR_UTC = EVENING_SLOT_HOUR_UTC
TIKTOK_DAILY_RECAP_END_HOUR_UTC = EVENING_SLOT_HOUR_UTC
TT_DAILY_RECAP_STATE_FILE = ".last_tt_daily_recap_date.txt"

EDUCATIONAL_CARDS = [
    (
        "📏 <b>Why Volatility-Adjusted Levels Beat Fixed Percentages</b>",
        "Market volatility varies across assets: a routine swing on one chart can be noise on another.\n\n"
        "• <b>ATR (14)</b> measures recent average price range.\n"
        "• Reference zones adapt to current market pace instead of rigid percentages.",
        "Why volatility-adjusted levels beat fixed percentages. Market volatility varies across assets, so ATR measures recent average price range and adapts reference zones to current market pace. Educational market overview only.",
    ),
]

exchange = ccxt.okx({"options": {"defaultType": "swap"}, "enableRateLimit": True})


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
# КОРОТКИЙ СИГНАЛ В ЛИЧНЫЕ СООБЩЕНИЯ (СТРЕЛКА + % СОВОКУПНОСТИ АНАЛИЗА)
# =====================================================================

def calc_confluence_pct(cand_or_sig, htf_dir=None):
    """
    Считает процент совокупности рыночных факторов (0..100%) для короткого сигнала.
    """
    direction = str((cand_or_sig or {}).get("direction") or "LONG").upper()
    vol_ratio = max(0.0, float((cand_or_sig or {}).get("vol_ratio") or 1.0))
    adx_raw = (cand_or_sig or {}).get("adx")
    adx_val = float(adx_raw) if pd.notna(adx_raw) else float(MIN_ADX)
    rsi_val = float((cand_or_sig or {}).get("rsi") or 50.0)
    entry = float((cand_or_sig or {}).get("entry") or 0.0)
    tp1 = float((cand_or_sig or {}).get("tp1") or entry)
    sl = float((cand_or_sig or {}).get("sl") or entry)

    # 1. Объём (до 30%)
    vol_norm = min(1.0, max(0.0, (vol_ratio - 1.0) / 3.0))
    vol_pts = vol_norm * 30.0

    # 2. Сила тренда ADX (до 25%)
    adx_norm = min(1.0, max(0.0, (adx_val - 15.0) / 35.0))
    adx_pts = adx_norm * 25.0

    # 3. Совпадение со старшим ТФ (до 20%)
    htf_text = str((cand_or_sig or {}).get("htf_text") or "").upper()
    htf_aligned = (
        (htf_dir and str(htf_dir).upper() == direction)
        or (direction == "LONG" and "BULLISH" in htf_text)
        or (direction == "SHORT" and "BEARISH" in htf_text)
    )
    htf_pts = 20.0 if htf_aligned else 8.0

    # 4. Импульс RSI без перегрева (до 15%)
    if direction == "LONG":
        rsi_pts = 15.0 if 50.0 <= rsi_val <= MAX_RSI_LONG else (9.0 if 45.0 <= rsi_val < 50.0 else 4.0)
    else:
        rsi_pts = 15.0 if MIN_RSI_SHORT <= rsi_val <= 50.0 else (9.0 if 50.0 < rsi_val <= 55.0 else 4.0)

    # 5. Качество R:R до TP1 (до 10%)
    risk = abs(entry - sl)
    reward = abs(tp1 - entry)
    rr1 = (reward / risk) if risk > 0 else 1.0
    rr_pts = min(10.0, max(0.0, (rr1 / max(float(MIN_NET_RR_TP1), 0.1)) * 7.5))

    pct = int(round(max(1, min(99, vol_pts + adx_pts + htf_pts + rsi_pts + rr_pts))))
    return pct


def format_short_dm_signal(direction, confluence_pct):
    dir_u = str(direction or "LONG").upper()
    arrow = "⬆️" if dir_u == "LONG" else "⬇️"
    pct_int = int(round(float(confluence_pct or 0)))
    return f"{arrow} {pct_int}%"


def send_private_signal_dm(direction, confluence_pct, chat_id=None):
    if not ENABLE_PRIVATE_DM_SIGNAL:
        return False
    target_chat = str(chat_id or DM_CHAT_ID or "").strip()
    if not TELEGRAM_TOKEN or not target_chat:
        return False

    msg_text = format_short_dm_signal(direction, confluence_pct)
    try:
        resp = http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={
                "chat_id": target_chat,
                "text": msg_text,
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        if not resp.ok:
            print(f"Private DM signal error: {resp.status_code} {resp.text}")
            return False
        return True
    except Exception as e:
        print(f"Private DM signal exception: {e}")
        return False


# =====================================================================
# SINGLE SLOT ORCHESTRATOR & IDEMPOTENT CLAIM GUARD (ANTI-DUPLICATE)
# =====================================================================

def get_active_schedule_slot(now_utc=None):
    dt = now_utc or datetime.now(timezone.utc)
    date_str = dt.strftime("%Y-%m-%d")
    if dt.hour == MORNING_SLOT_HOUR_UTC and 0 <= dt.minute <= MORNING_SLOT_MAX_MINUTE_UTC:
        return "morning", f"{date_str}:morning"
    if dt.hour == EVENING_SLOT_HOUR_UTC and 0 <= dt.minute <= EVENING_SLOT_MAX_MINUTE_UTC:
        if dt.weekday() == 6:
            return "weekly", f"{date_str}:weekly"
        return "evening", f"{date_str}:evening"
    return None, None


def _write_json_atomic(path, payload):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def _related_task_keys(task_key):
    keys = [task_key]
    parts = str(task_key or "").split(":")
    if len(parts) >= 3:
        day_str, slot_name, suffix = parts[0], parts[1], ":".join(parts[2:])
        if slot_name in ("evening", "weekly"):
            keys.append(f"{day_str}:evening:{suffix}")
            keys.append(f"{day_str}:weekly:{suffix}")
    return list(dict.fromkeys(keys))


def _is_schedule_task_claimed(task_key, now_ts, legacy_check_fn=None):
    if legacy_check_fn is not None:
        try:
            if legacy_check_fn():
                return True
        except Exception:
            pass
    slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
    for candidate_key in _related_task_keys(task_key):
        entry = slots.get(candidate_key)
        if isinstance(entry, dict):
            ts_val = float(entry.get("ts") or 0.0)
            status = str(entry.get("status") or "").lower()
            if status == "sent" and (ts_val <= 0 or (now_ts - ts_val) < 22 * 3600):
                return True
            if status == "claimed" and ts_val > 0 and (now_ts - ts_val) < 900:
                return True
        elif isinstance(entry, (int, float)) and (now_ts - float(entry)) < 22 * 3600:
            return True
    return False


def _claim_schedule_task(task_key, now_ts, meta=None):
    if _is_schedule_task_claimed(task_key, now_ts):
        return False
    slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
    slots[task_key] = {
        "status": "claimed",
        "ts": float(now_ts),
        "run_id": os.environ.get("GITHUB_RUN_ID") or "local",
        "meta": meta or {},
    }
    cutoff = now_ts - (45 * 86400)
    pruned = {
        k: v for k, v in slots.items()
        if (isinstance(v, dict) and float(v.get("ts") or now_ts) >= cutoff)
        or (isinstance(v, (int, float)) and float(v) >= cutoff)
    }
    try:
        _write_json_atomic(SCHEDULE_SLOTS_STATE_FILE, pruned)
    except Exception as e:
        print(f"Failed to persist schedule slot claim ({task_key}): {e}")
    return True


def _finalize_schedule_task(task_key, now_ts, ok=True):
    slots = load_json_state(SCHEDULE_SLOTS_STATE_FILE, {})
    if ok:
        for candidate_key in _related_task_keys(task_key):
            cur = slots.get(candidate_key)
            if isinstance(cur, dict):
                cur["status"] = "sent"
                cur["finished_ts"] = float(now_ts)
                slots[candidate_key] = cur
            else:
                slots[candidate_key] = {
                    "status": "sent",
                    "ts": float(now_ts),
                    "finished_ts": float(now_ts),
                    "run_id": os.environ.get("GITHUB_RUN_ID") or "local",
                }
    else:
        slots.pop(task_key, None)
    try:
        _write_json_atomic(SCHEDULE_SLOTS_STATE_FILE, slots)
    except Exception:
        pass


def _get_free_and_total_usdt_balance(tx):
    bal = tx.fetch_balance({"type": "swap"})
    usdt = bal.get("USDT") or {}
    free_val = usdt.get("free")
    if free_val is None:
        free_val = (bal.get("free") or {}).get("USDT", 0.0)
    total_val = usdt.get("total")
    if total_val is None:
        total_val = (bal.get("total") or {}).get("USDT", free_val)
    free_f = float(free_val or 0.0)
    total_f = float(total_val or free_f or 0.0)
    return free_f, max(total_f, free_f)


def _inspect_live_swap_positions(tx):
    info = {
        "count": 0,
        "long_count": 0,
        "short_count": 0,
        "used_margin_usd": 0.0,
        "open_symbols": set(),
    }
    if tx is None:
        return info
    positions = tx.fetch_positions() or []
    for pos in positions:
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


# =====================================================================
# DAILY CIRCUIT BREAKER & COMPOUNDING RISK GOVERNOR
# =====================================================================

def update_and_check_daily_risk_guard(equity_usd, signals_state=None, now_ts=None):
    ts = float(now_ts or datetime.now(timezone.utc).timestamp())
    day_key = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    eq = max(0.0, float(equity_usd or 0.0))
    state = load_json_state(DAILY_RISK_STATE_FILE, {})

    day_rec = state.get(day_key)
    if not isinstance(day_rec, dict) or float(day_rec.get("start_equity") or 0.0) <= 0:
        day_rec = {
            "date": day_key,
            "start_equity": eq,
            "peak_equity": eq,
            "consecutive_sl": 0,
            "last_seen_sl_ts": 0.0,
        }
    else:
        day_rec["peak_equity"] = max(float(day_rec.get("peak_equity") or eq), eq)

    day_start_ts = datetime.strptime(day_key, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    today_sl_events = []
    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict):
            continue
        rep = set(rec.get("reported") or [])
        if "sl" in rep and "tp1" not in rep and "be" not in rep:
            ev_ts = float(
                ((rec.get("last_event") or {}).get("ts") if isinstance(rec.get("last_event"), dict) else 0.0)
                or rec.get("closed_at")
                or 0.0
            )
            if ev_ts >= day_start_ts:
                today_sl_events.append(ev_ts)

    last_win_ts = 0.0
    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict):
            continue
        rep = set(rec.get("reported") or [])
        if "tp1" in rep or "tp2" in rep or "tp3" in rep:
            ev_ts = float(
                ((rec.get("last_event") or {}).get("ts") if isinstance(rec.get("last_event"), dict) else 0.0)
                or rec.get("published_at")
                or 0.0
            )
            if ev_ts >= day_start_ts:
                last_win_ts = max(last_win_ts, ev_ts)

    streak = sum(1 for t in today_sl_events if t > last_win_ts)
    day_rec["consecutive_sl"] = streak
    state[day_key] = day_rec

    cutoff_day = datetime.fromtimestamp(ts - 14 * 86400, tz=timezone.utc).strftime("%Y-%m-%d")
    pruned = {k: v for k, v in state.items() if k >= cutoff_day}
    _write_json_atomic(DAILY_RISK_STATE_FILE, pruned)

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
        risk_mult *= 0.70

    return True, f"ok (daily_dd={daily_dd_pct:.2f}%, sl_streak={streak}, mult={risk_mult:.2f})", risk_mult


def compute_dynamic_sizing(equity_usd, entry_price, sl_price, used_margin_usd=0.0, risk_mult=1.0):
    eq = max(0.0, float(equity_usd or 0.0))
    if eq <= 0:
        return {
            "equity_usd": 0.0,
            "leverage": max(1, int(OKX_MIN_LEVERAGE)),
            "margin_usd": 0.0,
            "notional_usd": 0.0,
            "max_risk_usd": 0.0,
            "sl_dist_pct": 0.0,
        }

    base_eq = max(float(OKX_BASE_EQUITY_USD), 1.0)
    if eq < base_eq:
        lev = max(int(OKX_MIN_LEVERAGE), min(int(OKX_MAX_LEVERAGE), 2))
    else:
        lev = max(int(OKX_MIN_LEVERAGE), min(int(OKX_MAX_LEVERAGE), int(OKX_LEVERAGE_FALLBACK)))
    lev = max(1, lev)

    margin_pct = max(float(OKX_MIN_MARGIN_PCT), min(float(OKX_MAX_MARGIN_PCT), 0.14))
    target_margin = eq * margin_pct
    max_total_margin = eq * float(OKX_MAX_TOTAL_MARGIN_RATIO)
    rem_margin_budget = max(0.0, max_total_margin - float(used_margin_usd or 0.0))
    margin_usd = min(target_margin, rem_margin_budget)

    entry_f = float(entry_price or 0.0)
    sl_f = float(sl_price or 0.0)
    raw_sl_pct = abs(entry_f - sl_f) / entry_f if entry_f > 0 and sl_f > 0 else 0.015
    total_cost_pct = max(0.004, raw_sl_pct) + ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)

    eff_risk_pct = max(0.25, float(OKX_MAX_RISK_PER_TRADE_PCT) * float(risk_mult or 1.0))
    max_risk_usd = eq * (eff_risk_pct / 100.0)
    max_notional_by_risk = max_risk_usd / total_cost_pct
    desired_notional = margin_usd * float(lev)
    final_notional = min(desired_notional, max_notional_by_risk)
    final_margin = final_notional / float(lev)

    return {
        "equity_usd": eq,
        "leverage": lev,
        "margin_usd": max(0.0, final_margin),
        "notional_usd": max(0.0, final_notional),
        "max_risk_usd": max_risk_usd,
        "sl_dist_pct": total_cost_pct * 100.0,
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
        positions = tx.fetch_positions([symbol]) or []
        total_contracts = 0.0
        for pos in positions:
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
        found = []
        seen_ids = set()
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
        except Exception as e:
            print(f"OKX batch cancel algos warning for {symbol}: {e}")
            for single in batch:
                try:
                    tx.privatePostTradeCancelAlgos([single])
                    cancelled += 1
                except Exception:
                    pass
    if cancelled > 0:
        print(f"OKX purged {cancelled} stale/duplicate algo order(s) for {symbol} (sl={cancel_sl}, tp={cancel_tp}).")
    return cancelled


def _mark_trade_closed_if_flat(tx, trade_rec, symbol):
    _cancel_order_safe(tx, trade_rec.get("sl_order_id"), symbol)
    trade_rec["sl_order_id"] = None
    _cancel_tp_orders_for_trade(tx, trade_rec, symbol)
    _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)
    trade_rec["remaining_contracts"] = 0.0
    trade_rec["closed_on_okx"] = True
    return trade_rec


def _has_active_okx_trade(rec):
    if not isinstance(rec, dict):
        return False
    tr = rec.get("okx_trade")
    if not isinstance(tr, dict):
        return False
    return bool(tr.get("enabled")) and not bool(tr.get("closed_on_okx")) and float(tr.get("remaining_contracts") or 0.0) > 0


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
        rem = float(tr_copy.get("remaining_contracts") or 0.0)
        if rem <= 0 and not tr_copy.get("closed_on_okx"):
            tr_copy["remaining_contracts"] = 0.0
            tr_copy["closed_on_okx"] = True
            tr_copy["sl_order_id"] = None
        updated["okx_trade"] = tr_copy
        tr = tr_copy

    has_terminal_report = (
        "tp3" in reported_set
        or "be" in reported_set
        or ("sl" in reported_set and "tp1" not in reported_set)
    )
    okx_closed = (
        isinstance(tr, dict)
        and bool(tr.get("enabled"))
        and bool(tr.get("closed_on_okx"))
        and float(tr.get("remaining_contracts") or 0.0) <= 0
    )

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
        positions = tx.fetch_positions([symbol]) or []
        for pos in positions:
            contracts = abs(float(pos.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            for key in ("liquidationPrice", "liqPx"):
                val = pos.get(key)
                if val is not None and float(val) > 0:
                    return float(val)
            info = pos.get("info") or {}
            liq_raw = info.get("liqPx")
            if liq_raw is not None and str(liq_raw).strip() not in ("", "0", "None"):
                liq_f = float(liq_raw)
                if liq_f > 0:
                    return liq_f
    except Exception:
        pass
    return None


def _clamp_stop_vs_liquidation(tx, symbol, direction, stop_price, entry_price):
    px = float(stop_price)
    entry_f = float(entry_price or 0.0)
    max_pct = max(0.8, float(OKX_MAX_SL_PCT)) / 100.0
    if entry_f > 0:
        if direction == "LONG":
            min_safe_sl = entry_f * (1.0 - max_pct)
            if px < min_safe_sl:
                px = min_safe_sl
        else:
            max_safe_sl = entry_f * (1.0 + max_pct)
            if px > max_safe_sl:
                px = max_safe_sl

    liq_px = _fetch_position_liq_price(tx, symbol)
    if liq_px and liq_px > 0:
        buf = max(1.05, float(OKX_LIQ_BUFFER_MULT))
        if direction == "LONG" and px <= liq_px * buf:
            px = liq_px * buf
        elif direction == "SHORT" and px >= liq_px / buf:
            px = liq_px / buf
    return float(tx.price_to_precision(symbol, max(1e-12, px)))


def has_active_position_for_symbol(signals_state, symbol, live_open_symbols=None, sent_events=None):
    if not PREVENT_REENTRY_WHILE_OPEN:
        return False
    sym_str = str(symbol or "")
    if live_open_symbols and sym_str in live_open_symbols:
        return True
    now_ts = datetime.now(timezone.utc).timestamp()
    cooldown_sec = float(REENTRY_COOLDOWN_HOURS) * 3600.0

    for ev_key, ev_ts in (sent_events or {}).items():
        if not isinstance(ev_key, str) or not ev_key.startswith(f"{sym_str}:"):
            continue
        parts = ev_key.split(":")
        ev_tag = parts[-1] if parts else ""
        if ev_tag in ("sl", "be", "tp3"):
            ts_val = float(ev_ts or 0.0)
            if ts_val > 0 and (now_ts - ts_val) < cooldown_sec:
                return True

    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict) or str(rec.get("symbol") or "") != sym_str:
            continue
        reported = set(rec.get("reported") or [])
        is_closed_rec = (
            bool(rec.get("closed"))
            or "tp3" in reported
            or "be" in reported
            or ("sl" in reported and "tp1" not in reported)
        )
        if is_closed_rec:
            closed_ts = float(
                rec.get("closed_at")
                or ((rec.get("last_event") or {}).get("ts") if isinstance(rec.get("last_event"), dict) else 0.0)
                or rec.get("published_at")
                or (float(rec.get("candle_ts") or 0.0) / 1000.0)
            )
            if closed_ts > 0 and (now_ts - closed_ts) < cooldown_sec:
                return True
            continue
        tr = rec.get("okx_trade") or {}
        if isinstance(tr, dict) and tr.get("enabled") and not tr.get("closed_on_okx"):
            if float(tr.get("remaining_contracts") or 0.0) > 0:
                return True
        if rec.get("message_id"):
            pub_ts = float(rec.get("published_at") or (float(rec.get("candle_ts") or 0.0) / 1000.0))
            if pub_ts > 0 and (now_ts - pub_ts) < cooldown_sec:
                return True
    return False


def calc_signal_quality_score(sig):
    vol_ratio = max(0.0, float(sig.get("vol_ratio") or 1.0))
    adx_raw = sig.get("adx")
    adx_val = float(adx_raw) if pd.notna(adx_raw) else float(MIN_ADX)
    rsi_val = float(sig.get("rsi") or 50.0)
    entry = float(sig.get("entry") or 0.0)
    tp1 = float(sig.get("tp1") or entry)
    tp1_pct = abs((tp1 - entry) / entry) * 100.0 if entry > 0 else 0.0

    vol_score = min(vol_ratio, 6.0) * 1.45
    adx_score = min(max(adx_val, 0.0), 60.0) * 0.10
    tp1_score = min(tp1_pct, 4.0) * 0.70
    rsi_penalty = max(0.0, abs(rsi_val - 55.0) - 8.0) * 0.08
    return vol_score + adx_score + tp1_score - rsi_penalty


def _ensure_margin_and_leverage(tx, symbol, leverage=OKX_LEVERAGE_FALLBACK, margin_mode=OKX_MARGIN_MODE):
    try:
        tx.set_margin_mode(margin_mode, symbol=symbol, params={"lever": str(leverage)})
    except Exception as e:
        msg = str(e).lower()
        if "no modification necessary" not in msg and "same" not in msg:
            print(f"OKX margin mode warning for {symbol}: {e}")
    try:
        tx.set_leverage(leverage, symbol=symbol, params={"mgnMode": margin_mode})
    except Exception as e:
        msg = str(e).lower()
        if "no modification necessary" not in msg and "same" not in msg:
            print(f"OKX leverage warning for {symbol}: {e}")


def calc_fee_protected_be_price(entry_price, direction, buffer_pct=OKX_BE_BUFFER_PCT):
    entry_f = float(entry_price)
    buf = max(0.0, float(buffer_pct)) / 100.0
    if direction == "LONG":
        return entry_f * (1.0 + buf)
    return max(1e-12, entry_f * (1.0 - buf))


def calc_tp2_trail_stop_price(entry_price, tp1_price, direction, cushion_pct=OKX_TP2_TRAIL_TP1_CUSHION_PCT):
    entry_f = float(entry_price)
    tp1_f = float(tp1_price) if tp1_price and float(tp1_price) > 0 else entry_f
    cush = max(0.0, float(cushion_pct)) / 100.0
    if direction == "LONG":
        target = tp1_f * (1.0 - cush)
        return max(calc_fee_protected_be_price(entry_f, direction), target)
    target = tp1_f * (1.0 + cush)
    return min(calc_fee_protected_be_price(entry_f, direction), target)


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
    cur = float(ref_price)
    pad = max(0.002, float(buf_pct) / 100.0)
    if direction == "LONG":
        if px >= cur * 0.999:
            px = cur * (1.0 - pad)
    else:
        if px <= cur * 1.001:
            px = cur * (1.0 + pad)
    return float(tx.price_to_precision(symbol, max(1e-12, px)))


def _send_sl_order_attempt(tx, symbol, direction, amount, stop_price):
    close_side = "sell" if direction == "LONG" else "buy"
    px_str = tx.price_to_precision(symbol, float(stop_price))
    amt_str = tx.amount_to_precision(symbol, float(amount))
    trig_px = float(px_str)

    inst_id = tx.market(symbol).get("id")
    if inst_id:
        algo_params = {
            "instId": inst_id,
            "tdMode": OKX_MARGIN_MODE,
            "side": close_side,
            "ordType": "conditional",
            "sz": str(amt_str),
            "reduceOnly": True,
            "slTriggerPx": str(trig_px),
            "slTriggerPxType": "mark",
            "slOrdPx": "-1",
        }
        if OKX_MARGIN_MODE == "isolated":
            algo_params["posSide"] = "net"
        res = tx.privatePostTradeOrderAlgo(algo_params)
        data_list = (res or {}).get("data") or []
        first = data_list[0] if data_list else {}
        s_code = str(first.get("sCode") or "0")
        if s_code == "0" and first.get("algoId"):
            return str(first["algoId"])
        raise RuntimeError(f"OKX SL algo rejected ({stop_price}): {res}")

    params = {
        "tdMode": OKX_MARGIN_MODE,
        "reduceOnly": True,
        "stopLoss": {
            "triggerPrice": trig_px,
        },
    }
    order = tx.create_order(symbol, "market", close_side, float(amt_str), None, params)
    return (order or {}).get("id")


def _place_stop_loss_order(tx, symbol, direction, amount, stop_price, is_breakeven=False, ref_price=None):
    has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
    if live_qty >= 0 and not has_live:
        print(f"OKX skip SL placement for {symbol}: no live position.")
        return None
    effective_amt = min(float(amount), live_qty) if live_qty > 0 else float(amount)
    if effective_amt <= 0:
        return None

    _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=False)

    cur_px = _fetch_current_mark_or_last_price(tx, symbol, fallback_price=ref_price)
    safe_stop = _sanitize_stop_price_for_market(tx, symbol, direction, stop_price, cur_px)
    if not is_breakeven:
        safe_stop = _clamp_stop_vs_liquidation(tx, symbol, direction, safe_stop, ref_price or cur_px or safe_stop)
        safe_stop = _sanitize_stop_price_for_market(tx, symbol, direction, safe_stop, cur_px)

    try:
        order_id = _send_sl_order_attempt(tx, symbol, direction, effective_amt, safe_stop)
        if order_id:
            print(f"OKX SL placed for {symbol} @ {fmt_price(safe_stop)} (qty={effective_amt}, cur={cur_px}, sl_id={order_id})")
        return order_id
    except Exception as e:
        err_str = str(e)
        print(f"OKX SL order error for {symbol} @ {fmt_price(safe_stop)} (cur={cur_px}): {err_str}")
        retry_px = _sanitize_stop_price_for_market(
            tx,
            symbol,
            direction,
            safe_stop,
            cur_px or stop_price,
            buf_pct=max(1.2, float(OKX_FALLBACK_SL_BUFFER_PCT) * 2.0),
        )
        if not is_breakeven:
            retry_px = _clamp_stop_vs_liquidation(tx, symbol, direction, retry_px, ref_price or cur_px or retry_px)
        try:
            order_id = _send_sl_order_attempt(tx, symbol, direction, effective_amt, retry_px)
            if order_id:
                print(f"OKX SL order recovered for {symbol} @ {fmt_price(retry_px)} (qty={effective_amt}, sl_id={order_id})")
            return order_id
        except Exception as e2:
            print(f"OKX SL retry also failed for {symbol} @ {fmt_price(retry_px)}: {e2}")
            return None


def _place_tp_conditional_order(tx, symbol, direction, amount, tp_price, label="TP"):
    if not OKX_PLACE_EXCHANGE_TP_ORDERS:
        return None
    if not amount or float(amount) <= 0 or not tp_price or float(tp_price) <= 0:
        return None
    close_side = "sell" if direction == "LONG" else "buy"
    px_str = tx.price_to_precision(symbol, float(tp_price))
    amt_str = tx.amount_to_precision(symbol, float(amount))
    if float(amt_str) <= 0:
        return None

    inst_id = tx.market(symbol).get("id")
    if inst_id:
        algo_params = {
            "instId": inst_id,
            "tdMode": OKX_MARGIN_MODE,
            "side": close_side,
            "ordType": "conditional",
            "sz": str(amt_str),
            "reduceOnly": True,
            "tpTriggerPx": str(float(px_str)),
            "tpTriggerPxType": "mark",
            "tpOrdPx": "-1",
        }
        if OKX_MARGIN_MODE == "isolated":
            algo_params["posSide"] = "net"
        try:
            res = tx.privatePostTradeOrderAlgo(algo_params)
            data_list = (res or {}).get("data") or []
            first = data_list[0] if data_list else {}
            if str(first.get("sCode") or "0") == "0" and first.get("algoId"):
                algo_id = str(first["algoId"])
                print(f"OKX {label} order placed for {symbol}: qty={amt_str} @ {fmt_price(px_str)} (id={algo_id})")
                return algo_id
            print(f"OKX {label} order rejected for {symbol} @ {fmt_price(px_str)}: {res}")
            return None
        except Exception as e:
            print(f"OKX {label} order error for {symbol} @ {fmt_price(px_str)}: {e}")
            return None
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
        try:
            tx.cancel_order(str(order_id), symbol=symbol)
        except Exception:
            pass


def _cancel_tp_orders_for_trade(tx, trade_rec, symbol, keys=("tp1_order_id", "tp2_order_id", "tp3_order_id")):
    for k in keys:
        oid = trade_rec.get(k)
        if oid:
            _cancel_order_safe(tx, oid, symbol)
            trade_rec[k] = None


def _place_initial_tp_orders_for_trade(tx, symbol, direction, total_contracts, tp1, tp2, tp3):
    order_ids = {"tp1_order_id": None, "tp2_order_id": None, "tp3_order_id": None}
    if not OKX_PLACE_EXCHANGE_TP_ORDERS or float(total_contracts) <= 0:
        return order_ids

    _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=False, cancel_tp=True)

    qty1 = float(tx.amount_to_precision(symbol, float(total_contracts) * OKX_TP1_CLOSE_RATIO))
    qty2 = float(tx.amount_to_precision(symbol, float(total_contracts) * OKX_TP2_CLOSE_RATIO))
    rem_for_tp3 = max(0.0, float(tx.amount_to_precision(symbol, max(0.0, float(total_contracts) - qty1 - qty2))))

    if qty1 > 0 and tp1 and float(tp1) > 0:
        order_ids["tp1_order_id"] = _place_tp_conditional_order(tx, symbol, direction, qty1, tp1, label="TP1")
    if qty2 > 0 and tp2 and float(tp2) > 0:
        order_ids["tp2_order_id"] = _place_tp_conditional_order(tx, symbol, direction, qty2, tp2, label="TP2")
    if rem_for_tp3 > 0 and tp3 and float(tp3) > 0:
        order_ids["tp3_order_id"] = _place_tp_conditional_order(tx, symbol, direction, rem_for_tp3, tp3, label="TP3")
    return order_ids


def _emergency_close_unprotected_position(tx, symbol, direction, amount):
    try:
        amt_str = tx.amount_to_precision(symbol, float(amount))
        qty = float(amt_str)
        if qty <= 0:
            return False
        close_side = "sell" if direction == "LONG" else "buy"
        tx.create_order(symbol, "market", close_side, qty, None, {"tdMode": OKX_MARGIN_MODE, "reduceOnly": True})
        print(f"OKX EMERGENCY CLOSE: closed unprotected {symbol} {direction} qty={qty} after SL failure.")
        return True
    except Exception as e:
        print(f"OKX EMERGENCY CLOSE failed for {symbol}: {e}")
        return False


def ensure_missing_okx_stop_loss(sig_rec):
    trade_rec = sig_rec.get("okx_trade")
    if not isinstance(trade_rec, dict) or not trade_rec.get("enabled") or trade_rec.get("closed_on_okx"):
        return trade_rec
    rem = float(trade_rec.get("remaining_contracts") or 0.0)
    if rem <= 0:
        return _mark_trade_closed_if_flat(trading_exchange, dict(trade_rec), sig_rec["symbol"]) if trading_exchange else trade_rec

    tx = trading_exchange
    if tx is None:
        return trade_rec

    symbol = sig_rec["symbol"]
    direction = sig_rec["direction"]
    has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
    if live_qty >= 0 and not has_live:
        print(f"OKX no open position for {symbol} {direction}; marking trade closed.")
        return _mark_trade_closed_if_flat(tx, dict(trade_rec), symbol)

    effective_rem = live_qty if live_qty > 0 else rem
    pending_algos = _list_pending_okx_algos_for_symbol(tx, symbol)
    live_sl_algos = [
        a for a in pending_algos
        if str(a.get("slTriggerPx") or "").strip() not in ("", "0", "None")
    ]

    if len(live_sl_algos) == 1:
        live_sl_id = str(live_sl_algos[0].get("algoId") or "")
        live_sl_sz = float(live_sl_algos[0].get("sz") or 0.0)
        if live_sl_id and abs(live_sl_sz - effective_rem) <= 1e-6:
            if trade_rec.get("sl_order_id") != live_sl_id or abs(rem - effective_rem) > 1e-9:
                updated_ok = dict(trade_rec)
                updated_ok["sl_order_id"] = live_sl_id
                updated_ok["remaining_contracts"] = effective_rem
                return updated_ok
            return trade_rec

    updated = dict(trade_rec)
    updated["remaining_contracts"] = effective_rem
    be_active = bool(sig_rec.get("breakeven_active")) or ("tp1" in set(sig_rec.get("reported") or []))
    entry_use = float(updated.get("entry_price") or sig_rec.get("entry") or 0.0)
    if updated.get("be_stop_price"):
        target_sl = float(updated["be_stop_price"])
    elif be_active and entry_use > 0:
        target_sl = calc_fee_protected_be_price(entry_use, direction, OKX_BE_BUFFER_PCT)
    else:
        target_sl = float(sig_rec.get("sl") or entry_use or 0.0)
    if target_sl <= 0:
        return updated

    try:
        if not tx.markets:
            tx.load_markets()
        sl_id = _place_stop_loss_order(
            tx,
            symbol,
            direction,
            effective_rem,
            target_sl,
            is_breakeven=be_active,
            ref_price=entry_use,
        )
        if sl_id:
            updated["sl_order_id"] = sl_id
            if be_active:
                updated["be_stop_price"] = target_sl
            print(f"OKX single SL reconciled for {symbol}: qty={effective_rem}, sl_id={sl_id}")
        else:
            print(f"OKX could not restore SL for {symbol}; closing unprotected position.")
            _cancel_tp_orders_for_trade(tx, updated, symbol)
            if _emergency_close_unprotected_position(tx, symbol, direction, effective_rem):
                updated["remaining_contracts"] = 0.0
                updated["closed_on_okx"] = True
    except Exception as e:
        print(f"OKX missing SL check failed for {symbol}: {e}")
    return updated


def sanitize_loaded_signals_state(signals_state, now_ts, sent_events=None):
    if not isinstance(signals_state, dict):
        return False
    changed = False
    max_open_age_sec = max(float(REENTRY_LOOKBACK_HOURS), 24.0) * 3600.0
    for k, rec in list(signals_state.items()):
        if not isinstance(rec, dict):
            continue
        sym = str(rec.get("symbol") or "")
        direction = str(rec.get("direction") or "")
        norm = normalize_signal_record(rec, now_ts=now_ts)
        reported = set(norm.get("reported") or [])
        rec_ts = float(
            norm.get("published_at")
            or (float(norm.get("candle_ts") or 0.0) / 1000.0)
            or 0.0
        )

        already_ended = (
            "tp3" in reported
            or "be" in reported
            or ("sl" in reported and "tp1" not in reported)
        )
        has_live_trade = _has_active_okx_trade(norm)
        is_stale = (not has_live_trade) and (rec_ts > 0 and (now_ts - rec_ts) > max_open_age_sec)

        if not norm.get("closed") and (already_ended or is_stale):
            norm["closed"] = True
            if not norm.get("closed_at"):
                norm["closed_at"] = now_ts
            tr = norm.get("okx_trade")
            if isinstance(tr, dict) and tr.get("enabled") and not tr.get("closed_on_okx"):
                tr_copy = dict(tr)
                tr_copy["remaining_contracts"] = 0.0
                tr_copy["closed_on_okx"] = True
                tr_copy["sl_order_id"] = None
                norm["okx_trade"] = tr_copy

        if norm != rec:
            signals_state[k] = norm
            changed = True

        if sym and direction and isinstance(sent_events, dict):
            for tag in ("be", "sl", "tp3"):
                if tag in reported:
                    ev_key = f"{sym}:{direction}:{tag}"
                    if ev_key not in sent_events:
                        sent_events[ev_key] = float(norm.get("closed_at") or now_ts)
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

        matching_keys = [
            k for k, v in signals_state.items()
            if isinstance(v, dict)
            and v.get("symbol") == symbol
            and (direction is None or str(v.get("direction") or "").upper() == direction)
        ]
        matching_keys.sort(
            key=lambda k: int(signals_state[k].get("published_at") or signals_state[k].get("candle_ts") or 0),
            reverse=True,
        )

        if matching_keys:
            k = matching_keys[0]
            rec = signals_state[k]
        else:
            dir_use = direction or "LONG"
            k = f"{symbol}:{dir_use}:live_{now_ts}"
            rec = {
                "symbol": symbol,
                "direction": dir_use,
                "candle_ts": now_ts * 1000,
                "published_at": float(now_ts),
                "entry": entry_px,
                "reported": [],
                "external_live": True,
            }

        tr = dict(rec.get("okx_trade") or {})
        dir_use = direction or rec.get("direction") or "LONG"
        entry_use = entry_px if entry_px > 0 else float(rec.get("entry") or 0.0)
        init_contracts = max(float(tr.get("initial_contracts") or 0.0), contracts)
        reported_set = set(rec.get("reported") or [])

        tp1_filled_on_exchange = (
            init_contracts > 0
            and contracts < init_contracts * 0.85
            and "tp1" not in reported_set
            and not rec.get("breakeven_active")
        )
        be_needed = bool(rec.get("breakeven_active")) or ("tp1" in reported_set) or tp1_filled_on_exchange

        pending_algos = _list_pending_okx_algos_for_symbol(tx, symbol)
        live_sl_algos = [
            a for a in pending_algos
            if str(a.get("slTriggerPx") or "").strip() not in ("", "0", "None")
        ]
        needs_sl_reconcile = (
            len(live_sl_algos) != 1
            or abs(float(live_sl_algos[0].get("sz") or 0.0) - contracts) > 1e-6
            or (be_needed and not tr.get("be_stop_price"))
        )

        if (
            not tr.get("enabled")
            or tr.get("closed_on_okx")
            or abs(float(tr.get("remaining_contracts") or 0.0) - contracts) > 1e-9
            or needs_sl_reconcile
        ):
            tr.update({
                "enabled": True,
                "symbol": symbol,
                "direction": dir_use,
                "margin_usd": float(tr.get("margin_usd") or OKX_MARGIN_USD_FALLBACK),
                "leverage": int(tr.get("leverage") or lev_px),
                "entry_price": entry_use if entry_use > 0 else float(tr.get("entry_price") or 0.0),
                "initial_contracts": init_contracts,
                "remaining_contracts": contracts,
                "tp1_taken": bool(tr.get("tp1_taken")) or be_needed,
                "closed_on_okx": False,
            })
            if needs_sl_reconcile and entry_use > 0:
                be_sl = calc_fee_protected_be_price(entry_use, dir_use, OKX_BE_BUFFER_PCT)
                fallback_sl = float(rec.get("sl") or 0.0)
                target_sl = be_sl if be_needed else (fallback_sl if fallback_sl > 0 else be_sl)
                sl_id = _place_stop_loss_order(
                    tx, symbol, dir_use, contracts, target_sl, is_breakeven=be_needed, ref_price=entry_use
                )
                if sl_id:
                    tr["sl_order_id"] = sl_id
                    if be_needed:
                        tr["be_stop_price"] = target_sl
            elif len(live_sl_algos) == 1:
                tr["sl_order_id"] = str(live_sl_algos[0].get("algoId"))

            updated_rec = {
                **rec,
                "entry": float(rec.get("entry") or 0.0) or entry_use,
                "closed": False,
                "okx_trade": tr,
            }
            if be_needed and entry_use > 0:
                be_buf_px = calc_fee_protected_be_price(entry_use, dir_use, OKX_BE_BUFFER_PCT)
                updated_rec["breakeven_active"] = True
                if "initial_sl" not in updated_rec and rec.get("sl"):
                    updated_rec["initial_sl"] = float(rec["sl"])
                updated_rec["sl"] = float(tr.get("be_stop_price") or be_buf_px)
            signals_state[k] = updated_rec
            changed = True
            print(f"OKX position synced to state: {symbol} {dir_use} qty={contracts} be={be_needed} (key={k})")

    for k, rec in list(signals_state.items()):
        if not isinstance(rec, dict) or rec.get("closed"):
            continue
        tr = rec.get("okx_trade")
        if not isinstance(tr, dict) or not tr.get("enabled") or tr.get("closed_on_okx"):
            continue
        sym = rec.get("symbol")
        dir_rec = str(rec.get("direction") or "").upper() or None
        is_open = (sym, dir_rec) in live_pairs or (sym, None) in live_pairs
        if not is_open:
            closed_tr = _mark_trade_closed_if_flat(tx, dict(tr), sym)
            reported_set = set(rec.get("reported") or [])
            was_in_be = bool(rec.get("breakeven_active")) or ("tp1" in reported_set) or bool(tr.get("tp1_taken"))

            if (
                was_in_be
                and "be" not in reported_set
                and "tp3" not in reported_set
                and rec.get("message_id")
                and not rec.get("external_live")
            ):
                entry_val = float(rec.get("entry") or tr.get("entry_price") or 0.0)
                if entry_val > 0 and not _is_recent_duplicate_event(
                    signals_state, sym, dir_rec, "be", float(now_ts), sent_events=sent_events
                ):
                    sym_msg_ids = sorted({
                        int(r.get("message_id"))
                        for r in signals_state.values()
                        if isinstance(r, dict) and r.get("symbol") == sym and r.get("message_id")
                    })
                    if send_breakeven_report(sym, dir_rec, entry_val, int(rec["message_id"]), related_msg_ids=sym_msg_ids):
                        propagate_event_for_pair(
                            signals_state, sym, dir_rec, "be", float(now_ts), close_siblings=True, sent_events=sent_events
                        )
                        reported_set.update({"tp1", "be"})

            signals_state[k] = normalize_signal_record(
                {
                    **rec,
                    "reported": sorted(reported_set),
                    "okx_trade": closed_tr,
                    "closed": True,
                    "closed_at": float(now_ts),
                },
                now_ts=now_ts,
            )
            changed = True
            print(f"OKX flat position reconciled as closed in state: {sym} {dir_rec} (be={was_in_be}, key={k})")

    return changed


def execute_okx_entry_for_signal(sig, markets=None, signals_state=None):
    tx = trading_exchange
    if tx is None:
        return None
    symbol = sig["symbol"]
    direction = sig["direction"]
    entry = float(sig["entry"])
    sl = float(sig["sl"])
    tp1 = float(sig.get("tp1") or 0.0)
    tp2 = float(sig.get("tp2") or 0.0)
    tp3 = float(sig.get("tp3") or 0.0)
    if not is_valid_crypto_perp(symbol, (markets or {}).get(symbol), require_major=False):
        return None

    try:
        if not tx.markets:
            tx.load_markets()
        if symbol not in tx.markets:
            print(f"OKX trading market not found for {symbol}; skipping auto-trade.")
            return None

        free_usdt, total_usdt = _get_free_and_total_usdt_balance(tx)
        allowed, guard_reason, risk_mult = update_and_check_daily_risk_guard(
            equity_usd=total_usdt,
            signals_state=signals_state,
        )
        if not allowed:
            print(f"OKX circuit breaker blocked entry for {symbol}: {guard_reason}")
            return None

        pos_info = _inspect_live_swap_positions(tx)
        if pos_info["count"] >= int(OKX_MAX_OPEN_POSITIONS):
            print(f"OKX max open positions reached ({pos_info['count']}/{OKX_MAX_OPEN_POSITIONS}); skipping {symbol}.")
            return None

        same_dir_cnt = pos_info["long_count"] if direction == "LONG" else pos_info["short_count"]
        if same_dir_cnt >= int(OKX_MAX_SAME_DIR_POSITIONS):
            print(
                f"OKX directional cap reached ({direction}: {same_dir_cnt}/{OKX_MAX_SAME_DIR_POSITIONS}); "
                f"skipping {symbol}."
            )
            return None

        sizing = compute_dynamic_sizing(
            equity_usd=total_usdt,
            entry_price=entry,
            sl_price=sl,
            used_margin_usd=pos_info["used_margin_usd"],
            risk_mult=risk_mult,
        )
        margin_usd = float(sizing["margin_usd"])
        leverage = int(sizing["leverage"])
        if margin_usd <= 0 or sizing["notional_usd"] <= 0:
            print(
                f"OKX margin/risk budget exhausted for {symbol} "
                f"(equity=${total_usdt:.2f}, used_margin=${pos_info['used_margin_usd']:.2f}, max_risk=${sizing['max_risk_usd']:.2f}); skipping."
            )
            return None

        required_usdt = margin_usd * max(1.0, float(OKX_MIN_MARGIN_BUFFER_MULT))
        if free_usdt < required_usdt:
            print(
                f"OKX insufficient free USDT ({free_usdt:.2f} < {required_usdt:.2f}, "
                f"margin=${margin_usd:.2f} x{OKX_MIN_MARGIN_BUFFER_MULT:.2f}); skipping {symbol}."
            )
            return None

        _ensure_margin_and_leverage(tx, symbol, leverage=leverage, margin_mode=OKX_MARGIN_MODE)
        market = tx.market(symbol)
        contract_size = float(market.get("contractSize") or 1.0)
        raw_contracts = float(sizing["notional_usd"]) / max(float(entry) * contract_size, 1e-12)
        min_amt = float(((market.get("limits") or {}).get("amount") or {}).get("min") or 0.0)
        if min_amt > 0 and raw_contracts < min_amt:
            print(f"OKX calculated contract size below min ({raw_contracts:.4f} < {min_amt}) for {symbol}; skipping.")
            return None
        contracts = float(tx.amount_to_precision(symbol, raw_contracts))
        if contracts <= 0:
            print(f"OKX precision-rounded contract size is 0 for {symbol}; skipping.")
            return None

        min_cost = float(((market.get("limits") or {}).get("cost") or {}).get("min") or 0.0)
        actual_notional = contracts * float(entry) * contract_size
        if min_cost > 0 and actual_notional < min_cost:
            print(f"OKX notional below exchange min cost (${actual_notional:.2f} < ${min_cost:.2f}) for {symbol}; skipping.")
            return None

        _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)

        side = "buy" if direction == "LONG" else "sell"
        order = tx.create_order(
            symbol,
            "market",
            side,
            contracts,
            None,
            {"tdMode": OKX_MARGIN_MODE},
        )
        order_id = (order or {}).get("id")
        avg_px = float((order or {}).get("average") or (order or {}).get("price") or entry)
        filled_amt = float((order or {}).get("filled") or contracts)
        if filled_amt <= 0:
            filled_amt = contracts

        safe_entry_sl = _clamp_stop_vs_liquidation(tx, symbol, direction, sl, avg_px)
        sl_order_id = _place_stop_loss_order(
            tx, symbol, direction, filled_amt, safe_entry_sl, is_breakeven=False, ref_price=avg_px
        )
        if not sl_order_id:
            _emergency_close_unprotected_position(tx, symbol, direction, filled_amt)
            return None

        tp_orders = _place_initial_tp_orders_for_trade(tx, symbol, direction, filled_amt, tp1, tp2, tp3)

        print(
            f"OKX LIVE ENTRY: {symbol} {direction} | equity=${total_usdt:.2f} margin=${margin_usd:.2f} x{leverage} "
            f"(risk_cap=${sizing['max_risk_usd']:.2f}, sl_cost_est={sizing['sl_dist_pct']:.2f}%, free_usdt=${free_usdt:.2f}) "
            f"| qty={filled_amt} @ ~{fmt_price(avg_px)} | sl={fmt_price(safe_entry_sl)} | order_id={order_id} | sl_id={sl_order_id}"
        )
        return {
            "enabled": True,
            "symbol": symbol,
            "direction": direction,
            "margin_usd": margin_usd,
            "leverage": leverage,
            "entry_order_id": order_id,
            "entry_price": avg_px,
            "sl_price": safe_entry_sl,
            "initial_contracts": filled_amt,
            "remaining_contracts": filled_amt,
            "sl_order_id": sl_order_id,
            "tp1_order_id": tp_orders.get("tp1_order_id"),
            "tp2_order_id": tp_orders.get("tp2_order_id"),
            "tp3_order_id": tp_orders.get("tp3_order_id"),
            "be_stop_price": None,
            "tp1_taken": False,
            "tp2_taken": False,
            "closed_on_okx": False,
        }
    except Exception as e:
        print(f"OKX entry execution failed for {symbol}: {e}")
        return None


def _close_partial_on_okx(tx, symbol, direction, ratio, trade_rec):
    has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
    if live_qty >= 0 and not has_live:
        print(f"OKX no open position for {symbol} {direction} to reduce/close; skipping order.")
        return 0.0

    state_rem = float(trade_rec.get("remaining_contracts") or 0.0)
    rem = min(state_rem if state_rem > 0 else live_qty, live_qty) if live_qty > 0 else state_rem
    if rem <= 0:
        _mark_trade_closed_if_flat(tx, trade_rec, symbol)
        return 0.0

    raw_qty = rem * float(ratio)
    amt_str = tx.amount_to_precision(symbol, raw_qty)
    qty = float(amt_str)
    if qty <= 0 or qty > rem:
        qty = float(tx.amount_to_precision(symbol, rem))
    if qty <= 0:
        return 0.0

    close_side = "sell" if direction == "LONG" else "buy"
    tx.create_order(symbol, "market", close_side, qty, None, {"tdMode": OKX_MARGIN_MODE, "reduceOnly": True})
    _, post_live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
    new_rem = post_live_qty if post_live_qty >= 0 else max(0.0, float(tx.amount_to_precision(symbol, max(0.0, rem - qty))))
    trade_rec["remaining_contracts"] = new_rem
    if new_rem <= 0:
        _mark_trade_closed_if_flat(tx, trade_rec, symbol)
    return qty


def sync_okx_trade_on_tp1(sig_rec, entry_price):
    trade_rec = sig_rec.get("okx_trade")
    if not isinstance(trade_rec, dict) or not trade_rec.get("enabled") or trade_rec.get("closed_on_okx"):
        return trade_rec
    tx = trading_exchange
    if tx is None:
        return trade_rec

    symbol = sig_rec["symbol"]
    direction = sig_rec["direction"]
    updated_trade = dict(trade_rec)
    try:
        if not tx.markets:
            tx.load_markets()

        has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
        if live_qty >= 0 and not has_live:
            print(f"OKX position already closed for {symbol} {direction} on TP1 sync.")
            return _mark_trade_closed_if_flat(tx, updated_trade, symbol)
        if live_qty > 0:
            updated_trade["remaining_contracts"] = live_qty

        if not updated_trade.get("tp1_taken"):
            if updated_trade.get("tp1_order_id"):
                _cancel_order_safe(tx, updated_trade.get("tp1_order_id"), symbol)
                updated_trade["tp1_order_id"] = None
            init_sz = float(updated_trade.get("initial_contracts") or live_qty or 0.0)
            if live_qty <= 0 or init_sz <= 0 or live_qty >= init_sz * 0.85:
                closed_qty = _close_partial_on_okx(tx, symbol, direction, OKX_TP1_CLOSE_RATIO, updated_trade)
            else:
                closed_qty = 0.0
                updated_trade["remaining_contracts"] = live_qty
            updated_trade["tp1_taken"] = True
            print(f"OKX TP1 partial close: {symbol} qty={closed_qty}, rem={updated_trade.get('remaining_contracts')}")

        _, post_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
        if post_qty > 0:
            updated_trade["remaining_contracts"] = post_qty
        rem = float(updated_trade.get("remaining_contracts") or 0.0)
        if rem > 0 and not updated_trade.get("closed_on_okx"):
            base_entry = float(updated_trade.get("entry_price") or entry_price)
            be_target_px = calc_fee_protected_be_price(base_entry, direction, OKX_BE_BUFFER_PCT)
            cur_px = _fetch_current_mark_or_last_price(tx, symbol, fallback_price=base_entry)
            if cur_px and cur_px > 0:
                if direction == "LONG" and be_target_px >= cur_px * 0.999:
                    be_target_px = float(tx.price_to_precision(symbol, cur_px * 0.995))
                elif direction == "SHORT" and be_target_px <= cur_px * 1.001:
                    be_target_px = float(tx.price_to_precision(symbol, cur_px * 1.005))

            new_sl_id = _place_stop_loss_order(
                tx, symbol, direction, rem, be_target_px, is_breakeven=True, ref_price=base_entry
            )
            if new_sl_id:
                updated_trade["sl_order_id"] = new_sl_id
                updated_trade["be_stop_price"] = be_target_px
                print(
                    f"OKX SL moved to fee-protected BE ({fmt_price(be_target_px)}, +{OKX_BE_BUFFER_PCT:.2f}% buf) "
                    f"for {symbol}, rem={rem}, sl_id={new_sl_id}"
                )
            else:
                print(
                    f"OKX BE stop placement failed for {symbol} @ {fmt_price(be_target_px)}; "
                    f"keeping prior sl_id={updated_trade.get('sl_order_id')} active, rem={rem}"
                )
    except Exception as e:
        print(f"OKX TP1/BE sync error for {symbol}: {e}")
    return updated_trade


def sync_okx_trade_on_tp2_or_tp3(sig_rec, tp_num, tp1_price=None):
    trade_rec = sig_rec.get("okx_trade")
    if not isinstance(trade_rec, dict) or not trade_rec.get("enabled") or trade_rec.get("closed_on_okx"):
        return trade_rec
    tx = trading_exchange
    if tx is None:
        return trade_rec

    symbol = sig_rec["symbol"]
    direction = sig_rec["direction"]
    updated_trade = dict(trade_rec)
    try:
        if not tx.markets:
            tx.load_markets()

        has_live, live_qty = _fetch_live_position_contracts(tx, symbol, direction=direction)
        if live_qty >= 0 and not has_live:
            print(f"OKX position already closed for {symbol} {direction} on TP{tp_num} sync.")
            return _mark_trade_closed_if_flat(tx, updated_trade, symbol)
        if live_qty > 0:
            updated_trade["remaining_contracts"] = live_qty

        if tp_num == 2 and not updated_trade.get("tp2_taken"):
            if updated_trade.get("tp2_order_id"):
                _cancel_order_safe(tx, updated_trade.get("tp2_order_id"), symbol)
                updated_trade["tp2_order_id"] = None
            rem = float(updated_trade.get("remaining_contracts") or 0.0)
            base_qty = float(updated_trade.get("initial_contracts") or rem)
            if live_qty <= 0 or base_qty <= 0 or live_qty >= base_qty * 0.50:
                ratio = min(1.0, (base_qty * OKX_TP2_CLOSE_RATIO) / max(rem, 1e-12)) if rem > 0 else 0.0
                closed_qty = _close_partial_on_okx(tx, symbol, direction, ratio, updated_trade)
            else:
                closed_qty = 0.0
                updated_trade["remaining_contracts"] = live_qty
            updated_trade["tp2_taken"] = True
            print(f"OKX TP2 partial close: {symbol} qty={closed_qty}, rem={updated_trade.get('remaining_contracts')}")

            _, post_qty2 = _fetch_live_position_contracts(tx, symbol, direction=direction)
            if post_qty2 > 0:
                updated_trade["remaining_contracts"] = post_qty2
            rem_after = float(updated_trade.get("remaining_contracts") or 0.0)
            base_entry = float(updated_trade.get("entry_price") or sig_rec.get("entry") or 0.0)
            tp1_val = float(tp1_price or sig_rec.get("tp1") or 0.0)
            if rem_after > 0 and not updated_trade.get("closed_on_okx") and base_entry > 0 and tp1_val > 0:
                trail_px = calc_tp2_trail_stop_price(base_entry, tp1_val, direction, OKX_TP2_TRAIL_TP1_CUSHION_PCT)
                cur_px = _fetch_current_mark_or_last_price(tx, symbol, fallback_price=base_entry)
                if cur_px and cur_px > 0:
                    if direction == "LONG" and trail_px >= cur_px * 0.999:
                        trail_px = float(tx.price_to_precision(symbol, cur_px * 0.995))
                    elif direction == "SHORT" and trail_px <= cur_px * 1.001:
                        trail_px = float(tx.price_to_precision(symbol, cur_px * 1.005))
                new_sl_id = _place_stop_loss_order(
                    tx, symbol, direction, rem_after, trail_px, is_breakeven=True, ref_price=base_entry
                )
                if new_sl_id:
                    updated_trade["sl_order_id"] = new_sl_id
                    updated_trade["be_stop_price"] = trail_px
                    print(
                        f"OKX SL trailed to TP1 lock ({fmt_price(trail_px)}) "
                        f"for {symbol}, rem={rem_after}, sl_id={new_sl_id}"
                    )
        elif tp_num >= 3:
            _cancel_tp_orders_for_trade(tx, updated_trade, symbol)
            _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)
            closed_qty = _close_partial_on_okx(tx, symbol, direction, 1.0, updated_trade)
            updated_trade["remaining_contracts"] = 0.0
            updated_trade["closed_on_okx"] = True
            print(f"OKX TP3 full close: {symbol} qty={closed_qty}")
    except Exception as e:
        print(f"OKX TP{tp_num} sync error for {symbol}: {e}")
    return updated_trade


def sync_okx_trade_on_exit(sig_rec):
    trade_rec = sig_rec.get("okx_trade")
    if not isinstance(trade_rec, dict) or not trade_rec.get("enabled") or trade_rec.get("closed_on_okx"):
        return trade_rec
    tx = trading_exchange
    if tx is None:
        return trade_rec
    symbol = sig_rec["symbol"]
    updated_trade = dict(trade_rec)
    try:
        _cancel_order_safe(tx, updated_trade.get("sl_order_id"), symbol)
        updated_trade["sl_order_id"] = None
        _cancel_tp_orders_for_trade(tx, updated_trade, symbol)
        _purge_okx_algos_for_symbol(tx, symbol, cancel_sl=True, cancel_tp=True)
        updated_trade["remaining_contracts"] = 0.0
        updated_trade["closed_on_okx"] = True
    except Exception as e:
        print(f"OKX exit cleanup error for {symbol}: {e}")
    return updated_trade


def http_request_with_retry(
    method,
    url,
    *,
    max_attempts=4,
    base_delay=1.2,
    timeout=20,
    file_factory=None,
    **kwargs,
):
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        req_kwargs = dict(kwargs)
        opened_files = []
        try:
            if file_factory is not None:
                files_map = file_factory()
                for v in files_map.values():
                    if hasattr(v, "read") and hasattr(v, "close"):
                        opened_files.append(v)
                req_kwargs["files"] = files_map

            resp = requests.request(method, url, timeout=timeout, **req_kwargs)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < max_attempts:
                    sleep_s = base_delay * (2 ** (attempt - 1))
                    print(f"HTTP {resp.status_code} on {url}, retry {attempt}/{max_attempts - 1} in {sleep_s:.1f}s")
                    time.sleep(sleep_s)
                    continue
            return resp
        except (ReqConnectionError, ChunkedEncodingError, ReqTimeout, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                sleep_s = base_delay * (2 ** (attempt - 1))
                print(f"Network error on {url} ({exc}), retry {attempt}/{max_attempts - 1} in {sleep_s:.1f}s")
                time.sleep(sleep_s)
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
    raise RuntimeError(f"Request failed after {max_attempts} attempts: {url}")


def load_json_state(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, type(default)) else default
    except Exception as e:
        print(f"Failed to load state {path}: {e}")
        return default


def save_json_state(path, data):
    try:
        if path == SIGNALS_STATE_FILE and isinstance(data, dict):
            now_ts = datetime.now(timezone.utc).timestamp()
            normalized = {}
            for k, v in data.items():
                normalized[k] = normalize_signal_record(v, now_ts=now_ts) if isinstance(v, dict) else v
            data = normalized
        _write_json_atomic(path, data)
    except Exception as e:
        print(f"Failed to save state {path}: {e}")


def fmt_price(val):
    v = float(val)
    abs_v = abs(v)
    if abs_v >= 10:
        formatted = f"{v:.2f}"
    elif abs_v >= 1:
        formatted = f"{v:.3f}"
    elif abs_v >= 0.01:
        formatted = f"{v:.4f}"
    else:
        formatted = f"{v:.6f}"
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


def clean_url(raw_url):
    if not raw_url:
        return None
    u = str(raw_url).strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        parsed = urlparse(u)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            _ = parsed.port
            return u
    except ValueError:
        return None
    return None


def build_signal_permalink(message_id):
    if not message_id:
        return None
    msg_num = int(message_id)
    ch = str(CHANNEL_ID or "").strip()
    if ch.startswith("@"):
        return f"https://t.me/{ch[1:]}/{msg_num}"
    cleaned_tg = clean_url(TG_CHANNEL_URL)
    if cleaned_tg:
        base = cleaned_tg.rstrip("/")
        if re.match(r"^https://t\.me/[A-Za-z0-9_]+$", base):
            return f"{base}/{msg_num}"
    if ch.startswith("-100") and ch[4:].isdigit():
        return f"https://t.me/c/{ch[4:]}/{msg_num}"
    return None


def calc_levels(entry, atr, direction):
    entry_f = float(entry)
    atr_f = float(atr)
    total_fee_mult = 1.0 + ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)
    max_sl_dist = entry_f * (max(0.8, float(OKX_MAX_SL_PCT)) / 100.0)
    raw_sl_dist = atr_f * 1.35
    sl_dist = min(raw_sl_dist, max_sl_dist) if max_sl_dist > 0 else raw_sl_dist
    if direction == "LONG":
        sl = round(entry_f - sl_dist, 6)
        tp1 = round(entry_f + (atr_f * 1.65) * total_fee_mult, 6)
        tp2 = round(entry_f + (atr_f * 2.85) * total_fee_mult, 6)
        tp3 = round(entry_f + (atr_f * 4.20) * total_fee_mult, 6)
    else:
        sl = round(entry_f + sl_dist, 6)
        tp1 = round(entry_f - (atr_f * 1.65) * total_fee_mult, 6)
        tp2 = round(entry_f - (atr_f * 2.85) * total_fee_mult, 6)
        tp3 = round(entry_f - (atr_f * 4.20) * total_fee_mult, 6)
    return sl, tp1, tp2, tp3


def calc_pct_change(entry, target):
    if not entry:
        return 0.0
    return ((target - entry) / entry) * 100


def has_valid_tp1_distance(entry, tp1):
    if not entry or entry <= 0:
        return False
    return abs((tp1 - entry) / entry) * 100 >= MIN_TP1_PCT


def calc_rr(entry, sl, target):
    risk = abs(entry - sl)
    fee_cost = abs(entry) * ((FEE_BUFFER_PCT * 2.0 + SLIPPAGE_BUFFER_PCT) / 100.0)
    reward = max(0.0, abs(target - entry) - fee_cost)
    if risk <= 0:
        return 0.0
    return reward / risk


def enrich_indicators(df):
    out = df.copy()
    out["vol_ma20"] = out["volume"].rolling(20).mean()
    out["rsi"] = ta.rsi(out["close"], length=14)
    out["atr"] = ta.atr(out["high"], out["low"], out["close"], length=14)
    adx_df = ta.adx(out["high"], out["low"], out["close"], length=14)
    if adx_df is not None and not adx_df.empty:
        adx_col = next((c for c in adx_df.columns if c.startswith("ADX_")), None)
        out["adx"] = adx_df[adx_col] if adx_col else pd.NA
    else:
        out["adx"] = pd.NA
    return out


def evaluate_row_filters(
    row,
    drop_stats=None,
    vol_mult=VOLUME_SPIKE_MULT,
    min_adx=MIN_ADX,
    require_adx=REQUIRE_ADX_FILTER,
    min_body=MIN_BODY_RATIO,
):
    vol_ma = row["vol_ma20"]
    atr = row["atr"]
    rsi_val = row["rsi"]
    close_f = float(row["close"])
    if pd.isna(vol_ma) or pd.isna(atr) or pd.isna(rsi_val) or float(vol_ma) <= 0 or close_f <= 0:
        if drop_stats is not None:
            drop_stats["na_ind"] = drop_stats.get("na_ind", 0) + 1
        return None

    atr_pct = (float(atr) / close_f) * 100.0
    if atr_pct > float(MAX_ATR_PCT):
        if drop_stats is not None:
            drop_stats["high_atr"] = drop_stats.get("high_atr", 0) + 1
        return None

    adx_val = row.get("adx", pd.NA)
    if require_adx and pd.notna(adx_val) and float(adx_val) < min_adx:
        if drop_stats is not None:
            drop_stats["low_adx"] = drop_stats.get("low_adx", 0) + 1
        return None

    vol_ratio = float(row["volume"]) / float(vol_ma)
    if vol_ratio < vol_mult:
        if drop_stats is not None:
            drop_stats["low_vol"] = drop_stats.get("low_vol", 0) + 1
        return None

    candle_range = float(row["high"]) - float(row["low"])
    if candle_range <= 0:
        if drop_stats is not None:
            drop_stats["zero_range"] = drop_stats.get("zero_range", 0) + 1
        return None

    body_ratio = abs(close_f - float(row["open"])) / candle_range
    if body_ratio < min_body:
        if drop_stats is not None:
            drop_stats["small_body"] = drop_stats.get("small_body", 0) + 1
        return None

    rsi_f = float(rsi_val)
    if row["close"] > row["open"]:
        if 48.0 < rsi_f < MAX_RSI_LONG:
            return "LONG"
        if drop_stats is not None:
            drop_stats["rsi_range"] = drop_stats.get("rsi_range", 0) + 1
        return None

    if row["close"] < row["open"]:
        if MIN_RSI_SHORT < rsi_f < 52.0:
            return "SHORT"
        if drop_stats is not None:
            drop_stats["rsi_range"] = drop_stats.get("rsi_range", 0) + 1
        return None

    if drop_stats is not None:
        drop_stats["doji"] = drop_stats.get("doji", 0) + 1
    return None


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

            if ema20 > ema50 * 1.0015:
                res = ("LONG", "1H Trend: Bullish (LONG)")
            elif ema20 < ema50 * 0.9985:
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
    if not re.fullmatch(r"[A-Z0-9]{2,12}", base):
        return False
    if base in EXCLUDED_BASES or any(base.startswith(p) for p in NON_CRYPTO_PREFIXES):
        return False
    if (STRICT_CRYPTO_WHITELIST or require_major) and base not in MAJOR_CRYPTO_BASES:
        return False
    if market is not None:
        if market.get("active") is False or market.get("linear") is False:
            return False
        quote = str(market.get("quote") or "").upper()
        if quote and quote != "USDT":
            return False
        inst_type = str((market.get("info") or {}).get("instType", "")).upper()
        if inst_type and inst_type != "SWAP":
            return False
    return True


def get_binance_coins():
    try:
        resp = http_request_with_retry("GET", "https://data-api.binance.vision/api/v3/exchangeInfo", timeout=12)
        data = resp.json()
        return {
            s["baseAsset"].upper()
            for s in data.get("symbols", [])
            if s.get("quoteAsset") == "USDT"
            and s.get("status") == "TRADING"
            and s.get("baseAsset", "").upper() not in EXCLUDED_BASES
            and not any(s.get("baseAsset", "").upper().startswith(p) for p in NON_CRYPTO_PREFIXES)
        }
    except Exception as e:
        print(f"Binance markets fetch error: {e}")
        return set()


def get_bybit_coins(binance_coins):
    try:
        resp = http_request_with_retry(
            "GET",
            "https://api.coingecko.com/api/v3/exchanges/bybit_derivatives/tickers",
            params={"page": 1},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=12,
        )
        if resp.status_code == 200:
            coins = {
                t["base"].upper()
                for t in resp.json().get("tickers", [])
                if t.get("target") == "USDT"
                and t.get("base")
                and t["base"].upper() not in EXCLUDED_BASES
                and not any(t["base"].upper().startswith(p) for p in NON_CRYPTO_PREFIXES)
            }
            if coins:
                return coins
    except Exception:
        pass
    return set(binance_coins)


def get_mexc_coins():
    try:
        mexc = ccxt.mexc({"options": {"defaultType": "swap"}})
        markets = mexc.load_markets()
        return {
            m["base"].upper()
            for m in markets.values()
            if m.get("quote") == "USDT"
            and m.get("active")
            and m.get("base", "").upper() not in EXCLUDED_BASES
            and not any(m.get("base", "").upper().startswith(p) for p in NON_CRYPTO_PREFIXES)
        }
    except Exception as e:
        print(f"MEXC markets fetch error: {e}")
        return set()


def build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins, okx_coins=None, rotation_idx=0):
    sym_u = str(clean_symbol or "").upper()
    candidates = []

    if sym_u in (bybit_coins or set()) and clean_url(BYBIT_REF_LINK):
        candidates.append(("bybit", f"🟡 {sym_u} on Bybit", clean_url(BYBIT_REF_LINK)))
    if sym_u in (binance_coins or set()) and clean_url(BINANCE_REF_LINK):
        candidates.append(("binance", f"⚡ {sym_u} on Binance", clean_url(BINANCE_REF_LINK)))
    if sym_u in (mexc_coins or set()) and clean_url(MEXC_REF_LINK):
        candidates.append(("mexc", f"🔵 {sym_u} on MEXC", clean_url(MEXC_REF_LINK)))
    if (okx_coins is None or sym_u in okx_coins) and clean_url(OKX_REF_LINK):
        candidates.append(("okx", f"🔥 {sym_u} on OKX", clean_url(OKX_REF_LINK)))

    if not candidates:
        return None

    digest_num = int(hashlib.md5(sym_u.encode("utf-8")).hexdigest()[:8], 16)
    shift = (int(rotation_idx or 0) + digest_num) % len(candidates)
    ordered = candidates[shift:] + candidates[:shift]

    row = [{"text": label, "url": url} for _, label, url in ordered[:2]]
    return {"inline_keyboard": [row]} if row else None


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
    symbols = []
    markets = markets or {}
    for s, d in (tickers or {}).items():
        mkt = markets.get(s)
        if not is_valid_crypto_perp(s, mkt, require_major=False):
            continue
        if estimate_usdt_volume(d, mkt) >= MIN_24H_VOLUME:
            symbols.append(s)
    return symbols


# =====================================================================
# ПУНКТ 3: ПОДПИСИ НА ГРАФИКАХ (РАЗНЕСЕНИЕ И ОФОРМЛЕНИЕ МЕТОК)
# =====================================================================

def _spread_y_labels(ax, labels_spec):
    y_min, y_max = ax.get_ylim()
    span = max(abs(float(y_max) - float(y_min)), 1e-12)
    min_gap = span * 0.045

    indexed = sorted(
        [(idx, float(p), tag, col) for idx, (p, tag, col) in enumerate(labels_spec)],
        key=lambda item: item[1],
    )
    adjusted = []
    last_y = None
    for idx, price_val, tag, col in indexed:
        y_pos = max(y_min + span * 0.02, min(y_max - span * 0.02, price_val))
        if last_y is not None and (y_pos - last_y) < min_gap:
            y_pos = min(y_max - span * 0.015, last_y + min_gap)
        adjusted.append((idx, price_val, y_pos, tag, col))
        last_y = y_pos

    adjusted.sort(key=lambda item: item[0])
    return [(price_val, y_pos, tag, col) for _, price_val, y_pos, tag, col in adjusted]


def generate_chart(
    df,
    symbol,
    entry,
    tp1,
    tp2,
    tp3,
    sl,
    filename="chart.png",
    breakeven_active=False,
    initial_sl=None,
):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")

    line_vals = [entry, tp1, tp2, tp3]
    line_cols = ["#2962FF", "#00C853", "#00A844", "#007E33"]
    line_styles = ["--", "--", "--", "--"]
    line_widths = [1.15, 1.15, 1.15, 1.15]
    labels_spec = [
        (entry, f"BE {fmt_price(entry)}" if breakeven_active else f"Entry {fmt_price(entry)}", "#FF9100" if breakeven_active else "#2962FF"),
        (tp1, f"TP1 {fmt_price(tp1)}", "#00C853"),
        (tp2, f"TP2 {fmt_price(tp2)}", "#00A844"),
        (tp3, f"TP3 {fmt_price(tp3)}", "#007E33"),
    ]

    if breakeven_active:
        line_vals.append(entry)
        line_cols.append("#FF9100")
        line_styles.append("-")
        line_widths.append(1.5)
        if initial_sl is not None and abs(float(initial_sl) - float(entry)) > 1e-12:
            init_sl_f = float(initial_sl)
            line_vals.append(init_sl_f)
            line_cols.append("#90A4AE")
            line_styles.append(":")
            line_widths.append(1.0)
            labels_spec.append((init_sl_f, f"Init SL {fmt_price(init_sl_f)}", "#78909C"))
    else:
        sl_f = float(sl)
        line_vals.append(sl_f)
        line_cols.append("#FF1744")
        line_styles.append("--")
        line_widths.append(1.15)
        labels_spec.append((sl_f, f"SL {fmt_price(sl_f)}", "#FF1744"))

    hlines = dict(
        hlines=line_vals,
        colors=line_cols,
        linestyle=line_styles,
        linewidths=line_widths,
    )
    fig, axes = mpf.plot(
        plot_df,
        type="candle",
        volume=True,
        style="charles",
        title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})",
        hlines=hlines,
        returnfig=True,
        figsize=(9.6, 5.4),
    )

    try:
        fig.subplots_adjust(right=0.82)
        ax_price = axes[0]
        x_right = len(plot_df) - 0.35
        for price_val, y_label_pos, tag, color in _spread_y_labels(ax_price, labels_spec):
            if abs(y_label_pos - price_val) > 1e-12:
                ax_price.plot(
                    [len(plot_df) - 1.0, x_right],
                    [price_val, y_label_pos],
                    color=color,
                    linestyle=":",
                    linewidth=0.8,
                    alpha=0.7,
                    clip_on=False,
                )
            ax_price.text(
                x_right,
                y_label_pos,
                f" {tag} ",
                color=color,
                fontsize=8.0,
                fontweight="bold",
                va="center",
                ha="left",
                clip_on=False,
                bbox=dict(boxstyle="round,pad=0.18", facecolor="#FFFFFF", edgecolor=color, linewidth=0.7, alpha=0.92),
            )

        fig.savefig(filename, dpi=150, bbox_inches="tight")
    finally:
        plt.close(fig)


def generate_clean_price_chart(df, symbol, filename="recap_market_chart.png"):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")
    fig, _ = mpf.plot(
        plot_df,
        type="candle",
        volume=True,
        style="charles",
        title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})",
        returnfig=True,
        figsize=(9, 5.0),
    )
    try:
        fig.savefig(filename, dpi=150, bbox_inches="tight")
    finally:
        plt.close(fig)


def load_font(size, bold=False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def draw_progress_bar(draw, width, step_idx, total_steps, accent):
    margin_x = 44
    gap = 14
    bar_w = (width - margin_x * 2 - gap * (total_steps - 1)) // total_steps
    y1, y2 = 40, 50
    for idx in range(total_steps):
        x1 = margin_x + idx * (bar_w + gap)
        x2 = x1 + bar_w
        fill = accent if idx <= step_idx else (45, 56, 80)
        draw.rounded_rectangle([x1, y1, x2, y2], radius=5, fill=fill)


def strip_html_tags(raw_html):
    return (
        str(raw_html)
        .replace("<b>", "")
        .replace("</b>", "")
        .replace("<i>", "")
        .replace("</i>", "")
        .replace("<code>", "")
        .replace("</code>", "")
    )


def wrap_text_lines(draw, text, font, max_width):
    lines = []
    for paragraph in str(text).split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        current = ""
        for w in paragraph.split(" "):
            trial = f"{current} {w}".strip() if current else w
            bbox = draw.textbbox((0, 0), trial, font=font)
            if (bbox[2] - bbox[0]) <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = w
        if current:
            lines.append(current)
    return "\n".join(lines)


def _format_voiceover_for_tts(raw_text):
    txt = str(raw_text or "")
    txt = txt.replace("+", " плюс ").replace("-", " минус ")
    txt = re.sub(r"\bTP1\b", "первую цель", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bTP2\b", "вторую цель", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bTP3\b", "третью цель", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bBE\b", "безубыток", txt)
    txt = re.sub(r"\bSL\b", "стоп", txt)
    txt = re.sub(r"\bBTC\b", "биткоин", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bETH\b", "эфир", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


async def _synthesize_tts_async(text, audio_path, voice, rate):
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(audio_path)


def _run_tts_attempt(text, audio_path, voice, rate):
    if os.path.exists(audio_path):
        os.remove(audio_path)
    asyncio.run(_synthesize_tts_async(text, audio_path, voice, rate))
    return os.path.exists(audio_path) and os.path.getsize(audio_path) > 0


def _run_gtts_fallback(text, audio_path, lang="ru"):
    if gTTS is None:
        return False
    try:
        if os.path.exists(audio_path):
            os.remove(audio_path)
        gTTS(text=text, lang=lang, slow=False).save(audio_path)
        return os.path.exists(audio_path) and os.path.getsize(audio_path) > 0
    except Exception as e:
        print(f"gTTS fallback error: {e}")
        return False


def _create_fallback_audio(audio_path, duration_sec=4.2):
    if gTTS is not None:
        try:
            if os.path.exists(audio_path):
                os.remove(audio_path)
            gTTS(text=".", lang="ru", slow=False).save(audio_path)
            if os.path.exists(audio_path) and os.path.getsize(audio_path) > 0:
                return True
        except Exception:
            pass
    return False


def get_media_duration(media_path, default_dur=4.0):
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                media_path,
            ],
            capture_output=True, text=True,
        )
        if res.returncode == 0 and res.stdout.strip():
            val = float(res.stdout.strip())
            if val > 0.2:
                return val
    except Exception:
        pass
    return default_dur


def generate_voiceover_audio(narration_text, audio_path="voiceover.mp3", voice=None, rate=None):
    spoken_text = _format_voiceover_for_tts(narration_text)
    if not spoken_text:
        return False

    primary_voice = (voice or TTS_VOICE or "en-US-AndrewNeural").strip()
    use_rate = (rate or TTS_RATE or "-2%").strip()
    voices_to_try = [primary_voice]
    if primary_voice.startswith("ru-RU") and TIKTOK_TTS_FALLBACK_VOICE not in voices_to_try:
        voices_to_try.append(TIKTOK_TTS_FALLBACK_VOICE)

    last_err = None
    for v_name in voices_to_try:
        for r_try in (use_rate, "+0%"):
            for attempt in range(2):
                try:
                    if _run_tts_attempt(spoken_text, audio_path, v_name, r_try):
                        if v_name != primary_voice:
                            print(f"TTS succeeded via fallback voice: {v_name}")
                        return True
                except Exception as e:
                    last_err = e
                    time.sleep(1.0 * (attempt + 1))

    fallback_lang = "ru" if primary_voice.startswith("ru-RU") else "en"
    if _run_gtts_fallback(spoken_text, audio_path, lang=fallback_lang):
        print(f"TTS succeeded via gTTS ({fallback_lang}) fallback.")
        return True

    print(f"TTS voiceover fallback (silent/no-audio): {last_err}")
    return False


def render_animated_slides_to_mp4(s1, s2, s3, video_path, narration_text=None, tts_voice=None, tts_rate=None):
    s1.save("reel_slide1.png")
    s2.save("reel_slide2.png")
    s3.save("reel_slide3.png")

    audio_path = "reel_voice.mp3"
    has_voice = bool(narration_text) and generate_voiceover_audio(
        narration_text, audio_path, voice=tts_voice, rate=tts_rate
    )

    filter_complex = (
        "[0:v]scale=2160:3840,"
        "zoompan=z='min(zoom+0.0005,1.05)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=102:s=1080x1920:fps=30,"
        "setsar=1[v0];"
        "[1:v]scale=2160:3840,"
        "zoompan=z='min(zoom+0.0003,1.055)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=192:s=1080x1920:fps=30,"
        "setsar=1[v1];"
        "[2:v]scale=2160:3840,"
        "zoompan=z='min(zoom+0.0005,1.05)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=90:s=1080x1920:fps=30,"
        "setsar=1[v2];"
        "[v0][v1]xfade=transition=fade:duration=0.35:offset=3.0[v01];"
        "[v01][v2]xfade=transition=fade:duration=0.35:offset=9.0,format=yuv420p[v]"
    )

    base_inputs = ["-i", "reel_slide1.png", "-i", "reel_slide2.png", "-i", "reel_slide3.png"]
    if has_voice:
        cmd = [
            "ffmpeg", "-y", *base_inputs, "-i", audio_path,
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "3:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-t", "12.0", video_path,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", *base_inputs,
            "-filter_complex", filter_complex,
            "-map", "[v]",
            "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-t", "12.0", video_path,
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"ffmpeg video build error: {res.stderr[-500:]}")
        return False
    return os.path.exists(video_path) and os.path.getsize(video_path) > 0


# =====================================================================
# ПУНКТ 4: ЧЕРНОВИКИ ДЛЯ X И TIKTOK (ШТАТНЫЙ ВЕЧЕРНИЙ СЛОТ БЕЗ ДУБЛЕЙ)
# =====================================================================

def _format_x_error(exc):
    parts = [str(exc)]
    resp = getattr(exc, "response", None)
    if resp is not None:
        status = getattr(resp, "status_code", None)
        if status is not None:
            parts.append(f"status={status}")
        try:
            body_txt = (resp.text or "").strip()
            if body_txt:
                parts.append(f"body={body_txt[:600]}")
        except Exception:
            pass
    return " | ".join(parts)


def _fit_tweet_280(body_lines, footer_text):
    footer = (footer_text or "").strip()
    max_body = 280 - len(footer) - (2 if footer else 0)
    if max_body < 40:
        return footer[:280]

    kept = []
    for line in body_lines:
        clean_line = re.sub(r"\s+", " ", str(line or "")).strip()
        if not clean_line:
            continue
        trial = "\n".join(kept + [clean_line])
        if len(trial) <= max_body:
            kept.append(clean_line)
        else:
            break

    body = "\n".join(kept).strip()
    if not body and body_lines:
        first = re.sub(r"\s+", " ", str(body_lines[0] or "")).strip()
        body = first[: max(1, max_body - 1)].rstrip() + "…"
    return f"{body}\n\n{footer}".strip() if footer else body


def dispatch_x_draft_to_telegram(tweet_text, context_label="DAILY 24H RECAP"):
    if not TIKTOK_DRAFT_CHAT_ID:
        return False
    msg_text = f"𝕏 <b>ЧЕРНОВИК ПОСТА ДЛЯ X ({context_label})</b>\n\n<code>{tweet_text}</code>"
    try:
        r = http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={
                "chat_id": TIKTOK_DRAFT_CHAT_ID,
                "text": msg_text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
        if not r.ok:
            print(f"X draft send error: {r.status_code} {r.text}")
            return False
        return True
    except Exception as e:
        print(f"X draft send exception: {e}")
        return False


def _has_sent_x_daily_post_today(today_str):
    if not os.path.exists(X_DAILY_POST_STATE_FILE):
        return False
    try:
        with open(X_DAILY_POST_STATE_FILE, encoding="utf-8") as f:
            return f.read().strip() == today_str
    except Exception:
        return False


def _mark_x_daily_post_sent(today_str):
    try:
        with open(X_DAILY_POST_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(today_str)
    except Exception as e:
        print(f"Failed to save X daily post state: {e}")


def _has_meaningful_x_recap_reason(summary, scanned_cache=None):
    total = int((summary or {}).get("total") or 0)
    tp1 = int((summary or {}).get("tp1") or 0)
    tp2 = int((summary or {}).get("tp2") or 0)
    tp3 = int((summary or {}).get("tp3") or 0)
    be = int((summary or {}).get("be") or 0)
    sl = int((summary or {}).get("sl") or 0)
    btc_chg = abs(float((summary or {}).get("btc_chg") or 0.0))
    eth_chg = abs(float((summary or {}).get("eth_chg") or 0.0))

    max_vol = max(
        [float(x.get("vol_ratio") or 0.0) for x in (scanned_cache or []) if isinstance(x, dict)] or [0.0]
    )
    has_trade_events = (total > 0) or ((tp1 + tp2 + tp3 + be + sl) > 0)
    has_market_impulse = (btc_chg >= 2.0) or (eth_chg >= 2.5) or (max_vol >= 2.5)
    return has_trade_events or has_market_impulse


def build_x_daily_recap_tweet(tickers, signals_state, scanned_cache=None, summary=None):
    if summary is None:
        summary = collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
    btc_chg = float((summary or {}).get("btc_chg") or 0.0)
    eth_chg = float((summary or {}).get("eth_chg") or 0.0)

    vol_spikes = sorted(
        [
            item for item in (scanned_cache or [])
            if isinstance(item, dict) and item.get("symbol") and float(item.get("vol_ratio") or 0.0) > 0
        ],
        key=lambda x: float(x.get("vol_ratio") or 0.0),
        reverse=True,
    )
    top_vol_str = ", ".join(
        f"${str(x['symbol']).split('/')[0].upper()} x{float(x['vol_ratio']):.1f}"
        for x in vol_spikes[:2]
    )

    top_deals = (summary or {}).get("top_deals") or []
    deals_str = ", ".join(
        f"${d['sym']} {d['pct']:+.1f}% ({d['stage']})"
        for d in top_deals[:3]
    )

    total = int((summary or {}).get("total") or 0)
    tp1 = int((summary or {}).get("tp1") or 0)
    tp2 = int((summary or {}).get("tp2") or 0)
    tp3 = int((summary or {}).get("tp3") or 0)
    be = int((summary or {}).get("be") or 0)
    sl = int((summary or {}).get("sl") or 0)
    tg_link = clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026"

    lines = [
        f"📊 24h Trading & Market Recap: BTC {btc_chg:+.1f}% | ETH {eth_chg:+.1f}%",
    ]
    if top_vol_str:
        lines.append(f"Vol spikes: {top_vol_str}")
    if deals_str:
        lines.append(f"Top setups: {deals_str}")
    lines.append(f"24h ({total} sig): TP1 {tp1} · TP2 {tp2} · TP3 {tp3} · BE {be} · SL {sl}")
    lines.append(f"Live calls: {tg_link}")

    return _fit_tweet_280(lines, "#Crypto #Trading")


def maybe_publish_daily_x_recap(tickers, signals_state, scanned_cache=None, slot_id=None, summary=None):
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_id is None:
        slot_type, active_slot = get_active_schedule_slot(now_utc)
        if slot_type not in ("evening", "weekly"):
            return False
        slot_id = active_slot

    today_str = now_utc.strftime("%Y-%m-%d")
    task_key = f"{slot_id}:x_recap"
    if _is_schedule_task_claimed(task_key, now_ts, legacy_check_fn=lambda: _has_sent_x_daily_post_today(today_str)):
        print(f"X daily recap already claimed/sent for {task_key}; skipping.")
        return False

    if summary is None:
        summary = collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
    if not _has_meaningful_x_recap_reason(summary, scanned_cache=scanned_cache):
        print("Skipping X daily recap draft: no meaningful trade events or market impulse today.")
        return False

    if not _claim_schedule_task(task_key, now_ts, meta={"date": today_str}):
        return False

    tweet_text = build_x_daily_recap_tweet(tickers, signals_state, scanned_cache=scanned_cache, summary=summary)
    sent_ok = dispatch_x_draft_to_telegram(tweet_text, context_label="DAILY 24H RECAP")
    if sent_ok:
        _mark_x_daily_post_sent(today_str)

    if not ENABLE_X_AUTO_POST:
        _finalize_schedule_task(task_key, now_ts, ok=sent_ok)
        return sent_ok
    if not (X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET):
        print("X API credentials not set — daily draft sent to Telegram.")
        _finalize_schedule_task(task_key, now_ts, ok=sent_ok)
        return sent_ok

    try:
        client = tweepy.Client(
            consumer_key=X_API_KEY, consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN, access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        resp = client.create_tweet(text=tweet_text)
        tweet_id = (resp.data or {}).get("id")
        print(f"Posted daily 24h recap to X (tweet_id={tweet_id}).")
        _mark_x_daily_post_sent(today_str)
        _finalize_schedule_task(task_key, now_ts, ok=True)
        return True
    except Exception as e:
        print(f"X daily recap publish error: {_format_x_error(e)}")
        _finalize_schedule_task(task_key, now_ts, ok=sent_ok)
        return sent_ok


def generate_x_deal_video(deal_info, video_path="x_deal_reel.mp4"):
    clean_symbol = deal_info["symbol"].split("/")[0]
    direction = deal_info["direction"]
    entry = deal_info["entry"]
    tp1 = deal_info["tp1"]
    tp2 = deal_info["tp2"]
    tp3 = deal_info["tp3"]
    sl = deal_info["sl"]
    be_active = bool(deal_info.get("breakeven_active", False))
    init_sl = deal_info.get("initial_sl")
    tp_num = deal_info["tp_num"]
    profit_pct = deal_info["profit_pct"]
    vol_ratio = deal_info["vol_ratio"]
    rsi_val = deal_info["rsi"]
    adx_val = deal_info["adx"]
    target_price = deal_info["target_price"]
    rr_val = calc_rr(entry, init_sl if init_sl is not None else sl, target_price)

    generate_chart(
        deal_info["df"],
        deal_info["symbol"],
        entry,
        tp1,
        tp2,
        tp3,
        sl,
        filename="x_reel_chart.png",
        breakeven_active=be_active,
        initial_sl=init_sl,
    )

    W, H = 1080, 1920
    bg_color = (12, 16, 26)
    card_color = (22, 29, 44)
    badge_bg = (18, 48, 42) if direction == "LONG" else (54, 24, 34)
    accent = (0, 224, 132) if direction == "LONG" else (255, 84, 108)
    border_soft = (46, 58, 84)
    text_main = (245, 247, 252)
    text_muted = (165, 176, 198)

    f_tag = load_font(28, bold=True)
    f_huge = load_font(70, bold=True)
    f_title = load_font(37, bold=True)
    f_h2 = load_font(35, bold=True)
    f_body = load_font(30, bold=False)
    f_body_b = load_font(32, bold=True)
    f_small = load_font(25, bold=False)

    s1 = Image.new("RGB", (W, H), bg_color)
    d1 = ImageDraw.Draw(s1)
    draw_progress_bar(d1, W, 0, 3, accent)
    d1.rounded_rectangle([60, 170, W - 60, H - 210], radius=40, fill=card_color, outline=border_soft, width=2)
    d1.rounded_rectangle([110, 230, 560, 292], radius=16, fill=badge_bg)
    d1.text((132, 245), f"SETUP RECAP • {TIMEFRAME}", fill=accent, font=f_tag)
    d1.text((110, 325), f"${clean_symbol} ({direction})", fill=text_main, font=f_huge)
    d1.rounded_rectangle([110, 430, 560, 535], radius=24, fill=badge_bg, outline=accent, width=2)
    d1.text((135, 445), f"+{profit_pct:.2f}%", fill=accent, font=f_huge)
    d1.text((110, 575), f"Target TP{tp_num} Hit (R:R 1:{rr_val:.1f})", fill=text_main, font=f_title)
    d1.text(
        (110, 690),
        "Key technical factors:\n• High-volume impulse confirmation\n• 1H trend & ADX alignment\n• Pre-planned ATR targets & stop",
        fill=text_muted, font=f_body, spacing=20,
    )
    d1.text((110, H - 295), "Not financial advice • Market analytics", fill=text_muted, font=f_small)

    s2 = Image.new("RGB", (W, H), bg_color)
    d2 = ImageDraw.Draw(s2)
    draw_progress_bar(d2, W, 1, 3, accent)
    d2.text((60, 100), f"${clean_symbol} {direction} CHART EXECUTION", fill=text_main, font=f_h2)
    chart_img = Image.open("x_reel_chart.png").convert("RGB")
    chart_w = W - 120
    chart_h = int(chart_img.height * (chart_w / chart_img.width))
    chart_y = 170
    chart_img = chart_img.resize((chart_w, chart_h))
    d2.rounded_rectangle([54, chart_y - 6, W - 54, chart_y + chart_h + 6], radius=22, outline=border_soft, width=2)
    s2.paste(chart_img, (60, chart_y))

    box_y = chart_y + chart_h + 28
    d2.rounded_rectangle([60, box_y, W - 60, H - 140], radius=32, fill=card_color, outline=border_soft, width=2)
    adx_str = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "n/a"
    sl_line = f"• Stop Loss (BE): {fmt_price(entry)}" if be_active else f"• Stop Loss (SL): {fmt_price(sl)}"
    d2.text((95, box_y + 32), "Confirmed levels & metrics:", fill=accent, font=f_body_b)
    d2.text(
        (95, box_y + 92),
        f"• Volume spike: x{vol_ratio:.1f} vs MA20\n"
        f"• RSI (14): {rsi_val:.1f} | ADX (14): {adx_str}\n"
        f"• Entry: {fmt_price(entry)}\n"
        f"• Target TP{tp_num}: {fmt_price(target_price)} (+{profit_pct:.2f}%)\n"
        f"{sl_line}",
        fill=text_main, font=f_body, spacing=16,
    )

    s3 = Image.new("RGB", (W, H), bg_color)
    d3 = ImageDraw.Draw(s3)
    draw_progress_bar(d3, W, 2, 3, accent)
    d3.rounded_rectangle([60, 210, W - 60, H - 230], radius=40, fill=card_color, outline=border_soft, width=2)
    d3.rounded_rectangle([110, 270, 565, 330], radius=16, fill=badge_bg)
    d3.text((132, 284), "RISK PROTOCOL", fill=accent, font=f_tag)
    d3.text((110, 365), "Consistent execution\nover hype", fill=text_main, font=f_title, spacing=14)
    d3.text(
        (110, 520),
        f"1. Lock partial profit at TP1\n2. Move SL to breakeven (+{OKX_BE_BUFFER_PCT:.2f}% buf)\n3. Trail stop after TP2\n4. Risk max {OKX_MAX_RISK_PER_TRADE_PCT:.1f}% per position",
        fill=text_main, font=f_body, spacing=22,
    )
    d3.text((110, H - 345), "Full real-time logs in Telegram.\nNot financial or investment advice.", fill=text_muted, font=f_small, spacing=10)

    dir_word = "long" if direction == "LONG" else "short"
    narration = (
        f"{clean_symbol} {dir_word} setup recap on the 15-minute chart. "
        f"Triggered on a {vol_ratio:.1f}x volume spike aligned with higher-timeframe momentum, "
        f"reaching take profit {tp_num} for a {profit_pct:.1f} percent unleveraged move. "
        f"Always manage risk with a hard stop loss. Not financial advice."
    )
    return render_animated_slides_to_mp4(s1, s2, s3, video_path, narration_text=narration, tts_voice=TTS_VOICE, tts_rate=TTS_RATE)


def publish_tp_win_to_x(win_info):
    return False


def publish_digest_to_x(digest_html_text):
    return False


# =====================================================================
# TIKTOK EVENING DAILY DEAL & MARKET RECAP REEL (CHARTS + DYNAMICS)
# =====================================================================

def sanitize_canvas_text(raw_text):
    txt = strip_html_tags(raw_text)
    txt = re.sub(
        r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u200d\ufe0f]",
        "",
        txt,
    )
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip()


def fit_text_to_box(draw, text, max_width, max_height, start_size=48, min_size=30, bold=True, line_spacing=10):
    for size in range(start_size, min_size - 1, -2):
        font = load_font(size, bold=bold)
        wrapped = wrap_text_lines(draw, text, font, max_width)
        bbox = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=line_spacing)
        if (bbox[2] - bbox[0]) <= max_width and (bbox[3] - bbox[1]) <= max_height:
            return font, wrapped
    font = load_font(min_size, bold=bold)
    return font, wrap_text_lines(draw, text, font, max_width)


def _draw_metric_strip(draw, left_x, y, max_w, metrics):
    if not metrics:
        return y
    cols = len(metrics)
    gap = 14
    tile_w = (max_w - gap * (cols - 1)) // cols
    tile_h = 128
    f_lbl = load_font(19, bold=True)
    f_val = load_font(31, bold=True)

    for i, (lbl, val, col) in enumerate(metrics):
        x1 = left_x + i * (tile_w + gap)
        draw.rounded_rectangle([x1, y, x1 + tile_w, y + tile_h], radius=16, fill=(15, 22, 36), outline=col, width=2)
        draw.text((x1 + 14, y + 14), sanitize_canvas_text(lbl).upper(), fill=(148, 163, 184), font=f_lbl)
        draw.text((x1 + 14, y + 56), sanitize_canvas_text(val), fill=col, font=f_val)
    return y + tile_h + 24


def draw_recap_frame(
    width, height, step_idx, kicker, big_stat, headline, bullets,
    metrics=None, is_bull=True, progress=0.5, chart_img=None, cta_box=None,
):
    bg = (7, 10, 18)
    accent = (16, 224, 140) if is_bull else (255, 78, 104)
    cyan = (56, 189, 248)
    amber = (250, 204, 21)
    fg = (248, 250, 252)
    muted = (176, 190, 214)

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    glow_col = accent if step_idx == 0 else (cyan if step_idx == 1 else amber)
    draw_progress_bar(draw, width, step_idx, 3, glow_col)

    left_x = 44
    max_w = (width - 88) - left_x
    cur_y = 74

    draw.text((left_x, cur_y), sanitize_canvas_text(kicker).upper(), fill=glow_col, font=load_font(25, bold=True))
    cur_y += 40

    if big_stat:
        f_stat = load_font(76, bold=True)
        stat_txt = sanitize_canvas_text(big_stat)
        sb = draw.textbbox((0, 0), stat_txt, font=f_stat)
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]
        shift_x = int((1.0 - progress) * 14)
        draw.text((left_x + shift_x, cur_y), stat_txt, fill=fg, font=f_stat)
        draw.rounded_rectangle(
            [left_x + shift_x, cur_y + sh + 10, left_x + shift_x + min(max_w, max(150, sw)), cur_y + sh + 18],
            radius=4, fill=glow_col,
        )
        cur_y += sh + 30

    f_head, w_head = fit_text_to_box(
        draw, sanitize_canvas_text(headline), max_w, 126, start_size=44, min_size=32, bold=True, line_spacing=8
    )
    draw.multiline_text((left_x, cur_y), w_head, fill=fg, font=f_head, spacing=8)
    cur_y = draw.multiline_textbbox((left_x, cur_y), w_head, font=f_head, spacing=8)[3] + 18

    if metrics:
        cur_y = _draw_metric_strip(draw, left_x, cur_y, max_w, metrics)

    if chart_img is not None:
        avail_h = (height - 460) - cur_y
        if avail_h >= 240:
            c_w = max_w
            c_h = min(int(chart_img.height * (c_w / chart_img.width)), avail_h)
            c_w = int(chart_img.width * (c_h / chart_img.height))
            zoom_factor = 1.0 + 0.03 * progress
            zw = max(1, int(c_w / zoom_factor))
            zh = max(1, int(c_h / zoom_factor))
            zx = max(0, (chart_img.width - zw) // 2)
            zy = max(0, (chart_img.height - zh) // 2)
            cropped = chart_img.crop((zx, zy, zx + zw, zy + zh)).resize((c_w, c_h), Image.Resampling.LANCZOS)
            draw.rounded_rectangle([left_x - 4, cur_y - 4, left_x + c_w + 4, cur_y + c_h + 4], radius=18, outline=glow_col, width=2)
            img.paste(cropped, (left_x, cur_y))
            cur_y += c_h + 22

    bottom_limit = height - 120
    clean_items = [sanitize_canvas_text(b) for b in (bullets or []) if sanitize_canvas_text(b)]
    if clean_items:
        shown = max(1, min(len(clean_items), int(progress * (len(clean_items) + 0.25)) + 1))
        f_line = load_font(34, bold=True)
        for idx in range(shown):
            if cur_y + 54 > bottom_limit:
                break
            is_curr = (idx == shown - 1)
            prefix = "▸ " if is_curr else "· "
            w_item = wrap_text_lines(draw, prefix + clean_items[idx], f_line, max_w)
            draw.multiline_text((left_x, cur_y), w_item, fill=(amber if is_curr else muted), font=f_line, spacing=8)
            cur_y = draw.multiline_textbbox((left_x, cur_y), w_item, font=f_line, spacing=8)[3] + 16

    if cta_box:
        box_h = 114
        by1 = height - 245
        by2 = by1 + box_h
        draw.rounded_rectangle([left_x, by1, left_x + max_w, by2], radius=22, fill=(17, 29, 46), outline=accent, width=2)
        draw.text((left_x + 24, by1 + 18), sanitize_canvas_text(cta_box[0]), fill=accent, font=load_font(28, bold=True))
        draw.text((left_x + 24, by1 + 60), sanitize_canvas_text(cta_box[1]), fill=fg, font=load_font(26, bold=False))

    return img


def render_recap_segment(spec, step_idx, seg_dur, fps, out_mp4, tmp_dir, chart_img=None):
    W, H, anim_fps = 1080, 1920, 15
    n_frames = max(12, int(round(seg_dur * anim_fps)))
    f_dir = os.path.join(tmp_dir, f"recap_s{step_idx}")
    os.makedirs(f_dir, exist_ok=True)

    for i in range(n_frames):
        p = i / max(1, n_frames - 1)
        frame = draw_recap_frame(
            W, H, step_idx=step_idx,
            kicker=spec["kicker"], big_stat=spec.get("big_stat", ""),
            headline=spec["headline"], bullets=spec.get("bullets", []),
            metrics=spec.get("metrics"), is_bull=spec.get("is_bull", True),
            progress=p, chart_img=chart_img, cta_box=spec.get("cta_box"),
        )
        frame.save(os.path.join(f_dir, f"f_{i:04d}.png"))

    cmd = [
        "ffmpeg", "-y",
        "-framerate", str(anim_fps),
        "-i", os.path.join(f_dir, "f_%04d.png"),
        "-filter_complex", f"[0:v]fps={fps},format=yuv420p[v]",
        "-map", "[v]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-t", str(seg_dur), out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"TikTok ffmpeg segment {step_idx + 1} stderr: {res.stderr[-400:]}")
        return False
    return True


def render_tiktok_video_isolated(slides_spec, video_path="tiktok_reel.mp4", chart_path=None):
    fps, cut_dur = 30, 0.10
    tmp_dir = tempfile.mkdtemp(prefix="tt_recap_")
    chart_img = None
    if chart_path and os.path.exists(chart_path):
        try:
            chart_img = Image.open(chart_path).convert("RGB")
        except Exception:
            chart_img = None

    try:
        specs = list(slides_spec[:3])
        while len(specs) < 3:
            specs.append(specs[-1])

        video_segs, audio_files, durations = [], [], []
        has_any_audio = True
        for idx, spec in enumerate(specs):
            vo_text = sanitize_canvas_text(spec.get("voiceover", ""))
            raw_mp3 = os.path.join(tmp_dir, f"vo_{idx + 1}.mp3")
            has_vo = bool(vo_text) and generate_voiceover_audio(vo_text, raw_mp3, voice=TIKTOK_TTS_VOICE, rate=TIKTOK_TTS_RATE)

            if has_vo:
                vo_dur = get_media_duration(raw_mp3, default_dur=11.0)
                seg_dur = round(max(10.5, vo_dur + 0.55), 2)
                audio_files.append(raw_mp3)
            else:
                seg_dur = 11.0
                fb_mp3 = os.path.join(tmp_dir, f"fb_{idx + 1}.mp3")
                if _create_fallback_audio(fb_mp3, duration_sec=seg_dur):
                    audio_files.append(fb_mp3)
                else:
                    has_any_audio = False

            seg_chart = chart_img if spec.get("show_chart") else None
            seg_mp4 = os.path.join(tmp_dir, f"vid_{idx + 1}.mp4")
            if not render_recap_segment(spec, idx, seg_dur, fps, seg_mp4, tmp_dir, chart_img=seg_chart):
                print(f"TikTok recap slide {idx + 1} error")
                return False
            video_segs.append(seg_mp4)
            durations.append(seg_dur)

        d0, d1, d2 = durations
        off1 = round(d0 - cut_dur, 3)
        off2 = round(off1 + d1 - cut_dur, 3)
        total_dur = round(off2 + d2, 3)

        if has_any_audio and len(audio_files) == 3:
            concat_txt = os.path.join(tmp_dir, "audio_list.txt")
            with open(concat_txt, "w", encoding="utf-8") as f_list:
                for af in audio_files:
                    f_list.write(f"file '{af}'\n")

            merged_audio = os.path.join(tmp_dir, "merged.mp3")
            a_res = subprocess.run(
                ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", merged_audio],
                capture_output=True, text=True,
            )
            if a_res.returncode != 0:
                merged_audio = audio_files[0]

            v_res = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", video_segs[0], "-i", video_segs[1], "-i", video_segs[2], "-i", merged_audio,
                    "-filter_complex",
                    f"[0:v][1:v]xfade=transition=fade:duration={cut_dur}:offset={off1}[v01];"
                    f"[v01][2:v]xfade=transition=fade:duration={cut_dur}:offset={off2},format=yuv420p[v]",
                    "-map", "[v]", "-map", "3:a?",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k",
                    "-t", str(total_dur),
                    video_path,
                ],
                capture_output=True, text=True,
            )
        else:
            v_res = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", video_segs[0], "-i", video_segs[1], "-i", video_segs[2],
                    "-filter_complex",
                    f"[0:v][1:v]xfade=transition=fade:duration={cut_dur}:offset={off1}[v01];"
                    f"[v01][2:v]xfade=transition=fade:duration={cut_dur}:offset={off2},format=yuv420p[v]",
                    "-map", "[v]",
                    "-an",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                    "-t", str(total_dur),
                    video_path,
                ],
                capture_output=True, text=True,
            )

        if v_res.returncode != 0:
            print(f"TikTok ffmpeg error: {v_res.stderr[-500:]}")
            return False

        print(f"TikTok evening deal & market recap rendered ({total_dur}s).")
        return os.path.exists(video_path) and os.path.getsize(video_path) > 0
    finally:
        if chart_img is not None:
            try:
                chart_img.close()
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


# =====================================================================
# ЕДИНАЯ СТАТИСТИКА СИГНАЛОВ (24Ч / 7Д / 30Д) И СВОДКА ДЛЯ X / TIKTOK
# =====================================================================

def _extract_record_event_ts(rec):
    last_ev = rec.get("last_event") if isinstance(rec.get("last_event"), dict) else {}
    for cand in (last_ev.get("ts"), rec.get("closed_at")):
        if cand is not None and float(cand) > 0:
            return float(cand)
    return 0.0


def _extract_record_published_ts(rec):
    raw_pub = rec.get("published_at")
    raw_candle = rec.get("candle_ts")
    if raw_pub is not None and float(raw_pub) > 0:
        return float(raw_pub)
    if raw_candle is not None and float(raw_candle) > 0:
        return float(raw_candle) / 1000.0
    return 0.0


def _collect_window_signal_records(signals_state, window_hours=None, now_ts=None):
    ts_now = float(now_ts or datetime.now(timezone.utc).timestamp())
    cutoff_ts = (ts_now - float(window_hours) * 3600.0) if window_hours else None

    published_recs = []
    recent_event_recs = []
    seen_pub = set()
    seen_ev = set()

    for _, rec in (signals_state or {}).items():
        if not isinstance(rec, dict) or not rec.get("message_id"):
            continue
        sym = str(rec.get("symbol") or "").upper()
        if not is_valid_crypto_perp(sym, require_major=False):
            continue

        pub_ts = _extract_record_published_ts(rec)
        ev_ts = _extract_record_event_ts(rec)
        dedup_id = f"{sym}:{str(rec.get('direction') or '').upper()}:{int(rec.get('message_id'))}"

        pub_in = (cutoff_ts is None) or (pub_ts > 0 and cutoff_ts <= pub_ts <= ts_now + 3600)
        ev_in = (cutoff_ts is None) or (ev_ts > 0 and cutoff_ts <= ev_ts <= ts_now + 3600)

        if pub_in and dedup_id not in seen_pub:
            seen_pub.add(dedup_id)
            published_recs.append((pub_ts, rec))

        if ev_in and dedup_id not in seen_ev:
            seen_ev.add(dedup_id)
            recent_event_recs.append((ev_ts or pub_ts, rec))

    published_recs.sort(key=lambda x: x[0], reverse=True)
    recent_event_recs.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in published_recs], [r for _, r in recent_event_recs]


def collect_published_signal_stats(signals_state, window_hours=None):
    pub_recs, _ = _collect_window_signal_records(signals_state, window_hours=window_hours)
    total = tp1 = tp2 = tp3 = be = sl = 0

    for rec in pub_recs:
        total += 1
        reported = set(rec.get("reported") or [])
        has_tp1 = ("tp1" in reported) or bool(rec.get("breakeven_active")) or ("be" in reported)
        has_tp2 = "tp2" in reported
        has_tp3 = "tp3" in reported
        has_be = "be" in reported
        has_sl = ("sl" in reported) and (not has_tp1) and (not has_be)

        if has_tp1:
            tp1 += 1
        if has_tp2:
            tp2 += 1
        if has_tp3:
            tp3 += 1
        if has_be:
            be += 1
        if has_sl:
            sl += 1

    return {"total": total, "tp1": tp1, "tp2": tp2, "tp3": tp3, "be": be, "sl": sl}


def _calc_honest_deal_move_pct(rec):
    entry = float(rec.get("entry") or 0.0)
    tp1 = float(rec.get("tp1") or 0.0)
    tp2 = float(rec.get("tp2") or 0.0)
    tp3 = float(rec.get("tp3") or 0.0)
    init_sl = float(
        rec.get("initial_sl") if rec.get("initial_sl") is not None else (rec.get("sl") or 0.0)
    )
    reported = set(rec.get("reported") or [])
    has_tp1 = "tp1" in reported or bool(rec.get("breakeven_active")) or ("be" in reported)
    has_tp2 = "tp2" in reported
    has_tp3 = "tp3" in reported
    has_be = "be" in reported
    has_sl = "sl" in reported and not has_tp1 and not has_be

    if entry <= 0:
        return None, "OPEN"

    tp1_pct = abs((tp1 - entry) / entry) * 100.0 if tp1 > 0 else 0.0
    tp2_pct = abs((tp2 - entry) / entry) * 100.0 if tp2 > 0 else tp1_pct
    tp3_pct = abs((tp3 - entry) / entry) * 100.0 if tp3 > 0 else tp2_pct
    sl_pct = -abs((init_sl - entry) / entry) * 100.0 if init_sl > 0 else -1.5
    be_pct = float(OKX_BE_BUFFER_PCT)

    if has_sl:
        return sl_pct, "SL"

    if has_tp3 and tp3 > 0:
        est = (
            OKX_TP1_CLOSE_RATIO * tp1_pct
            + OKX_TP2_CLOSE_RATIO * tp2_pct
            + max(0.0, 1.0 - OKX_TP1_CLOSE_RATIO - OKX_TP2_CLOSE_RATIO) * tp3_pct
        )
        return est, "TP3"

    if has_tp2 and tp2 > 0:
        rem_ratio = max(0.0, 1.0 - OKX_TP1_CLOSE_RATIO - OKX_TP2_CLOSE_RATIO)
        tail_pct = be_pct if bool(rec.get("closed")) else 0.0
        est = OKX_TP1_CLOSE_RATIO * tp1_pct + OKX_TP2_CLOSE_RATIO * tp2_pct + rem_ratio * tail_pct
        return est, "TP2"

    if has_be:
        rem_ratio = max(0.0, 1.0 - OKX_TP1_CLOSE_RATIO)
        est = OKX_TP1_CLOSE_RATIO * tp1_pct + rem_ratio * be_pct
        return est, "BE"

    if has_tp1 and tp1 > 0:
        est = OKX_TP1_CLOSE_RATIO * tp1_pct
        stage = "TP1" if bool(rec.get("closed")) else "TP1+"
        return est, stage

    return None, "OPEN"


def collect_24h_honest_deal_summary(signals_state, scanned_cache=None, tickers=None):
    pub_24h_recs, ev_24h_recs = _collect_window_signal_records(signals_state, window_hours=24)
    stats_24h = collect_published_signal_stats(signals_state, window_hours=24)

    total = stats_24h["total"]
    tp1_cnt = stats_24h["tp1"]
    tp2_cnt = stats_24h["tp2"]
    tp3_cnt = stats_24h["tp3"]
    be_cnt = stats_24h["be"]
    sl_cnt = stats_24h["sl"]
    open_cnt = sum(1 for r in pub_24h_recs if not bool(r.get("closed")))

    net_pct_sum = 0.0
    best_move_txt = None
    best_move_val = None
    featured_rec = None
    deal_entries = []

    cache_by_sym = {}
    vol_spikes = []
    for item in (scanned_cache or []):
        if isinstance(item, dict) and item.get("symbol") and item.get("df") is not None:
            s_key = str(item["symbol"])
            cache_by_sym[s_key] = item["df"]
            vr = float(item.get("vol_ratio") or 0.0)
            if vr > 0:
                vol_spikes.append((s_key.split("/")[0].upper(), vr))
    vol_spikes.sort(key=lambda x: x[1], reverse=True)
    max_vol_str = f"${vol_spikes[0][0]} x{vol_spikes[0][1]:.1f}" if vol_spikes else "x1.5+"

    btc_chg = float(((tickers or {}).get("BTC/USDT:USDT") or {}).get("percentage") or 0.0)
    eth_chg = float(((tickers or {}).get("ETH/USDT:USDT") or {}).get("percentage") or 0.0)

    combined_for_moves = {}
    for rec in pub_24h_recs + ev_24h_recs:
        uid = f"{rec.get('symbol')}:{rec.get('direction')}:{rec.get('message_id')}"
        if uid not in combined_for_moves:
            combined_for_moves[uid] = rec

    for rec in combined_for_moves.values():
        sym_full = str(rec.get("symbol") or "").upper()
        direction = str(rec.get("direction") or "LONG").upper()
        clean_sym = sym_full.split("/")[0]
        deal_est_pct, stage_label = _calc_honest_deal_move_pct(rec)

        if deal_est_pct is not None:
            net_pct_sum += deal_est_pct
            deal_entries.append({
                "sym": clean_sym,
                "sym_full": sym_full,
                "dir": direction,
                "pct": deal_est_pct,
                "stage": stage_label,
                "rec": rec,
            })
            if best_move_val is None or deal_est_pct > best_move_val:
                best_move_val = deal_est_pct
                best_move_txt = f"${clean_sym} {direction} ({deal_est_pct:+.2f}%)"

    deal_entries.sort(key=lambda x: x["pct"], reverse=True)
    top_deals = deal_entries[:3]
    if top_deals and top_deals[0].get("rec"):
        featured_rec = top_deals[0]["rec"]
    elif pub_24h_recs:
        featured_rec = pub_24h_recs[0]
    elif ev_24h_recs:
        featured_rec = ev_24h_recs[0]

    closed_deals = max(0, total - open_cnt)
    sl_rate_all_pct = (sl_cnt / total * 100.0) if total > 0 else 0.0
    sl_rate_closed_pct = (sl_cnt / closed_deals * 100.0) if closed_deals > 0 else 0.0

    chart_file = "tt_recap_chart.png"
    chart_built = False
    chart_label = None
    if featured_rec and featured_rec.get("symbol") in cache_by_sym:
        f_sym = str(featured_rec["symbol"])
        f_df = cache_by_sym[f_sym]
        f_entry = float(featured_rec.get("entry") or 0.0)
        f_tp1 = float(featured_rec.get("tp1") or 0.0)
        f_tp2 = float(featured_rec.get("tp2") or 0.0)
        f_tp3 = float(featured_rec.get("tp3") or 0.0)
        f_sl = float(featured_rec.get("sl") or 0.0)
        f_init_sl = featured_rec.get("initial_sl")
        f_be = bool(featured_rec.get("breakeven_active"))
        if f_entry > 0 and f_tp1 > 0 and f_tp2 > 0 and f_tp3 > 0 and f_sl > 0:
            generate_chart(
                f_df, f_sym, f_entry, f_tp1, f_tp2, f_tp3, f_sl,
                filename=chart_file, breakeven_active=f_be, initial_sl=f_init_sl,
            )
            chart_built = os.path.exists(chart_file)
            chart_label = f"${f_sym.split('/')[0]} {featured_rec.get('direction', '')}"
    elif cache_by_sym:
        pick_sym = "BTC/USDT:USDT" if "BTC/USDT:USDT" in cache_by_sym else next(iter(cache_by_sym.keys()))
        generate_clean_price_chart(cache_by_sym[pick_sym], pick_sym, filename=chart_file)
        chart_built = os.path.exists(chart_file)
        chart_label = f"${pick_sym.split('/')[0]}"

    return {
        "total": total,
        "closed": closed_deals,
        "open": open_cnt,
        "tp1": tp1_cnt,
        "tp2": tp2_cnt,
        "tp3": tp3_cnt,
        "be": be_cnt,
        "sl": sl_cnt,
        "sl_rate_all_pct": sl_rate_all_pct,
        "sl_rate_closed_pct": sl_rate_closed_pct,
        "net_pct_sum": net_pct_sum,
        "best_move": best_move_txt or ("в работе" if open_cnt > 0 else "нет сделок"),
        "top_deals": top_deals,
        "btc_chg": btc_chg,
        "eth_chg": eth_chg,
        "max_vol_str": max_vol_str,
        "chart_path": chart_file if chart_built else None,
        "chart_label": chart_label,
    }


def generate_daily_deals_recap_reel(summary):
    total = int(summary.get("total") or 0)
    open_cnt = int(summary.get("open") or 0)
    tp1 = int(summary.get("tp1") or 0)
    tp2 = int(summary.get("tp2") or 0)
    tp3 = int(summary.get("tp3") or 0)
    be = int(summary.get("be") or 0)
    sl = int(summary.get("sl") or 0)
    sl_rate_all = float(summary.get("sl_rate_all_pct") or 0.0)
    net_sum = float(summary.get("net_pct_sum") or 0.0)
    btc_chg = float(summary.get("btc_chg") or 0.0)
    eth_chg = float(summary.get("eth_chg") or 0.0)
    max_vol_str = str(summary.get("max_vol_str") or "x2.0+")
    top_deals = summary.get("top_deals") or []
    chart_path = summary.get("chart_path")
    chart_label = summary.get("chart_label") or "BTC"

    is_positive_day = net_sum >= 0.0
    tg_handle = clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026"
    tg_short = tg_handle.replace("https://", "").replace("http://", "")

    has_any_signals = total > 0 or bool(top_deals) or (tp1 + tp2 + tp3 + be + sl) > 0

    if top_deals:
        deal_bullets = [
            f"${d['sym']} {d['dir']}: {d['pct']:+.2f}% ({d['stage']})"
            for d in top_deals[:3]
        ]
    elif total > 0:
        deal_bullets = [
            f"Новых сигналов за 24ч: {total}",
            f"В работе сейчас: {open_cnt}",
            "Следим за подходом к целям и стопам",
        ]
    else:
        deal_bullets = [
            "Ждём чистый импульс и всплеск объёма",
            "В слабый боковик бот не заходит",
            "Все живые сетапы выходят в Telegram",
        ]

    vo_1 = (
        f"Как прошёл день на крипторынке. Биткоин за сутки {btc_chg:+.1f}%, "
        f"эфир — {eth_chg:+.1f}%. По объёмам сильнее всего выстрелил {max_vol_str}."
    )

    if top_deals:
        best_spoken = ", ".join(
            f"{d['sym']} {d['dir']} {d['pct']:+.1f}%, {d['stage']}"
            for d in top_deals[:2]
        )
        vo_2 = (
            f"По сделкам лучше всего отработали: {best_spoken}. "
            f"На графике {chart_label} отмечены вход, цели и защитный стоп."
        )
    elif total > 0:
        vo_2 = (
            f"За сутки бот дал {total} сигнал, сейчас в работе {open_cnt}. "
            f"На графике {chart_label} видно, как цена отрабатывает рабочие уровни."
        )
    else:
        vo_2 = (
            f"Сегодня рынок шёл вязко, поэтому бот не лез в лишние сделки и бережно фильтровал шум. "
            f"На графике {chart_label} — текущая картина по импульсу и объёмам."
        )

    if has_any_signals:
        vo_3 = (
            f"Итог за сутки: сигналов {total}, в работе {open_cnt}. "
            f"Целей достигли: первой {tp1}, второй {tp2}, третьей {tp3}. "
            f"Безубытков {be}, стопов {sl} — это {sl_rate_all:.0f}% от всех сигналов. "
            f"Все сигналы и апдейты — в Telegram, ссылка в описании."
        )
    else:
        vo_3 = (
            f"Итог за сутки честный: новых сигналов ноль, стопов ноль. "
            f"Как только появится нормальный импульс с объёмом и трендом, сигнал сразу выйдет в Telegram — заглядывайте."
        )

    slides = [
        {
            "kicker": "ДИНАМИКА РЫНКА И ОБЪЁМЫ • 24Ч",
            "big_stat": f"BTC {btc_chg:+.1f}%",
            "headline": f"ETH {eth_chg:+.1f}% • Пик объёма {max_vol_str}",
            "metrics": [
                ("BTC 24Ч", f"{btc_chg:+.1f}%", "#10E08C" if btc_chg >= 0 else "#FF4E68"),
                ("ETH 24Ч", f"{eth_chg:+.1f}%", "#10E08C" if eth_chg >= 0 else "#FF4E68"),
                ("ОБЪЁМ", max_vol_str, "#38BDF8"),
            ],
            "bullets": [
                "Импульсы и всплески объёмов на 15m",
                "Фильтр тренда 1H и силы движения ADX",
                "Только понятные точки входа по бирже",
            ],
            "voiceover": vo_1,
            "show_chart": False,
            "is_bull": (btc_chg + eth_chg) >= 0,
        },
        {
            "kicker": f"РАЗБОР СДЕЛОК И ГРАФИК • {chart_label}",
            "big_stat": f"{net_sum:+.1f}%",
            "headline": "Отработка входов по целям" if has_any_signals else "Оценка рынка без лишних входов",
            "metrics": [
                ("TP1 / TP2", f"{tp1} / {tp2}", "#10E08C"),
                ("TP3 / BE", f"{tp3} / {be}", "#38BDF8"),
                ("В РАБОТЕ", str(open_cnt), "#FACC15"),
            ],
            "bullets": deal_bullets,
            "voiceover": vo_2,
            "show_chart": bool(chart_path),
            "is_bull": is_positive_day,
        },
        {
            "kicker": "ИТОГ ЗА 24Ч И LIVE-СИГНАЛЫ",
            "big_stat": f"SL {sl_rate_all:.0f}%",
            "headline": f"Сигналов: {total} • Стопов: {sl} • BE: {be}",
            "metrics": [
                ("СИГНАЛОВ", str(total), "#38BDF8"),
                ("BE / SL", f"{be} / {sl}", "#FACC15"),
                ("СУММА ХОДОВ", f"{net_sum:+.1f}%", "#10E08C" if is_positive_day else "#FF4E68"),
            ],
            "bullets": [
                "После TP1 стоп переводится в безубыток",
                "Никаких удалённых стопов и задним числом",
                "Все сигналы и апдейты — в Telegram",
            ],
            "cta_box": ("Сигналы и цели в реальном времени:", tg_short),
            "voiceover": vo_3,
            "show_chart": False,
            "is_bull": True,
        },
    ]

    top_tags = " ".join(f"${d['sym']}" for d in top_deals[:3])
    tags_part = f" ({top_tags} BTC ETH)" if top_tags else " (BTC ETH)"
    caption = (
        f"Рынок и сделки за 24ч{tags_part}: {net_sum:+.1f}%, TP1:{tp1} TP2:{tp2} TP3:{tp3}, BE:{be}, SL:{sl}. "
        f"Live в ТГ: {tg_short} #крипта #трейдинг"
    )
    video_path = "tiktok_reel.mp4"
    caption_path = "tiktok_caption.txt"
    try:
        if not render_tiktok_video_isolated(slides, video_path=video_path, chart_path=chart_path):
            return False
        with open(caption_path, "w", encoding="utf-8") as f:
            f.write(caption[:150])
        if not publish_to_tiktok(video_path, caption_path):
            return dispatch_tiktok_draft(video_path, caption_path)
        return True
    finally:
        _cleanup_tiktok_artifacts(video_path, caption_path, chart_path)


def publish_to_tiktok(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    if not ENABLE_TIKTOK_AUTO_POST or not TIKTOK_ACCESS_TOKEN:
        return False
    with open(caption_path, "r", encoding="utf-8") as f_cap:
        title_text = f_cap.read().strip()[:150]
    file_size = os.path.getsize(video_path)
    if file_size <= 0:
        return False

    headers_init = {"Authorization": f"Bearer {TIKTOK_ACCESS_TOKEN}", "Content-Type": "application/json; charset=UTF-8"}
    if TIKTOK_PUBLISH_MODE == "DIRECT":
        endpoint = "https://open.tiktokapis.com/v2/post/publish/video/init/"
        payload = {
            "post_info": {"title": title_text, "privacy_level": TIKTOK_PRIVACY_LEVEL, "disable_duet": False, "disable_comment": False, "disable_stitch": False},
            "source_info": {"source": "FILE_UPLOAD", "video_size": file_size, "chunk_size": file_size, "total_chunk_count": 1},
        }
    else:
        endpoint = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
        payload = {"source_info": {"source": "FILE_UPLOAD", "video_size": file_size, "chunk_size": file_size, "total_chunk_count": 1}}

    try:
        init_resp = http_request_with_retry("POST", endpoint, headers=headers_init, json=payload, timeout=30)
        init_data = init_resp.json()
        if not init_resp.ok or init_data.get("error", {}).get("code") not in (None, "ok"):
            print(f"TikTok init error: {init_resp.status_code} {init_resp.text}")
            return False
        upload_url = init_data.get("data", {}).get("upload_url")
        publish_id = init_data.get("data", {}).get("publish_id")
        if not upload_url:
            print(f"TikTok missing upload_url: {init_data}")
            return False
        with open(video_path, "rb") as f_vid:
            vid_bytes = f_vid.read()
        up_resp = http_request_with_retry(
            "PUT",
            upload_url,
            headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{file_size - 1}/{file_size}"},
            data=vid_bytes,
            timeout=90,
        )
        if not up_resp.ok:
            print(f"TikTok upload error: {up_resp.status_code} {up_resp.text}")
            return False
        print(f"TikTok video sent (mode={TIKTOK_PUBLISH_MODE}, publish_id={publish_id}).")
        return True
    except Exception as e:
        print(f"TikTok publish exception: {e}")
        return False


def dispatch_tiktok_draft(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    if not TIKTOK_DRAFT_CHAT_ID:
        print("TIKTOK_DRAFT_CHAT_ID not set — saved locally to tiktok_reel.mp4.")
        return True
    with open(caption_path, "r", encoding="utf-8") as f_cap:
        tt_caption = f_cap.read()
    msg_text = (
        f"🎬 <b>ВЕЧЕРНИЙ ЧЕРНОВИК TIKTOK ГОТОВ (RU)</b>\n\n"
        f"<b>Режим:</b> {TIKTOK_PUBLISH_MODE} (рынок, объёмы и топ-сделки за 24ч)\n\n"
        f"<b>Описание:</b>\n<code>{tt_caption}</code>"
    )
    try:
        r = http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo",
            data={"chat_id": TIKTOK_DRAFT_CHAT_ID, "caption": msg_text, "parse_mode": "HTML"},
            file_factory=lambda: {"video": open(video_path, "rb")},
            timeout=45,
        )
        if not r.ok:
            print(f"TikTok draft send error: {r.status_code} {r.text}")
            return False
        print("TikTok draft dispatched.")
        return True
    except Exception as e:
        print(f"TikTok draft send exception: {e}")
        return False


def _cleanup_tiktok_artifacts(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt", extra_chart_path=None):
    for p in (
        video_path, caption_path, extra_chart_path,
        "tt_recap_chart.png", "reel_slide1.png", "reel_slide2.png", "reel_slide3.png", "reel_voice.mp3",
    ):
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass


def maybe_generate_tiktok_reels(
    symbols,
    candidate_signals=None,
    scanned_cache=None,
    signals_state=None,
    tickers=None,
    slot_id=None,
    summary=None,
):
    if not ENABLE_TIKTOK_REELS:
        return 0

    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_id is None:
        slot_type, active_slot = get_active_schedule_slot(now_utc)
        if slot_type not in ("evening", "weekly"):
            return 0
        slot_id = active_slot

    today_str = now_utc.strftime("%Y-%m-%d")
    task_key = f"{slot_id}:tiktok_recap"

    def _legacy_tt_done():
        return (
            os.path.exists(TT_DAILY_RECAP_STATE_FILE)
            and open(TT_DAILY_RECAP_STATE_FILE, encoding="utf-8").read().strip() == today_str
        )

    if _is_schedule_task_claimed(task_key, now_ts, legacy_check_fn=_legacy_tt_done):
        print(f"TikTok evening recap already claimed/sent for {task_key}; skipping.")
        return 0

    if not _claim_schedule_task(task_key, now_ts, meta={"date": today_str}):
        return 0

    try:
        if summary is None:
            summary = collect_24h_honest_deal_summary(signals_state or {}, scanned_cache=scanned_cache, tickers=tickers)
        ok = generate_daily_deals_recap_reel(summary)
        if ok:
            try:
                with open(TT_DAILY_RECAP_STATE_FILE, "w", encoding="utf-8") as f:
                    f.write(today_str)
            except Exception:
                pass
        _finalize_schedule_task(task_key, now_ts, ok=ok)
        return 1 if ok else 0
    except Exception as e:
        print(f"TikTok daily recap reel error: {e}")
        _finalize_schedule_task(task_key, now_ts, ok=False)
    finally:
        _cleanup_tiktok_artifacts()

    return 0


# =====================================================================
# TELEGRAM SIGNALS, REPORTS, RADAR, SCENARIO B WATCH & DIGESTS
# =====================================================================

def find_prior_signals_for_symbol(
    signals_state,
    symbol,
    exclude_key=None,
    direction=None,
    max_age_hours=REENTRY_LOOKBACK_HOURS,
):
    now_ts = datetime.now(timezone.utc).timestamp()
    max_age_sec = max(0.0, float(max_age_hours or 0.0)) * 3600.0
    matches = []
    for k, rec in (signals_state or {}).items():
        if k == exclude_key or not isinstance(rec, dict):
            continue
        if rec.get("symbol") != symbol or not rec.get("message_id"):
            continue
        if not is_valid_crypto_perp(str(rec.get("symbol") or ""), require_major=False):
            continue
        if direction and str(rec.get("direction") or "").upper() != str(direction).upper():
            continue
        if max_age_sec > 0:
            rec_ts = _extract_record_published_ts(rec)
            if rec_ts <= 0:
                continue
            if (now_ts - rec_ts) > max_age_sec:
                continue
        matches.append(rec)

    matches.sort(key=lambda r: int(r.get("published_at") or r.get("candle_ts") or 0))
    return matches


def send_telegram_signal(
    symbol, direction, entry, tp1, tp2, tp3, sl,
    vol_ratio, rsi_val, adx_val, htf_text,
    binance_coins, bybit_coins, mexc_coins,
    okx_coins=None, rotation_idx=0, prior_signals=None, exec_meta=None,
):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return None

    clean_symbol = symbol.split("/")[0].upper()
    emoji = "🟢" if direction == "LONG" else "🔴"
    pct_tp1, pct_tp2, pct_tp3, pct_sl = (
        calc_pct_change(entry, tp1), calc_pct_change(entry, tp2),
        calc_pct_change(entry, tp3), calc_pct_change(entry, sl),
    )
    rr1, rr2, rr3 = calc_rr(entry, sl, tp1), calc_rr(entry, sl, tp2), calc_rr(entry, sl, tp3)
    adx_txt = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "n/a"

    reentry_block = ""
    reply_to_id = None
    if prior_signals:
        first_sig = prior_signals[0]
        first_msg_id = first_sig.get("message_id")
        if first_msg_id:
            reply_to_id = int(first_msg_id)
        first_link = build_signal_permalink(first_msg_id)
        ref_txt = (
            f'<a href="{first_link}">initial #{clean_symbol} signal @ {fmt_price(first_sig.get("entry") or entry)}</a>'
            if first_link else f"initial #{clean_symbol} signal @ {fmt_price(first_sig.get('entry') or entry)}"
        )
        reentry_block = f"♻️ <i>Asset shows a re-entry opportunity — ref: {ref_txt}</i>\n"

    exec_line = ""
    if isinstance(exec_meta, dict) and exec_meta.get("leverage") and exec_meta.get("margin_usd"):
        exec_line = (
            f"⚙️ <b>Risk Profile:</b> {int(exec_meta['leverage'])}x | "
            f"Margin <code>${float(exec_meta['margin_usd']):.2f}</code> "
            f"(max risk {OKX_MAX_RISK_PER_TRADE_PCT:.1f}%)\n"
        )

    caption = (
        f"{emoji} <b>SIGNAL: #{clean_symbol} ({direction})</b>\n"
        f"🧭 <i>{htf_text} (1H + ADX filter)</i>\n"
        f"{exec_line}"
        f"{reentry_block}\n"
        f"📊 <b>Volume spike:</b> x{vol_ratio:.1f} vs MA20\n"
        f"📈 <b>RSI (14):</b> {rsi_val:.1f} | <b>ADX (14):</b> {adx_txt}\n\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"🎯 <b>TP1:</b> <code>{fmt_price(tp1)}</code> (<code>{pct_tp1:+.2f}%</code> | net R:R 1:{rr1:.1f})\n"
        f"🎯 <b>TP2:</b> <code>{fmt_price(tp2)}</code> (<code>{pct_tp2:+.2f}%</code> | net R:R 1:{rr2:.1f})\n"
        f"🎯 <b>TP3:</b> <code>{fmt_price(tp3)}</code> (<code>{pct_tp3:+.2f}%</code> | net R:R 1:{rr3:.1f})\n"
        f"🛑 <b>SL:</b> <code>{fmt_price(sl)}</code> (<code>{pct_sl:+.2f}%</code>)\n\n"
        f"<i>⚠️ Not financial advice (est. fee+slip buffer {FEE_BUFFER_PCT*2+SLIPPAGE_BUFFER_PCT:.2f}%). Max risk {OKX_MAX_RISK_PER_TRADE_PCT:.1f}%/trade.</i>"
    )

    reply_markup = build_compact_signal_buttons(
        clean_symbol, binance_coins, bybit_coins, mexc_coins,
        okx_coins=okx_coins, rotation_idx=rotation_idx,
    )
    payload = {"chat_id": CHANNEL_ID, "caption": caption, "parse_mode": "HTML"}
    if reply_to_id:
        payload["reply_to_message_id"] = reply_to_id
        payload["allow_sending_without_reply"] = True
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)

    try:
        r = http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto",
            data=payload,
            file_factory=lambda: {"photo": open("chart.png", "rb")},
            timeout=25,
        )
        if not r.ok:
            print(f"Signal send error {symbol}: {r.status_code} {r.text}")
            return None
        res_json = r.json()
        msg_id = (res_json.get("result") or {}).get("message_id")
        if msg_id is None:
            print(f"Signal sent for {symbol} but Telegram returned no message_id: {res_json}")
            return None
        return int(msg_id)
    except Exception as e:
        print(f"Signal send exception {symbol}: {e}")
        return None


def post_channel_message(text, reply_to_message_id=None):
    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to_message_id:
        msg_id = int(reply_to_message_id)
        body["reply_to_message_id"] = msg_id
        body["allow_sending_without_reply"] = True
        body["reply_parameters"] = {"message_id": msg_id, "allow_sending_without_reply": True}
    try:
        return http_request_with_retry(
            "POST",
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json=body,
            timeout=20,
        )
    except Exception as e:
        print(f"Telegram sendMessage exception: {e}")

        class _ErrResp:
            ok = False
            status_code = 599
            text = str(e)

        return _ErrResp()


def _format_signal_ref_line(clean_symbol, direction, entry, primary_msg_id, related_msg_ids=None):
    related = [int(m) for m in (related_msg_ids or []) if m]
    if len(related) > 1:
        links = [
            f'<a href="{build_signal_permalink(mid)}">#{idx}</a>' if build_signal_permalink(mid)
            else f"#{idx}"
            for idx, mid in enumerate(related, start=1)
        ]
        return f"🔗 <b>Signals ({clean_symbol} {direction}):</b> " + " • ".join(links)
    link = build_signal_permalink(primary_msg_id)
    if link:
        return f'🔗 <b>Entry Signal:</b> <a href="{link}">#{clean_symbol} {direction} @ {fmt_price(entry)}</a>'
    return f"🔗 <b>Entry Signal:</b> #{clean_symbol} {direction} @ {fmt_price(entry)}"


def _prune_sent_events(sent_events, now_ts):
    if not isinstance(sent_events, dict):
        return {}
    max_keep_sec = max(float(UPDATE_DEDUP_COOLDOWN_HOURS), float(REENTRY_COOLDOWN_HOURS), 48.0) * 3600.0
    return {
        k: float(v)
        for k, v in sent_events.items()
        if isinstance(k, str) and isinstance(v, (int, float)) and (now_ts - float(v)) <= max_keep_sec
    }


def _record_sent_event(sent_events, symbol, direction, event_tag, now_ts):
    if not isinstance(sent_events, dict):
        return
    ev_key = f"{symbol}:{direction}:{event_tag}"
    sent_events[ev_key] = float(now_ts)
    cleaned = _prune_sent_events(sent_events, now_ts)
    sent_events.clear()
    sent_events.update(cleaned)
    save_json_state(SENT_EVENTS_STATE_FILE, sent_events)


def _is_recent_duplicate_event(signals_state, symbol, direction, event_tag, now_ts, sent_events=None):
    cooldown_sec = float(UPDATE_DEDUP_COOLDOWN_HOURS) * 3600.0
    ev_key = f"{symbol}:{direction}:{event_tag}"
    if isinstance(sent_events, dict) and ev_key in sent_events:
        ev_ts = float(sent_events.get(ev_key) or 0.0)
        if ev_ts > 0 and (now_ts - ev_ts) < cooldown_sec:
            return True

    for rec in (signals_state or {}).values():
        if not isinstance(rec, dict):
            continue
        if rec.get("symbol") != symbol or rec.get("direction") != direction:
            continue
        rep_set = set(rec.get("reported") or [])
        if event_tag in rep_set and bool(rec.get("closed")):
            closed_ts = float(rec.get("closed_at") or 0.0)
            if closed_ts <= 0 or (now_ts - closed_ts) < cooldown_sec:
                return True
        last_ev = rec.get("last_event") or {}
        if isinstance(last_ev, dict) and last_ev.get("tag") == event_tag:
            ev_ts = float(last_ev.get("ts") or 0.0)
            if ev_ts > 0 and (now_ts - ev_ts) < cooldown_sec:
                return True
    return False


def propagate_event_for_pair(signals_state, symbol, direction, event_tag, now_ts, close_siblings=False, sent_events=None):
    _record_sent_event(sent_events, symbol, direction, event_tag, now_ts)
    if not isinstance(signals_state, dict):
        return
    add_map = {
        "tp1": ["tp1"],
        "tp2": ["tp1", "tp2"],
        "tp3": ["tp1", "tp2", "tp3"],
        "be": ["tp1", "be"],
        "sl": ["sl"],
    }
    tags_to_add = add_map.get(event_tag, [event_tag])
    for k, rec in list(signals_state.items()):
        if not isinstance(rec, dict):
            continue
        if rec.get("symbol") != symbol or rec.get("direction") != direction:
            continue
        rep = set(rec.get("reported") or [])
        rep.update(tags_to_add)
        updated = {
            **rec,
            "reported": sorted(rep),
            "last_event": {"tag": event_tag, "ts": now_ts},
        }
        if event_tag == "tp1":
            entry_val = float(rec.get("entry") or 0.0)
            init_sl_val = float(rec.get("initial_sl") if rec.get("initial_sl") is not None else (rec.get("sl") or 0.0))
            if entry_val > 0:
                if "initial_sl" not in updated:
                    updated["initial_sl"] = init_sl_val
                be_buf_px = calc_fee_protected_be_price(entry_val, direction, OKX_BE_BUFFER_PCT)
                updated["sl"] = be_buf_px
                updated["breakeven_active"] = True
        if close_siblings or event_tag in ("be", "sl", "tp3"):
            updated["closed"] = True
            if not updated.get("closed_at"):
                updated["closed_at"] = now_ts
        signals_state[k] = normalize_signal_record(updated, now_ts=now_ts)


def send_tp_report(
    symbol,
    direction,
    entry,
    target_price,
    tp_num,
    reply_to_message_id=None,
    related_msg_ids=None,
    tp1_price=None,
):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return False
    clean_symbol = symbol.split("/")[0].upper()
    profit_pct = ((target_price - entry) / entry) * 100 if direction == "LONG" else ((entry - target_price) / entry) * 100
    be_buf_px = calc_fee_protected_be_price(entry, direction, OKX_BE_BUFFER_PCT)
    base_tp1 = float(tp1_price) if tp1_price and float(tp1_price) > 0 else float(target_price)
    trail_px = calc_tp2_trail_stop_price(entry, base_tp1, direction, OKX_TP2_TRAIL_TP1_CUSHION_PCT)

    status_lines = {
        1: (
            f"TP1 hit — partial profit locked, SL moved to BE (+{OKX_BE_BUFFER_PCT:.2f}% fee buffer).",
            "Protected stop covers exit fees while keeping upside toward TP2 and TP3.",
        ),
        2: (
            "TP2 hit — strong momentum follow-through, SL trailed near TP1.",
            "Profit lock tightened on remaining size toward TP3.",
        ),
        3: (
            "Final target TP3 hit — move completed in full.",
            "All signal targets reached; trade closed in profit.",
        ),
    }
    status_line, advice = status_lines.get(tp_num, status_lines[1])
    related = [int(m) for m in (related_msg_ids or []) if m]
    use_reply = reply_to_message_id if len(related) <= 1 else None
    ref_line = _format_signal_ref_line(clean_symbol, direction, entry, reply_to_message_id, related)

    if tp_num == 1:
        be_line = f"🛡️ <b>New SL (BE +{OKX_BE_BUFFER_PCT:.2f}% buf):</b> <code>{fmt_price(be_buf_px)}</code>\n"
    elif tp_num == 2:
        be_line = f"🛡️ <b>Trailed SL (near TP1):</b> <code>{fmt_price(trail_px)}</code>\n"
    else:
        be_line = ""

    text = (
        f"✅ <b>TRADE UPDATE: #{clean_symbol} ({direction})</b>\n"
        f"{ref_line}\n\n"
        f"📌 <b>Status:</b> {status_line}\n"
        f"🎯 <b>TP{tp_num}:</b> <code>{fmt_price(target_price)}</code>\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"{be_line}"
        f"📈 <b>Move:</b> <b>+{profit_pct:.2f}%</b> (unleveraged)\n\n"
        f"<i>{advice}</i>"
    )
    r = post_channel_message(text, reply_to_message_id=use_reply)
    if not r.ok:
        print(f"TP{tp_num} report error {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_breakeven_report(symbol, direction, entry, reply_to_message_id=None, related_msg_ids=None):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return False
    clean_symbol = symbol.split("/")[0].upper()
    be_buf_px = calc_fee_protected_be_price(entry, direction, OKX_BE_BUFFER_PCT)
    related = [int(m) for m in (related_msg_ids or []) if m]
    use_reply = reply_to_message_id if len(related) <= 1 else None
    ref_line = _format_signal_ref_line(clean_symbol, direction, entry, reply_to_message_id, related)

    text = (
        f"🛡️ <b>BREAKEVEN UPDATE: #{clean_symbol} ({direction})</b>\n"
        f"{ref_line}\n\n"
        f"📌 <b>Status:</b> Price returned to protected breakeven stop after TP1.\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"🛡️ <b>Protected SL (BE +{OKX_BE_BUFFER_PCT:.2f}% buf):</b> <code>{fmt_price(be_buf_px)}</code>\n\n"
        f"<i>Partial profit was locked at TP1 and remaining size exited on protective stop.</i>"
    )
    r = post_channel_message(text, reply_to_message_id=use_reply)
    if not r.ok:
        print(f"Breakeven report error {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_sl_report(symbol, direction, entry, sl_price, reply_to_message_id=None, related_msg_ids=None):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return False
    clean_symbol = symbol.split("/")[0].upper()
    loss_pct = abs((sl_price - entry) / entry) * 100
    related = [int(m) for m in (related_msg_ids or []) if m]
    use_reply = reply_to_message_id if len(related) <= 1 else None
    ref_line = _format_signal_ref_line(clean_symbol, direction, entry, reply_to_message_id, related)

    text = (
        f"🛑 <b>RISK UPDATE: #{clean_symbol} ({direction})</b>\n"
        f"{ref_line}\n\n"
        f"📌 <b>Status:</b> Stopped out at SL before TP1.\n"
        f"❌ <b>SL:</b> <code>{fmt_price(sl_price)}</code>\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"📉 <b>Adverse move:</b> <b>-{loss_pct:.2f}%</b> (unleveraged)\n\n"
        f"<i>Hard stops and conservative risk caps protect capital for the next setup.</i>"
    )
    r = post_channel_message(text, reply_to_message_id=use_reply)
    if not r.ok:
        print(f"SL report error {symbol}: {r.status_code} {r.text}")
        return False
    return True


def _cooldown_passed(state_file, cooldown_hours, now_ts):
    if not os.path.exists(state_file):
        return True
    try:
        with open(state_file, encoding="utf-8") as f:
            last_ts = float(f.read().strip() or 0)
        return (now_ts - last_ts) >= cooldown_hours * 3600
    except Exception:
        return True


# =====================================================================
# ПУНКТ 2: РАДАР АКТИВНОСТИ (2 РАЗА В СУТКИ: УТРО И ВЕЧЕР, БЕЗ ДУБЛЕЙ)
# =====================================================================

def _get_radar_slot_info(now_utc):
    hour = now_utc.hour
    date_str = now_utc.strftime("%Y-%m-%d")
    if 7 <= hour <= 8:
        return f"{date_str}-morning", "MORNING"
    if 18 <= hour <= 19:
        return f"{date_str}-evening", "EVENING"
    return None, None


def _has_sent_radar_slot(slot_key):
    if not slot_key or not os.path.exists(RADAR_SLOT_STATE_FILE):
        return False
    try:
        with open(RADAR_SLOT_STATE_FILE, encoding="utf-8") as f:
            return f.read().strip() == slot_key
    except Exception:
        return False


def _mark_radar_slot_sent(slot_key, now_ts):
    try:
        with open(RADAR_SLOT_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(slot_key)
    except Exception as e:
        print(f"Failed to save radar slot marker: {e}")
    try:
        with open(RADAR_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(str(now_ts))
    except Exception as e:
        print(f"Failed to save radar timestamp: {e}")


def send_market_radar(radar_hits, has_activity=False):
    if has_activity:
        return False
    crypto_hits = [
        h for h in (radar_hits or [])
        if is_valid_crypto_perp(f"{str(h.get('sym') or '').upper()}/USDT:USDT", require_major=False)
    ]
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    slot_key, slot_label = _get_radar_slot_info(now_utc)
    if not slot_key:
        return False
    if _is_schedule_task_claimed(f"radar:{slot_key}", now_ts, legacy_check_fn=lambda: _has_sent_radar_slot(slot_key)):
        return False
    if len(crypto_hits) < RADAR_MIN_COINS or not _cooldown_passed(RADAR_STATE_FILE, RADAR_MIN_GAP_HOURS, now_ts):
        return False
    if not _claim_schedule_task(f"radar:{slot_key}", now_ts):
        return False

    crypto_hits.sort(key=lambda x: x["vol_ratio"], reverse=True)
    lines = [
        f"{'🟢' if item['chg_15m'] >= 0 else '🔴'} <b>#{item['sym']}</b> — vol <b>x{item['vol_ratio']:.1f}</b> ({item['chg_15m']:+.2f}% / 15m)"
        for item in crypto_hits[:6]
    ]
    text = (
        f"📡 <b>MARKET ACTIVITY RADAR • {slot_label} ({TIMEFRAME})</b>\n\n"
        f"Volume spike (from x{RADAR_SPIKE_MULT:.1f}) across <b>{len(crypto_hits)}</b> crypto pairs:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Watching for follow-through and clean signal triggers.</i>"
    )
    r = post_channel_message(text)
    if not r.ok:
        print(f"Radar send error: {r.status_code} {r.text}")
        _finalize_schedule_task(f"radar:{slot_key}", now_ts, ok=False)
        return False
    _mark_radar_slot_sent(slot_key, now_ts)
    _finalize_schedule_task(f"radar:{slot_key}", now_ts, ok=True)
    print(f"Market radar ({slot_key}) sent for {len(crypto_hits)} pairs.")
    return True


def send_24h_watchlist_radar(watch_hits):
    if not ENABLE_SCENARIO_B_WATCH:
        return False
    crypto_hits = [
        h for h in (watch_hits or [])
        if is_valid_crypto_perp(f"{str(h.get('sym') or '').upper()}/USDT:USDT", require_major=False)
    ]
    now_ts = datetime.now(timezone.utc).timestamp()
    if len(crypto_hits) < WATCHLIST_MIN_COINS or not _cooldown_passed(WATCHLIST_STATE_FILE, WATCHLIST_COOLDOWN_HOURS, now_ts):
        return False

    crypto_hits.sort(key=lambda x: (abs(float(x.get("chg_24h") or 0)), float(x.get("vol_ratio") or 0)), reverse=True)
    lines = [
        f"{'🟢' if float(item.get('chg_24h') or 0) >= 0 else '🔴'} <b>#{item['sym']}</b> — 24h <b>{float(item.get('chg_24h') or 0):+.1f}%</b> | 15m vol <b>x{float(item.get('vol_ratio') or 0):.1f}</b>"
        for item in crypto_hits[:6]
    ]
    text = (
        f"👀 <b>EARLY WATCH & 24H MOVERS (QUIET MODE)</b>\n\n"
        f"Quiet watch filter — crypto pairs with |24h move| >={WATCHLIST_24H_MIN_MOVE_PCT:.0f}% <b>or</b> 15m vol >=x{WATCHLIST_EARLY_VOL_MULT:.1f}:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Observation list only — main LONG/SHORT signals require full trend, ADX & volume confirmation.</i>"
    )
    r = post_channel_message(text)
    if not r.ok:
        print(f"24h watchlist radar error: {r.status_code} {r.text}")
        return False
    try:
        with open(WATCHLIST_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(str(now_ts))
    except Exception as e:
        print(f"Failed to save 24h watchlist timestamp: {e}")
    print(f"24h watchlist radar sent for {len(crypto_hits)} pairs.")
    return True


def _simulate_outcome_on_bars(future_df, direction, entry, tp1, tp2, tp3, sl):
    hit_tp1 = hit_tp2 = hit_tp3 = False
    active_sl = sl
    for _, bar in future_df.iterrows():
        hi, lo = float(bar["high"]), float(bar["low"])
        if direction == "LONG":
            if lo <= active_sl:
                return "BE" if hit_tp1 else "SL"
            if hi >= tp1:
                hit_tp1 = True
                active_sl = max(active_sl, calc_fee_protected_be_price(entry, direction, OKX_BE_BUFFER_PCT))
            if hi >= tp2:
                hit_tp2 = True
            if hi >= tp3:
                hit_tp3 = True
        else:
            if hi >= active_sl:
                return "BE" if hit_tp1 else "SL"
            if lo <= tp1:
                hit_tp1 = True
                active_sl = min(active_sl, calc_fee_protected_be_price(entry, direction, OKX_BE_BUFFER_PCT))
            if lo <= tp2:
                hit_tp2 = True
            if lo <= tp3:
                hit_tp3 = True
    return "TP3" if hit_tp3 else ("TP2" if hit_tp2 else ("TP1" if hit_tp1 else "OPEN"))


def _fmt_backtest_stats(label, stats):
    total = stats["total"]
    if total <= 0:
        return f"  [{label}] entries=0"
    closed = total - stats["OPEN"]
    pct_all = lambda k: (stats[k] / total) * 100.0
    pct_cl = lambda k: (stats[k] / closed) * 100.0 if closed > 0 else 0.0
    be_cnt = stats.get("BE", 0)
    return (
        f"  [{label}] entries={total} (closed={closed}, open={stats['OPEN']}) | "
        f"TP1={stats['TP1']} ({pct_all('TP1'):.1f}% all / {pct_cl('TP1'):.1f}% closed) | "
        f"TP2={stats['TP2']} ({pct_all('TP2'):.1f}% all / {pct_cl('TP2'):.1f}% closed) | "
        f"TP3={stats['TP3']} ({pct_all('TP3'):.1f}% all / {pct_cl('TP3'):.1f}% closed) | "
        f"BE={be_cnt} ({pct_all('BE'):.1f}% all / {pct_cl('BE'):.1f}% closed) | "
        f"SL={stats['SL']} ({pct_all('SL'):.1f}% all / {pct_cl('SL'):.1f}% closed)"
    )


def maybe_run_24h_reverse_backtest(symbols, force=False):
    if not ENABLE_24H_BACKTEST_LOG:
        return
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    if not force and os.path.exists(BACKTEST_24H_STATE_FILE):
        try:
            with open(BACKTEST_24H_STATE_FILE, encoding="utf-8") as f:
                if f.read().strip() == today_str:
                    return
        except Exception:
            pass

    strict_stats = {"total": 0, "TP1": 0, "TP2": 0, "TP3": 0, "BE": 0, "SL": 0, "OPEN": 0}
    scen_b_stats = {"total": 0, "TP1": 0, "TP2": 0, "TP3": 0, "BE": 0, "SL": 0, "OPEN": 0}
    watch_24h_coins = 0
    window_bars = LOOKBACK_24H_BARS
    scanned_pairs = 0

    for sym in (symbols or [])[:60]:
        if not is_valid_crypto_perp(sym, require_major=False):
            continue
        try:
            ohlcv = exchange.fetch_ohlcv(sym, timeframe=TIMEFRAME, limit=220)
            if not ohlcv or len(ohlcv) < 50:
                continue
            df = enrich_indicators(pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]))
            closed_df = df.iloc[:-1].reset_index(drop=True)
            if len(closed_df) < 30:
                continue

            scanned_pairs += 1
            start_idx = max(25, len(closed_df) - window_bars)
            bar_24h_ago = closed_df.iloc[max(0, len(closed_df) - 1 - window_bars)]
            last_bar = closed_df.iloc[-1]
            if float(bar_24h_ago["close"]) > 0:
                if abs((float(last_bar["close"]) - float(bar_24h_ago["close"])) / float(bar_24h_ago["close"])) * 100.0 >= WATCHLIST_24H_MIN_MOVE_PCT:
                    watch_24h_coins += 1

            for i in range(start_idx, len(closed_df) - 1):
                row = closed_df.iloc[i]
                future = closed_df.iloc[i + 1 :]
                entry = float(row["close"])
                atr = float(row["atr"]) if pd.notna(row["atr"]) and float(row["atr"]) > 0 else 0.0
                if entry <= 0 or atr <= 0:
                    continue

                d_strict = evaluate_row_filters(row, vol_mult=VOLUME_SPIKE_MULT, min_adx=MIN_ADX, require_adx=REQUIRE_ADX_FILTER, min_body=MIN_BODY_RATIO)
                if d_strict:
                    sl, tp1, tp2, tp3 = calc_levels(entry, atr, d_strict)
                    if has_valid_tp1_distance(entry, tp1):
                        out_s = _simulate_outcome_on_bars(future, d_strict, entry, tp1, tp2, tp3, sl)
                        strict_stats["total"] += 1
                        strict_stats[out_s] += 1

                d_b = evaluate_row_filters(row, vol_mult=WATCHLIST_EARLY_VOL_MULT, min_adx=WATCHLIST_EARLY_ADX, require_adx=REQUIRE_ADX_FILTER, min_body=max(0.35, MIN_BODY_RATIO - 0.06))
                if d_b:
                    sl_b, tp1_b, tp2_b, tp3_b = calc_levels(entry, atr, d_b)
                    if has_valid_tp1_distance(entry, tp1_b):
                        out_b = _simulate_outcome_on_bars(future, d_b, entry, tp1_b, tp2_b, tp3_b, sl_b)
                        scen_b_stats["total"] += 1
                        scen_b_stats[out_b] += 1
        except Exception:
            continue

    print(f"=== 24H REVERSE BACKTEST ({scanned_pairs} pairs, last {window_bars} 15m bars, 24h movers >={WATCHLIST_24H_MIN_MOVE_PCT:.0f}%: {watch_24h_coins}) ===")
    print(_fmt_backtest_stats("STRICT MAIN", strict_stats))
    print(_fmt_backtest_stats("SCENARIO B WATCH", scen_b_stats))
    print("=== END 24H BACKTEST ===")
    try:
        with open(BACKTEST_24H_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(today_str)
    except Exception:
        pass


def send_quiet_educational_card(tickers):
    if not ENABLE_QUIET_CONTENT or not EDUCATIONAL_CARDS:
        return False
    now_utc = datetime.now(timezone.utc)
    if now_utc.hour % QUIET_CARD_INTERVAL_HOURS != 0:
        return False
    slot_idx = (now_utc.timetuple().tm_yday * (24 // QUIET_CARD_INTERVAL_HOURS)) + (now_utc.hour // QUIET_CARD_INTERVAL_HOURS)
    title, body_txt, _ = EDUCATIONAL_CARDS[slot_idx % len(EDUCATIONAL_CARDS)]
    return post_channel_message(f"🎓 <b>BREAKDOWN</b>\n\n{title}\n\n{body_txt}").ok


# =====================================================================
# ПУНКТ 1: СТАТИСТИКА В ДАЙДЖЕСТАХ (СИГНАЛЫ + СОБЫТИЯ ЗА ОКНО, БЕЗ ДУБЛЕЙ)
# =====================================================================

def format_tp_line(label, hits, total):
    if total <= 0:
        return f"• <b>{label}:</b> 0.0% (0/0)"
    return f"• <b>{label}:</b> {(hits / total) * 100:.1f}% ({hits}/{total})"


def _should_skip_duplicate_digest(slot_key, now_ts):
    day_prefix = slot_key.split("-")[0] if "-" in slot_key else ""
    slot_kind = slot_key.split("-")[-1] if "-" in slot_key else ""

    if os.path.exists(DIGEST_STATE_FILE):
        try:
            with open(DIGEST_STATE_FILE, encoding="utf-8") as f:
                last_marker = f.read().strip()
            if last_marker == slot_key:
                return True
            if day_prefix and slot_kind in ("evening", "weekly") and last_marker.startswith(f"{day_prefix}-") and last_marker.endswith(("-evening", "-weekly")):
                return True
        except Exception:
            pass

    history = load_json_state(DIGEST_HISTORY_FILE, {})
    for hist_key, prev in history.items():
        if hist_key == slot_key or (
            day_prefix and slot_kind in ("evening", "weekly")
            and str(hist_key).startswith(f"{day_prefix}-")
            and str(hist_key).endswith(("-evening", "-weekly"))
        ):
            if isinstance(prev, dict) and prev.get("sent"):
                ts_prev = float(prev.get("ts") or now_ts)
                if (now_ts - ts_prev) < 22 * 3600:
                    return True
            if isinstance(prev, (int, float)) and (now_ts - float(prev)) < 22 * 3600:
                return True
    return False


def _mark_digest_sent(slot_key, now_ts):
    try:
        with open(DIGEST_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(slot_key)
    except Exception as e:
        print(f"Failed to save digest marker: {e}")

    history = load_json_state(DIGEST_HISTORY_FILE, {})
    history[slot_key] = {"sent": True, "ts": now_ts}
    cutoff = now_ts - (45 * 86400)
    pruned = {
        k: v for k, v in history.items()
        if (isinstance(v, dict) and float(v.get("ts") or now_ts) >= cutoff)
        or (isinstance(v, (int, float)) and float(v) >= cutoff)
    }
    save_json_state(DIGEST_HISTORY_FILE, pruned)


def send_scheduled_digests(tickers, symbols, signals_state=None, slot_type=None, slot_id=None):
    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    if slot_type is None or slot_id is None:
        slot_type, slot_id = get_active_schedule_slot(now_utc)
    if slot_type not in ("morning", "evening", "weekly"):
        return False, False

    is_weekly = slot_type == "weekly"
    is_evening = slot_type == "evening"
    legacy_slot_key = slot_id.replace(":", "-")
    task_key = f"{slot_id}:tg_digest"

    if _is_schedule_task_claimed(
        task_key,
        now_ts,
        legacy_check_fn=lambda: _should_skip_duplicate_digest(legacy_slot_key, now_ts),
    ):
        print(f"Digest already claimed/sent for slot {slot_id} (UTC {now_utc.strftime('%H:%M')}).")
        return False, False

    if not _claim_schedule_task(task_key, now_ts, meta={"slot_type": slot_type}):
        return False, False

    btc = (tickers or {}).get("BTC/USDT:USDT", {})
    eth = (tickers or {}).get("ETH/USDT:USDT", {})
    btc_price, btc_chg = float(btc.get("last") or 0), float(btc.get("percentage") or 0)
    eth_price, eth_chg = float(eth.get("last") or 0), float(eth.get("percentage") or 0)

    movers = []
    for s, d in (tickers or {}).items():
        if not is_valid_crypto_perp(s, require_major=True):
            continue
        vol = float(d.get("quoteVolume") or 0) or (float(d.get("baseVolume") or 0) * float(d.get("last") or 0))
        if vol >= MIN_24H_VOLUME and d.get("percentage") is not None:
            movers.append((s.split("/")[0].upper(), float(d["percentage"]), vol))

    top_gainers = sorted([m for m in movers if m[1] > 0], key=lambda x: x[1], reverse=True)[:3]
    top_losers = sorted([m for m in movers if m[1] < 0], key=lambda x: x[1])[:3]
    strongest = max(movers, key=lambda x: abs(x[1])) if movers else None

    highlight_txt = f"⚡️ <b>Top 24h Move:</b> <b>#{strongest[0]}</b> ({strongest[1]:+.1f}%)\n\n" if strongest else ""
    gainers_txt = "\n".join([f"🟢 <b>#{sym}</b>: {chg:+.1f}%" for sym, chg, _ in top_gainers]) or "No major advancers in 24h"
    losers_txt = "\n".join([f"🔴 <b>#{sym}</b>: {chg:+.1f}%" for sym, chg, _ in top_losers]) or "No major decliners in 24h"

    state_ref = signals_state or {}
    s_24h = collect_published_signal_stats(state_ref, window_hours=24)
    s_7d = collect_published_signal_stats(state_ref, window_hours=24 * 7)
    s_30d = collect_published_signal_stats(state_ref, window_hours=24 * 30)
    print(f"Digest signal stats ({slot_id}): 24h={s_24h}, 7d={s_7d}, 30d={s_30d}")

    slot_clock_utc = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    if is_weekly:
        header = f"🗓️ <b>WEEKLY SUMMARY ({slot_clock_utc})</b>"
        tp_stats_txt = (
            f"📊 <b>Published Signals Stats ({TIMEFRAME}, {s_7d['total']} sig / 7d):</b>\n"
            f"• <b>TP1 / TP2 / TP3:</b> {s_7d['tp1']} / {s_7d['tp2']} / {s_7d['tp3']}\n"
            f"• <b>BE / SL:</b> {s_7d['be']} / {s_7d['sl']}\n"
            f"<i>30d ({s_30d['total']} sig): TP1 {s_30d['tp1']} | TP2 {s_30d['tp2']} | TP3 {s_30d['tp3']} | BE {s_30d['be']} | SL {s_30d['sl']}</i>"
        )
    else:
        base_title = "MARKET WRAP" if is_evening else "MARKET BRIEF"
        header = f"{'🌆' if is_evening else '☀️'} <b>{base_title} ({slot_clock_utc})</b>"
        tp_stats_txt = (
            f"🎯 <b>Published Signals (24h, {s_24h['total']} sig):</b>\n"
            f"{format_tp_line('TP1 Hit', s_24h['tp1'], s_24h['total'])}\n"
            f"{format_tp_line('TP2 Hit', s_24h['tp2'], s_24h['total'])}\n"
            f"{format_tp_line('TP3 Hit', s_24h['tp3'], s_24h['total'])}\n"
            f"<i>BE: {s_24h['be']} • SL: {s_24h['sl']} • "
            f"7d: {s_7d['total']} sig (TP1 {s_7d['tp1']}, TP2 {s_7d['tp2']}, TP3 {s_7d['tp3']}, BE {s_7d['be']}, SL {s_7d['sl']}) • "
            f"30d: {s_30d['total']} sig (TP1 {s_30d['tp1']}, TP2 {s_30d['tp2']}, TP3 {s_30d['tp3']}, BE {s_30d['be']}, SL {s_30d['sl']})</i>"
        )

    text = (
        f"{header}\n\n"
        f"₿ <b>BTC:</b> <code>${fmt_price(btc_price)}</code> ({btc_chg:+.2f}%)\n"
        f"Ξ <b>ETH:</b> <code>${fmt_price(eth_price)}</code> ({eth_chg:+.2f}%)\n\n"
        f"{highlight_txt}"
        f"🚀 <b>Top Gainers (24h, majors):</b>\n{gainers_txt}\n\n"
        f"📉 <b>Top Losers (24h, majors):</b>\n{losers_txt}\n\n"
        f"{tp_stats_txt}"
    )

    r = post_channel_message(text)
    print(f"Digest status ({header}): {r.status_code} {r.text if not r.ok else 'OK'}")
    if r.ok:
        _mark_digest_sent(legacy_slot_key, now_ts)
    _finalize_schedule_task(task_key, now_ts, ok=bool(r.ok))
    return bool(r.ok), False


def run_scheduled_slot_tasks(tickers, symbols, signals_state, scanned_cache=None, candidate_signals=None):
    now_utc = datetime.now(timezone.utc)
    slot_type, slot_id = get_active_schedule_slot(now_utc)
    if not slot_type or not slot_id:
        return False, 0, 0

    digest_sent, _ = send_scheduled_digests(
        tickers,
        symbols,
        signals_state=signals_state,
        slot_type=slot_type,
        slot_id=slot_id,
    )

    x_posts_sent = 0
    tt_reels_sent = 0
    if slot_type in ("evening", "weekly"):
        shared_summary = collect_24h_honest_deal_summary(
            signals_state or {},
            scanned_cache=scanned_cache,
            tickers=tickers,
        )
        if maybe_publish_daily_x_recap(
            tickers,
            signals_state,
            scanned_cache=scanned_cache,
            slot_id=slot_id,
            summary=shared_summary,
        ):
            x_posts_sent += 1

        tt_reels_sent = maybe_generate_tiktok_reels(
            symbols,
            candidate_signals=candidate_signals,
            scanned_cache=scanned_cache,
            signals_state=signals_state,
            tickers=tickers,
            slot_id=slot_id,
            summary=shared_summary,
        )

    return digest_sent, x_posts_sent, tt_reels_sent


def _resolve_signal_bar_index(df, candle_ts):
    if candle_ts <= 0 or df.empty:
        return None
    ts_list = [int(x) for x in df["timestamp"]]
    ts_to_idx = {ts: idx for idx, ts in enumerate(ts_list)}
    if candle_ts in ts_to_idx:
        return ts_to_idx[candle_ts]
    best_idx = None
    best_diff = 900_000
    for idx, ts in enumerate(ts_list):
        diff = abs(ts - candle_ts)
        if diff <= best_diff:
            best_diff = diff
            best_idx = idx
    return best_idx


def _apply_breakeven_on_tp1(sig_rec, entry, sl):
    updated = dict(sig_rec)
    if "initial_sl" not in updated:
        updated["initial_sl"] = float(sl)
    direction = str(updated.get("direction") or "LONG").upper()
    be_px = calc_fee_protected_be_price(float(entry), direction, OKX_BE_BUFFER_PCT)
    tr = updated.get("okx_trade")
    if isinstance(tr, dict) and tr.get("be_stop_price"):
        be_px = float(tr["be_stop_price"])
    updated["sl"] = float(be_px)
    updated["breakeven_active"] = True
    return updated


def check_past_signals_tp(df, symbol, x_wins, signals_state, current_price=None, sent_events=None):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return 0

    reports_sent = 0
    if len(df) < 3:
        return 0

    now_ts = datetime.now(timezone.utc).timestamp()
    last_closed = df.iloc[-2]
    symbol_msg_ids = sorted({
        int(rec.get("message_id"))
        for rec in (signals_state or {}).values()
        if isinstance(rec, dict) and rec.get("symbol") == symbol and rec.get("message_id")
    })

    for sig_key, sig_rec in list(signals_state.items()):
        if not isinstance(sig_rec, dict) or sig_rec.get("symbol") != symbol:
            continue

        sig_rec = normalize_signal_record(signals_state.get(sig_key, sig_rec), now_ts=now_ts)
        signals_state[sig_key] = sig_rec

        if bool(sig_rec.get("closed")):
            continue

        synced_sl_rec = ensure_missing_okx_stop_loss(sig_rec)
        if synced_sl_rec != sig_rec.get("okx_trade"):
            sig_rec = normalize_signal_record({**sig_rec, "okx_trade": synced_sl_rec}, now_ts=now_ts)
            signals_state[sig_key] = sig_rec
            save_json_state(SIGNALS_STATE_FILE, signals_state)

        if bool(sig_rec.get("external_live")) or not sig_rec.get("message_id"):
            continue

        reported_events = set(sig_rec.get("reported", []))
        if bool(sig_rec.get("closed")) or "tp3" in reported_events or "be" in reported_events or (
            "sl" in reported_events and "tp1" not in reported_events
        ):
            continue

        direction = sig_rec.get("direction")
        candle_ts = int(sig_rec.get("candle_ts") or 0)
        entry = float(sig_rec.get("entry") or 0)
        tp1 = float(sig_rec.get("tp1") or 0)
        tp2 = float(sig_rec.get("tp2") or 0)
        tp3 = float(sig_rec.get("tp3") or 0)
        initial_sl = float(sig_rec.get("initial_sl") if sig_rec.get("initial_sl") is not None else (sig_rec.get("sl") or 0))
        current_sl = float(sig_rec.get("sl") or initial_sl)

        if direction not in ("LONG", "SHORT") or entry <= 0 or tp1 <= 0 or tp2 <= 0 or tp3 <= 0:
            continue
        sig_idx = _resolve_signal_bar_index(df, candle_ts)
        if sig_idx is None or sig_idx >= len(df) - 2:
            continue

        reply_msg_id = int(sig_rec.get("message_id"))
        sub = df.iloc[sig_idx + 1 : len(df) - 2]

        is_long = direction == "LONG"
        hit_tp1_before = (
            "tp1" in reported_events
            or bool(sig_rec.get("breakeven_active"))
            or ((not sub.empty) and (float(sub["high"].max()) >= tp1 if is_long else float(sub["low"].min()) <= tp1))
        )
        hit_tp2_before = (
            "tp2" in reported_events
            or ((not sub.empty) and (float(sub["high"].max()) >= tp2 if is_long else float(sub["low"].min()) <= tp2))
        )
        hit_tp3_before = (
            "tp3" in reported_events
            or ((not sub.empty) and (float(sub["high"].max()) >= tp3 if is_long else float(sub["low"].min()) <= tp3))
        )

        if hit_tp3_before and "tp3" not in reported_events:
            if _is_recent_duplicate_event(signals_state, symbol, direction, "tp3", now_ts, sent_events=sent_events):
                synced_okx = sync_okx_trade_on_tp2_or_tp3(sig_rec, 3, tp1_price=tp1)
                signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                propagate_event_for_pair(signals_state, symbol, direction, "tp3", now_ts, close_siblings=True, sent_events=sent_events)
                save_json_state(SIGNALS_STATE_FILE, signals_state)
                continue
            if send_tp_report(symbol, direction, entry, tp3, 3, reply_msg_id, related_msg_ids=symbol_msg_ids, tp1_price=tp1):
                reports_sent += 1
                synced_okx = sync_okx_trade_on_tp2_or_tp3(sig_rec, 3, tp1_price=tp1)
                signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                propagate_event_for_pair(signals_state, symbol, direction, "tp3", now_ts, close_siblings=True, sent_events=sent_events)
                save_json_state(SIGNALS_STATE_FILE, signals_state)
                profit_pct = ((tp3 - entry) / entry) * 100 if is_long else ((entry - tp3) / entry) * 100
                x_wins.append({
                    "symbol": symbol, "df": df, "direction": direction,
                    "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sig_rec["sl"],
                    "initial_sl": sig_rec.get("initial_sl", initial_sl),
                    "breakeven_active": bool(sig_rec.get("breakeven_active", False)),
                    "tp_num": 3, "target_price": tp3, "profit_pct": profit_pct,
                    "vol_ratio": float(sig_rec.get("vol_ratio") or 1.0),
                    "rsi": float(sig_rec.get("rsi") or 50.0),
                    "adx": sig_rec.get("adx", pd.NA),
                })
            continue

        if hit_tp3_before:
            synced_okx = sync_okx_trade_on_tp2_or_tp3(sig_rec, 3, tp1_price=tp1)
            signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
            propagate_event_for_pair(signals_state, symbol, direction, "tp3", now_ts, close_siblings=True, sent_events=sent_events)
            save_json_state(SIGNALS_STATE_FILE, signals_state)
            continue

        be_protected_sl = calc_fee_protected_be_price(entry, direction, OKX_BE_BUFFER_PCT)
        active_sl = (float(sig_rec.get("sl") or be_protected_sl) if hit_tp1_before else initial_sl)
        if hit_tp1_before and (not sig_rec.get("breakeven_active") or abs(current_sl - be_protected_sl) > 1e-12):
            sig_rec = _apply_breakeven_on_tp1(sig_rec, entry, initial_sl)
            synced_okx = sync_okx_trade_on_tp1(sig_rec, entry)
            if isinstance(synced_okx, dict) and synced_okx.get("be_stop_price"):
                sig_rec["sl"] = float(synced_okx["be_stop_price"])
            active_sl = float(sig_rec["sl"])
            signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
            save_json_state(SIGNALS_STATE_FILE, signals_state)

        if not sub.empty:
            sl_before = float(sub["low"].min()) <= initial_sl if is_long else float(sub["high"].max()) >= initial_sl
            if sl_before and not hit_tp1_before:
                synced_okx = sync_okx_trade_on_exit(sig_rec)
                signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                propagate_event_for_pair(signals_state, symbol, direction, "sl", now_ts, close_siblings=True, sent_events=sent_events)
                save_json_state(SIGNALS_STATE_FILE, signals_state)
                continue

        cur_px = float(current_price) if current_price and float(current_price) > 0 else None
        sl_hit_now = (
            (float(last_closed["low"]) <= active_sl or (cur_px is not None and cur_px <= active_sl))
            if is_long
            else (float(last_closed["high"]) >= active_sl or (cur_px is not None and cur_px >= active_sl))
        )
        if sl_hit_now:
            if hit_tp1_before:
                if "be" not in reported_events:
                    if _is_recent_duplicate_event(signals_state, symbol, direction, "be", now_ts, sent_events=sent_events):
                        synced_okx = sync_okx_trade_on_exit(sig_rec)
                        signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                        propagate_event_for_pair(signals_state, symbol, direction, "be", now_ts, close_siblings=True, sent_events=sent_events)
                        save_json_state(SIGNALS_STATE_FILE, signals_state)
                        continue
                    if send_breakeven_report(symbol, direction, entry, reply_msg_id, related_msg_ids=symbol_msg_ids):
                        reports_sent += 1
                        synced_okx = sync_okx_trade_on_exit(sig_rec)
                        signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                        propagate_event_for_pair(signals_state, symbol, direction, "be", now_ts, close_siblings=True, sent_events=sent_events)
                        save_json_state(SIGNALS_STATE_FILE, signals_state)
            else:
                if "sl" not in reported_events:
                    if _is_recent_duplicate_event(signals_state, symbol, direction, "sl", now_ts, sent_events=sent_events):
                        synced_okx = sync_okx_trade_on_exit(sig_rec)
                        signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                        propagate_event_for_pair(signals_state, symbol, direction, "sl", now_ts, close_siblings=True, sent_events=sent_events)
                        save_json_state(SIGNALS_STATE_FILE, signals_state)
                        continue
                    if send_sl_report(symbol, direction, entry, initial_sl, reply_msg_id, related_msg_ids=symbol_msg_ids):
                        reports_sent += 1
                        synced_okx = sync_okx_trade_on_exit(sig_rec)
                        signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                        propagate_event_for_pair(signals_state, symbol, direction, "sl", now_ts, close_siblings=True, sent_events=sent_events)
                        save_json_state(SIGNALS_STATE_FILE, signals_state)
            continue

        tp2_hit_now = (float(last_closed["high"]) >= tp2 or (cur_px is not None and cur_px >= tp2)) if is_long else (float(last_closed["low"]) <= tp2 or (cur_px is not None and cur_px <= tp2))
        if (hit_tp2_before or tp2_hit_now) and "tp2" not in reported_events:
            if not hit_tp1_before and "tp1" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id, related_msg_ids=symbol_msg_ids, tp1_price=tp1):
                    reports_sent += 1
                    sig_rec = _apply_breakeven_on_tp1(sig_rec, entry, initial_sl)
                    synced_okx = sync_okx_trade_on_tp1(sig_rec, entry)
                    if isinstance(synced_okx, dict) and synced_okx.get("be_stop_price"):
                        sig_rec["sl"] = float(synced_okx["be_stop_price"])
                    signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                    propagate_event_for_pair(signals_state, symbol, direction, "tp1", now_ts, close_siblings=False, sent_events=sent_events)
                    reported_events = set(signals_state[sig_key].get("reported", []))
                    save_json_state(SIGNALS_STATE_FILE, signals_state)

            if not _is_recent_duplicate_event(signals_state, symbol, direction, "tp2", now_ts, sent_events=sent_events):
                if send_tp_report(symbol, direction, entry, tp2, 2, reply_msg_id, related_msg_ids=symbol_msg_ids, tp1_price=tp1):
                    reports_sent += 1
                    synced_okx = sync_okx_trade_on_tp2_or_tp3(sig_rec, 2, tp1_price=tp1)
                    if isinstance(synced_okx, dict) and synced_okx.get("be_stop_price"):
                        sig_rec["sl"] = float(synced_okx["be_stop_price"])
                    signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                    propagate_event_for_pair(signals_state, symbol, direction, "tp2", now_ts, close_siblings=False, sent_events=sent_events)
                    reported_events = set(signals_state[sig_key].get("reported", []))
                    save_json_state(SIGNALS_STATE_FILE, signals_state)
                    profit_pct = ((tp2 - entry) / entry) * 100 if is_long else ((entry - tp2) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sig_rec["sl"],
                        "initial_sl": sig_rec.get("initial_sl", initial_sl),
                        "breakeven_active": bool(sig_rec.get("breakeven_active", False)),
                        "tp_num": 2, "target_price": tp2, "profit_pct": profit_pct,
                        "vol_ratio": float(sig_rec.get("vol_ratio") or 1.0),
                        "rsi": float(sig_rec.get("rsi") or 50.0),
                        "adx": sig_rec.get("adx", pd.NA),
                    })

        tp1_hit_now = (float(last_closed["high"]) >= tp1 or (cur_px is not None and cur_px >= tp1)) if is_long else (float(last_closed["low"]) <= tp1 or (cur_px is not None and cur_px <= tp1))
        if (hit_tp1_before or tp1_hit_now) and "tp1" not in reported_events:
            if not _is_recent_duplicate_event(signals_state, symbol, direction, "tp1", now_ts, sent_events=sent_events):
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id, related_msg_ids=symbol_msg_ids, tp1_price=tp1):
                    reports_sent += 1
                    sig_rec = _apply_breakeven_on_tp1(sig_rec, entry, initial_sl)
                    synced_okx = sync_okx_trade_on_tp1(sig_rec, entry)
                    if isinstance(synced_okx, dict) and synced_okx.get("be_stop_price"):
                        sig_rec["sl"] = float(synced_okx["be_stop_price"])
                    signals_state[sig_key] = {**sig_rec, "okx_trade": synced_okx}
                    propagate_event_for_pair(signals_state, symbol, direction, "tp1", now_ts, close_siblings=False, sent_events=sent_events)
                    save_json_state(SIGNALS_STATE_FILE, signals_state)
                    profit_pct = ((tp1 - entry) / entry) * 100 if is_long else ((entry - tp1) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sig_rec["sl"],
                        "initial_sl": sig_rec.get("initial_sl", initial_sl),
                        "breakeven_active": bool(sig_rec.get("breakeven_active", True)),
                        "tp_num": 1, "target_price": tp1, "profit_pct": profit_pct,
                        "vol_ratio": float(sig_rec.get("vol_ratio") or 1.0),
                        "rsi": float(sig_rec.get("rsi") or 50.0),
                        "adx": sig_rec.get("adx", pd.NA),
                    })

    return reports_sent


def analyze_symbol(df, symbol, htf_cache=None, drop_stats=None):
    if len(df) < 25:
        return None
    last = df.iloc[-2]
    direction = evaluate_row_filters(last, drop_stats=drop_stats)
    if not direction:
        return None

    htf_dir, htf_text = get_htf_trend_state(symbol, cache=htf_cache)
    if REQUIRE_HTF_TREND and htf_dir not in ("LONG", "SHORT"):
        if drop_stats is not None:
            drop_stats["htf_mismatch"] = drop_stats.get("htf_mismatch", 0) + 1
        return None
    if REQUIRE_HTF_TREND and htf_dir != direction:
        if drop_stats is not None:
            drop_stats["htf_mismatch"] = drop_stats.get("htf_mismatch", 0) + 1
        return None

    entry = float(last["close"])
    atr = float(last["atr"])
    sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)

    if not has_valid_tp1_distance(entry, tp1):
        if drop_stats is not None:
            drop_stats["small_tp1"] = drop_stats.get("small_tp1", 0) + 1
        return None

    rr1 = calc_rr(entry, sl, tp1)
    rr2 = calc_rr(entry, sl, tp2)
    if rr1 < float(MIN_NET_RR_TP1) or rr2 < float(MIN_NET_RR_TP2):
        if drop_stats is not None:
            drop_stats["low_rr"] = drop_stats.get("low_rr", 0) + 1
        return None

    cand = {
        "symbol": symbol,
        "df": df,
        "direction": direction,
        "candle_ts": int(last["timestamp"]),
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "vol_ratio": float(last["volume"]) / float(last["vol_ma20"]),
        "rsi": float(last["rsi"]),
        "adx": last.get("adx", pd.NA),
        "htf_text": htf_text,
    }
    cand["confluence_pct"] = calc_confluence_pct(cand, htf_dir=htf_dir)
    return cand


def main():
    if not TELEGRAM_TOKEN or not CHANNEL_ID:
        print("TELEGRAM_TOKEN or CHANNEL_ID missing.")
        return

    now_utc = datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    signals_state = load_json_state(SIGNALS_STATE_FILE, {})
    sent_events = _prune_sent_events(load_json_state(SENT_EVENTS_STATE_FILE, {}), now_ts)

    state_sanitized = sanitize_loaded_signals_state(signals_state, now_ts, sent_events=sent_events)
    okx_synced = sync_live_okx_positions_with_state(signals_state, sent_events=sent_events)
    if state_sanitized or okx_synced:
        save_json_state(SIGNALS_STATE_FILE, signals_state)
        save_json_state(SENT_EVENTS_STATE_FILE, sent_events)

    live_open_symbols = _get_live_open_symbols(trading_exchange) if trading_exchange is not None else set()

    tickers = {}
    markets = {}
    try:
        markets = exchange.load_markets() or {}
        tickers = exchange.fetch_tickers() or {}
    except Exception as e:
        print(f"Ticker fetch error: {e}")

    symbols = get_top_symbols(tickers, markets=markets)
    if not symbols and tickers:
        symbols = [
            s for s in tickers.keys()
            if is_valid_crypto_perp(s, markets.get(s), require_major=False)
        ]

    binance_coins = get_binance_coins()
    bybit_coins = get_bybit_coins(binance_coins)
    mexc_coins = get_mexc_coins()
    okx_coins = {s.split("/")[0].upper() for s in symbols if "/USDT:USDT" in s}

    maybe_run_24h_reverse_backtest(symbols)

    x_wins = []
    candidate_signals = []
    scanned_cache = []
    radar_hits = []
    watch_hits = []
    htf_cache = {}
    drop_stats = {}
    reports_sent = 0

    for sym in symbols:
        if not is_valid_crypto_perp(sym, markets.get(sym), require_major=False):
            continue
        try:
            ohlcv = exchange.fetch_ohlcv(sym, timeframe=TIMEFRAME, limit=120)
            if not ohlcv or len(ohlcv) < 25:
                continue
            raw_df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df = enrich_indicators(raw_df)
            cur_px = float((tickers.get(sym) or {}).get("last") or df.iloc[-1]["close"])
            reports_sent += check_past_signals_tp(df, sym, x_wins, signals_state, current_price=cur_px, sent_events=sent_events)

            last = df.iloc[-2]
            vol_ma = last["vol_ma20"]
            vol_ratio = float(last["volume"]) / float(vol_ma) if pd.notna(vol_ma) and float(vol_ma) > 0 else 0.0
            chg_15m = ((float(last["close"]) - float(last["open"])) / float(last["open"])) * 100.0 if float(last["open"]) > 0 else 0.0
            chg_24h = float((tickers.get(sym) or {}).get("percentage") or 0.0)
            clean_sym = sym.split("/")[0].upper()

            scanned_cache.append({
                "symbol": sym,
                "df": df,
                "vol_ratio": vol_ratio,
                "chg_15m": chg_15m,
                "chg_24h": chg_24h,
            })

            if vol_ratio >= RADAR_SPIKE_MULT:
                radar_hits.append({"sym": clean_sym, "vol_ratio": vol_ratio, "chg_15m": chg_15m})

            if abs(chg_24h) >= WATCHLIST_24H_MIN_MOVE_PCT or vol_ratio >= WATCHLIST_EARLY_VOL_MULT:
                watch_hits.append({"sym": clean_sym, "chg_24h": chg_24h, "vol_ratio": vol_ratio})

            cand = analyze_symbol(df, sym, htf_cache=htf_cache, drop_stats=drop_stats)
            if cand:
                candidate_signals.append(cand)
        except Exception as e:
            print(f"Scan error for {sym}: {e}")

    candidate_signals.sort(key=calc_signal_quality_score, reverse=True)

    signals_sent = 0
    for cand in candidate_signals:
        if signals_sent >= MAX_SIGNALS_PER_RUN:
            break
        sym = cand["symbol"]
        direction = cand["direction"]
        sig_key = f"{sym}:{direction}:{cand['candle_ts']}"
        if sig_key in signals_state:
            continue
        if has_active_position_for_symbol(signals_state, sym, live_open_symbols=live_open_symbols, sent_events=sent_events):
            print(f"Skipping {sym} ({direction}): active or recently closed position within {REENTRY_COOLDOWN_HOURS}h cooldown.")
            continue

        prior_signals = find_prior_signals_for_symbol(signals_state, sym, exclude_key=sig_key)

        exec_meta = None
        if trading_exchange is not None:
            sizing_preview = compute_dynamic_sizing(
                equity_usd=float(OKX_BASE_EQUITY_USD),
                entry_price=cand["entry"],
                sl_price=cand["sl"],
                used_margin_usd=0.0,
                risk_mult=1.0,
            )
            exec_meta = {
                "leverage": sizing_preview["leverage"],
                "margin_usd": sizing_preview["margin_usd"],
            }

        generate_chart(cand["df"], sym, cand["entry"], cand["tp1"], cand["tp2"], cand["tp3"], cand["sl"])
        msg_id = send_telegram_signal(
            sym, direction, cand["entry"], cand["tp1"], cand["tp2"], cand["tp3"], cand["sl"],
            cand["vol_ratio"], cand["rsi"], cand["adx"], cand["htf_text"],
            binance_coins, bybit_coins, mexc_coins,
            okx_coins=okx_coins, rotation_idx=signals_sent,
            prior_signals=prior_signals, exec_meta=exec_meta,
        )
        if msg_id is not None:
            confluence_pct = int(cand.get("confluence_pct") or calc_confluence_pct(cand))
            send_private_signal_dm(direction, confluence_pct)

            okx_trade = execute_okx_entry_for_signal(cand, markets=markets, signals_state=signals_state)
            signals_state[sig_key] = normalize_signal_record({
                "symbol": sym,
                "direction": direction,
                "candle_ts": cand["candle_ts"],
                "published_at": float(datetime.now(timezone.utc).timestamp()),
                "entry": cand["entry"],
                "sl": cand["sl"],
                "tp1": cand["tp1"],
                "tp2": cand["tp2"],
                "tp3": cand["tp3"],
                "vol_ratio": cand["vol_ratio"],
                "rsi": cand["rsi"],
                "adx": float(cand["adx"]) if pd.notna(cand["adx"]) else None,
                "confluence_pct": confluence_pct,
                "message_id": int(msg_id),
                "reported": [],
                "okx_trade": okx_trade,
            }, now_ts=datetime.now(timezone.utc).timestamp())
            live_open_symbols.add(sym)
            signals_sent += 1
            save_json_state(SIGNALS_STATE_FILE, signals_state)

    has_activity = (signals_sent > 0) or (reports_sent > 0)
    radar_sent = send_market_radar(radar_hits, has_activity=has_activity)
    if not has_activity and not radar_sent:
        watch_sent = send_24h_watchlist_radar(watch_hits)
        if not watch_sent:
            send_quiet_educational_card(tickers)

    run_scheduled_slot_tasks(
        tickers,
        symbols,
        signals_state,
        scanned_cache=scanned_cache,
        candidate_signals=candidate_signals,
    )

    if drop_stats:
        print("Filter drop stats:", drop_stats)


if __name__ == "__main__":
    main()
