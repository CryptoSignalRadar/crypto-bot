import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import ccxt
import edge_tts
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests
import tweepy
from PIL import Image, ImageDraw, ImageFont

try:
    from requests_oauthlib import OAuth1
except Exception:
    OAuth1 = None

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
TG_CHANNEL_URL = (os.environ.get("TG_CHANNEL_URL") or "https://t.me/CryptoSignalRadar2026").strip()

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

# Voiceover settings: English for X, Russian female voice for TikTok with fallback
TTS_VOICE = "en-US-AndrewNeural"
TTS_RATE = "-4%"
TIKTOK_TTS_VOICE = (os.environ.get("TIKTOK_TTS_VOICE") or "ru-RU-SvetlanaNeural").strip()
TIKTOK_TTS_FALLBACK_VOICE = "ru-RU-DmitryNeural"
TIKTOK_TTS_RATE = (os.environ.get("TIKTOK_TTS_RATE") or "+4%").strip()

TIMEFRAME = "15m"
HTF_TIMEFRAME = "1h"
MIN_24H_VOLUME = 10_000_000
MIN_TP1_PCT = 0.7

# Tuned entry filters (~5-8 high-conviction setups per day)
VOLUME_SPIKE_MULT = 2.4
MIN_BODY_RATIO = 0.42
REQUIRE_HTF_TREND = True
REQUIRE_ADX_FILTER = True
MIN_ADX = 20.0
MAX_SIGNALS_PER_RUN = 3

# Activity radar — throttled and high-threshold
RADAR_SPIKE_MULT = 2.6
RADAR_MIN_COINS = 8
RADAR_COOLDOWN_HOURS = 4
RADAR_STATE_FILE = ".last_radar_ts.txt"

LOOKBACK_24H_BARS = 96
LOOKBACK_7D_BARS = 672

ENABLE_QUIET_CONTENT = False
QUIET_CARD_INTERVAL_HOURS = 4

DIGEST_STATE_FILE = ".last_digest_slot.txt"
SIGNALS_STATE_FILE = ".active_signals.json"

# True: allow only MAJOR_CRYPTO_BASES; False: all liquid crypto USDT perps minus EXCLUDED_BASES
STRICT_CRYPTO_WHITELIST = False

# Whitelist of liquid crypto bases across signals, digests, and reports
MAJOR_CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "DOT",
    "SUI", "APT", "NEAR", "FIL", "LTC", "BCH", "ETC", "ATOM", "UNI", "AAVE",
    "ARB", "OP", "INJ", "TIA", "SEI", "RUNE", "FET", "RENDER", "WLD", "PEPE",
    "WIF", "BONK", "SHIB", "TRX", "TON", "HBAR", "ALGO", "SAND", "MANA", "CRV",
    "LDO", "MKR", "COMP", "SNX", "DYDX", "GMX", "PENDLE", "ENA", "JUP", "PYTH",
}

# Excluded non-crypto (stocks, equities, ETFs, commodities, FX) and non-tradable/noisy tickers
EXCLUDED_BASES = {
    "BE", "DRAM", "MU",
    "TQQQ", "SQQQ", "SPY", "QQQ", "IWM", "DIA", "USO", "CRWV",
    "NVDA", "GOOGL", "GOOG", "INTC", "MRVL", "MSTR", "AAPL", "MSFT", "AMZN", "META",
    "TSLA", "AMD", "PLTR", "COIN", "HOOD", "NFLX", "BABA", "CRM", "ORCL",
    "XAU", "XAG", "XPT", "XPD", "GOLD", "SILVER", "WTI", "BRENT", "OIL", "NATGAS",
    "CRCL", "ANTHROPIC", "UNITREE", "LITE", "SPACEX", "SPCX", "OPENAI", "XAI",
    "EUR", "GBP", "JPY", "CHF", "CAD", "AUD",
    "BTW", "SNXX", "WLFI", "BZ",
}

# TikTok reels settings — wide UTC windows (>=) so delayed cron runs never miss a slot
ENABLE_TIKTOK_REELS = True
ENABLE_TIKTOK_AUTO_POST = True
ENABLE_TIKTOK_DAILY_EDU_REEL = True
ENABLE_TIKTOK_STRUCTURE_REEL = True
ENABLE_TIKTOK_VOLUME_REEL = True
TIKTOK_EDU_START_HOUR_UTC = 11
TIKTOK_VOLUME_START_HOUR_UTC = 14
TIKTOK_STRUCTURE_START_HOUR_UTC = 16
EDU_REEL_STATE_FILE = ".last_edu_reel_date.txt"
TT_STRUCTURE_STATE_FILE = ".last_tt_structure_date.txt"
TT_VOLUME_STATE_FILE = ".last_tt_volume_date.txt"

EDUCATIONAL_CARDS = [
    (
        "📏 <b>Why Volatility-Adjusted Levels Beat Fixed Percentages</b>",
        "Market volatility varies across assets: a routine swing on one chart can be noise on another.\n\n"
        "• <b>ATR (14)</b> measures recent average price range.\n"
        "• Reference zones adapt to current market pace instead of rigid percentages.",
        "Why volatility-adjusted levels beat fixed percentages. Market volatility varies across assets, so ATR measures recent average price range and adapts reference zones to current market pace. Educational market overview only.",
    ),
    (
        "🧭 <b>Why Higher-Timeframe Context (1H) Matters</b>",
        "Short-term momentum on a <code>15m</code> chart behaves differently when aligned with broader structure.\n\n"
        "• Checking the <code>1H</code> trend helps filter out brief counter-trend noise.\n"
        "• Broader context brings clarity before evaluating any chart movement.",
        "Why higher-timeframe context matters. Short-term momentum on a 15-minute chart behaves differently when aligned with the broader one-hour structure, helping filter out brief market noise. Educational overview only.",
    ),
    (
        "🎯 <b>Structured Position Sizing and Breakeven Discipline</b>",
        "Planning risk in advance is what separates structured analysis from emotional decisions.\n\n"
        "• Defining invalidation levels early keeps downside predictable.\n"
        "• Step-by-step risk management protects capital during sudden reversals.",
        "Structured position sizing and risk discipline. Defining invalidation levels early keeps downside predictable and helps protect capital during sudden market reversals. Educational market notes only.",
    ),
    (
        "🕯️ <b>How Volume, RSI, and ADX Filter Market Noise</b>",
        "A single sharp candle does not always indicate sustainable momentum.\n\n"
        "• Candle body ratio and <b>RSI (14)</b> highlight overextended moves.\n"
        "• <b>ADX (14)</b> helps distinguish directional trends from sideways chop.",
        "How volume, RSI, and ADX filter market noise. A single sharp candle does not always mean sustainable momentum. Combining volume with RSI and ADX helps separate real trends from sideways chop. Educational overview only.",
    ),
    (
        "🛡️ <b>Why Quiet Market Hours Are Part of Risk Control</b>",
        "Periods without alerts are a normal result of strict analytical filtering.\n\n"
        "• Avoiding low-conviction conditions preserves focus for cleaner setups.\n"
        "• Patience and strict <b>1–2%</b> risk limits keep drawdowns controlled.",
        "Why quiet market hours are part of risk control. Periods without alerts are a normal result of strict filtering, preserving focus and discipline until cleaner market conditions appear. Educational notes only.",
    ),
]

TIKTOK_RU_EDU_CARDS = [
    {
        "topic": "Почему уровни по ATR лучше фиксированных процентов",
        "slides": [
            {
                "badge": "Обучение • 1/3",
                "headline": "Почему уровни по ATR лучше фиксированных процентов",
                "body": (
                    "- У каждой монеты свой темп и волатильность\n"
                    "- Одинаковый процент работает не на всех графиках\n"
                    "- ATR помогает учитывать реальный диапазон"
                ),
                "voiceover": "Почему уровни по ATR лучше фиксированных процентов. Разбираем, как учитывать реальную волатильность каждой монеты.",
                "chart_mode": "atr",
            },
            {
                "badge": "Логика • 2/3",
                "headline": "Как работает индикатор ATR",
                "body": (
                    "- ATR (14) оценивает средний диапазон последних свечей\n"
                    "- Опорные зоны гибко подстраиваются под рынок\n"
                    "- Видно сжатие диапазона и переход к импульсу"
                ),
                "voiceover": "У каждой монеты свой темп движения. Индикатор ATR оценивает средний диапазон колебаний, поэтому опорные зоны подстраиваются под текущий рынок.",
                "chart_mode": "atr",
            },
            {
                "badge": "Итог • 3/3",
                "headline": "Адаптация важнее шаблонов",
                "body": (
                    "Сверяем волатильность перед оценкой дистанций\n"
                    "Не применяем жёсткий процент в резкий импульс\n"
                    "Сохраняем разбор для проверки логики\n"
                    "Учебный обзор без торговых рекомендаций"
                ),
                "voiceover": "Адаптация к рынку снижает риск случайных ошибок. Сохраните разбор, чтобы вернуться к логике расчёта. Учебный обзор, не рекомендация.",
                "chart_mode": "risk",
            },
        ],
    },
    {
        "topic": "Зачем смотреть на старший таймфрейм 1H",
        "slides": [
            {
                "badge": "Обучение • 1/3",
                "headline": "Зачем смотреть на старший таймфрейм 1H",
                "body": (
                    "- Локальный импульс на 15m легко переоценить\n"
                    "- Старший таймфрейм 1H задаёт общий контекст\n"
                    "- Видно, куда направлен основной тренд"
                ),
                "voiceover": "Зачем проверять старший таймфрейм один час. Локальный импульс на пятнадцати минутах воспринимается иначе, когда видна общая структура.",
                "chart_mode": "trend",
            },
            {
                "badge": "Логика • 2/3",
                "headline": "Что даёт проверка 1H",
                "body": (
                    "- Показывает основное направление движения рынка\n"
                    "- Помогает отсеивать шум против тренда\n"
                    "- Снижает число выводов по одной свече"
                ),
                "voiceover": "Часовой график показывает основное направление движения и помогает отсеивать краткосрочный рыночный шум против тренда.",
                "chart_mode": "trend",
            },
            {
                "badge": "Итог • 3/3",
                "headline": "Сначала контекст, потом детали",
                "body": (
                    "Смотрим старшую структуру на 1H\n"
                    "Оцениваем локальный импульс на 15m\n"
                    "Заранее определяем границы отмены\n"
                    "Сохраните разбор и напишите свой вопрос"
                ),
                "voiceover": "Сначала смотрим общий контекст, и только потом детали. Сохраните разбор и напишите в комментариях, какой график разобрать дальше. Учебный материал.",
                "chart_mode": "risk",
            },
        ],
    },
    {
        "topic": "Как объём, RSI и ADX помогают отсеивать шум",
        "slides": [
            {
                "badge": "Обучение • 1/3",
                "headline": "Как объём, RSI и ADX помогают отсеивать шум",
                "body": (
                    "- Одна резкая свеча ещё не доказывает силу\n"
                    "- Нужна проверка объёмом и индикаторами\n"
                    "- Разбираем три быстрых фильтра"
                ),
                "voiceover": "Как объём, RSI и ADX помогают отсеивать рыночный шум. Одной резкой свечи недостаточно, чтобы оценить силу импульса.",
                "chart_mode": "volume",
            },
            {
                "badge": "Логика • 2/3",
                "headline": "Роль каждого индикатора",
                "body": (
                    "- Объём показывает реальный всплеск активности\n"
                    "- RSI (14) помогает отследить перегрев движения\n"
                    "- ADX (14) отделяет тренд от бокового шума"
                ),
                "voiceover": "Объём показывает активность участников, RSI отслеживает перегрев, а индикатор ADX помогает отличать тренд от обычного боковика.",
                "chart_mode": "volume",
            },
            {
                "badge": "Итог • 3/3",
                "headline": "Фильтрация вместо спешки",
                "body": (
                    "Проверяем всплеск объёма к среднему\n"
                    "Смотрим RSI и силу тренда по ADX\n"
                    "Пропускаем размытый боковой шум\n"
                    "Сохраните чек-лист для практики"
                ),
                "voiceover": "Сочетание фильтров снижает количество ложных оценок и помогает не торопиться в боковике. Сохраните разбор. Только образовательная аналитика.",
                "chart_mode": "chop",
            },
        ],
    },
    {
        "topic": "Зачем заранее задавать границы риска",
        "slides": [
            {
                "badge": "Обучение • 1/3",
                "headline": "Зачем заранее задавать границы риска",
                "body": (
                    "- Резкие свечи быстро провоцируют эмоции\n"
                    "- Чёткий план до движения держит фокус\n"
                    "- Важно заранее знать точку отмены"
                ),
                "voiceover": "Зачем заранее задавать границы риска. Чёткие правила до начала движения защищают от эмоций при резких скачках графика.",
                "chart_mode": "risk",
            },
            {
                "badge": "Логика • 2/3",
                "headline": "Как работает планирование риска",
                "body": (
                    "- Заранее понятен уровень отмены сценария\n"
                    "- Ограниченный риск снижает напряжение\n"
                    "- Меньше решений на эмоциях при скачках"
                ),
                "voiceover": "Когда уровень отмены и лимит риска известны заранее, волатильность не застаёт врасплох и не заставляет действовать на эмоциях.",
                "chart_mode": "risk",
            },
            {
                "badge": "Итог • 3/3",
                "headline": "Процесс важнее догадок",
                "body": (
                    "Фиксируем правила до появления импульса\n"
                    "Соблюдаем лимит риска на сделку\n"
                    "Не догоняем цену после промаха\n"
                    "Сохраните пост, чтобы не терять правила"
                ),
                "voiceover": "Стабильность в аналитике строится на дисциплине и контроле риска, а не на попытках угадать рынок. Не финансовый совет.",
                "chart_mode": "risk",
            },
        ],
    },
    {
        "topic": "Почему спокойные периоды на рынке — это норма",
        "slides": [
            {
                "badge": "Обучение • 1/3",
                "headline": "Почему спокойные периоды на рынке — это норма",
                "body": (
                    "- Отсутствие сетапов — работа строгих фильтров\n"
                    "- В боковике часто много случайного шума\n"
                    "- Не каждый час подходит для импульса"
                ),
                "voiceover": "Почему спокойные периоды на рынке это норма. Отсутствие частых сигналов на графике — естественный результат работы строгих фильтров.",
                "chart_mode": "chop",
            },
            {
                "badge": "Логика • 2/3",
                "headline": "На что обращать внимание",
                "body": (
                    "- В узком флэте слабый объём и пилы\n"
                    "- Фильтры отсеивают нечёткую структуру\n"
                    "- Экономим внимание для чистых моментов"
                ),
                "voiceover": "Когда на графике много шума и нет чёткой структуры, строгие фильтры пропускают такие моменты, экономя внимание и нервы.",
                "chart_mode": "chop",
            },
            {
                "badge": "Итог • 3/3",
                "headline": "Терпение — часть дисциплины",
                "body": (
                    "Не ищем сделки там, где нет структуры\n"
                    "Ждём подтверждения объёмом и трендом\n"
                    "Бережём фокус и капитал в боковике\n"
                    "Сохраните видео и подпишитесь"
                ),
                "voiceover": "Терпение и отказ от лишних действий в рыночном шуме — важная часть дисциплины. Сохраните видео. Материал носит учебный характер.",
                "chart_mode": "chop",
            },
        ],
    },
]

