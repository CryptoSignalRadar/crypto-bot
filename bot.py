import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse
import ccxt
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
BINANCE_REF_LINK = os.environ.get("REFERRAL_LINK", "https://www.binance.com")
BYBIT_REF_LINK = os.environ.get("BYBIT_REF_LINK", "https://www.bybit.com")
MEXC_REF_LINK = os.environ.get("MEXC_REF_LINK", "https://www.mexc.com")
OKX_REF_LINK = os.environ.get("OKX_REF_LINK", "https://www.okx.com")

TIMEFRAME = "15m"
HTF_TIMEFRAME = "1h"
MIN_24H_VOLUME = 15_000_000
VOLUME_SPIKE_MULT = 3.2
MIN_BODY_RATIO = 0.40
REQUIRE_HTF_TREND = True
MAX_SIGNALS_PER_RUN = 3
RADAR_SPIKE_MULT = 2.2
RADAR_MIN_COINS = 5
LOOKBACK_24H_BARS = 96  # 24 часа на 15m таймфрейме

ENABLE_QUIET_CONTENT = True
QUIET_CARD_INTERVAL_HOURS = 4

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
        "🕯️ <b>Зачем нужен фильтр тела свечи и коридора RSI</b>",
        "Резкий всплеск объёма не всегда означает здоровое продолжение движения.\n\n"
        "• Длинные тени и слабое тело свечи часто говорят о сборе ликвидности и быстром откате.\n"
        "• Рабочий коридор <b>RSI (14)</b> помогает не запрыгивать в уже перегретый или истощённый импульс.",
    ),
    (
        "🛡️ <b>Риск на сделку 1–2% и дисциплина в «тихие» часы</b>",
        "Отсутствие сигналов в течение нескольких часов — нормальная часть работы фильтра, а не сбой.\n\n"
        "• Алгоритм пропускает слабые и шумные сетапы, чтобы не тратить риск на сомнительные входы.\n"
        "• Жёсткий <b>SL</b> и лимит риска <b>1–2%</b> позволяют пережить серию стопов без критической просадки.",
    ),
]

exchange = ccxt.okx({"options": {"defaultType": "swap"}})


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
    """Рассчитывает SL и цели TP1, TP2, TP3 по ATR (умеренный режим для лучшей доходимости)."""
    if direction == "LONG":
        sl = round(entry - (atr * 1.6), 6)
        tp1 = round(entry + (atr * 1.8), 6)
        tp2 = round(entry + (atr * 3.0), 6)
        tp3 = round(entry + (atr * 4.2), 6)
    else:
        sl = round(entry + (atr * 1.6), 6)
        tp1 = round(entry - (atr * 1.8), 6)
        tp2 = round(entry - (atr * 3.0), 6)
        tp3 = round(entry - (atr * 4.2), 6)
    return sl, tp1, tp2, tp3


def calc_pct_change(entry, target):
    if not entry:
        return 0.0
    return ((target - entry) / entry) * 100


def calc_rr(entry, sl, target):
    risk = abs(entry - sl)
    reward = abs(target - entry)
    if risk <= 0:
        return 0.0
    return reward / risk


def detect_signal_direction(row):
    """Определяет направление сигнала (LONG/SHORT) по свече, объему, телу и RSI."""
    vol_ma = row["vol_ma20"]
    atr = row["atr"]
    if pd.isna(vol_ma) or pd.isna(atr) or pd.isna(row["rsi"]) or vol_ma == 0:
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

    if row["close"] > row["open"] and 46 < row["rsi"] < 68:
        return "LONG"
    if row["close"] < row["open"] and 32 < row["rsi"] < 54:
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


def get_binance_coins():
    """Загружает список USDT-пар Binance через незаблокированное CDN-зеркало data-api.binance.vision."""
    try:
        resp = requests.get("https://data-api.binance.vision/api/v3/exchangeInfo", timeout=15)
        data = resp.json()
        return {
            s["baseAsset"]
            for s in data.get("symbols", [])
            if s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"
        }
    except Exception as e:
        print(f"Ошибка загрузки рынков Binance: {e}")
        return set()


