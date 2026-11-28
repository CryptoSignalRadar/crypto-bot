import json
import os
import subprocess
from datetime import datetime, timezone
from urllib.parse import urlparse
import ccxt
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests
from PIL import Image, ImageDraw, ImageFont

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
TIKTOK_DRAFT_CHAT_ID = os.environ.get("TIKTOK_DRAFT_CHAT_ID", "").strip()
TIKTOK_ACCESS_TOKEN = os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()
TIKTOK_PUBLISH_MODE = os.environ.get("TIKTOK_PUBLISH_MODE", "DRAFT").strip().upper()
BINANCE_REF_LINK = os.environ.get("REFERRAL_LINK", "https://www.binance.com")
BYBIT_REF_LINK = os.environ.get("BYBIT_REF_LINK", "https://www.bybit.com")
MEXC_REF_LINK = os.environ.get("MEXC_REF_LINK", "https://www.mexc.com")
OKX_REF_LINK = os.environ.get("OKX_REF_LINK", "https://www.okx.com")

TIMEFRAME = "15m"
HTF_TIMEFRAME = "1h"
MIN_24H_VOLUME = 20_000_000
MIN_TP1_PCT = 0.7  # Минимальный дистанс до TP1 (%), чтобы цель перекрывала комиссии и спред

# Ужесточённые фильтры для отбора ~5–8 самых сильных сетапов в сутки
VOLUME_SPIKE_MULT = 3.6
MIN_BODY_RATIO = 0.45
REQUIRE_HTF_TREND = True
REQUIRE_ADX_FILTER = True
MIN_ADX = 24.0
MAX_SIGNALS_PER_RUN = 3

# Радар активности — редкий и только при сильном всплеске
RADAR_SPIKE_MULT = 2.6
RADAR_MIN_COINS = 8
RADAR_COOLDOWN_HOURS = 4
RADAR_STATE_FILE = ".last_radar_ts.txt"

LOOKBACK_24H_BARS = 96  # 24 часа на 15m таймфрейме

# Отключаем повторяющиеся посты-заглушки в паузе, чтобы не выжигать ленту
ENABLE_QUIET_CONTENT = False
QUIET_CARD_INTERVAL_HOURS = 4

DIGEST_STATE_FILE = ".last_digest_slot.txt"
SIGNALS_STATE_FILE = ".active_signals.json"

# Белый список ликвидных крипто-пар для обзоров, сигналов и отчётов
MAJOR_CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "DOT",
    "SUI", "APT", "NEAR", "FIL", "LTC", "BCH", "ETC", "ATOM", "UNI", "AAVE",
    "ARB", "OP", "INJ", "TIA", "SEI", "RUNE", "FET", "RENDER", "WLD", "PEPE",
    "WIF", "BONK", "SHIB", "TRX", "TON", "HBAR", "ALGO", "SAND", "MANA", "CRV",
    "LDO", "MKR", "COMP", "SNX", "DYDX", "GMX", "PENDLE", "ENA", "JUP", "PYTH",
}

# Тикеры акций, индексов, сырья и спорных/низколиквидных пар — исключаем из крипто-ленты
EXCLUDED_BASES = {
    "TQQQ", "SQQQ", "SPY", "QQQ", "IWM", "DIA",
    "NVDA", "GOOGL", "GOOG", "INTC", "MRVL", "MSTR", "AAPL", "MSFT", "AMZN", "META",
    "TSLA", "AMD", "PLTR", "COIN", "HOOD", "NFLX", "BABA", "CRM", "ORCL",
    "XAU", "XAG", "GOLD", "SILVER", "WTI", "BRENT", "OIL", "NATGAS",
    "CRCL", "ANTHROPIC", "UNITREE", "LITE", "SPACEX", "OPENAI", "XAI",
    "EUR", "GBP", "JPY", "CHF", "CAD", "AUD",
    "BTW", "SNXX", "WLFI", "BZ",
}

# Настройки генерации и публикации роликов TikTok
ENABLE_TIKTOK_REELS = True
ENABLE_TIKTOK_AUTO_POST = True
REEL_MIN_PROFIT_PCT = 5.0
MAX_REELS_PER_RUN = 1

# Обучающий ролик раз в сутки, если не было ролика по сделке
ENABLE_TIKTOK_DAILY_EDU_REEL = True
TIKTOK_EDU_REEL_HOUR_UTC = 12
EDU_REEL_STATE_FILE = ".last_edu_reel_date.txt"