exchange = ccxt.okx({"options": {"defaultType": "swap"}})


def load_json_state(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def save_json_state(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Failed to save state {path}: {e}")


def fmt_price(val):
    v = float(val)
    abs_v = abs(v)
    if abs_v >= 1000:
        formatted = f"{v:.2f}"
    elif abs_v >= 10:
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


def calc_levels(entry, atr, direction):
    if direction == "LONG":
        sl = round(entry - (atr * 2.2), 6)
        tp1 = round(entry + (atr * 1.5), 6)
        tp2 = round(entry + (atr * 2.8), 6)
        tp3 = round(entry + (atr * 4.2), 6)
    else:
        sl = round(entry + (atr * 2.2), 6)
        tp1 = round(entry - (atr * 1.5), 6)
        tp2 = round(entry - (atr * 2.8), 6)
        tp3 = round(entry - (atr * 4.2), 6)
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
    reward = abs(target - entry)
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


def evaluate_row_filters(row, drop_stats=None):
    vol_ma = row["vol_ma20"]
    atr = row["atr"]
    rsi_val = row["rsi"]
    if pd.isna(vol_ma) or pd.isna(atr) or pd.isna(rsi_val) or float(vol_ma) <= 0:
        if drop_stats is not None:
            drop_stats["na_ind"] = drop_stats.get("na_ind", 0) + 1
        return None

    adx_val = row.get("adx", pd.NA)
    if REQUIRE_ADX_FILTER and pd.notna(adx_val) and float(adx_val) < MIN_ADX:
        if drop_stats is not None:
            drop_stats["low_adx"] = drop_stats.get("low_adx", 0) + 1
        return None

    vol_ratio = float(row["volume"]) / float(vol_ma)
    if vol_ratio < VOLUME_SPIKE_MULT:
        if drop_stats is not None:
            drop_stats["low_vol"] = drop_stats.get("low_vol", 0) + 1
        return None

    candle_range = float(row["high"]) - float(row["low"])
    if candle_range <= 0:
        if drop_stats is not None:
            drop_stats["zero_range"] = drop_stats.get("zero_range", 0) + 1
        return None

    body_ratio = abs(float(row["close"]) - float(row["open"])) / candle_range
    if body_ratio < MIN_BODY_RATIO:
        if drop_stats is not None:
            drop_stats["small_body"] = drop_stats.get("small_body", 0) + 1
        return None

    rsi_f = float(rsi_val)
    if row["close"] > row["open"]:
        if 45 < rsi_f < 72:
            return "LONG"
        if drop_stats is not None:
            drop_stats["rsi_range"] = drop_stats.get("rsi_range", 0) + 1
        return None

    if row["close"] < row["open"]:
        if 28 < rsi_f < 55:
            return "SHORT"
        if drop_stats is not None:
            drop_stats["rsi_range"] = drop_stats.get("rsi_range", 0) + 1
        return None

    if drop_stats is not None:
        drop_stats["doji"] = drop_stats.get("doji", 0) + 1
    return None


def detect_signal_direction(row):
    return evaluate_row_filters(row, drop_stats=None)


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
    if not symbol.endswith("/USDT:USDT"):
        return False
    base = symbol.split("/")[0].upper()
    if not re.fullmatch(r"[A-Z0-9]{2,12}", base):
        return False
    if base in EXCLUDED_BASES:
        return False
    if (STRICT_CRYPTO_WHITELIST or require_major) and base not in MAJOR_CRYPTO_BASES:
        return False
    if market is not None:
        if market.get("active") is False:
            return False
        if market.get("linear") is False:
            return False
        inst_type = str((market.get("info") or {}).get("instType", "")).upper()
        if inst_type and inst_type != "SWAP":
            return False
    return True


def get_binance_coins():
    try:
        resp = requests.get("https://data-api.binance.vision/api/v3/exchangeInfo", timeout=15)
        data = resp.json()
        return {
            s["baseAsset"].upper()
            for s in data.get("symbols", [])
            if s.get("quoteAsset") == "USDT"
            and s.get("status") == "TRADING"
            and s.get("baseAsset", "").upper() not in EXCLUDED_BASES
        }
    except Exception as e:
        print(f"Binance markets fetch error: {e}")
        return set()


def get_bybit_coins(binance_coins):
    try:
        resp = requests.get(
            "https://api.coingecko.com/api/v3/exchanges/bybit_derivatives/tickers",
            params={"page": 1},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        if resp.status_code == 200:
            tickers = resp.json().get("tickers", [])
            coins = {
                t["base"].upper()
                for t in tickers
                if t.get("target") == "USDT"
                and t.get("base")
                and t["base"].upper() not in EXCLUDED_BASES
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
        }
    except Exception as e:
        print(f"MEXC markets fetch error: {e}")
        return set()


def build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins):
    row = []

    u_bybit = clean_url(BYBIT_REF_LINK)
    u_binance = clean_url(BINANCE_REF_LINK)
    u_mexc = clean_url(MEXC_REF_LINK)
    u_okx = clean_url(OKX_REF_LINK)

    if clean_symbol in bybit_coins and u_bybit:
        row.append({"text": f"🟡 {clean_symbol} on Bybit", "url": u_bybit})
    elif clean_symbol in binance_coins and u_binance:
        row.append({"text": f"⚡ {clean_symbol} on Binance", "url": u_binance})
    elif clean_symbol in mexc_coins and u_mexc:
        row.append({"text": f"🔵 {clean_symbol} on MEXC", "url": u_mexc})

    if u_okx and len(row) < 2:
        row.append({"text": "🔥 OKX -20%", "url": u_okx})
    elif u_binance and len(row) < 2 and not any("Binance" in b["text"] for b in row):
        row.append({"text": "⚡ Binance -10%", "url": u_binance})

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
    for s, d in tickers.items():
        mkt = markets.get(s)
        if not is_valid_crypto_perp(s, mkt, require_major=False):
            continue
        vol = estimate_usdt_volume(d, mkt)
        if vol >= MIN_24H_VOLUME:
            symbols.append(s)
    return symbols


def generate_chart(df, symbol, entry, tp1, tp2, tp3, sl, filename="chart.png"):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")
    hlines = dict(
        hlines=[entry, tp1, tp2, tp3, sl],
        colors=["#2962FF", "#00C853", "#00A844", "#007E33", "#FF1744"],
        linestyle="--",
        linewidths=1.1,
    )
    fig, axes = mpf.plot(
        plot_df,
        type="candle",
        volume=True,
        style="charles",
        title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})",
        hlines=hlines,
        returnfig=True,
        figsize=(9, 5.2),
    )

    ax_price = axes[0]
    x_pos = len(plot_df) - 1
    labels = [
        (entry, "Entry", "#2962FF"),
        (tp1, "TP1", "#00C853"),
        (tp2, "TP2", "#00A844"),
        (tp3, "TP3", "#007E33"),
        (sl, "SL", "#FF1744"),
    ]
    for price_val, tag, color in labels:
        ax_price.text(
            x_pos,
            price_val,
            f" {tag}",
            color=color,
            fontsize=8.5,
            fontweight="bold",
            va="center",
            ha="left",
            bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none", alpha=0.75),
        )

    fig.savefig(filename, dpi=150, bbox_inches="tight")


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
        words = paragraph.split(" ")
        current = ""
        for w in words:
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


async def _synthesize_tts_async(text, audio_path, voice, rate):
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(audio_path)


def _run_tts_attempt(text, audio_path, voice, rate):
    if os.path.exists(audio_path):
        os.remove(audio_path)
    asyncio.run(_synthesize_tts_async(text, audio_path, voice, rate))
    return os.path.exists(audio_path) and os.path.getsize(audio_path) > 0


def get_media_duration(media_path, default_dur=4.0):
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                media_path,
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and res.stdout.strip():
            val = float(res.stdout.strip())
            if val > 0.2:
                return val
    except Exception:
        pass
    return default_dur


def generate_voiceover_audio(
    narration_text,
    audio_path="voiceover.mp3",
    voice=None,
    rate=None,
):
    primary_voice = (voice or TTS_VOICE or "en-US-AndrewNeural").strip()
    use_rate = (rate or TTS_RATE or "-3%").strip()

    voices_to_try = [primary_voice]
    if primary_voice.startswith("ru-RU") and TIKTOK_TTS_FALLBACK_VOICE not in voices_to_try:
        voices_to_try.append(TIKTOK_TTS_FALLBACK_VOICE)

    last_err = None
    for v_name in voices_to_try:
        for attempt in range(2):
            try:
                if _run_tts_attempt(narration_text, audio_path, v_name, use_rate):
                    if v_name != primary_voice:
                        print(f"TTS succeeded via fallback voice: {v_name}")
                    return True
            except Exception as e:
                last_err = e
                time.sleep(0.8 * (attempt + 1))

    print(f"TTS voiceover fallback (silent audio): {last_err}")
    return False


def render_animated_slides_to_mp4(
    s1,
    s2,
    s3,
    video_path,
    narration_text=None,
    tts_voice=None,
    tts_rate=None,
):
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

    if has_voice:
        cmd = [
            "ffmpeg",
            "-y",
            "-i", "reel_slide1.png",
            "-i", "reel_slide2.png",
            "-i", "reel_slide3.png",
            "-i", audio_path,
            "-filter_complex", filter_complex + ";[3:a]apad=whole_dur=12.0[a]",
            "-map", "[v]",
            "-map", "[a]",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-t", "12.0",
            video_path,
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-i", "reel_slide1.png",
            "-i", "reel_slide2.png",
            "-i", "reel_slide3.png",
            "-f", "lavfi",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-filter_complex", filter_complex,
            "-map", "[v]",
            "-map", "3:a",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "96k",
            "-t", "12.0",
            video_path,
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"ffmpeg video build error: {res.stderr}")
        return False
    return os.path.exists(video_path) and os.path.getsize(video_path) > 0