def get_bybit_coins(binance_coins):
    """Загружает список фьючерсов Bybit через открытый агрегатор (без блокировки US IP)."""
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
                if t.get("target") == "USDT" and t.get("base")
            }
            if coins:
                return coins
    except Exception:
        pass
    return set(binance_coins)


def get_mexc_coins():
    """Загружает множество базовых тикеров активных USDT-фьючерсов на MEXC."""
    try:
        mexc = ccxt.mexc({"options": {"defaultType": "swap"}})
        markets = mexc.load_markets()
        return {
            m["base"]
            for m in markets.values()
            if m.get("quote") == "USDT" and m.get("active")
        }
    except Exception as e:
        print(f"Ошибка загрузки рынков MEXC: {e}")
        return set()


def build_trade_buttons(clean_symbol, binance_coins, bybit_coins, mexc_coins, action_word="Торговать"):
    """Формирует кнопки исключительно для тех бирж, где торгуется данная монета."""
    buttons = []

    u_binance = clean_url(BINANCE_REF_LINK)
    if clean_symbol in binance_coins and u_binance:
        buttons.append([{
            "text": f"⚡ {action_word} {clean_symbol} на Binance (-10% комиссия)",
            "url": u_binance,
        }])

    u_bybit = clean_url(BYBIT_REF_LINK)
    if clean_symbol in bybit_coins and u_bybit:
        buttons.append([{
            "text": f"🟡 {action_word} {clean_symbol} на Bybit (бонус до $500)",
            "url": u_bybit,
        }])

    u_mexc = clean_url(MEXC_REF_LINK)
    if clean_symbol in mexc_coins and u_mexc:
        buttons.append([{
            "text": f"🔵 {action_word} {clean_symbol} на MEXC (0% мейкер)",
            "url": u_mexc,
        }])

    u_okx = clean_url(OKX_REF_LINK)
    if u_okx:
        buttons.append([{
            "text": f"🔥 {action_word} {clean_symbol} на OKX (-20% комиссия)",
            "url": u_okx,
        }])

    return {"inline_keyboard": buttons} if buttons else None


def get_top_symbols(tickers):
    symbols = []
    for s, d in tickers.items():
        if s.endswith("/USDT:USDT"):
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

    caption = (
        f"{emoji} <b>СИГНАЛ: #{clean_symbol} ({direction})</b>\n"
        f"🧭 <i>{htf_text} (умеренный фильтр)</i>\n\n"
        f"📊 <b>Аномалия объема:</b> x{vol_ratio:.1f} от среднего\n"
        f"📈 <b>RSI (14):</b> {rsi_val:.1f}\n\n"
        f"💰 <b>Вход (Entry):</b> <code>{entry}</code>\n"
        f"🎯 <b>Цель 1 (TP1):</b> <code>{tp1}</code> (<code>{pct_tp1:+.2f}%</code> | R:R 1:{rr1:.1f})\n"
        f"🎯 <b>Цель 2 (TP2):</b> <code>{tp2}</code> (<code>{pct_tp2:+.2f}%</code> | R:R 1:{rr2:.1f})\n"
        f"🎯 <b>Цель 3 (TP3):</b> <code>{tp3}</code> (<code>{pct_tp3:+.2f}%</code> | R:R 1:{rr3:.1f})\n"
        f"🛑 <b>Стоп (SL):</b> <code>{sl}</code> (<code>{pct_sl:+.2f}%</code>)\n\n"
        f"<i>⚠️ Не финансовый совет. Соблюдайте риск-менеджмент (1–2% на сделку).</i>"
    )

    reply_markup = build_trade_buttons(
        clean_symbol, binance_coins, bybit_coins, mexc_coins, action_word="Торговать"
    )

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
            return False
    return True