EDUCATIONAL_CARDS = [
    (
        "📏 <b>Зачем бот считает TP и SL через ATR, а не в фиксированных %</b>",
        "Волатильность у разных монет отличается в разы: то, что для спокойной пары является пробоем, для активного альта — обычный рыночный шум.\n\n"
        "• <b>ATR (14)</b> измеряет средний ход цены за последние свечи.\n"
        "• Стоп и цели подстраиваются под текущую динамику инструмента, а не ставятся «на глаз».",
    ),
    (
        "🧭 <b>Почему важен контекст старшего таймфрейма 1H</b>",
        "Импульс на <code>15m</code> часто отрабатывает заметно увереннее, когда совпадает с направлением старшего тренда.\n\n"
        "• Совпадение с трендом <code>1H</code> снижает риск зайти в коррекцию против основного движения.\n"
        "• Если старший график тянет в другую сторону, импульсы чаще сталкиваются с фиксацией прибыли.",
    ),
    (
        "🎯 <b>Логика целей TP1 → TP2 → TP3 и перевода в безубыток</b>",
        "Вход в рынок — лишь половина дела; результат серии сделок определяет сопровождение.\n\n"
        "• На <b>TP1</b> логично зафиксировать часть объёма и перенести <b>SL</b> в безубыток (<code>Entry</code>).\n"
        "• Это защищает депозит и позволяет спокойно сопровождать остаток к <b>TP2</b> и <b>TP3</b>.",
    ),
    (
        "🕯️ <b>Зачем нужен фильтр тела свечи, RSI и ADX</b>",
        "Резкий всплеск объёма не всегда означает здоровое продолжение движения.\n\n"
        "• Тело свечи и рабочий коридор <b>RSI (14)</b> отсекают «хвосты» и перегретые входы.\n"
        "• <b>ADX (14)</b> помогает отбирать направленное движение вместо «пилы» в узком боковике.",
    ),
    (
        "🛡️ <b>Риск на сделку 1–2% и дисциплина в «тихие» часы</b>",
        "Отсутствие сигналов в течение нескольких часов — нормальная часть работы фильтра, а не сбой.\n\n"
        "• Алгоритм пропускает слабые и шумные сетапы, чтобы не тратить риск на сомнительные входы.\n"
        "• Жёсткий <b>SL</b> и лимит риска <b>1–2%</b> позволяют пережить серию стопов без критической просадки.",
    ),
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
        print(f"Не удалось сохранить состояние {path}: {e}")


def fmt_price(val):
    """Округляет цену аккуратно в зависимости от масштаба инструмента."""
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
    """Очищает URL от пробелов и проверяет корректность схемы, хоста и порта."""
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
    """Рассчитывает SL (с запасом от шума 15m) и цели TP1, TP2, TP3 по ATR."""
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
    """Проверяет, что дистанция до TP1 не меньше MIN_TP1_PCT (с учётом комиссий и спреда)."""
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
    """Добавляет скользящую объема, RSI (14), ATR (14) и ADX (14)."""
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


def detect_signal_direction(row):
    """Определяет направление сигнала (LONG/SHORT) по объему, телу свечи, RSI и ADX."""
    vol_ma = row["vol_ma20"]
    atr = row["atr"]
    if pd.isna(vol_ma) or pd.isna(atr) or pd.isna(row["rsi"]) or vol_ma == 0:
        return None

    adx_val = row.get("adx", pd.NA)
    if REQUIRE_ADX_FILTER and pd.notna(adx_val) and float(adx_val) < MIN_ADX:
        return None

    vol_ratio = float(row["volume"]) / float(vol_ma)
    if vol_ratio < VOLUME_SPIKE_MULT:
        return None

    candle_range = float(row["high"]) - float(row["low"])
    if candle_range <= 0:
        return None
    body_ratio = abs(float(row["close"]) - float(row["open"])) / candle_range
    if body_ratio < MIN_BODY_RATIO:
        return None

    if row["close"] > row["open"] and 48 < row["rsi"] < 65:
        return "LONG"
    if row["close"] < row["open"] and 35 < row["rsi"] < 52:
        return "SHORT"
    return None


def get_htf_trend_state(symbol):
    """Возвращает ('LONG' | 'SHORT' | 'FLAT' | None) и текстовое описание по 1H EMA20/EMA50."""
    try:
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe=HTF_TIMEFRAME, limit=60)
        if len(ohlcv_1h) < 52:
            return None, "Контекст 1H: мало данных"
        df_1h = pd.DataFrame(ohlcv_1h, columns=["timestamp", "open", "high", "low", "close", "volume"])
        ema20 = df_1h["close"].ewm(span=20, adjust=False).mean().iloc[-2]
        ema50 = df_1h["close"].ewm(span=50, adjust=False).mean().iloc[-2]

        if ema20 > ema50 * 1.001:
            return "LONG", "Контекст 1H: восходящий тренд (LONG)"
        if ema20 < ema50 * 0.999:
            return "SHORT", "Контекст 1H: нисходящий тренд (SHORT)"
        return "FLAT", "Контекст 1H: боковик / флэт"
    except Exception:
        return None, "Контекст 1H: нет данных"


def is_valid_crypto_perp(symbol, market=None, require_major=False):
    """Проверяет, что пара — стандартный крипто-фьючерс USDT без акций, сырья и премаркетов."""
    if not symbol.endswith("/USDT:USDT"):
        return False
    base = symbol.split("/")[0].upper()
    if base in EXCLUDED_BASES:
        return False
    if require_major and base not in MAJOR_CRYPTO_BASES:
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
    """Загружает список крипто USDT-пар Binance."""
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
        print(f"Ошибка загрузки рынков Binance: {e}")
        return set()


def get_bybit_coins(binance_coins):
    """Загружает список крипто-фьючерсов Bybit без стоков и сырья."""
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
    """Загружает множество крипто-тикеров активных USDT-фьючерсов на MEXC."""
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
        print(f"Ошибка загрузки рынков MEXC: {e}")
        return set()


def build_compact_signal_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins):
    """Формирует максимум 2 компактные кнопки в один ряд ТОЛЬКО под торговыми сигналами."""
    row = []

    u_bybit = clean_url(BYBIT_REF_LINK)
    u_binance = clean_url(BINANCE_REF_LINK)
    u_mexc = clean_url(MEXC_REF_LINK)
    u_okx = clean_url(OKX_REF_LINK)

    if clean_symbol in bybit_coins and u_bybit:
        row.append({"text": f"🟡 {clean_symbol} на Bybit", "url": u_bybit})
    elif clean_symbol in binance_coins and u_binance:
        row.append({"text": f"⚡ {clean_symbol} на Binance", "url": u_binance})
    elif clean_symbol in mexc_coins and u_mexc:
        row.append({"text": f"🔵 {clean_symbol} на MEXC", "url": u_mexc})

    if u_okx and len(row) < 2:
        row.append({"text": "🔥 OKX -20%", "url": u_okx})
    elif u_binance and len(row) < 2 and not any("Binance" in b["text"] for b in row):
        row.append({"text": "⚡ Binance -10%", "url": u_binance})

    return {"inline_keyboard": [row]} if row else None


def get_top_symbols(tickers, markets=None):
    symbols = []
    markets = markets or {}
    for s, d in tickers.items():
        if not is_valid_crypto_perp(s, markets.get(s), require_major=True):
            continue
        vol = float(d.get("quoteVolume") or 0)
        if vol == 0:
            vol = float(d.get("baseVolume") or 0) * float(d.get("last") or 0)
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
    """Рисует аккуратную верхнюю шкалу прогресса из 3 сегментов."""
    margin_x = 60
    gap = 16
    bar_w = (width - margin_x * 2 - gap * (total_steps - 1)) // total_steps
    y1, y2 = 44, 54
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
    """Разбивает текст на строки, гарантированно помещающиеся в max_width."""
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