# =====================================================================
# X (TWITTER) GENERATION & PUBLISHING (ENGLISH VOICEOVER, PRESERVED)
# =====================================================================

def _format_x_error(exc):
    parts = [str(exc)]
    resp = getattr(exc, "response", None)
    if resp is not None:
        status = getattr(resp, "status_code", None)
        if status is not None:
            parts.append(f"status={status}")
        try:
            headers = getattr(resp, "headers", None)
            if headers:
                interesting = {}
                for k, v in headers.items():
                    kl = str(k).lower()
                    if kl.startswith("x-") or kl in ("www-authenticate", "content-type"):
                        interesting[str(k)] = str(v)
                if interesting:
                    parts.append(f"headers={interesting}")
        except Exception:
            pass
        try:
            body_txt = (resp.text or "").strip()
            if body_txt:
                parts.append(f"body={body_txt[:600]}")
        except Exception:
            pass
    api_codes = getattr(exc, "api_codes", None)
    api_messages = getattr(exc, "api_messages", None)
    if api_codes:
        parts.append(f"codes={api_codes}")
    if api_messages:
        parts.append(f"messages={api_messages}")
    return " | ".join(parts)


def run_x_auth_probe():
    if not (X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET):
        print("X auth probe: credentials missing.")
        return

    if OAuth1 is not None:
        try:
            auth = OAuth1(
                X_API_KEY,
                client_secret=X_API_SECRET,
                resource_owner_key=X_ACCESS_TOKEN,
                resource_owner_secret=X_ACCESS_TOKEN_SECRET,
            )
            r = requests.get("https://api.x.com/2/users/me", auth=auth, timeout=15)
            hdrs = {
                str(k): str(v)
                for k, v in (r.headers or {}).items()
                if str(k).lower().startswith("x-") or str(k).lower() in ("www-authenticate", "content-type")
            }
            print(f"X auth probe (GET /2/users/me): status={r.status_code} | headers={hdrs} | body={(r.text or '').strip()[:400]}")
            return
        except Exception as e:
            print(f"X auth probe requests error: {_format_x_error(e)}")

    try:
        client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        me = client.get_me()
        print(f"X auth probe (tweepy get_me): data={getattr(me, 'data', None)}")
    except Exception as e:
        print(f"X auth probe tweepy error: {_format_x_error(e)}")


def generate_x_deal_video(deal_info, video_path="x_deal_reel.mp4"):
    clean_symbol = deal_info["symbol"].split("/")[0]
    direction = deal_info["direction"]
    entry = deal_info["entry"]
    tp1 = deal_info["tp1"]
    tp2 = deal_info["tp2"]
    tp3 = deal_info["tp3"]
    sl = deal_info["sl"]
    tp_num = deal_info["tp_num"]
    profit_pct = deal_info["profit_pct"]
    vol_ratio = deal_info["vol_ratio"]
    rsi_val = deal_info["rsi"]
    adx_val = deal_info["adx"]
    target_price = deal_info["target_price"]
    rr_val = calc_rr(entry, sl, target_price)

    generate_chart(deal_info["df"], deal_info["symbol"], entry, tp1, tp2, tp3, sl, filename="x_reel_chart.png")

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
        "Key technical factors:\n"
        "• High-volume impulse confirmation\n"
        "• 1H trend & ADX alignment\n"
        "• Pre-planned ATR targets & stop",
        fill=text_muted,
        font=f_body,
        spacing=20,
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
    d2.text((95, box_y + 32), "Confirmed levels & metrics:", fill=accent, font=f_body_b)
    d2.text(
        (95, box_y + 92),
        f"• Volume spike: x{vol_ratio:.1f} vs MA20\n"
        f"• RSI (14): {rsi_val:.1f} | ADX (14): {adx_str}\n"
        f"• Entry: {fmt_price(entry)}\n"
        f"• Target TP{tp_num}: {fmt_price(target_price)} (+{profit_pct:.2f}%)\n"
        f"• Stop Loss (SL): {fmt_price(sl)}",
        fill=text_main,
        font=f_body,
        spacing=16,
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
        "1. Lock partial profit at TP1\n"
        "2. Move SL to breakeven (Entry)\n"
        "3. Trail remainder to TP2 and TP3\n"
        "4. Risk 1–2% max per position",
        fill=text_main,
        font=f_body,
        spacing=22,
    )
    d3.text(
        (110, H - 345),
        "Full real-time logs in Telegram.\nNot financial or investment advice.",
        fill=text_muted,
        font=f_small,
        spacing=10,
    )

    dir_word = "long" if direction == "LONG" else "short"
    narration = (
        f"{clean_symbol} {dir_word} setup recap on the 15-minute chart. "
        f"Triggered on a {vol_ratio:.1f}x volume spike aligned with higher-timeframe momentum, "
        f"reaching take profit {tp_num} for a {profit_pct:.1f} percent unleveraged move. "
        f"Always manage risk with a hard stop loss. Not financial advice."
    )

    return render_animated_slides_to_mp4(
        s1, s2, s3, video_path, narration_text=narration, tts_voice=TTS_VOICE, tts_rate=TTS_RATE
    )


def publish_tp_win_to_x(win_info):
    tp_num = win_info["tp_num"]
    if not ENABLE_X_AUTO_POST or tp_num < 2:
        return False
    if not (X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET):
        print("X API credentials not set — skipping X post.")
        return False

    symbol = win_info["symbol"]
    direction = win_info["direction"]
    profit_pct = win_info["profit_pct"]
    entry = win_info["entry"]
    tp1 = win_info["tp1"]
    tp2 = win_info["tp2"]
    tp3 = win_info["tp3"]
    sl = win_info["sl"]
    target_val = tp2 if tp_num == 2 else tp3

    clean_symbol = symbol.split("/")[0].upper()
    tg_link = clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026"
    tweet_text = (
        f"${clean_symbol} {direction} — TP{tp_num} hit (+{profit_pct:.2f}%) on {TIMEFRAME}\n\n"
        f"Entry: {fmt_price(entry)} | TP{tp_num}: {fmt_price(target_val)}\n"
        f"Real-time alerts & full logs: {tg_link}\n"
        f"#Crypto #Trading #CryptoTrading"
    )[:280]

    use_video = (tp_num >= 3) or (profit_pct >= X_VIDEO_MIN_PROFIT_PCT)

    try:
        auth = tweepy.OAuth1UserHandler(
            X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET
        )
        api_v1 = tweepy.API(auth)

        media = None
        if use_video:
            x_video_path = f"x_video_{clean_symbol}_tp{tp_num}.mp4"
            if generate_x_deal_video(win_info, video_path=x_video_path):
                media = api_v1.media_upload(
                    filename=x_video_path,
                    media_category="tweet_video",
                    chunked=True,
                )

        if media is None:
            x_chart_path = f"x_chart_{clean_symbol}_tp{tp_num}.png"
            generate_chart(win_info["df"], symbol, entry, tp1, tp2, tp3, sl, filename=x_chart_path)
            media = api_v1.media_upload(filename=x_chart_path)

        client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        resp = client.create_tweet(text=tweet_text, media_ids=[media.media_id])
        tweet_id = (resp.data or {}).get("id")
        media_kind = "voiced video" if use_video else "chart"
        print(f"Posted TP{tp_num} {media_kind} tweet for ${clean_symbol} (tweet_id={tweet_id}).")
        return True
    except Exception as e:
        print(f"X publish error for ${clean_symbol} TP{tp_num}: {_format_x_error(e)}")
        return False


def publish_digest_to_x(digest_html_text):
    if not ENABLE_X_AUTO_POST:
        return False
    if not (X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET):
        print("X API credentials not set — skipping X digest post.")
        return False

    clean_txt = strip_html_tags(digest_html_text).strip()
    tg_link = clean_url(TG_CHANNEL_URL) or "https://t.me/CryptoSignalRadar2026"
    footer = f"\n\nLive alerts & logs: {tg_link}\n#Crypto #Trading #Bitcoin"

    max_body_len = 280 - len(footer)
    if len(clean_txt) > max_body_len:
        clean_txt = clean_txt[: max_body_len - 1].rstrip() + "…"

    tweet_text = clean_txt + footer

    try:
        client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        resp = client.create_tweet(text=tweet_text)
        tweet_id = (resp.data or {}).get("id")
        print(f"Posted digest to X (tweet_id={tweet_id}).")
        return True
    except Exception as e:
        print(f"X digest publish error: {_format_x_error(e)}")
        return False


# =====================================================================
# TIKTOK ISOLATED GENERATION & PUBLISHING (STEP-BY-STEP + POINTER CHART)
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


def fit_text_to_box(draw, text, max_width, max_height, start_size=36, min_size=24, bold=False, line_spacing=16):
    for size in range(start_size, min_size - 1, -2):
        font = load_font(size, bold=bold)
        wrapped = wrap_text_lines(draw, text, font, max_width)
        bbox = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=line_spacing)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        if w <= max_width and h <= max_height:
            return font, wrapped
    font = load_font(min_size, bold=bold)
    wrapped = wrap_text_lines(draw, text, font, max_width)
    return font, wrapped


def build_demo_candles(mode="atr"):
    if mode == "trend":
        return [
            (100, 103, 99, 102, 24), (102, 105, 101, 104, 28), (104, 104, 101, 102, 20),
            (102, 107, 102, 106, 36), (106, 109, 105, 108, 42), (108, 108, 105, 106, 22),
            (106, 112, 106, 111, 52), (111, 115, 110, 114, 58), (114, 114, 111, 112, 25),
            (112, 118, 111, 117, 64), (117, 121, 116, 120, 70), (120, 120, 117, 118, 30),
            (118, 124, 118, 123, 76), (123, 127, 122, 126, 82), (126, 128, 124, 127, 68),
            (127, 131, 126, 130, 88),
        ]
    if mode == "volume":
        return [
            (108, 110, 107, 109, 22), (109, 110, 107, 108, 20), (108, 109, 106, 107, 18),
            (107, 109, 106, 108, 21), (108, 109, 107, 108, 19), (108, 110, 107, 109, 24),
            (109, 110, 108, 109, 20), (109, 110, 107, 108, 22), (108, 116, 108, 115, 95),
            (115, 119, 114, 118, 86), (118, 121, 117, 120, 72), (120, 123, 119, 122, 65),
            (122, 124, 120, 123, 54), (123, 126, 122, 125, 62), (125, 127, 123, 126, 58),
            (126, 129, 125, 128, 66),
        ]
    if mode == "risk":
        return [
            (114, 116, 112, 115, 34), (115, 117, 113, 114, 30), (114, 115, 111, 112, 32),
            (112, 114, 110, 113, 28), (113, 114, 110, 111, 35), (111, 113, 109, 112, 40),
            (112, 118, 111, 117, 78), (117, 121, 116, 120, 84), (120, 123, 119, 122, 74),
            (122, 125, 120, 124, 68), (124, 126, 122, 123, 45), (123, 127, 122, 126, 70),
            (126, 129, 125, 128, 76), (128, 130, 126, 129, 64), (129, 132, 128, 131, 72),
            (131, 133, 129, 132, 68),
        ]
    if mode == "chop":
        return [
            (112, 115, 109, 113, 28), (113, 116, 110, 111, 24), (111, 114, 108, 113, 26),
            (113, 115, 109, 110, 22), (110, 114, 108, 113, 25), (113, 116, 110, 111, 21),
            (111, 114, 108, 112, 23), (112, 115, 109, 110, 20), (110, 114, 108, 113, 24),
            (113, 115, 109, 111, 19), (111, 114, 108, 112, 22), (112, 115, 109, 110, 21),
            (110, 114, 108, 113, 25), (113, 115, 109, 111, 20), (111, 114, 108, 112, 23),
            (112, 115, 109, 113, 24),
        ]
    return [
        (106, 107.5, 105, 106.5, 24), (106.5, 108, 105.5, 107, 22), (107, 108.2, 106, 107.2, 25),
        (107.2, 108.5, 106.2, 106.8, 21), (106.8, 108, 105.8, 107.4, 23), (107.4, 108.8, 106.4, 107.8, 26),
        (107.8, 109, 106.8, 108.1, 24), (108.1, 109.2, 107, 108.4, 27), (108.4, 114, 107.5, 113, 68),
        (113, 118, 110, 116.5, 76), (116.5, 121, 112, 114, 82), (114, 122, 111, 120.5, 88),
        (120.5, 126, 116, 124, 92), (124, 128, 118, 121, 85), (121, 129, 119, 127.5, 90),
        (127.5, 131, 122, 129, 86),
    ]