def send_tp_report(symbol, direction, entry, target_price, tp_num, binance_coins, bybit_coins, mexc_coins):
    clean_symbol = symbol.split("/")[0]
    if direction == "LONG":
        profit_pct = ((target_price - entry) / entry) * 100
    else:
        profit_pct = ((entry - target_price) / entry) * 100

    if tp_num == 1:
        status_line = "<b>Статус сделки:</b> TP1 взят — рекомендуется зафиксировать часть и перевести SL в БУ (Entry)."
        advice = "Риск по сделке снят при сохранении потенциала к TP2 и TP3."
    else:
        status_line = f"<b>Статус сделки:</b> Цель TP{tp_num} достигнута — импульс отработал уверенно."
        advice = "Можно зафиксировать основную часть прибыли или сопровождать остаток до TP3."

    text = (
        f"✅ <b>ОТЧЕТ ПО СИГНАЛУ: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 {status_line}\n"
        f"🎯 <b>Достигнута Цель {tp_num} (TP{tp_num}):</b> <code>{target_price}</code>\n"
        f"💰 <b>Цена входа была:</b> <code>{entry}</code>\n"
        f"📈 <b>Чистое движение:</b> <b>+{profit_pct:.2f}%</b> (без учета плеча)\n\n"
        f"<i>{advice}</i>"
    )

    reply_markup = build_trade_buttons(
        clean_symbol, binance_coins, bybit_coins, mexc_coins, action_word="Открыть"
    )

    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup:
        body["reply_markup"] = reply_markup

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    r = requests.post(url, json=body, timeout=20)
    if not r.ok:
        print(f"Ошибка отправки отчета TP{tp_num} {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_sl_report(symbol, direction, entry, sl_price, binance_coins, bybit_coins, mexc_coins):
    clean_symbol = symbol.split("/")[0]
    loss_pct = abs((sl_price - entry) / entry) * 100

    text = (
        f"🛑 <b>ОТЧЕТ ПО РИСКУ: #{clean_symbol} ({direction})</b>\n\n"
        f"📌 <b>Статус сделки:</b> Закрыто по Стопу (SL) до достижения TP1.\n"
        f"❌ <b>Цена достигла Стопа (SL):</b> <code>{sl_price}</code>\n"
        f"💰 <b>Цена входа была:</b> <code>{entry}</code>\n"
        f"📉 <b>Движение против входа:</b> <b>-{loss_pct:.2f}%</b> (без учета плеча)\n\n"
        f"<i>Именно для таких сценариев нужен жесткий стоп и риск 1–2% на сделку — сохраняем депозит для следующих импульсов.</i>"
    )

    reply_markup = build_trade_buttons(
        clean_symbol, binance_coins, bybit_coins, mexc_coins, action_word="Открыть"
    )

    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup:
        body["reply_markup"] = reply_markup

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    r = requests.post(url, json=body, timeout=20)
    if not r.ok:
        print(f"Ошибка отправки отчета SL {symbol}: {r.status_code} {r.text}")
        return False
    return True


def send_market_radar(radar_hits):
    """Публикует радар рыночной активности при всплеске объема сразу на нескольких парах."""
    if len(radar_hits) < RADAR_MIN_COINS:
        return False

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
        f"Зафиксирован всплеск объема (от x{RADAR_SPIKE_MULT:.1f}) сразу на <b>{len(radar_hits)}</b> парах:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Рынок оживает — следите за закреплением импульсов и появлением четких сетапов.</i>"
    )

    reply_markup = build_referral_keyboard()
    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup:
        body["reply_markup"] = reply_markup

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    r = requests.post(url, json=body, timeout=20)
    if not r.ok:
        print(f"Ошибка отправки радара активности: {r.status_code} {r.text}")
        return False
    print(f"Отправлен радар активности по {len(radar_hits)} парам.")
    return True