def render_animated_slides_to_mp4(s1, s2, s3, video_path):
    """Рендерит 3 слайда 1080x1920 с плавным зумом и переходами xfade в .mp4."""
    s1.save("reel_slide1.png")
    s2.save("reel_slide2.png")
    s3.save("reel_slide3.png")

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
        "[v0][v1]xfade=transition=fade:duration=0.4:offset=3.0[v01];"
        "[v01][v2]xfade=transition=fade:duration=0.4:offset=9.0,format=yuv420p[v]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i", "reel_slide1.png",
        "-i", "reel_slide2.png",
        "-i", "reel_slide3.png",
        "-filter_complex", filter_complex,
        "-map", "[v]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Ошибка сборки видео ffmpeg: {res.stderr}")
        return False
    return os.path.exists(video_path) and os.path.getsize(video_path) > 0


def generate_tiktok_reel(deal_info, video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    """Собирает 12-секундный динамичный вертикальный ролик 1080x1920 по сделке."""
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
    rr_val = calc_rr(entry, sl, deal_info["target_price"])

    generate_chart(deal_info["df"], deal_info["symbol"], entry, tp1, tp2, tp3, sl, filename="reel_chart.png")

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
    d1.text((132, 245), f"РАЗБОР ИМПУЛЬСА • {TIMEFRAME}", fill=accent, font=f_tag)
    d1.text((110, 325), f"#{clean_symbol} ({direction})", fill=text_main, font=f_huge)

    d1.rounded_rectangle([110, 430, 560, 535], radius=24, fill=badge_bg, outline=accent, width=2)
    d1.text((135, 445), f"+{profit_pct:.2f}%", fill=accent, font=f_huge)

    d1.text((110, 575), f"Достигнута цель TP{tp_num} (R:R 1:{rr_val:.1f})", fill=text_main, font=f_title)
    d1.text(
        (110, 690),
        "Разбираем по шагам:\n"
        "• Как отфильтровали шум\n"
        "• Где была точка входа и стоп\n"
        "• Как сопровождали движение",
        fill=text_muted,
        font=f_body,
        spacing=20,
    )
    d1.text((110, H - 295), "Не финансовый совет • Только аналитика", fill=text_muted, font=f_small)

    s2 = Image.new("RGB", (W, H), bg_color)
    d2 = ImageDraw.Draw(s2)
    draw_progress_bar(d2, W, 1, 3, accent)
    d2.text((60, 100), f"КАК ОТРАБОТАЛ #{clean_symbol} ({direction})", fill=text_main, font=f_h2)

    chart_img = Image.open("reel_chart.png").convert("RGB")
    chart_w = W - 120
    chart_h = int(chart_img.height * (chart_w / chart_img.width))
    chart_y = 170
    chart_img = chart_img.resize((chart_w, chart_h))
    d2.rounded_rectangle([54, chart_y - 6, W - 54, chart_y + chart_h + 6], radius=22, outline=border_soft, width=2)
    s2.paste(chart_img, (60, chart_y))

    box_y = chart_y + chart_h + 28
    d2.rounded_rectangle([60, box_y, W - 60, H - 140], radius=32, fill=card_color, outline=border_soft, width=2)
    adx_str = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "н/д"
    d2.text((95, box_y + 32), "Условия отбора сигнала:", fill=accent, font=f_body_b)
    d2.text(
        (95, box_y + 92),
        f"• Всплеск объема: x{vol_ratio:.1f} от среднего\n"
        f"• RSI (14): {rsi_val:.1f} | ADX (14): {adx_str}\n"
        f"• Вход (Entry): {fmt_price(entry)}\n"
        f"• Цель TP{tp_num}: {fmt_price(deal_info['target_price'])} (+{profit_pct:.2f}%)\n"
        f"• Защитный стоп (SL): {fmt_price(sl)}",
        fill=text_main,
        font=f_body,
        spacing=16,
    )

    s3 = Image.new("RGB", (W, H), bg_color)
    d3 = ImageDraw.Draw(s3)
    draw_progress_bar(d3, W, 2, 3, accent)
    d3.rounded_rectangle([60, 210, W - 60, H - 230], radius=40, fill=card_color, outline=border_soft, width=2)
    d3.rounded_rectangle([110, 270, 565, 330], radius=16, fill=badge_bg)
    d3.text((132, 284), "ПРАВИЛА СОПРОВОЖДЕНИЯ", fill=accent, font=f_tag)
    d3.text((110, 365), "Как удерживать\nсильные движения", fill=text_main, font=f_title, spacing=14)
    d3.text(
        (110, 520),
        "1. Фиксация части позиции на TP1\n"
        "2. Перевод стопа в безубыток (Entry)\n"
        "3. Сопровождение остатка к TP2 и TP3\n"
        "4. Риск на сделку не выше 1–2%",
        fill=text_main,
        font=f_body,
        spacing=22,
    )
    d3.text(
        (110, H - 345),
        "Материал носит информационный характер\nи не является финансовой рекомендацией.",
        fill=text_muted,
        font=f_small,
        spacing=10,
    )

    if not render_animated_slides_to_mp4(s1, s2, s3, video_path):
        return False

    caption_text = (
        f"Разбор сделки #{clean_symbol} ({direction}) на {TIMEFRAME}: "
        f"движение +{profit_pct:.2f}% и отработка цели TP{tp_num} (R:R 1:{rr_val:.1f}).\n"
        f"Вход по всплеску объема x{vol_ratio:.1f}, подтверждению тренда 1H и фильтру ADX.\n"
        f"Не финансовый совет. Соблюдайте риск-менеджмент.\n"
        f"#крипта #трейдинг #теханализ #{clean_symbol.lower()} #криптовалюта"
    )
    with open(caption_path, "w", encoding="utf-8") as f:
        f.write(caption_text)

    return True


def generate_educational_reel(card_title, card_body, video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    """Собирает 12-секундный обучающий ролик 1080x1920, когда за день нет ролика по сделке."""
    clean_title = strip_html_tags(card_title).strip()
    clean_body = strip_html_tags(card_body).strip()

    W, H = 1080, 1920
    bg_color = (12, 16, 26)
    card_color = (22, 29, 44)
    badge_bg = (22, 42, 68)
    accent = (56, 189, 248)
    border_soft = (46, 58, 84)
    text_main = (245, 247, 252)
    text_muted = (165, 176, 198)

    f_tag = load_font(28, bold=True)
    f_title = load_font(42, bold=True)
    f_body = load_font(32, bold=False)
    f_small = load_font(25, bold=False)

    s1 = Image.new("RGB", (W, H), bg_color)
    d1 = ImageDraw.Draw(s1)
    draw_progress_bar(d1, W, 0, 3, accent)
    d1.rounded_rectangle([60, 180, W - 60, H - 220], radius=40, fill=card_color, outline=border_soft, width=2)
    d1.rounded_rectangle([110, 240, 560, 300], radius=16, fill=badge_bg)
    d1.text((132, 255), "БАЗА ТРЕЙДИНГА • РАЗБОР", fill=accent, font=f_tag)
    wrapped_s1_title = wrap_text_lines(d1, clean_title, f_title, W - 220)
    d1.text((110, 360), wrapped_s1_title, fill=text_main, font=f_title, spacing=18)
    d1.text(
        (110, 650),
        "Короткий разбор логики алгоритма\nи управления рисками без лишней воды.",
        fill=text_muted,
        font=f_body,
        spacing=18,
    )
    d1.text((110, H - 305), "Не финансовый совет • Обучающий материал", fill=text_muted, font=f_small)

    s2 = Image.new("RGB", (W, H), bg_color)
    d2 = ImageDraw.Draw(s2)
    draw_progress_bar(d2, W, 1, 3, accent)
    d2.rounded_rectangle([60, 170, W - 60, H - 210], radius=40, fill=card_color, outline=border_soft, width=2)
    d2.rounded_rectangle([110, 230, 560, 290], radius=16, fill=badge_bg)
    d2.text((132, 244), "КЛЮЧЕВАЯ ЛОГИКА", fill=accent, font=f_tag)
    wrapped_s2_body = wrap_text_lines(d2, clean_body, f_body, W - 220)
    d2.text((110, 345), wrapped_s2_body, fill=text_main, font=f_body, spacing=20)

    s3 = Image.new("RGB", (W, H), bg_color)
    d3 = ImageDraw.Draw(s3)
    draw_progress_bar(d3, W, 2, 3, accent)
    d3.rounded_rectangle([60, 210, W - 60, H - 230], radius=40, fill=card_color, outline=border_soft, width=2)
    d3.rounded_rectangle([110, 270, 565, 330], radius=16, fill=badge_bg)
    d3.text((132, 284), "ПРАКТИЧЕСКИЙ ВЫВОД", fill=accent, font=f_tag)
    d3.text((110, 365), "Дисциплина важнее\nслучайных входов", fill=text_main, font=f_title, spacing=14)
    d3.text(
        (110, 520),
        "• Ждём подтверждение объёмом и трендом\n"
        "• Ставим стоп до входа в позицию\n"
        "• Ограничиваем риск 1–2% на сделку\n"
        "• Оцениваем результат на дистанции",
        fill=text_main,
        font=f_body,
        spacing=22,
    )
    d3.text(
        (110, H - 345),
        "Материал носит информационный характер\nи не является финансовой рекомендацией.",
        fill=text_muted,
        font=f_small,
        spacing=10,
    )

    if not render_animated_slides_to_mp4(s1, s2, s3, video_path):
        return False

    caption_text = (
        f"{clean_title}.\n"
        f"Разбираем логику фильтрации импульсов и контроля риска на дистанции.\n"
        f"Не финансовый совет.\n"
        f"#крипта #трейдинг #обучениетрейдингу #рискменеджмент #криптовалюта"
    )
    with open(caption_path, "w", encoding="utf-8") as f:
        f.write(caption_text)

    return True


def maybe_generate_daily_edu_reel():
    """Генерирует обучающий ролик раз в сутки, если не было ролика по сделке."""
    if not (ENABLE_TIKTOK_REELS and ENABLE_TIKTOK_DAILY_EDU_REEL and EDUCATIONAL_CARDS):
        return False

    now_utc = datetime.now(timezone.utc)
    if now_utc.hour != TIKTOK_EDU_REEL_HOUR_UTC or now_utc.minute >= 60:
        return False

    today_str = now_utc.strftime("%Y-%m-%d")
    if os.path.exists(EDU_REEL_STATE_FILE):
        try:
            with open(EDU_REEL_STATE_FILE, "r", encoding="utf-8") as f:
                if f.read().strip() == today_str:
                    return False
        except Exception:
            pass

    day_idx = now_utc.timetuple().tm_yday % len(EDUCATIONAL_CARDS)
    title, body_txt = EDUCATIONAL_CARDS[day_idx]
    if generate_educational_reel(title, body_txt):
        try:
            with open(EDU_REEL_STATE_FILE, "w", encoding="utf-8") as f:
                f.write(today_str)
        except Exception as e:
            print(f"Не удалось записать маркер обучающего ролика: {e}")
        return True
    return False


def publish_to_tiktok(video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    """Загружает .mp4 в TikTok через Content Posting API (режим черновика или прямой публикации)."""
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
                "privacy_level": "SELF_ONLY",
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
            print(f"Ошибка инициализации TikTok API: {init_resp.status_code} {init_resp.text}")
            return False

        upload_url = init_data.get("data", {}).get("upload_url")
        publish_id = init_data.get("data", {}).get("publish_id")
        if not upload_url:
            print(f"TikTok API не вернул upload_url: {init_data}")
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
            print(f"Ошибка загрузки видео в TikTok: {up_resp.status_code} {up_resp.text}")
            return False

        print(f"Видео отправлено в TikTok (режим: {TIKTOK_PUBLISH_MODE}, publish_id: {publish_id}).")
        return True
    except Exception as e:
        print(f"Исключение при публикации в TikTok: {e}")
        return False


def dispatch_tiktok_draft(deal_info=None, video_path="tiktok_reel.mp4", caption_path="tiktok_caption.txt"):
    """Отправляет готовый .mp4 и подпись в чат черновиков Telegram (если задан TIKTOK_DRAFT_CHAT_ID)."""
    if not TIKTOK_DRAFT_CHAT_ID:
        print("TIKTOK_DRAFT_CHAT_ID не задан — ролик сохранен локально в tiktok_reel.mp4.")
        return True

    with open(caption_path, "r", encoding="utf-8") as f:
        tt_caption = f.read()

    if deal_info:
        meta_block = (
            f"<b>Монета:</b> #{deal_info['symbol'].split('/')[0]} ({deal_info['direction']})\n"
            f"<b>Результат:</b> +{deal_info['profit_pct']:.2f}% (TP{deal_info['tp_num']})\n\n"
        )
    else:
        meta_block = "<b>Формат:</b> Ежедневный обучающий разбор\n\n"

    msg_text = (
        f"🎬 <b>ЧЕРНОВИК ДЛЯ TIKTOK ГОТОВ</b>\n\n"
        f"{meta_block}"
        f"<b>Готовый текст для описания:</b>\n<code>{tt_caption}</code>"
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
            print(f"Ошибка отправки черновика TikTok: {r.status_code} {r.text}")
            return False
    print("Черновик ролика для TikTok отправлен в TIKTOK_DRAFT_CHAT_ID.")
    return True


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

    adx_txt = f"{float(adx_val):.1f}" if pd.notna(adx_val) else "н/д"

    caption = (
        f"{emoji} <b>СИГНАЛ: #{clean_symbol} ({direction})</b>\n"
        f"🧭 <i>{htf_text} (фильтр 1H + ADX)</i>\n\n"
        f"📊 <b>Аномалия объема:</b> x{vol_ratio:.1f} от среднего\n"
        f"📈 <b>RSI (14):</b> {rsi_val:.1f} | <b>ADX (14):</b> {adx_txt}\n\n"
        f"💰 <b>Вход (Entry):</b> <code>{fmt_price(entry)}</code>\n"
        f"🎯 <b>Цель 1 (TP1):</b> <code>{fmt_price(tp1)}</code> (<code>{pct_tp1:+.2f}%</code> | R:R 1:{rr1:.1f})\n"
        f"🎯 <b>Цель 2 (TP2):</b> <code>{fmt_price(tp2)}</code> (<code>{pct_tp2:+.2f}%</code> | R:R 1:{rr2:.1f})\n"
        f"🎯 <b>Цель 3 (TP3):</b> <code>{fmt_price(tp3)}</code> (<code>{pct_tp3:+.2f}%</code> | R:R 1:{rr3:.1f})\n"
        f"🛑 <b>Стоп (SL):</b> <code>{fmt_price(sl)}</code> (<code>{pct_sl:+.2f}%</code>)\n\n"
        f"<i>⚠️ Не финансовый совет. Соблюдайте риск-менеджмент (1–2% на сделку).</i>"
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
            print(f"Ошибка отправки сигнала {symbol}: {r.status_code} {r.text}")
            return None
        try:
            return r.json().get("result", {}).get("message_id")
        except Exception:
            return None


def post_channel_message(text, reply_to_message_id=None):
    """Отправляет сообщение в канал с гарантированной привязкой (reply) к исходному сигналу при наличии ID."""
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
    """Информационный отчет о достижении цели TP с привязкой (reply) к исходному сигналу."""
    clean_symbol = symbol.split("/")[0]
    if direction == "LONG":
        profit_pct = ((target_price - entry) / entry) * 100
    else:
        profit_pct = ((entry - target_price) / entry) * 100

    if tp_num == 1:
        status_line = "<b>Статус сделки:</b> TP1 взят — зафиксируйте часть и переведите SL в БУ (Entry)."
        advice = "Риск по сделке снижен при сохранении потенциала к TP2 и TP3."
    elif tp_num == 2:
        status_line = "<b>Статус сделки:</b> Цель TP2 достигнута — импульс отработал уверенно."
        advice = "Можно зафиксировать основную часть прибыли или сопровождать остаток к TP3."
    else:
        status_line = "<b>Статус сделки:</b> Финальная цель TP3 достигнута — движение полностью отработано."
        advice = "Все цели сигнала выполнены; сделка закрыта в плюсе."

    text = (
        f"✅ <b>ОТЧЕТ ПО СИГНАЛУ: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 {status_line}\n"
        f"🎯 <b>Цель TP{tp_num}:</b> <code>{fmt_price(target_price)}</code>\n"
        f"💰 <b>Вход (Entry):</b> <code>{fmt_price(entry)}</code>\n"
        f"📈 <b>Движение:</b> <b>+{profit_pct:.2f}%</b> (без плеча)\n\n"
        f"<i>{advice}</i>"
    )

    r = post_channel_message(text, reply_to_message_id=reply_to_message_id)
    if not r.ok:
        print(f"Ошибка отправки отчета TP{tp_num} {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_sl_report(symbol, direction, entry, sl_price, reply_to_message_id=None):
    """Информационный отчет о срабатывании стопа SL с привязкой (reply) к исходному сигналу."""
    clean_symbol = symbol.split("/")[0]
    loss_pct = abs((sl_price - entry) / entry) * 100

    text = (
        f"🛑 <b>ОТЧЕТ ПО РИСКУ: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 <b>Статус сделки:</b> Закрыто по Стопу (SL) до достижения TP1.\n"
        f"❌ <b>Уровень SL:</b> <code>{fmt_price(sl_price)}</code>\n"
        f"💰 <b>Вход (Entry):</b> <code>{fmt_price(entry)}</code>\n"
        f"📉 <b>Движение против входа:</b> <b>-{loss_pct:.2f}%</b> (без плеча)\n\n"
        f"<i>Защитный стоп и лимит риска 1–2% сохраняют депозит для следующих импульсов.</i>"
    )

    r = post_channel_message(text, reply_to_message_id=reply_to_message_id)
    if not r.ok:
        print(f"Ошибка отправки отчета SL {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_market_radar(radar_hits):
    """Публикует радар активности не чаще раза в RADAR_COOLDOWN_HOURS при сильном всплеске."""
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
            f"{arrow} <b>#{item['sym']}</b> — объем <b>x{item['vol_ratio']:.1f}</b> "
            f"({item['chg_15m']:+.2f}% за 15m)"
        )

    text = (
        f"📡 <b>РАДАР АКТИВНОСТИ РЫНКА ({TIMEFRAME})</b>\n\n"
        f"Сильный всплеск объема (от x{RADAR_SPIKE_MULT:.1f}) сразу на <b>{len(radar_hits)}</b> крипто-парах:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Следим за закреплением импульсов и появлением чистых сетапов.</i>"
    )

    r = post_channel_message(text)
    if not r.ok:
        print(f"Ошибка отправки радара активности: {r.status_code} {r.text}")
        return False

    try:
        with open(RADAR_STATE_FILE, "w", encoding="utf-8") as f:
            f.write(str(now_ts))
    except Exception as e:
        print(f"Не удалось сохранить время радара: {e}")

    print(f"Отправлен радар активности по {len(radar_hits)} парам.")
    return True


def send_quiet_educational_card(tickers):
    """Опциональная карточка в паузе (по умолчанию отключена, чтобы не спамить ленту)."""
    if not ENABLE_QUIET_CONTENT or not EDUCATIONAL_CARDS:
        return False

    now_utc = datetime.now(timezone.utc)
    if now_utc.hour % QUIET_CARD_INTERVAL_HOURS != 0 or now_utc.minute >= 60:
        return False

    day_of_year = now_utc.timetuple().tm_yday
    slot_idx = (day_of_year * (24 // QUIET_CARD_INTERVAL_HOURS)) + (now_utc.hour // QUIET_CARD_INTERVAL_HOURS)
    title, body_txt = EDUCATIONAL_CARDS[slot_idx % len(EDUCATIONAL_CARDS)]

    text = f"🎓 <b>РАЗБОР</b>\n\n{title}\n\n{body_txt}"
    r = post_channel_message(text)
    return r.ok


def collect_24h_tp_stats(symbols):
    """Считает срабатывание сигналов по TP1, TP2 и TP3 за последние 24 часа (96 свечей 15m)."""
    total_signals = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0

    for symbol in symbols:
        if not is_valid_crypto_perp(symbol, require_major=True):
            continue
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=140)
            if len(ohlcv) < 35:
                continue
            df = enrich_indicators(
                pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            )

            last_closed_idx = len(df) - 2
            start_idx = max(21, last_closed_idx - LOOKBACK_24H_BARS)

            for i in range(start_idx, last_closed_idx):
                row = df.iloc[i]
                direction = detect_signal_direction(row)
                if not direction:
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
    }


def format_tp_line(label, hits, total):
    if total <= 0:
        return f"• <b>{label}:</b> 0.0% (0/0)"
    pct = (hits / total) * 100
    return f"• <b>{label}:</b> {pct:.1f}% ({hits}/{total})"


def send_scheduled_digests(tickers, symbols):
    """Отправляет утренний (07:xx UTC), вечерний (19:xx UTC) и недельный (вс 08:xx UTC) дайджесты строго 1 раз за слот."""
    now_utc = datetime.now(timezone.utc)
    is_morning = now_utc.hour == 7 and now_utc.minute < 60
    is_evening = now_utc.hour == 19 and now_utc.minute < 60
    is_weekly = now_utc.weekday() == 6 and now_utc.hour == 8 and now_utc.minute < 60

    if not (is_morning or is_evening or is_weekly):
        return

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
                    return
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

    movers.sort(key=lambda x: x[1], reverse=True)
    top_gainers = movers[:3]
    top_losers = movers[-3:][::-1]

    strongest = max(movers, key=lambda x: abs(x[1])) if movers else None
    highlight_txt = (
        f"⚡️ <b>Главный импульс за 24ч:</b> <b>#{strongest[0]}</b> ({strongest[1]:+.1f}%)\n\n"
        if strongest
        else ""
    )

    gainers_txt = "\n".join([f"🟢 <b>#{sym}</b>: +{chg:.1f}%" for sym, chg, _ in top_gainers]) or "—"
    losers_txt = "\n".join([f"🔴 <b>#{sym}</b>: {chg:.1f}%" for sym, chg, _ in top_losers]) or "—"

    stats = collect_24h_tp_stats(symbols)
    total = stats["total"]
    tp_stats_txt = (
        f"🎯 <b>Срабатывание целей за 24ч ({TIMEFRAME}):</b>\n"
        f"{format_tp_line('TP1', stats['tp1'], total)}\n"
        f"{format_tp_line('TP2', stats['tp2'], total)}\n"
        f"{format_tp_line('TP3', stats['tp3'], total)}"
    )

    if is_weekly:
        header = "🗓️ <b>НЕДЕЛЬНЫЙ ИТОГ РЫНКА И СТАТИСТИКИ</b>"
    elif is_evening:
        header = "🌆 <b>ВЕЧЕРНИЙ СРЕЗ РЫНКА</b>"
    else:
        header = "☀️ <b>УТРЕННИЙ ОБЗОР РЫНКА</b>"

    text = (
        f"{header}\n\n"
        f"₿ <b>BTC:</b> <code>${fmt_price(btc_price)}</code> ({btc_chg:+.2f}%)\n"
        f"Ξ <b>ETH:</b> <code>${fmt_price(eth_price)}</code> ({eth_chg:+.2f}%)\n\n"
        f"{highlight_txt}"
        f"🚀 <b>Топ роста за 24ч (топ-монеты):</b>\n{gainers_txt}\n\n"
        f"📉 <b>Топ падения за 24ч (топ-монеты):</b>\n{losers_txt}\n\n"
        f"{tp_stats_txt}"
    )

    r = post_channel_message(text)
    print(f"Статус сводки ({header}): {r.status_code} {r.text if not r.ok else 'OK'}")
    if r.ok:
        try:
            with open(DIGEST_STATE_FILE, "w", encoding="utf-8") as f:
                f.write(slot_key)
        except Exception as e:
            print(f"Не удалось записать маркер отчёта: {e}")


def check_past_signals_tp(df, symbol, super_deals, signals_state):
    if not is_valid_crypto_perp(symbol, require_major=True):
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
                    print(f"Отчет SL отправлен: {symbol}")
                continue

            if last_closed["high"] >= tp3 and not hit_tp3_before and "tp3" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp3, 3, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2", "tp3"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((tp3 - entry) / entry) * 100
                    if profit_pct >= REEL_MIN_PROFIT_PCT:
                        super_deals.append({
                            "symbol": symbol,
                            "df": df,
                            "direction": direction,
                            "entry": entry,
                            "tp1": tp1,
                            "tp2": tp2,
                            "tp3": tp3,
                            "sl": sl,
                            "tp_num": 3,
                            "target_price": tp3,
                            "profit_pct": profit_pct,
                            "vol_ratio": vol_ratio,
                            "rsi": float(row["rsi"]),
                            "adx": row.get("adx", pd.NA),
                        })
                    print(f"Отчет TP3 отправлен: {symbol}")
            elif last_closed["high"] >= tp2 and not hit_tp2_before and "tp2" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp2, 2, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((tp2 - entry) / entry) * 100
                    if profit_pct >= REEL_MIN_PROFIT_PCT:
                        super_deals.append({
                            "symbol": symbol,
                            "df": df,
                            "direction": direction,
                            "entry": entry,
                            "tp1": tp1,
                            "tp2": tp2,
                            "tp3": tp3,
                            "sl": sl,
                            "tp_num": 2,
                            "target_price": tp2,
                            "profit_pct": profit_pct,
                            "vol_ratio": vol_ratio,
                            "rsi": float(row["rsi"]),
                            "adx": row.get("adx", pd.NA),
                        })
                    print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["high"] >= tp1 and not hit_tp1_before and "tp1" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("tp1")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"Отчет TP1 отправлен: {symbol}")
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
                    print(f"Отчет SL отправлен: {symbol}")
                continue

            if last_closed["low"] <= tp3 and not hit_tp3_before and "tp3" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp3, 3, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2", "tp3"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((entry - tp3) / entry) * 100
                    if profit_pct >= REEL_MIN_PROFIT_PCT:
                        super_deals.append({
                            "symbol": symbol,
                            "df": df,
                            "direction": direction,
                            "entry": entry,
                            "tp1": tp1,
                            "tp2": tp2,
                            "tp3": tp3,
                            "sl": sl,
                            "tp_num": 3,
                            "target_price": tp3,
                            "profit_pct": profit_pct,
                            "vol_ratio": vol_ratio,
                            "rsi": float(row["rsi"]),
                            "adx": row.get("adx", pd.NA),
                        })
                    print(f"Отчет TP3 отправлен: {symbol}")
            elif last_closed["low"] <= tp2 and not hit_tp2_before and "tp2" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp2, 2, reply_msg_id):
                    reports_sent += 1
                    reported_events.update(["tp1", "tp2"])
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    profit_pct = ((entry - tp2) / entry) * 100
                    if profit_pct >= REEL_MIN_PROFIT_PCT:
                        super_deals.append({
                            "symbol": symbol,
                            "df": df,
                            "direction": direction,
                            "entry": entry,
                            "tp1": tp1,
                            "tp2": tp2,
                            "tp3": tp3,
                            "sl": sl,
                            "tp_num": 2,
                            "target_price": tp2,
                            "profit_pct": profit_pct,
                            "vol_ratio": vol_ratio,
                            "rsi": float(row["rsi"]),
                            "adx": row.get("adx", pd.NA),
                        })
                    print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["low"] <= tp1 and not hit_tp1_before and "tp1" not in reported_events:
                if send_tp_report(symbol, direction, entry, tp1, 1, reply_msg_id):
                    reports_sent += 1
                    reported_events.add("tp1")
                    signals_state[sig_key] = {**sig_rec, "reported": sorted(reported_events)}
                    print(f"Отчет TP1 отправлен: {symbol}")

    return reports_sent


def run_health_check(tickers, binance_coins, bybit_coins, mexc_coins, symbols):
    """Полная диагностика при ручном запуске (workflow_dispatch)."""
    print("=== ДИАГНОСТИКА ПРИ РУЧНОМ ЗАПУСКЕ ===")

    try:
        me_resp = requests.get(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getMe", timeout=15)
        me_data = me_resp.json()
        if me_resp.ok and me_data.get("ok"):
            bot_user = me_data["result"].get("username", "unknown")
            print(f"[OK] Telegram Bot API доступен (@{bot_user})")
        else:
            print(f"[FAIL] Telegram getMe вернул ошибку: {me_resp.status_code} {me_resp.text}")
    except Exception as e:
        print(f"[FAIL] Ошибка подключения к Telegram API: {e}")

    try:
        chat_resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getChat",
            json={"chat_id": CHANNEL_ID},
            timeout=15,
        )
        chat_data = chat_resp.json()
        if chat_resp.ok and chat_data.get("ok"):
            chat_title = chat_data["result"].get("title") or CHANNEL_ID
            print(f"[OK] Доступ к каналу/чату подтвержден ({chat_title})")
        else:
            print(f"[FAIL] Нет доступа к CHANNEL_ID ({CHANNEL_ID}): {chat_resp.status_code} {chat_resp.text}")
    except Exception as e:
        print(f"[FAIL] Ошибка проверки CHANNEL_ID: {e}")

    for name, raw in [
        ("REFERRAL_LINK (Binance)", BINANCE_REF_LINK),
        ("BYBIT_REF_LINK", BYBIT_REF_LINK),
        ("MEXC_REF_LINK", MEXC_REF_LINK),
        ("OKX_REF_LINK", OKX_REF_LINK),
    ]:
        cleaned = clean_url(raw)
        if cleaned:
            print(f"[OK] {name}: валидный URL ({cleaned})")
        else:
            print(f"[WARN] {name}: некорректный URL, кнопка будет пропущена")

    ff_check = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
    if ff_check.returncode == 0:
        print("[OK] ffmpeg доступен для сборки вертикальных роликов")
    else:
        print("[WARN] ffmpeg не найден — установите его в workflow для сборки .mp4")

    print(f"[OK] Крипто-пар >= ${MIN_24H_VOLUME:,}: {len(symbols)}, мин. TP1: {MIN_TP1_PCT}%")
    print(
        f"[OK] Списки крипто-монет — Binance: {len(binance_coins)}, Bybit: {len(bybit_coins)}, MEXC: {len(mexc_coins)}"
    )
    print("=== КОНЕЦ ДИАГНОСТИКИ ===")


def analyze_market():
    markets = {}
    try:
        markets = exchange.load_markets()
    except Exception as e:
        print(f"Не удалось загрузить метаданные рынков OKX: {e}")

    tickers = exchange.fetch_tickers()
    binance_coins = get_binance_coins()
    bybit_coins = get_bybit_coins(binance_coins)
    mexc_coins = get_mexc_coins()

    symbols = get_top_symbols(tickers, markets)
    signals_state = load_json_state(SIGNALS_STATE_FILE, {})

    try:
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            run_health_check(tickers, binance_coins, bybit_coins, mexc_coins, symbols)

        send_scheduled_digests(tickers, symbols)

        signals_sent = 0
        reports_sent = 0
        radar_hits = []
        candidate_signals = []
        super_deals = []
        seen_symbols = set()

        print(
            f"Сканирование {len(symbols)} крипто-пар "
            f"(Binance: {len(binance_coins)}, Bybit: {len(bybit_coins)}, MEXC: {len(mexc_coins)})..."
        )

        for symbol in symbols:
            try:
                ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=110)
                df = enrich_indicators(
                    pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
                )

                reports_sent += check_past_signals_tp(df, symbol, super_deals, signals_state)

                last = df.iloc[-2]
                vol_ma = last["vol_ma20"]
                if pd.notna(vol_ma) and vol_ma > 0:
                    vol_ratio = float(last["volume"]) / float(vol_ma)
                    if vol_ratio >= RADAR_SPIKE_MULT and float(last["open"]) > 0:
                        chg_15m = ((float(last["close"]) - float(last["open"])) / float(last["open"])) * 100
                        radar_hits.append({
                            "sym": symbol.split("/")[0],
                            "vol_ratio": vol_ratio,
                            "chg_15m": chg_15m,
                        })

                if symbol in seen_symbols:
                    continue

                direction = detect_signal_direction(last)
                if not direction:
                    continue

                htf_dir, htf_text = get_htf_trend_state(symbol)
                if REQUIRE_HTF_TREND and htf_dir in ("LONG", "SHORT") and htf_dir != direction:
                    continue

                vol_ratio = float(last["volume"]) / float(last["vol_ma20"])
                atr = float(last["atr"])
                entry = float(last["close"])
                sl, tp1, tp2, tp3 = calc_levels(entry, atr, direction)
                if not has_valid_tp1_distance(entry, tp1):
                    continue

                seen_symbols.add(symbol)
                candidate_signals.append({
                    "symbol": symbol,
                    "df": df,
                    "direction": direction,
                    "entry": entry,
                    "tp1": tp1,
                    "tp2": tp2,
                    "tp3": tp3,
                    "sl": sl,
                    "vol_ratio": vol_ratio,
                    "rsi": float(last["rsi"]),
                    "adx": last["adx"],
                    "htf_text": htf_text,
                    "candle_ts": int(last["timestamp"]),
                })
            except Exception as e:
                print(f"Ошибка при обработке {symbol}: {e}")
                continue

        candidate_signals.sort(key=lambda item: item["vol_ratio"], reverse=True)
        for sig in candidate_signals[:MAX_SIGNALS_PER_RUN]:
            try:
                generate_chart(
                    sig["df"], sig["symbol"], sig["entry"], sig["tp1"], sig["tp2"], sig["tp3"], sig["sl"]
                )
                msg_id = send_telegram_signal(
                    sig["symbol"],
                    sig["direction"],
                    sig["entry"],
                    sig["tp1"],
                    sig["tp2"],
                    sig["tp3"],
                    sig["sl"],
                    sig["vol_ratio"],
                    sig["rsi"],
                    sig["adx"],
                    sig["htf_text"],
                    binance_coins,
                    bybit_coins,
                    mexc_coins,
                )
                if msg_id is not None:
                    signals_sent += 1
                    sig_key = f"{sig['symbol']}:{sig['direction']}:{sig['candle_ts']}"
                    existing = signals_state.get(sig_key, {})
                    signals_state[sig_key] = {
                        "message_id": msg_id,
                        "reported": existing.get("reported", []),
                    }
                    print(f"Отправлен сигнал: {sig['symbol']} (msg_id={msg_id})")
            except Exception as e:
                print(f"Ошибка при отправке сигнала {sig['symbol']}: {e}")

        reels_created = 0
        if ENABLE_TIKTOK_REELS and super_deals:
            super_deals.sort(key=lambda d: (d["profit_pct"], d["tp_num"]), reverse=True)
            for deal in super_deals[:MAX_REELS_PER_RUN]:
                if generate_tiktok_reel(deal):
                    reels_created += 1
                    tiktok_ok = publish_to_tiktok()
                    if not tiktok_ok:
                        dispatch_tiktok_draft(deal)

        if reels_created == 0 and maybe_generate_daily_edu_reel():
            reels_created += 1
            tiktok_ok = publish_to_tiktok()
            if not tiktok_ok:
                dispatch_tiktok_draft(None)

        radar_sent = 1 if send_market_radar(radar_hits) else 0
        quiet_sent = 0
        if signals_sent == 0 and reports_sent == 0 and radar_sent == 0:
            if send_quiet_educational_card(tickers):
                quiet_sent = 1

        print(
            f"Итог прогона: новых сигналов — {signals_sent} "
            f"(кандидатов: {len(candidate_signals)}, лимит: {MAX_SIGNALS_PER_RUN}), "
            f"отчетов TP/SL — {reports_sent}, радаров — {radar_sent}, "
            f"карточек паузы — {quiet_sent}, роликов TikTok — {reels_created}."
        )
    finally:
        save_json_state(SIGNALS_STATE_FILE, signals_state)


if __name__ == "__main__":
    analyze_market()