def draw_dynamic_chart_panel(box, mode="atr", progress=0.5, real_chart_path=None):
    x1, y1, x2, y2 = box
    w = max(360, x2 - x1)
    h = max(300, y2 - y1)

    panel = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(panel)

    d.rounded_rectangle(
        [0, 0, w - 1, h - 1],
        radius=28,
        fill=(9, 14, 24, 255),
        outline=(56, 189, 248, 130),
        width=2,
    )

    if real_chart_path and os.path.exists(real_chart_path):
        c_img = Image.open(real_chart_path).convert("RGBA")
        pad = 12
        cw, ch = w - pad * 2, h - pad * 2
        c_img = c_img.resize((cw, ch))
        panel.paste(c_img, (pad, pad))

        scan_x = int(pad + cw * (0.15 + 0.72 * progress))
        d.line([(scan_x, pad), (scan_x, h - pad)], fill=(56, 189, 248, 190), width=3)
        px = scan_x
        py = int(pad + ch * (0.56 - 0.24 * math.sin(progress * math.pi)))
    else:
        candles = build_demo_candles(mode)
        n = len(candles)
        pad_l, pad_r, pad_t, pad_b = 28, 28, 60, 24
        price_top = pad_t
        price_bot = int(h * 0.72)
        vol_top = price_bot + 16
        vol_bot = h - pad_b

        for k in range(4):
            gy = int(price_top + (price_bot - price_top) * (k / 3))
            d.line([(pad_l, gy), (w - pad_r, gy)], fill=(28, 39, 62, 255), width=1)

        all_hi = max(c[1] for c in candles)
        all_lo = min(c[2] for c in candles)
        span = max(1e-6, all_hi - all_lo)
        max_vol = max(c[4] for c in candles)

        def p_to_y(val):
            return int(price_bot - ((val - all_lo) / span) * (price_bot - price_top))

        step_x = (w - pad_l - pad_r) / n
        candle_w = max(12, int(step_x * 0.6))
        visible_count = max(4, min(n, int(math.ceil(progress * n))))
        pts_mid = []

        for i in range(visible_count):
            op, hi, lo, cl, vol = candles[i]
            cx = int(pad_l + (i + 0.5) * step_x)
            y_hi, y_lo = p_to_y(hi), p_to_y(lo)
            y_op, y_cl = p_to_y(op), p_to_y(cl)
            is_bull = cl >= op
            col = (16, 224, 140, 255) if is_bull else (255, 78, 104, 255)

            d.line([(cx, y_hi), (cx, y_lo)], fill=col, width=4)
            top_b, bot_b = min(y_op, y_cl), max(y_op, y_cl)
            if bot_b - top_b < 5:
                bot_b = top_b + 5
            d.rounded_rectangle([cx - candle_w // 2, top_b, cx + candle_w // 2, bot_b], radius=4, fill=col)

            vh = int((vol / max_vol) * (vol_bot - vol_top))
            v_col = (16, 224, 140, 165) if is_bull else (255, 78, 104, 165)
            d.rounded_rectangle([cx - candle_w // 2, vol_bot - vh, cx + candle_w // 2, vol_bot], radius=3, fill=v_col)

            pts_mid.append((cx, (y_op + y_cl) // 2, y_hi, y_lo))

        if len(pts_mid) >= 2:
            d.line([(p[0], p[1]) for p in pts_mid], fill=(56, 189, 248, 220), width=4)

        if mode == "risk":
            sl_y = p_to_y(109.5)
            d.line([(pad_l, sl_y), (w - pad_r, sl_y)], fill=(255, 78, 104, 245), width=4)
            d.rounded_rectangle([pad_l, sl_y - 16, w - pad_r, sl_y + 16], radius=8, fill=(255, 78, 104, 35))

        last_pt = pts_mid[-1]
        px, py = last_pt[0], last_pt[1]

        tag_map = {
            "atr": "ATR • ДИНАМИКА ВОЛАТИЛЬНОСТИ",
            "trend": "1H • НАПРАВЛЕНИЕ И СТРУКТУРА",
            "volume": "ОБЪЁМ • ИМПУЛЬС В РЫНКЕ",
            "risk": "РИСК • УРОВЕНЬ ОТМЕНЫ",
            "chop": "ФЛЭТ • ФИЛЬТР ШУМА",
        }
        f_tag = load_font(22, bold=True)
        d.text((pad_l, 16), tag_map.get(mode, "РАЗБОР ГРАФИКА"), fill=(125, 211, 252, 255), font=f_tag)

    halo_r = int(24 + 8 * math.sin(progress * math.pi * 4))
    d.ellipse([px - halo_r, py - halo_r, px + halo_r, py + halo_r], fill=(56, 189, 248, 70))
    d.ellipse([px - 15, py - 15, px + 15, py + 15], fill=(56, 189, 248, 180), outline=(255, 255, 255, 255), width=3)
    d.ellipse([px - 6, py - 6, px + 6, py + 6], fill=(255, 255, 255, 255))

    return panel


def _draw_step_card(draw, box, icon_text, title_text, sub_text="", accent=(56, 189, 248), active=True):
    x1, y1, x2, y2 = box
    fill_col = (24, 33, 52) if active else (15, 20, 32)
    outline_col = accent if active else (42, 54, 78)
    draw.rounded_rectangle([x1, y1, x2, y2], radius=22, fill=fill_col, outline=outline_col, width=2)

    badge_w = 52
    bx1, by1 = x1 + 16, y1 + (y2 - y1 - 52) // 2
    draw.rounded_rectangle([bx1, by1, bx1 + badge_w, by1 + 52], radius=14, fill=accent)
    f_ico = load_font(25, bold=True)
    draw.text((bx1 + 14, by1 + 10), icon_text, fill=(10, 14, 24), font=f_ico)

    tx = bx1 + badge_w + 18
    f_title = load_font(27, bold=True)
    title_clean = sanitize_canvas_text(title_text)
    max_tw = max(120, x2 - tx - 16)
    t_wrapped = wrap_text_lines(draw, title_clean, f_title, max_tw)

    if sub_text:
        f_sub = load_font(20, bold=False)
        s_wrapped = wrap_text_lines(draw, sanitize_canvas_text(sub_text), f_sub, max_tw)
        draw.multiline_text((tx, y1 + 14), t_wrapped, fill=(248, 250, 252), font=f_title, spacing=4)
        draw.multiline_text((tx, y1 + 48), s_wrapped, fill=(168, 182, 206), font=f_sub, spacing=2)
    else:
        tb = draw.multiline_textbbox((0, 0), t_wrapped, font=f_title, spacing=4)
        ty = y1 + ((y2 - y1) - (tb[3] - tb[1])) // 2 - 2
        draw.multiline_text((tx, ty), t_wrapped, fill=(248, 250, 252), font=f_title, spacing=4)


def draw_tiktok_frame(
    width,
    height,
    step_idx,
    badge_text,
    headline,
    body_text,
    footer_text,
    chart_path=None,
    chart_mode=None,
    pointer_progress=0.5,
):
    bg_color = (8, 11, 19)
    card_color = (16, 22, 36)
    accent = (56, 189, 248)
    accent_green = (16, 224, 140)
    accent_red = (255, 78, 104)
    accent_amber = (250, 204, 21)
    border_col = (48, 64, 96)
    text_main = (248, 250, 252)
    text_sub = (188, 200, 222)

    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    left_x = 36
    right_x = width - 84
    content_w = right_x - left_x
    top_y = 84
    bottom_y = height - 180

    draw_progress_bar(draw, width, step_idx, 3, accent)

    draw.rounded_rectangle(
        [left_x, top_y, right_x, bottom_y],
        radius=34,
        fill=card_color,
        outline=border_col,
        width=2,
    )

    inner_x = left_x + 28
    inner_w = content_w - 56
    cur_y = top_y + 26

    f_badge = load_font(24, bold=True)
    badge_clean = sanitize_canvas_text(badge_text).upper()
    b_box = draw.textbbox((0, 0), badge_clean, font=f_badge)
    badge_w = (b_box[2] - b_box[0]) + 28
    draw.rounded_rectangle([inner_x, cur_y, inner_x + badge_w, cur_y + 42], radius=12, fill=(22, 46, 76))
    draw.text((inner_x + 14, cur_y + 8), badge_clean, fill=accent, font=f_badge)

    if pointer_progress >= 0.45:
        stamp_txt = "ВАЖНО" if step_idx == 0 else ("МЕТРИКИ" if step_idx == 1 else "ПРАВИЛО")
        stamp_col = accent_amber if step_idx == 0 else (accent_green if step_idx == 1 else accent_red)
        f_st = load_font(22, bold=True)
        sb = draw.textbbox((0, 0), stamp_txt, font=f_st)
        sw = (sb[2] - sb[0]) + 24
        draw.rounded_rectangle([inner_x + inner_w - sw, cur_y, inner_x + inner_w, cur_y + 42], radius=12, fill=stamp_col)
        draw.text((inner_x + inner_w - sw + 12, cur_y + 9), stamp_txt, fill=(10, 14, 24), font=f_st)

    cur_y += 58

    headline_clean = sanitize_canvas_text(headline)
    f_head, wrapped_head = fit_text_to_box(
        draw, headline_clean, max_width=inner_w, max_height=150, start_size=44, min_size=30, bold=True, line_spacing=8
    )
    draw.multiline_text((inner_x, cur_y), wrapped_head, fill=text_main, font=f_head, spacing=8)
    head_bbox = draw.multiline_textbbox((inner_x, cur_y), wrapped_head, font=f_head, spacing=8)
    cur_y = head_bbox[3] + 18

    footer_zone_y = bottom_y - 52
    avail_h = footer_zone_y - cur_y - 16

    raw_lines = [
        re.sub(r"^[-•*]\s*", "", ln).strip()
        for ln in sanitize_canvas_text(body_text).splitlines()
        if ln.strip()
    ]

    if step_idx == 2 and len(raw_lines) >= 2:
        card_gap = 14
        cards_area_h = int(avail_h * 0.58)
        c_h = max(72, min(104, (cards_area_h - card_gap * (len(raw_lines) - 1)) // len(raw_lines)))
        icons = ["1", "2", "3", "!"]
        cols = [accent, accent_green, accent_amber, accent_red]
        for idx, line in enumerate(raw_lines[:4]):
            reveal_threshold = idx / max(1, len(raw_lines)) * 0.75
            if pointer_progress < reveal_threshold:
                continue
            cy1 = cur_y + idx * (c_h + card_gap)
            _draw_step_card(
                draw,
                (inner_x, cy1, inner_x + inner_w, cy1 + c_h),
                icons[idx % len(icons)],
                line,
                accent=cols[idx % len(cols)],
                active=True,
            )
        chain_bottom = cur_y + min(len(raw_lines), 4) * (c_h + card_gap) + 8
        if footer_zone_y - chain_bottom >= 240:
            chart_panel = draw_dynamic_chart_panel(
                (inner_x, chain_bottom, inner_x + inner_w, footer_zone_y - 14),
                mode=chart_mode or "risk",
                progress=pointer_progress,
                real_chart_path=chart_path,
            )
            base_rgba = img.convert("RGBA")
            base_rgba.alpha_composite(chart_panel, (inner_x, chain_bottom))
            img = base_rgba.convert("RGB")
            draw = ImageDraw.Draw(img)
    else:
        shown_count = max(1, min(len(raw_lines), int(math.ceil(pointer_progress * (len(raw_lines) + 0.25))))) if raw_lines else 0
        if raw_lines:
            f_b = load_font(29, bold=False)
            f_b_hi = load_font(30, bold=True)
            by = cur_y
            for idx in range(shown_count):
                is_latest = (idx == shown_count - 1)
                use_f = f_b_hi if is_latest else f_b
                col = accent_amber if is_latest else text_sub
                prefix = "> " if is_latest else "• "
                wrapped_item = wrap_text_lines(draw, prefix + raw_lines[idx], use_f, inner_w)
                draw.multiline_text((inner_x, by), wrapped_item, fill=col, font=use_f, spacing=6)
                bb = draw.multiline_textbbox((inner_x, by), wrapped_item, font=use_f, spacing=6)
                by = bb[3] + 10
            cur_y = by + 12

        if footer_zone_y - cur_y >= 280:
            effective_mode = chart_mode or ("volume" if step_idx == 1 else "atr")
            chart_panel = draw_dynamic_chart_panel(
                (inner_x, cur_y, inner_x + inner_w, footer_zone_y - 14),
                mode=effective_mode,
                progress=pointer_progress,
                real_chart_path=chart_path,
            )
            base_rgba = img.convert("RGBA")
            base_rgba.alpha_composite(chart_panel, (inner_x, cur_y))
            img = base_rgba.convert("RGB")
            draw = ImageDraw.Draw(img)

    footer_clean = sanitize_canvas_text(footer_text)
    f_foot, wrapped_foot = fit_text_to_box(
        draw, footer_clean, max_width=inner_w, max_height=46, start_size=20, min_size=18, bold=False, line_spacing=4
    )
    draw.multiline_text((inner_x, footer_zone_y), wrapped_foot, fill=text_sub, font=f_foot, spacing=4)
    return img


def render_animated_slide_segment(spec, step_idx, seg_dur, fps, out_mp4, tmp_dir):
    W, H = 1080, 1920
    anim_fps = 12
    n_frames = max(14, int(round(seg_dur * anim_fps)))
    frames_dir = os.path.join(tmp_dir, f"frames_s{step_idx}")
    os.makedirs(frames_dir, exist_ok=True)

    for f_idx in range(n_frames):
        prog = f_idx / max(1, n_frames - 1)
        eased = prog * prog * (3.0 - 2.0 * prog)
        frame_img = draw_tiktok_frame(
            W, H,
            step_idx=step_idx,
            badge_text=spec["badge"],
            headline=spec["headline"],
            body_text=spec["body"],
            footer_text=spec["footer"],
            chart_path=spec.get("chart_path"),
            chart_mode=spec.get("chart_mode"),
            pointer_progress=eased,
        )
        frame_img.save(os.path.join(frames_dir, f"f_{f_idx:04d}.png"))

    cmd = [
        "ffmpeg", "-y",
        "-framerate", str(anim_fps),
        "-i", os.path.join(frames_dir, "f_%04d.png"),
        "-vf", f"fps={fps},format=yuv420p",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-t", str(seg_dur),
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.returncode == 0


def render_tiktok_video_isolated(slides_spec, video_path="tiktok_reel.mp4"):
    fps = 30
    fade_dur = 0.22
    tmp_dir = tempfile.mkdtemp(prefix="tt_reel_")

    try:
        specs = list(slides_spec[:3])
        while len(specs) < 3:
            specs.append(specs[-1])

        video_segs = []
        audio_files = []
        slide_durations = []

        for idx, spec in enumerate(specs):
            vo_text = sanitize_canvas_text(spec.get("voiceover", ""))
            raw_mp3 = os.path.join(tmp_dir, f"raw_vo_{idx + 1}.mp3")
            seg_wav = os.path.join(tmp_dir, f"seg_vo_{idx + 1}.wav")

            has_vo = bool(vo_text) and generate_voiceover_audio(
                vo_text, raw_mp3, voice=TIKTOK_TTS_VOICE, rate=TIKTOK_TTS_RATE
            )

            if has_vo:
                spoken_dur = get_media_duration(raw_mp3, default_dur=3.6)
                seg_dur = round(max(3.0, spoken_dur + 0.45), 2)
                subprocess.run(
                    [
                        "ffmpeg", "-y",
                        "-i", raw_mp3,
                        "-af", f"apad=whole_dur={seg_dur}",
                        "-ar", "44100", "-ac", "2",
                        "-t", str(seg_dur),
                        seg_wav,
                    ],
                    capture_output=True,
                    text=True,
                )
            else:
                seg_dur = 3.8
                subprocess.run(
                    [
                        "ffmpeg", "-y",
                        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                        "-t", str(seg_dur),
                        seg_wav,
                    ],
                    capture_output=True,
                    text=True,
                )

            seg_mp4 = os.path.join(tmp_dir, f"seg_v_{idx + 1}.mp4")
            if not render_animated_slide_segment(spec, idx, seg_dur, fps, seg_mp4, tmp_dir):
                print(f"TikTok slide {idx + 1} render error")
                return False

            video_segs.append(seg_mp4)
            audio_files.append(seg_wav)
            slide_durations.append(seg_dur)

        merged_audio = os.path.join(tmp_dir, "merged_vo.wav")
        a_cmd = [
            "ffmpeg", "-y",
            "-i", audio_files[0],
            "-i", audio_files[1],
            "-i", audio_files[2],
            "-filter_complex",
            f"[0:a][1:a]acrossfade=d={fade_dur}:c1=tri:c2=tri[a01];"
            f"[a01][2:a]acrossfade=d={fade_dur}:c1=tri:c2=tri[aout]",
            "-map", "[aout]",
            merged_audio,
        ]
        a_res = subprocess.run(a_cmd, capture_output=True, text=True)
        if a_res.returncode != 0:
            print(f"TikTok audio merge error: {a_res.stderr}")
            return False

        d0, d1, d2 = slide_durations
        off1 = round(d0 - fade_dur, 3)
        off2 = round(off1 + d1 - fade_dur, 3)

        v_cmd = [
            "ffmpeg", "-y",
            "-i", video_segs[0],
            "-i", video_segs[1],
            "-i", video_segs[2],
            "-i", merged_audio,
            "-filter_complex",
            f"[0:v][1:v]xfade=transition=fade:duration={fade_dur}:offset={off1}[v01];"
            f"[v01][2:v]xfade=transition=fade:duration={fade_dur}:offset={off2},format=yuv420p[v]",
            "-map", "[v]",
            "-map", "3:a",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-shortest",
            video_path,
        ]

        res = subprocess.run(v_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"TikTok ffmpeg error: {res.stderr}")
            return False
        total_dur = round(off2 + d2, 1)
        print(f"TikTok reel rendered cleanly ({total_dur}s, step-by-step + pointer chart).")
        return os.path.exists(video_path) and os.path.getsize(video_path) > 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def generate_educational_reel(
    card_item,
    video_path="tiktok_reel.mp4",
    caption_path="tiktok_caption.txt",
):
    disclaimer = "Учебный обзор рынка. Не является финансовой рекомендацией."
    slides = []
    for s in card_item["slides"]:
        slides.append({
            "badge": s["badge"],
            "headline": s["headline"],
            "body": s["body"],
            "voiceover": s["voiceover"],
            "footer": disclaimer,
            "chart_mode": s.get("chart_mode"),
        })

    if not render_tiktok_video_isolated(slides, video_path=video_path):
        return False

    short_topic = sanitize_canvas_text(card_item["topic"])[:65].rstrip(".")
    caption_text = (
        f"{short_topic}. Сохраните разбор. "
        f"#анализграфика #теханализ #рискменеджмент #криптообучение"
    )[:150]
    with open(caption_path, "w", encoding="utf-8") as f:
        f.write(caption_text)
    return True


def generate_market_structure_reel(
    symbol,
    df,
    entry,
    tp1,
    tp2,
    tp3,
    sl,
    rsi_val,
    adx_val,
    vol_ratio,
    video_path="tiktok_reel.mp4",
    caption_path="tiktok_caption.txt",
):
    clean_symbol = symbol.split("/")[0].upper()
    if clean_symbol not in MAJOR_CRYPTO_BASES:
        clean_symbol = "BTC"

    tmp_chart = "tt_structure_chart.png"
    try:
        generate_chart(df, f"{clean_symbol}/USDT:USDT", entry, tp1, tp2, tp3, sl, filename=tmp_chart)
        adx_txt = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "н/д"
        disclaimer = "Учебный разбор структуры графика. Не финансовый совет."

        slides = [
            {
                "badge": f"Разбор • {TIMEFRAME} • 1/3",
                "headline": f"{clean_symbol}: структура и волатильность",
                "body": (
                    "- Смотрим объёмы и силу движения\n"
                    "- Оцениваем темп волатильности\n"
                    "- Сверяем опорную зону на графике"
                ),
                "voiceover": (
                    f"Учебный разбор графика {clean_symbol} на пятнадцатиминутном таймфрейме. "
                    f"Смотрим на объёмы, индикаторы и структуру волатильности."
                ),
                "footer": disclaimer,
                "chart_mode": "trend",
            },
            {
                "badge": "Метрики • 2/3",
                "headline": f"{clean_symbol}: показатели и диапазон",
                "body": (
                    f"- Объём к средней: x{vol_ratio:.1f}\n"
                    f"- RSI (14): {rsi_val:.1f} | ADX (14): {adx_txt}\n"
                    f"- Опорный уровень: {fmt_price(entry)}"
                ),
                "voiceover": (
                    f"Объём составил {vol_ratio:.1f} к среднему значению, "
                    f"индекс RSI на уровне {rsi_val:.1f}, а ADX равен {adx_txt}."
                ),
                "footer": disclaimer,
                "chart_path": tmp_chart,
            },
            {
                "badge": "Риск • 3/3",
                "headline": "Зачем нужна структура и лимиты",
                "body": (
                    "Проверяем старший контекст до входа\n"
                    "Оцениваем импульс без лишней спешки\n"
                    "Заранее задаём границу отмены\n"
                    "Сохраните разбор для сверки"
                ),
                "voiceover": (
                    "Оценка контекста и заранее заданные границы риска удерживают от эмоций. "
                    "Сохраните разбор. Только образовательный обзор, не рекомендация."
                ),
                "footer": disclaimer,
                "chart_mode": "risk",
            },
        ]

        if not render_tiktok_video_isolated(slides, video_path=video_path):
            return False

        caption_text = (
            f"{clean_symbol} ({TIMEFRAME}): разбор структуры и индикаторов. Сохраните разбор. "
            f"#криптовалюты #теханализ #разборграфика #обучение"
        )[:150]
        with open(caption_path, "w", encoding="utf-8") as f:
            f.write(caption_text)
        return True
    finally:
        if os.path.exists(tmp_chart):
            os.remove(tmp_chart)


def generate_volume_spike_reel(
    symbol,
    df,
    direction,
    entry,
    tp1,
    tp2,
    tp3,
    sl,
    vol_ratio,
    rsi_val,
    adx_val,
    htf_text,
    video_path="tiktok_reel.mp4",
    caption_path="tiktok_caption.txt",
):
    clean_symbol = symbol.split("/")[0].upper()
    adx_txt = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "н/д"
    dir_ru = "рост / LONG" if direction == "LONG" else "снижение / SHORT"
    disclaimer = "Учебный разбор рыночной активности. Не финансовый совет."

    tmp_chart = "tt_vol_chart.png"
    try:
        generate_chart(df, symbol, entry, tp1, tp2, tp3, sl, filename=tmp_chart)

        slides = [
            {
                "badge": f"Объём x{vol_ratio:.1f} • {TIMEFRAME} • 1/3",
                "headline": f"#{clean_symbol}: всплеск объёма x{vol_ratio:.1f}",
                "body": (
                    f"- Активность выше среднего в {vol_ratio:.1f} раза\n"
                    f"- Направление свечи: {dir_ru}\n"
                    f"- Смотрим структуру и метрики"
                ),
                "voiceover": (
                    f"В сканере отмечен всплеск объёма по {clean_symbol} в {vol_ratio:.1f} раза "
                    f"относительно среднего на таймфрейме 15 минут. Разбираем структуру движения."
                ),
                "footer": disclaimer,
                "chart_mode": "volume",
            },
            {
                "badge": "График и метрики • 2/3",
                "headline": f"#{clean_symbol}: индикаторы на графике",
                "body": (
                    f"- RSI (14): {rsi_val:.1f} | ADX (14): {adx_txt}\n"
                    f"- Контекст: {sanitize_canvas_text(htf_text)}\n"
                    f"- Опорный уровень: {fmt_price(entry)}"
                ),
                "voiceover": (
                    f"Индекс RSI на уровне {rsi_val:.1f}, ADX равен {adx_txt}, "
                    f"опорный уровень {fmt_price(entry)}. Проверяем согласованность с общим фоном."
                ),
                "footer": disclaimer,
                "chart_path": tmp_chart,
            },
            {
                "badge": "Разбор риска • 3/3",
                "headline": "Как оценивать такие импульсы",
                "body": (
                    "Сверяем младший график с 1H\n"
                    "Смотрим реакцию цены после всплеска\n"
                    "Заранее задаём уровень отмены\n"
                    "Соблюдаем лимит риска"
                ),
                "voiceover": (
                    "Даже сильный всплеск объёма требует проверки старшего контекста и чёткой границы риска. "
                    "Сохраните разбор. Материал носит учебный характер."
                ),
                "footer": disclaimer,
                "chart_mode": "risk",
            },
        ]

        if not render_tiktok_video_isolated(slides, video_path=video_path):
            return False

        caption_text = (
            f"#{clean_symbol} объём x{vol_ratio:.1f} ({TIMEFRAME}): разбор графика и индикаторов. "
            f"#криптовалюты #теханализ #объемы #разборграфика"
        )[:150]
        with open(caption_path, "w", encoding="utf-8") as f:
            f.write(caption_text)
        return True
    finally:
        if os.path.exists(tmp_chart):
            os.remove(tmp_chart)


def publish_to_tiktok(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    if not ENABLE_TIKTOK_AUTO_POST or not TIKTOK_ACCESS_TOKEN:
        return False

    with open(caption_path, "r", encoding="utf-8") as f:
        title_text = f.read().strip()[:150]

    file_size = os.path.getsize(video_path)
    if file_size <= 0:
        return False

    headers_init = {
        "Authorization": f"Bearer {TIKTOK_ACCESS_TOKEN}",
        "Content-Type": "application/json; charset=UTF-8",
    }

    if TIKTOK_PUBLISH_MODE == "DIRECT":
        endpoint = "https://open.tiktokapis.com/v2/post/publish/video/init/"
        payload = {
            "post_info": {
                "title": title_text,
                "privacy_level": TIKTOK_PRIVACY_LEVEL,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": file_size,
                "total_chunk_count": 1,
            },
        }
    else:
        endpoint = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
        payload = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": file_size,
                "total_chunk_count": 1,
            }
        }

    try:
        init_resp = requests.post(endpoint, headers=headers_init, json=payload, timeout=30)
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
            up_resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                },
                data=f_vid,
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

    with open(caption_path, "r", encoding="utf-8") as f:
        tt_caption = f.read()

    msg_text = (
        f"🎬 <b>ЧЕРНОВИК ДЛЯ TIKTOK ГОТОВ (RU)</b>\n\n"
        f"<b>Режим:</b> {TIKTOK_PUBLISH_MODE} (озвучка RU + пошаговая графика)\n\n"
        f"<b>Описание:</b>\n<code>{tt_caption}</code>"
    )

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo"
    with open(video_path, "rb") as vid:
        r = requests.post(
            url,
            data={
                "chat_id": TIKTOK_DRAFT_CHAT_ID,
                "caption": msg_text,
                "parse_mode": "HTML",
            },
            files={"video": vid},
            timeout=45,
        )
        if not r.ok:
            print(f"TikTok draft send error: {r.status_code} {r.text}")
            return False
    print("TikTok draft dispatched.")
    return True


def _cleanup_tiktok_artifacts(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    for p in (video_path, caption_path, "tt_structure_chart.png", "tt_vol_chart.png"):
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass


def maybe_generate_tiktok_reels(symbols, candidate_signals=None):
    if not ENABLE_TIKTOK_REELS:
        return 0

    created = 0
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    already_edu = (
        os.path.exists(EDU_REEL_STATE_FILE)
        and open(EDU_REEL_STATE_FILE, encoding="utf-8").read().strip() == today_str
    )
    already_vol = (
        os.path.exists(TT_VOLUME_STATE_FILE)
        and open(TT_VOLUME_STATE_FILE, encoding="utf-8").read().strip() == today_str
    )
    already_struct = (
        os.path.exists(TT_STRUCTURE_STATE_FILE)
        and open(TT_STRUCTURE_STATE_FILE, encoding="utf-8").read().strip() == today_str
    )

    if (
        ENABLE_TIKTOK_DAILY_EDU_REEL
        and TIKTOK_RU_EDU_CARDS
        and not already_edu
        and now_utc.hour >= TIKTOK_EDU_START_HOUR_UTC
    ):
        day_idx = now_utc.timetuple().tm_yday % len(TIKTOK_RU_EDU_CARDS)
        card_item = TIKTOK_RU_EDU_CARDS[day_idx]
        try:
            if generate_educational_reel(card_item):
                with open(EDU_REEL_STATE_FILE, "w", encoding="utf-8") as f:
                    f.write(today_str)
                if not publish_to_tiktok():
                    dispatch_tiktok_draft()
                created += 1
        finally:
            _cleanup_tiktok_artifacts()

    if (
        ENABLE_TIKTOK_VOLUME_REEL
        and not already_vol
        and now_utc.hour >= TIKTOK_VOLUME_START_HOUR_UTC
    ):
        top_sig = None
        if candidate_signals:
            top_sig = max(candidate_signals, key=lambda item: float(item.get("vol_ratio") or 0))
        elif symbols:
            best_sym = None
            best_ratio = 0.0
            best_df = None
            best_last = None
            for sym in symbols[:25]:
                try:
                    ohlcv = exchange.fetch_ohlcv(sym, timeframe=TIMEFRAME, limit=70)
                    if len(ohlcv) < 35:
                        continue
                    df_c = enrich_indicators(
                        pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    )
                    row_c = df_c.iloc[-2]
                    v_ma = row_c["vol_ma20"]
                    if pd.notna(v_ma) and float(v_ma) > 0:
                        vr = float(row_c["volume"]) / float(v_ma)
                        if vr > best_ratio:
                            best_ratio = vr
                            best_sym = sym
                            best_df = df_c
                            best_last = row_c
                except Exception:
                    continue
            if best_sym and best_df is not None and best_last is not None:
                entry_v = float(best_last["close"])
                atr_v = float(best_last["atr"]) if pd.notna(best_last["atr"]) and float(best_last["atr"]) > 0 else entry_v * 0.01
                dir_v = "LONG" if float(best_last["close"]) >= float(best_last["open"]) else "SHORT"
                sl_v, tp1_v, tp2_v, tp3_v = calc_levels(entry_v, atr_v, dir_v)
                _, htf_txt_v = get_htf_trend_state(best_sym)
                top_sig = {
                    "symbol": best_sym,
                    "df": best_df,
                    "direction": dir_v,
                    "entry": entry_v,
                    "tp1": tp1_v,
                    "tp2": tp2_v,
                    "tp3": tp3_v,
                    "sl": sl_v,
                    "vol_ratio": best_ratio,
                    "rsi": float(best_last["rsi"]) if pd.notna(best_last["rsi"]) else 50.0,
                    "adx": best_last.get("adx", pd.NA),
                    "htf_text": htf_txt_v,
                }

        if top_sig is not None:
            try:
                if generate_volume_spike_reel(
                    top_sig["symbol"],
                    top_sig["df"],
                    top_sig["direction"],
                    top_sig["entry"],
                    top_sig["tp1"],
                    top_sig["tp2"],
                    top_sig["tp3"],
                    top_sig["sl"],
                    top_sig["vol_ratio"],
                    top_sig["rsi"],
                    top_sig["adx"],
                    top_sig["htf_text"],
                ):
                    with open(TT_VOLUME_STATE_FILE, "w", encoding="utf-8") as f:
                        f.write(today_str)
                    if not publish_to_tiktok():
                        dispatch_tiktok_draft()
                    created += 1
            except Exception as e:
                print(f"TikTok volume reel error: {e}")
            finally:
                _cleanup_tiktok_artifacts()

    if (
        ENABLE_TIKTOK_STRUCTURE_REEL
        and symbols
        and not already_struct
        and now_utc.hour >= TIKTOK_STRUCTURE_START_HOUR_UTC
    ):
        major_list = [s for s in symbols if s.split("/")[0] in ("BTC", "ETH", "SOL", "BNB", "XRP", "AVAX", "LINK", "SUI")]
        pool = major_list if major_list else symbols
        pick_sym = pool[now_utc.timetuple().tm_yday % len(pool)]
        try:
            ohlcv = exchange.fetch_ohlcv(pick_sym, timeframe=TIMEFRAME, limit=80)
            if len(ohlcv) >= 35:
                df = enrich_indicators(
                    pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
                )
                last = df.iloc[-2]
                entry = float(last["close"])
                atr = float(last["atr"]) if pd.notna(last["atr"]) and float(last["atr"]) > 0 else entry * 0.01
                direction = "LONG" if float(last["close"]) >= float(last["open"]) else "SHORT"
                sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
                vol_ma = (
                    float(last["vol_ma20"])
                    if pd.notna(last["vol_ma20"]) and float(last["vol_ma20"]) > 0
                    else float(last["volume"])
                )
                vol_ratio = float(last["volume"]) / max(vol_ma, 1e-9)
                rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0
                adx_val = last.get("adx", pd.NA)

                if generate_market_structure_reel(
                    pick_sym, df, entry, tp1, tp2, tp3, sl, rsi_val, adx_val, vol_ratio
                ):
                    with open(TT_STRUCTURE_STATE_FILE, "w", encoding="utf-8") as f:
                        f.write(today_str)
                    if not publish_to_tiktok():
                        dispatch_tiktok_draft()
                    created += 1
        except Exception as e:
            print(f"TikTok structure reel error: {e}")
        finally:
            _cleanup_tiktok_artifacts()

    return created


# =====================================================================
# TELEGRAM SIGNALS, REPORTS, RADAR & DIGESTS
# =====================================================================

def send_telegram_signal(
    symbol,
    direction,
    entry,
    tp1,
    tp2,
    tp3,
    sl,
    vol_ratio,
    rsi_val,
    adx_val,
    htf_text,
    binance_coins,
    bybit_coins,
    mexc_coins,
):
    clean_symbol = symbol.split("/")[0]
    emoji = "🟢" if direction == "LONG" else "🔴"

    pct_tp1 = calc_pct_change(entry, tp1)
    pct_tp2 = calc_pct_change(entry, tp2)
    pct_tp3 = calc_pct_change(entry, tp3)
    pct_sl = calc_pct_change(entry, sl)

    rr1 = calc_rr(entry, sl, tp1)
    rr2 = calc_rr(entry, sl, tp2)
    rr3 = calc_rr(entry, sl, tp3)

    adx_txt = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "n/a"

    caption = (
        f"{emoji} <b>SIGNAL: #{clean_symbol} ({direction})</b>\n"
        f"🧭 <i>{htf_text} (1H + ADX filter)</i>\n\n"
        f"📊 <b>Volume spike:</b> x{vol_ratio:.1f} vs MA20\n"
        f"📈 <b>RSI (14):</b> {rsi_val:.1f} | <b>ADX (14):</b> {adx_txt}\n\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"🎯 <b>TP1:</b> <code>{fmt_price(tp1)}</code> (<code>{pct_tp1:+.2f}%</code> | R:R 1:{rr1:.1f})\n"
        f"🎯 <b>TP2:</b> <code>{fmt_price(tp2)}</code> (<code>{pct_tp2:+.2f}%</code> | R:R 1:{rr2:.1f})\n"
        f"🎯 <b>TP3:</b> <code>{fmt_price(tp3)}</code> (<code>{pct_tp3:+.2f}%</code> | R:R 1:{rr3:.1f})\n"
        f"🛑 <b>SL:</b> <code>{fmt_price(sl)}</code> (<code>{pct_sl:+.2f}%</code>)\n\n"
        f"<i>⚠️ Not financial advice. Risk 1–2% per trade.</i>"
    )

    reply_markup = build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins)

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    with open("chart.png", "rb") as photo:
        payload = {
            "chat_id": CHANNEL_ID,
            "caption": caption,
            "parse_mode": "HTML",
        }
        if reply_markup:
            payload["reply_markup"] = json.dumps(reply_markup)
        r = requests.post(url, data=payload, files={"photo": photo}, timeout=20)
        if not r.ok:
            print(f"Signal send error {symbol}: {r.status_code} {r.text}")
            return None
        try:
            return r.json().get("result", {}).get("message_id")
        except Exception:
            return None


def post_channel_message(text, reply_to_message_id=None):
    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_to_message_id:
        msg_id = int(reply_to_message_id)
        body["reply_to_message_id"] = msg_id
        body["allow_sending_without_reply"] = True
        body["reply_parameters"] = {
            "message_id": msg_id,
            "allow_sending_without_reply": True,
        }

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    return requests.post(url, json=body, timeout=20)


def send_tp_report(symbol, direction, entry, target_price, tp_num, reply_to_message_id=None):
    clean_symbol = symbol.split("/")[0]
    if direction == "LONG":
        profit_pct = ((target_price - entry) / entry) * 100
    else:
        profit_pct = ((entry - target_price) / entry) * 100

    if tp_num == 1:
        status_line = "<b>Status:</b> TP1 hit — take partial profit and move SL to breakeven (Entry)."
        advice = "Downside risk is reduced while keeping upside toward TP2 and TP3."
    elif tp_num == 2:
        status_line = "<b>Status:</b> TP2 hit — strong momentum follow-through."
        advice = "Consider locking major profit or trailing remaining size toward TP3."
    else:
        status_line = "<b>Status:</b> Final target TP3 hit — move completed in full."
        advice = "All signal targets reached; trade closed in profit."

    text = (
        f"✅ <b>TRADE UPDATE: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 {status_line}\n"
        f"🎯 <b>TP{tp_num}:</b> <code>{fmt_price(target_price)}</code>\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"📈 <b>Move:</b> <b>+{profit_pct:.2f}%</b> (unleveraged)\n\n"
        f"<i>{advice}</i>"
    )

    r = post_channel_message(text, reply_to_message_id=reply_to_message_id)
    if not r.ok:
        print(f"TP{tp_num} report error {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_sl_report(symbol, direction, entry, sl_price, reply_to_message_id=None):
    clean_symbol = symbol.split("/")[0]
    loss_pct = abs((sl_price - entry) / entry) * 100

    text = (
        f"🛑 <b>RISK UPDATE: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 <b>Status:</b> Stopped out at SL before TP1.\n"
        f"❌ <b>SL:</b> <code>{fmt_price(sl_price)}</code>\n"
        f"💰 <b>Entry:</b> <code>{fmt_price(entry)}</code>\n"
        f"📉 <b>Adverse move:</b> <b>-{loss_pct:.2f}%</b> (unleveraged)\n\n"
        f"<i>Hard stops and 1–2% risk caps protect capital for the next setup.</i>"
    )

    r = post_channel_message(text, reply_to_message_id=reply_to_message_id)
    if not r.ok:
        print(f"SL report error {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_market_radar(radar_hits):
    if len(radar_hits) < RADAR_MIN_COINS:
        return False

    now_ts = datetime.now(timezone.utc).timestamp()
    if os.path.exists(RADAR_STATE_FILE):
        try:
            with open(RADAR_STATE_FILE, "r", encoding="utf-8") as f:
                last_ts = float(f.read().strip() or 0)
                if (now_ts - last_ts) < RADAR_COOLDOWN_HOURS * 3600:
                    return False
        except Exception:
            pass

    radar_hits.sort(key=lambda x: x["vol_ratio"], reverse=True)
    top_items = radar_hits[:6]

    lines = []
    for item in top_items:
        arrow = "🟢" if item["chg_15m"] >= 0 else "🔴"
        lines.append(
            f"{arrow} <b>#{item['sym']}</b> — vol <b>x{item['vol_ratio']:.1f}</b> "
            f"({item['chg_15m']:+.2f}% / 15m)"
        )

    text = (
        f"📡 <b>MARKET ACTIVITY RADAR ({TIMEFRAME})</b>\n\n"
        f"Volume spike (from x{RADAR_SPIKE_MULT:.1f}) across <b>{len(radar_hits)}</b> major pairs:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Watching for follow-through and clean signal triggers.</i>"
    )

    r = post_channel_message(text)
    if not r.ok:
        print(f"Radar send error: {r.status_code} {r.text}")
        return False

    try:
        with open(RADAR_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(str(now_ts))
    except Exception as e:
        print(f"Failed to save radar timestamp: {e}")

    print(f"Market radar sent for {len(radar_hits)} pairs.")
    return True


def send_quiet_educational_card(tickers):
    if not ENABLE_QUIET_CONTENT or not EDUCATIONAL_CARDS:
        return False

    now_utc = datetime.now(timezone.utc)
    if now_utc.hour % QUIET_CARD_INTERVAL_HOURS != 0:
        return False

    day_of_year = now_utc.timetuple().tm_yday
    slot_idx = (day_of_year * (24 // QUIET_CARD_INTERVAL_HOURS)) + (now_utc.hour // QUIET_CARD_INTERVAL_HOURS)
    title, body_txt, _ = EDUCATIONAL_CARDS[slot_idx % len(EDUCATIONAL_CARDS)]

    text = f"🎓 <b>BREAKDOWN</b>\n\n{title}\n\n{body_txt}"
    r = post_channel_message(text)
    return r.ok


def collect_period_tp_stats(symbols, lookback_bars=LOOKBACK_24H_BARS):
    total_signals = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0
    sl_hits = 0

    fetch_limit = max(140, lookback_bars + 45)
    htf_cache = {}

    for symbol in symbols:
        if not is_valid_crypto_perp(symbol, require_major=False):
            continue
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=fetch_limit)
            if len(ohlcv) < 35:
                continue
            df = enrich_indicators(
                pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            )

            htf_dir = None
            if REQUIRE_HTF_TREND:
                htf_dir, _ = get_htf_trend_state(symbol, cache=htf_cache)

            last_closed_idx = len(df) - 2
            start_idx = max(21, last_closed_idx - lookback_bars)

            for i in range(start_idx, last_closed_idx):
                row = df.iloc[i]
                direction = detect_signal_direction(row)
                if not direction:
                    continue

                if REQUIRE_HTF_TREND and htf_dir in ("LONG", "SHORT") and htf_dir != direction:
                    continue

                entry = float(row["close"])
                atr = float(row["atr"])
                sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
                if not has_valid_tp1_distance(entry, tp1):
                    continue

                after = df.iloc[i + 1 : len(df) - 1]
                if after.empty:
                    continue

                total_signals += 1

                if direction == "LONG":
                    sl_idx = after.index[after["low"] <= sl].tolist()
                    first_sl_pos = sl_idx[0] if sl_idx else None

                    hit1 = after.index[after["high"] >= tp1].tolist()
                    if hit1 and (first_sl_pos is None or hit1[0] < first_sl_pos):
                        tp1_hits += 1
                    elif first_sl_pos is not None:
                        sl_hits += 1

                    hit2 = after.index[after["high"] >= tp2].tolist()
                    if hit2 and (first_sl_pos is None or hit2[0] < first_sl_pos):
                        tp2_hits += 1

                    hit3 = after.index[after["high"] >= tp3].tolist()
                    if hit3 and (first_sl_pos is None or hit3[0] < first_sl_pos):
                        tp3_hits += 1
                else:
                    sl_idx = after.index[after["high"] >= sl].tolist()
                    first_sl_pos = sl_idx[0] if sl_idx else None

                    hit1 = after.index[after["low"] <= tp1].tolist()
                    if hit1 and (first_sl_pos is None or hit1[0] < first_sl_pos):
                        tp1_hits += 1
                    elif first_sl_pos is not None:
                        sl_hits += 1

                    hit2 = after.index[after["low"] <= tp2].tolist()
                    if hit2 and (first_sl_pos is None or hit2[0] < first_sl_pos):
                        tp2_hits += 1

                    hit3 = after.index[after["low"] <= tp3].tolist()
                    if hit3 and (first_sl_pos is None or hit3[0] < first_sl_pos):
                        tp3_hits += 1
        except Exception:
            continue

    return {
        "total": total_signals,
        "tp1": tp1_hits,
        "tp2": tp2_hits,
        "tp3": tp3_hits,
        "sl": sl_hits,
    }


def format_tp_line(label, hits, total):
    if total <= 0:
        return f"• <b>{label}:</b> 0.0% (0/0)"
    pct = (hits / total) * 100
    return f"• <b>{label}:</b> {pct:.1f}% ({hits}/{total})"


def send_scheduled_digests(tickers, symbols):
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        print("Manual run (workflow_dispatch): skipping scheduled digest to avoid duplicates.")
        return False, False

    now_utc = datetime.now(timezone.utc)
    is_morning = 8 <= now_utc.hour <= 10
    is_weekly = now_utc.weekday() == 6 and (18 <= now_utc.hour <= 20)
    is_evening = (now_utc.weekday() != 6) and (19 <= now_utc.hour <= 21)

    if not (is_morning or is_evening or is_weekly):
        return False, False

    date_str = now_utc.strftime("%Y-%m-%d")
    if is_weekly:
        slot_key = f"{date_str}-weekly"
    elif is_evening:
        slot_key = f"{date_str}-evening"
    else:
        slot_key = f"{date_str}-morning"

    if os.path.exists(DIGEST_STATE_FILE):
        try:
            with open(DIGEST_STATE_FILE, "r", encoding="utf-8") as f:
                if f.read().strip() == slot_key:
                    print(f"Digest already sent for slot {slot_key} (UTC {now_utc.strftime('%H:%M')}).")
                    return False, False
        except Exception:
            pass

    btc = tickers.get("BTC/USDT:USDT", {})
    eth = tickers.get("ETH/USDT:USDT", {})
    btc_price = float(btc.get("last") or 0)
    btc_chg = float(btc.get("percentage") or 0)
    eth_price = float(eth.get("last") or 0)
    eth_chg = float(eth.get("percentage") or 0)

    movers = []
    for s, d in tickers.items():
        if not is_valid_crypto_perp(s, require_major=True):
            continue
        base = s.split("/")[0].upper()
        vol = float(d.get("quoteVolume") or 0)
        if vol == 0:
            vol = float(d.get("baseVolume") or 0) * float(d.get("last") or 0)
        if vol >= MIN_24H_VOLUME and d.get("percentage") is not None:
            movers.append((base, float(d["percentage"]), vol))

    gainers_only = [m for m in movers if m[1] > 0]
    gainers_only.sort(key=lambda x: x[1], reverse=True)
    top_gainers = gainers_only[:3]

    losers_only = [m for m in movers if m[1] < 0]
    losers_only.sort(key=lambda x: x[1])
    top_losers = losers_only[:3]

    strongest = max(movers, key=lambda x: abs(x[1])) if movers else None
    highlight_txt = (
        f"⚡️ <b>Top 24h Move:</b> <b>#{strongest[0]}</b> ({strongest[1]:+.1f}%)\n\n"
        if strongest
        else ""
    )

    gainers_txt = "\n".join([f"🟢 <b>#{sym}</b>: {chg:+.1f}%" for sym, chg, _ in top_gainers]) or "—"
    losers_txt = "\n".join([f"🔴 <b>#{sym}</b>: {chg:+.1f}%" for sym, chg, _ in top_losers]) or "—"

    if is_weekly:
        stats = collect_period_tp_stats(symbols, lookback_bars=LOOKBACK_7D_BARS)
        total = stats["total"]
        tp_stats_txt = (
            f"📊 <b>7d Performance ({TIMEFRAME}, {total} setups):</b>\n"
            f"{format_tp_line('TP1 Hit', stats['tp1'], total)}\n"
            f"{format_tp_line('TP2 Hit', stats['tp2'], total)}\n"
            f"{format_tp_line('TP3 Hit', stats['tp3'], total)}\n"
            f"{format_tp_line('Stopped (SL)', stats['sl'], total)}"
        )
        header = "🗓️ <b>WEEKLY MARKET & STATS SUMMARY</b>"
    else:
        stats = collect_period_tp_stats(symbols, lookback_bars=LOOKBACK_24H_BARS)
        total = stats["total"]
        tp_stats_txt = (
            f"🎯 <b>24h Target Hit Rate ({TIMEFRAME}):</b>\n"
            f"{format_tp_line('TP1', stats['tp1'], total)}\n"
            f"{format_tp_line('TP2', stats['tp2'], total)}\n"
            f"{format_tp_line('TP3', stats['tp3'], total)}"
        )
        header = "🌆 <b>EVENING MARKET WRAP</b>" if is_evening else "☀️ <b>MORNING MARKET BRIEF</b>"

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
    x_ok = False
    if r.ok:
        x_ok = publish_digest_to_x(text)
        try:
            with open(DIGEST_STATE_FILE, "w", encoding="utf-8") as f:
                f.write(slot_key)
        except Exception as e:
            print(f"Failed to save digest marker: {e}")
    return r.ok, x_ok


def check_past_signals_tp(df, symbol, x_wins, signals_state):
    if not is_valid_crypto_perp(symbol, require_major=False):
        return 0

    reports_sent = 0
    last_closed = df.iloc[-2]
    prev_closed = df.iloc[-3] if len(df) >= 3 else None
    start_idx = max(21, len(df) - 50)

    for i in range(start_idx, len(df) - 2):
        row = df.iloc[i]
        direction = detect_signal_direction(row)
        if not direction:
            continue

        entry = float(row["close"])
        atr = float(row["atr"])
        sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
        if not has_valid_tp1_distance(entry, tp1):
            continue

        candle_ts = int(row["timestamp"])
        sig_key = f"{symbol}:{direction}:{candle_ts}"
        sig_rec = signals_state.get(sig_key, {})
        reply_msg_id = sig_rec.get("message_id")
        reported_events = set(sig_rec.get("reported", []))
        vol_ratio = float(row["volume"]) / float(row["vol_ma20"])

        sub = df.iloc[i + 1 : len(df) - 2]
        if direction == "LONG":
            sl_before = not sub.empty and (sub["low"].min() <= sl)
            hit_tp1_before = not sub.empty and (sub["high"].max() >= tp1)
            hit_tp2_before = not sub.empty and (sub["high"].max() >= tp2)
            hit_tp3_before = not sub.empty and (sub["high"].max() >= tp3)

            if sl_before:
                continue

            if last_closed["low"] <= sl and not hit_tp1_before and "sl" not in reported_events:
                prev_hit_sl = prev_closed is not None and prev_closed["low"] <= sl
                if not prev_hit_sl and send_sl_report(symbol, direction, entry, sl, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("sl")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"SL report sent: {symbol}")
                continue

            if last_closed["high"] >= tp3 and not hit_tp3_before and "tp3" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp3, 3, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2", "tp3"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((tp3 - entry) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
                        "tp_num": 3, "target_price": tp3, "profit_pct": profit_pct,
                        "vol_ratio": vol_ratio, "rsi": float(row["rsi"]), "adx": row.get("adx", pd.NA),
                    })
                    print(f"TP3 report sent: {symbol}")
            elif last_closed["high"] >= tp2 and not hit_tp2_before and "tp2" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp2, 2, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((tp2 - entry) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
                        "tp_num": 2, "target_price": tp2, "profit_pct": profit_pct,
                        "vol_ratio": vol_ratio, "rsi": float(row["rsi"]), "adx": row.get("adx", pd.NA),
                    })
                    print(f"TP2 report sent: {symbol}")
            elif last_closed["high"] >= tp1 and not hit_tp1_before and "tp1" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("tp1")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"TP1 report sent: {symbol}")
        else:
            sl_before = not sub.empty and (sub["high"].max() >= sl)
            hit_tp1_before = not sub.empty and (sub["low"].min() <= tp1)
            hit_tp2_before = not sub.empty and (sub["low"].min() <= tp2)
            hit_tp3_before = not sub.empty and (sub["low"].min() <= tp3)

            if sl_before:
                continue

            if last_closed["high"] >= sl and not hit_tp1_before and "sl" not in reported_events:
                prev_hit_sl = prev_closed is not None and prev_closed["high"] >= sl
                if not prev_hit_sl and send_sl_report(symbol, direction, entry, sl, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("sl")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"SL report sent: {symbol}")
                continue

            if last_closed["low"] <= tp3 and not hit_tp3_before and "tp3" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp3, 3, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2", "tp3"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((entry - tp3) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
                        "tp_num": 3, "target_price": tp3, "profit_pct": profit_pct,
                        "vol_ratio": vol_ratio, "rsi": float(row["rsi"]), "adx": row.get("adx", pd.NA),
                    })
                    print(f"TP3 report sent: {symbol}")
            elif last_closed["low"] <= tp2 and not hit_tp2_before and "tp2" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp2, 2, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((entry - tp2) / entry) * 100
                    x_wins.append({
                        "symbol": symbol, "df": df, "direction": direction,
                        "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
                        "tp_num": 2, "target_price": tp2, "profit_pct": profit_pct,
                        "vol_ratio": vol_ratio, "rsi": float(row["rsi"]), "adx": row.get("adx", pd.NA),
                    })
                    print(f"TP2 report sent: {symbol}")
            elif last_closed["low"] <= tp1 and not hit_tp1_before and "tp1" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("tp1")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"TP1 report sent: {symbol}")

    return reports_sent


def run_health_check(tickers, binance_coins, bybit_coins, mexc_coins, symbols):
    print("=== MANUAL RUN DIAGNOSTICS ===")

    try:
        me_resp = requests.get(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getMe", timeout=15)
        me_data = me_resp.json()
        if me_resp.ok and me_data.get("ok"):
            print(f"[OK] Telegram Bot API ready (@{me_data['result'].get('username', 'unknown')})")
        else:
            print(f"[FAIL] Telegram getMe error: {me_resp.status_code} {me_resp.text}")
    except Exception as e:
        print(f"[FAIL] Telegram API error: {e}")

    try:
        chat_resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getChat",
            json={"chat_id": CHANNEL_ID},
            timeout=15,
        )
        chat_data = chat_resp.json()
        if chat_resp.ok and chat_data.get("ok"):
            print(f"[OK] Channel access verified ({chat_data['result'].get('title') or CHANNEL_ID})")
        else:
            print(f"[FAIL] Channel access error ({CHANNEL_ID}): {chat_resp.status_code} {chat_resp.text}")
    except Exception as e:
        print(f"[FAIL] CHANNEL_ID check error: {e}")

    if X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET:
        print("[OK] X (Twitter) API credentials configured")
    else:
        print("[WARN] X (Twitter) API credentials missing")

    for name, raw in [
        ("REFERRAL_LINK (Binance)", BINANCE_REF_LINK),
        ("BYBIT_REF_LINK", BYBIT_REF_LINK),
        ("MEXC_REF_LINK", MEXC_REF_LINK),
        ("OKX_REF_LINK", OKX_REF_LINK),
        ("TG_CHANNEL_URL", TG_CHANNEL_URL),
    ]:
        cleaned = clean_url(raw)
        if cleaned:
            print(f"[OK] {name}: valid URL ({cleaned})")
        else:
            print(f"[WARN] {name}: invalid URL")

    ff_check = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
    if ff_check.returncode == 0:
        print("[OK] ffmpeg available")
    else:
        print("[WARN] ffmpeg not found")

    mode_label = "STRICT_WHITELIST" if STRICT_CRYPTO_WHITELIST else "DYNAMIC_CRYPTO_PERP"
    print(
        f"[OK] TikTok voice: {TIKTOK_TTS_VOICE} | mode: {TIKTOK_PUBLISH_MODE} | "
        f"Windows: edu >= {TIKTOK_EDU_START_HOUR_UTC}:00 UTC, "
        f"volume >= {TIKTOK_VOLUME_START_HOUR_UTC}:00 UTC, "
        f"structure >= {TIKTOK_STRUCTURE_START_HOUR_UTC}:00 UTC"
    )
    print(f"[OK] Liquid crypto pairs ({mode_label}) >= ${MIN_24H_VOLUME:,}: {len(symbols)}, min TP1: {MIN_TP1_PCT}%")
    print(f"[OK] Exchange lists — Binance: {len(binance_coins)}, Bybit: {len(bybit_coins)}, MEXC: {len(mexc_coins)}")
    print("=== END DIAGNOSTICS ===")


def analyze_market():
    markets = {}
    try:
        markets = exchange.load_markets()
    except Exception as e:
        print(f"OKX market metadata error: {e}")

    tickers = exchange.fetch_tickers()
    binance_coins = get_binance_coins()
    bybit_coins = get_bybit_coins(binance_coins)
    mexc_coins = get_mexc_coins()

    symbols = get_top_symbols(tickers, markets)
    signals_state = load_json_state(SIGNALS_STATE_FILE, {})

    try:
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            run_health_check(tickers, binance_coins, bybit_coins, mexc_coins, symbols)

        _, x_digest_sent = send_scheduled_digests(tickers, symbols)

        signals_sent = 0
        reports_sent = 0
        x_posts_sent = 1 if x_digest_sent else 0
        radar_hits = []
        candidate_signals = []
        x_wins = []
        seen_symbols = set()
        drop_stats = {}
        vol_snapshots = []

        print(f"Scanning {len(symbols)} liquid crypto pairs...")

        for symbol in symbols:
            try:
                ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=110)
                df = enrich_indicators(
                    pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
                )

                reports_sent += check_past_signals_tp(df, symbol, x_wins, signals_state)

                last = df.iloc[-2]
                vol_ma = last["vol_ma20"]
                if pd.notna(vol_ma) and float(vol_ma) > 0:
                    vol_ratio = float(last["volume"]) / float(vol_ma)
                    vol_snapshots.append((symbol.split("/")[0], vol_ratio))
                    if vol_ratio >= RADAR_SPIKE_MULT and float(last["open"]) > 0:
                        chg_15m = ((float(last["close"]) - float(last["open"])) / float(last["open"])) * 100
                        radar_hits.append({
                            "sym": symbol.split("/")[0],
                            "vol_ratio": vol_ratio,
                            "chg_15m": chg_15m,
                        })

                if symbol in seen_symbols:
                    continue

                direction = evaluate_row_filters(last, drop_stats=drop_stats)
                if not direction:
                    continue

                htf_dir, htf_text = get_htf_trend_state(symbol)
                if REQUIRE_HTF_TREND and htf_dir in ("LONG", "SHORT") and htf_dir != direction:
                    drop_stats["htf_mismatch"] = drop_stats.get("htf_mismatch", 0) + 1
                    continue

                vol_ratio = float(last["volume"]) / float(last["vol_ma20"])
                atr = float(last["atr"])
                entry = float(last["close"])
                sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
                if not has_valid_tp1_distance(entry, tp1):
                    drop_stats["small_tp1"] = drop_stats.get("small_tp1", 0) + 1
                    continue

                seen_symbols.add(symbol)
                candidate_signals.append({
                    "symbol": symbol, "df": df, "direction": direction,
                    "entry": entry, "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
                    "vol_ratio": vol_ratio, "rsi": float(last["rsi"]), "adx": last["adx"],
                    "htf_text": htf_text, "candle_ts": int(last["timestamp"]),
                })
            except Exception as e:
                print(f"Error processing {symbol}: {e}")
                continue

        if drop_stats:
            stats_str = ", ".join(f"{k}={v}" for k, v in sorted(drop_stats.items()))
            print(f"Filter drop breakdown: {stats_str}")
        if vol_snapshots:
            vol_snapshots.sort(key=lambda item: item[1], reverse=True)
            top_vol_str = ", ".join(f"{sym}:x{vr:.2f}" for sym, vr in vol_snapshots[:5])
            print(f"Top vol ratios (last closed 15m): {top_vol_str}")

        candidate_signals.sort(key=lambda item: item["vol_ratio"], reverse=True)
        for sig in candidate_signals[:MAX_SIGNALS_PER_RUN]:
            try:
                generate_chart(
                    sig["df"], sig["symbol"], sig["entry"], sig["tp1"], sig["tp2"], sig["tp3"], sig["sl"]
                )
                msg_id = send_telegram_signal(
                    sig["symbol"], sig["direction"], sig["entry"],
                    sig["tp1"], sig["tp2"], sig["tp3"], sig["sl"],
                    sig["vol_ratio"], sig["rsi"], sig["adx"], sig["htf_text"],
                    binance_coins, bybit_coins, mexc_coins,
                )
                if msg_id is not None:
                    signals_sent += 1
                    sig_key = f"{sig['symbol']}:{sig['direction']}:{sig['candle_ts']}"
                    existing = signals_state.get(sig_key, {})
                    signals_state[sig_key] = {
                        "message_id": msg_id,
                        "reported": existing.get("reported", []),
                    }
                    print(f"Signal sent: {sig['symbol']} (msg_id={msg_id})")
            except Exception as e:
                print(f"Signal send error {sig['symbol']}: {e}")

        if x_wins:
            x_wins.sort(key=lambda w: (w["tp_num"], w["profit_pct"]), reverse=True)
            best_win = x_wins[0]
            if publish_tp_win_to_x(best_win):
                x_posts_sent += 1

        reels_created = maybe_generate_tiktok_reels(symbols, candidate_signals=candidate_signals)

        radar_sent = 1 if send_market_radar(radar_hits) else 0
        quiet_sent = 0
        if signals_sent == 0 and reports_sent == 0 and radar_sent == 0:
            if send_quiet_educational_card(tickers):
                quiet_sent = 1

        print(
            f"Run summary: new signals — {signals_sent} "
            f"(candidates: {len(candidate_signals)}, cap: {MAX_SIGNALS_PER_RUN}), "
            f"TP/SL reports — {reports_sent}, X posts — {x_posts_sent}, "
            f"radars — {radar_sent}, quiet cards — {quiet_sent}, TikTok reels — {reels_created}."
        )
    finally:
        save_json_state(SIGNALS_STATE_FILE, signals_state)


if __name__ == "__main__":
    analyze_market()