def send_quiet_educational_card(tickers):
    """Публикует обучающую заметку в редкие окна, когда за прогон нет сигналов, отчетов и радара."""
    if not ENABLE_QUIET_CONTENT or not EDUCATIONAL_CARDS:
        return False

    now_utc = datetime.now(timezone.utc)
    if now_utc.hour % QUIET_CARD_INTERVAL_HOURS != 0 or now_utc.minute >= 45:
        return False

    day_of_year = now_utc.timetuple().tm_yday
    slot_idx = (day_of_year * (24 // QUIET_CARD_INTERVAL_HOURS)) + (now_utc.hour // QUIET_CARD_INTERVAL_HOURS)
    title, body_txt = EDUCATIONAL_CARDS[slot_idx % len(EDUCATIONAL_CARDS)]

    green_cnt = 0
    red_cnt = 0
    for s, d in tickers.items():
        if s.endswith("/USDT:USDT") and d.get("percentage") is not None:
            vol = float(d.get("quoteVolume") or 0)
            if vol == 0:
                vol = float(d.get("baseVolume") or 0) * float(d.get("last") or 0)
            if vol >= MIN_24H_VOLUME:
                chg = float(d["percentage"])
                if chg > 0:
                    green_cnt += 1
                elif chg < 0:
                    red_cnt += 1

    breadth_line = ""
    if (green_cnt + red_cnt) > 0:
        breadth_line = (
            f"\n\n📊 <b>Фон ликвидных пар (24ч):</b> в плюсе <b>{green_cnt}</b>, в минусе <b>{red_cnt}</b>."
        )

    text = (
        f"🎓 <b>РАЗБОР В ПАУЗЕ МЕЖДУ СИГНАЛАМИ</b>\n\n"
        f"{title}\n\n"
        f"{body_txt}"
        f"{breadth_line}\n\n"
        f"<i>Сигналов в этот прогон нет — алгоритм ждёт чистого импульса с объёмом и подтверждением.</i>"
    )

    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    r = requests.post(url, json=body, timeout=20)
    if not r.ok:
        print(f"Ошибка отправки обучающей карточки: {r.status_code} {r.text}")
        return False
    print("Отправлена обучающая карточка в паузе.")
    return True


def collect_24h_tp_stats(symbols):
    """Считает срабатывание сигналов по TP1, TP2 и TP3 за последние 24 часа (96 свечей 15m)."""
    total_signals = 0
    tp1_hits = 0
    tp2_hits = 0
    tp3_hits = 0

    for symbol in symbols:
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=130)
            if len(ohlcv) < 30:
                continue
            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df["vol_ma20"] = df["volume"].rolling(20).mean()
            df["rsi"] = ta.rsi(df["close"], length=14)
            df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)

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


def build_referral_keyboard():
    keyboard_rows = []
    for text_btn, raw_link in [
        ("⚡ Регистрация на Binance (-10% комиссия)", BINANCE_REF_LINK),
        ("🟡 Регистрация на Bybit (бонус до $500)", BYBIT_REF_LINK),
        ("🔵 Регистрация на MEXC (0% мейкер)", MEXC_REF_LINK),
        ("🔥 Регистрация на OKX (-20% комиссия)", OKX_REF_LINK),
    ]:
        valid_link = clean_url(raw_link)
        if valid_link:
            keyboard_rows.append([{"text": text_btn, "url": valid_link}])
    return {"inline_keyboard": keyboard_rows} if keyboard_rows else None


def send_scheduled_digests(tickers, symbols):
    """Отправляет утренний (07:00-07:45 UTC), вечерний (19:00-19:45 UTC) и недельный (вс 08:00-08:45 UTC) дайджесты."""
    now_utc = datetime.now(timezone.utc)
    is_morning = now_utc.hour == 7 and now_utc.minute < 45
    is_evening = now_utc.hour == 19 and now_utc.minute < 45
    is_weekly = now_utc.weekday() == 6 and now_utc.hour == 8 and now_utc.minute < 45

    if not (is_morning or is_evening or is_weekly):
        return

    btc = tickers.get("BTC/USDT:USDT", {})
    eth = tickers.get("ETH/USDT:USDT", {})
    btc_price = float(btc.get("last") or 0)
    btc_chg = float(btc.get("percentage") or 0)
    eth_price = float(eth.get("last") or 0)
    eth_chg = float(eth.get("percentage") or 0)

    movers = []
    for s, d in tickers.items():
        if s.endswith("/USDT:USDT"):
            vol = float(d.get("quoteVolume") or 0)
            if vol == 0:
                vol = float(d.get("baseVolume") or 0) * float(d.get("last") or 0)
            if vol >= MIN_24H_VOLUME and d.get("percentage") is not None:
                movers.append((s.split("/")[0], float(d["percentage"]), vol))

    movers.sort(key=lambda x: x[1], reverse=True)
    top_gainers = movers[:3]
    top_losers = movers[-3:][::-1]

    strongest = max(movers, key=lambda x: abs(x[1])) if movers else None
    highlight_txt = (
        f"⚡️ <b>Главный импульс за 24ч:</b> <b>#{strongest[0]}</b> ({strongest[1]:+.1f}%)\n\n"
        if strongest
        else ""
    )

    gainers_txt = "\n".join([f"🟢 <b>#{sym}</b>: +{chg:.1f}%" for sym, chg, _ in top_gainers])
    losers_txt = "\n".join([f"🔴 <b>#{sym}</b>: {chg:.1f}%" for sym, chg, _ in top_losers])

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
        f"₿ <b>BTC:</b> <code>${btc_price:,.1f}</code> ({btc_chg:+.2f}%)\n"
        f"Ξ <b>ETH:</b> <code>${eth_price:,.1f}</code> ({eth_chg:+.2f}%)\n\n"
        f"{highlight_txt}"
        f"🚀 <b>Топ роста за 24ч:</b>\n{gainers_txt}\n\n"
        f"📉 <b>Топ падения за 24ч:</b>\n{losers_txt}\n\n"
        f"{tp_stats_txt}\n\n"
        f"💡 <b>Торгуйте на выгодных условиях и не переплачивайте биржам!</b>\n"
        f"Регистрируйтесь по нашим партнерским ссылкам ниже, чтобы забрать:\n"
        f"• <b>Пожизненную скидку на комиссии до 20%</b> и <b>0% на мейкер-ордера</b> — на дистанции это сохраняет до четверти вашего депозита.\n"
        f"• <b>Приветственные бонусы до $500</b> для новых аккаунтов на стартовый депозит.\n"
        f"• <b>Мгновенный доступ ко всем монетам из сигналов</b> — от ликвидных топов до редких альткоинов и токенизированных акций.\n\n"
        f"👇 <i>Выберите удобную площадку и подготовьте аккаунт до выхода следующего импульса:</i>"
    )

    body = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
    }
    reply_markup = build_referral_keyboard()
    if reply_markup:
        body["reply_markup"] = reply_markup

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    r = requests.post(url, json=body, timeout=20)
    print(f"Статус сводки ({header}): {r.status_code} {r.text if not r.ok else 'OK'}")


def check_past_signals_tp(df, symbol, binance_coins, bybit_coins, mexc_coins):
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
        sl, tp1, tp2, _ = calc_levels(entry, atr, direction)

        sub = df.iloc[i + 1 : len(df) - 2]
        if direction == "LONG":
            sl_before = not sub.empty and (sub["low"].min() <= sl)
            hit_tp1_before = not sub.empty and (sub["high"].max() >= tp1)
            hit_tp2_before = not sub.empty and (sub["high"].max() >= tp2)

            if sl_before:
                continue

            if last_closed["low"] <= sl and not hit_tp1_before:
                prev_hit_sl = prev_closed is not None and prev_closed["low"] <= sl
                if not prev_hit_sl and send_sl_report(
                    symbol, direction, entry, sl, binance_coins, bybit_coins, mexc_coins
                ):
                    reports_sent += 1
                    print(f"Отчет SL отправлен: {symbol}")
                continue

            if last_closed["high"] >= tp2 and not hit_tp2_before:
                if send_tp_report(symbol, direction, entry, tp2, 2, binance_coins, bybit_coins, mexc_coins):
                    reports_sent += 1
                    print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["high"] >= tp1 and not hit_tp1_before:
                if send_tp_report(symbol, direction, entry, tp1, 1, binance_coins, bybit_coins, mexc_coins):
                    reports_sent += 1
                    print(f"Отчет TP1 отправлен: {symbol}")
        else:
            sl_before = not sub.empty and (sub["high"].max() >= sl)
            hit_tp1_before = not sub.empty and (sub["low"].min() <= tp1)
            hit_tp2_before = not sub.empty and (sub["low"].min() <= tp2)

            if sl_before:
                continue

            if last_closed["high"] >= sl and not hit_tp1_before:
                prev_hit_sl = prev_closed is not None and prev_closed["high"] >= sl
                if not prev_hit_sl and send_sl_report(
                    symbol, direction, entry, sl, binance_coins, bybit_coins, mexc_coins
                ):
                    reports_sent += 1
                    print(f"Отчет SL отправлен: {symbol}")
                continue

            if last_closed["low"] <= tp2 and not hit_tp2_before:
                if send_tp_report(symbol, direction, entry, tp2, 2, binance_coins, bybit_coins, mexc_coins):
                    reports_sent += 1
                    print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["low"] <= tp1 and not hit_tp1_before:
                if send_tp_report(symbol, direction, entry, tp1, 1, binance_coins, bybit_coins, mexc_coins):
                    reports_sent += 1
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

    print(
        f"[OK] Тикеров OKX: {len(tickers)}, ликвидных пар >= ${MIN_24H_VOLUME:,}: {len(symbols)}"
    )
    print(
        f"[OK] Списки монет — Binance: {len(binance_coins)}, Bybit: {len(bybit_coins)}, MEXC: {len(mexc_coins)}"
    )

    sample_sym = "BTC/USDT:USDT" if "BTC/USDT:USDT" in symbols else (symbols[0] if symbols else None)
    if sample_sym:
        try:
            sample_ohlcv = exchange.fetch_ohlcv(sample_sym, timeframe=TIMEFRAME, limit=50)
            df_test = pd.DataFrame(sample_ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_test["vol_ma20"] = df_test["volume"].rolling(20).mean()
            df_test["rsi"] = ta.rsi(df_test["close"], length=14)
            df_test["atr"] = ta.atr(df_test["high"], df_test["low"], df_test["close"], length=14)
            last_p = float(df_test["close"].iloc[-2])
            last_atr = float(df_test["atr"].iloc[-2]) if pd.notna(df_test["atr"].iloc[-2]) else last_p * 0.01
            sl_t, tp1_t, tp2_t, tp3_t = calc_levels(last_p, last_atr, "LONG")
            generate_chart(df_test, sample_sym, last_p, tp1_t, tp2_t, tp3_t, sl_t, filename="health_chart.png")
            chart_ok = os.path.exists("health_chart.png") and os.path.getsize("health_chart.png") > 0
            print(f"[OK] Свечи/индикаторы ({sample_sym}) и рендер графика: {'OK' if chart_ok else 'FAIL'}")
        except Exception as e:
            print(f"[FAIL] Ошибка проверки графика/индикаторов: {e}")

    print("=== КОНЕЦ ДИАГНОСТИКИ ===")


def analyze_market():
    tickers = exchange.fetch_tickers()
    binance_coins = get_binance_coins()
    bybit_coins = get_bybit_coins(binance_coins)
    mexc_coins = get_mexc_coins()

    symbols = get_top_symbols(tickers)

    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        run_health_check(tickers, binance_coins, bybit_coins, mexc_coins, symbols)

    send_scheduled_digests(tickers, symbols)

    signals_sent = 0
    reports_sent = 0
    radar_hits = []
    candidate_signals = []
    seen_symbols = set()

    print(
        f"Сканирование {len(symbols)} монет "
        f"(Binance: {len(binance_coins)}, Bybit: {len(bybit_coins)}, MEXC: {len(mexc_coins)})..."
    )

    for symbol in symbols:
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=100)
            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])

            df["vol_ma20"] = df["volume"].rolling(20).mean()
            df["rsi"] = ta.rsi(df["close"], length=14)
            df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)

            reports_sent += check_past_signals_tp(df, symbol, binance_coins, bybit_coins, mexc_coins)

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
                "htf_text": htf_text,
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
            if send_telegram_signal(
                sig["symbol"],
                sig["direction"],
                sig["entry"],
                sig["tp1"],
                sig["tp2"],
                sig["tp3"],
                sig["sl"],
                sig["vol_ratio"],
                sig["rsi"],
                sig["htf_text"],
                binance_coins,
                bybit_coins,
                mexc_coins,
            ):
                signals_sent += 1
                print(f"Отправлен сигнал: {sig['symbol']}")
        except Exception as e:
            print(f"Ошибка при отправке сигнала {sig['symbol']}: {e}")

    radar_sent = 1 if send_market_radar(radar_hits) else 0
    quiet_sent = 0
    if signals_sent == 0 and reports_sent == 0 and radar_sent == 0:
        if send_quiet_educational_card(tickers):
            quiet_sent = 1

    print(
        f"Итог прогона: новых сигналов — {signals_sent} "
        f"(кандидатов: {len(candidate_signals)}, лимит: {MAX_SIGNALS_PER_RUN}), "
        f"отчетов TP/SL — {reports_sent}, радаров — {radar_sent}, карточек паузы — {quiet_sent}."
    )


if __name__ == "__main__":
    analyze_market()
