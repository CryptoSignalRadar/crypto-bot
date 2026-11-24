import json
import os
from datetime import datetime, timezone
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
MIN_24H_VOLUME = 15_000_000
VOLUME_SPIKE_MULT = 3.0

exchange = ccxt.okx({"options": {"defaultType": "swap"}})


def get_binance_coins():
    """Загружает список USDT-пары Binance через незаблокированное CDN-зеркало data-api.binance.vision."""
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


def get_bybit_coins():
    """Загружает список USDT-фьючерсов Bybit через глобальные зеркала, доступные из US IP."""
    endpoints = [
        "https://api.bybit.nl/v5/market/instruments-info",
        "https://api.bybit-global.com/v5/market/instruments-info",
        "https://api.bybit.com/v5/market/instruments-info",
    ]
    headers = {"User-Agent": "Mozilla/5.0"}
    for url in endpoints:
        try:
            resp = requests.get(
                url,
                params={"category": "linear", "limit": 1000},
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200 and resp.text.strip().startswith("{"):
                data = resp.json()
                coins = {
                    item["baseCoin"]
                    for item in data.get("result", {}).get("list", [])
                    if item.get("quoteCoin") == "USDT" and item.get("status") == "Trading"
                }
                if coins:
                    return coins
        except Exception:
            continue
    print("Не удалось загрузить рынки Bybit ни с одного зеркала")
    return set()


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

    if clean_symbol in binance_coins:
        buttons.append([{
            "text": f"⚡ {action_word} {clean_symbol} на Binance (-10% комиссия)",
            "url": BINANCE_REF_LINK,
        }])

    if clean_symbol in bybit_coins:
        buttons.append([{
            "text": f"🟡 {action_word} {clean_symbol} на Bybit (бонус до $500)",
            "url": BYBIT_REF_LINK,
        }])

    if clean_symbol in mexc_coins:
        buttons.append([{
            "text": f"🔵 {action_word} {clean_symbol} на MEXC (0% мейкер)",
            "url": MEXC_REF_LINK,
        }])

    # OKX — источник сигнала, поэтому кнопка доступна всегда
    buttons.append([{
        "text": f"🔥 {action_word} {clean_symbol} на OKX (-20% комиссия)",
        "url": OKX_REF_LINK,
    }])

    return {"inline_keyboard": buttons}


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


def generate_chart(df, symbol, entry, tp, sl, filename="chart.png"):
    plot_df = df.tail(45).copy()
    plot_df.index = pd.to_datetime(plot_df["timestamp"], unit="ms")
    hlines = dict(
        hlines=[entry, tp, sl],
        colors=["#2962FF", "#00C853", "#FF1744"],
        linestyle="--",
        linewidths=1.2,
    )
    mpf.plot(
        plot_df,
        type="candle",
        volume=True,
        style="charles",
        title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})",
        hlines=hlines,
        savefig=dict(fname=filename, dpi=150, bbox_inches="tight"),
    )


def send_telegram_signal(
    symbol, direction, entry, tp1, tp2, sl, vol_ratio, rsi_val, binance_coins, bybit_coins, mexc_coins
):
    clean_symbol = symbol.split("/")[0]
    emoji = "🟢" if direction == "LONG" else "🔴"

    caption = (
        f"{emoji} <b>СИГНАЛ: #{clean_symbol} ({direction})</b>\n\n"
        f"📊 <b>Аномалия объема:</b> x{vol_ratio:.1f} от среднего\n"
        f"📈 <b>RSI (14):</b> {rsi_val:.1f}\n\n"
        f"💰 <b>Вход (Entry):</b> <code>{entry}</code>\n"
        f"🎯 <b>Цель 1 (TP1):</b> <code>{tp1}</code>\n"
        f"🎯 <b>Цель 2 (TP2):</b> <code>{tp2}</code>\n"
        f"🛑 <b>Стоп (SL):</b> <code>{sl}</code>\n\n"
        f"<i>⚠️ Соблюдайте риск-менеджмент (1–2% на сделку).</i>"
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
            "reply_markup": json.dumps(reply_markup),
        }
        requests.post(url, data=payload, files={"photo": photo})


def send_tp_report(symbol, direction, entry, target_price, tp_num, binance_coins, bybit_coins, mexc_coins):
    clean_symbol = symbol.split("/")[0]
    if direction == "LONG":
        profit_pct = ((target_price - entry) / entry) * 100
    else:
        profit_pct = ((entry - target_price) / entry) * 100

    text = (
        f"✅ <b>ОТЧЕТ ПО СИГНАЛУ: #{clean_symbol} ({direction})</b>\n\n"
        f"🎯 <b>Достигнута Цель {tp_num} (TP{tp_num}):</b> <code>{target_price}</code>\n"
        f"💰 <b>Цена входа была:</b> <code>{entry}</code>\n"
        f"📈 <b>Чистое движение:</b> <b>+{profit_pct:.2f}%</b> (без учета плеча)\n\n"
        f"<i>Поздравляем всех, кто заходил в сделку! Часть позиции можно фиксировать, стоп — в безубыток.</i>"
    )

    reply_markup = build_trade_buttons(
        clean_symbol, binance_coins, bybit_coins, mexc_coins, action_word="Открыть"
    )

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": reply_markup
    })


def send_morning_digest(tickers):
    now_utc = datetime.now(timezone.utc)
    # 07:00 - 07:14 UTC = 09:00 по Киеву / 10:00 по МСК (1 раз в сутки)
    if not (now_utc.hour == 7 and now_utc.minute < 15):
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
                movers.append((s.split("/")[0], float(d["percentage"])))

    movers.sort(key=lambda x: x[1], reverse=True)
    top_gainers = movers[:3]
    top_losers = movers[-3:][::-1]

    gainers_txt = "\n".join([f"🟢 <b>#{sym}</b>: +{chg:.1f}%" for sym, chg in top_gainers])
    losers_txt = "\n".join([f"🔴 <b>#{sym}</b>: {chg:.1f}%" for sym, chg in top_losers])

    text = (
        f"☀️ <b>УТРЕННИЙ ОБЗОР РЫНКА</b>\n\n"
        f"₿ <b>BTC:</b> <code>${btc_price:,.1f}</code> ({btc_chg:+.2f}%)\n"
        f"Ξ <b>ETH:</b> <code>${eth_price:,.1f}</code> ({eth_chg:+.2f}%)\n\n"
        f"🚀 <b>Топ роста за 24ч:</b>\n{gainers_txt}\n\n"
        f"📉 <b>Топ падения за 24ч:</b>\n{losers_txt}\n\n"
        f"💡 <b>Торгуйте на выгодных условиях и не переплачивайте биржам!</b>\n"
        f"Регистрируйтесь по нашим партнерским ссылкам ниже, чтобы забрать:\n"
        f"• <b>Пожизненную скидку на комиссии до 20%</b> и <b>0% на мейкер-ордера</b> — на дистанции это сохраняет до четверти вашего депозита.\n"
        f"• <b>Приветственные бонусы до $500</b> для новых аккаунтов на стартовый депозит.\n"
        f"• <b>Мгновенный доступ ко всем монетам из сигналов</b> — от ликвидных топов до редких альткоинов и токенизированных акций.\n\n"
        f"👇 <i>Выберите удобную площадку и подготовьте аккаунт до выхода следующего импульса:</i>"
    )

    reply_markup = {
        "inline_keyboard": [
            [{"text": "⚡ Регистрация на Binance (-10% комиссия)", "url": BINANCE_REF_LINK}],
            [{"text": "🟡 Регистрация на Bybit (бонус до $500)", "url": BYBIT_REF_LINK}],
            [{"text": "🔵 Регистрация на MEXC (0% мейкер)", "url": MEXC_REF_LINK}],
            [{"text": "🔥 Регистрация на OKX (-20% комиссия)", "url": OKX_REF_LINK}],
        ]
    }

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": reply_markup
    })


def check_past_signals_tp(df, symbol, binance_coins, bybit_coins, mexc_coins):
    last_closed = df.iloc[-2]
    start_idx = max(21, len(df) - 50)

    for i in range(start_idx, len(df) - 2):
        row = df.iloc[i]
        vol_ma = row["vol_ma20"]
        atr = row["atr"]
        if pd.isna(vol_ma) or pd.isna(atr) or vol_ma == 0:
            continue

        vol_ratio = row["volume"] / vol_ma
        if vol_ratio < VOLUME_SPIKE_MULT:
            continue

        entry = row["close"]
        if row["close"] > row["open"] and 45 < row["rsi"] < 72:
            direction = "LONG"
            sl = round(entry - (atr * 1.5), 6)
            tp1 = round(entry + (atr * 2.0), 6)
            tp2 = round(entry + (atr * 3.5), 6)
        elif row["close"] < row["open"] and 28 < row["rsi"] < 55:
            direction = "SHORT"
            sl = round(entry + (atr * 1.5), 6)
            tp1 = round(entry - (atr * 2.0), 6)
            tp2 = round(entry - (atr * 3.5), 6)
        else:
            continue

        sub = df.iloc[i + 1 : len(df) - 2]
        if direction == "LONG":
            if not sub.empty and (sub["low"].min() <= sl):
                continue
            hit_tp1_before = not sub.empty and (sub["high"].max() >= tp1)
            hit_tp2_before = not sub.empty and (sub["high"].max() >= tp2)

            if last_closed["low"] <= sl:
                continue
            if last_closed["high"] >= tp2 and not hit_tp2_before:
                send_tp_report(symbol, direction, entry, tp2, 2, binance_coins, bybit_coins, mexc_coins)
                print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["high"] >= tp1 and not hit_tp1_before:
                send_tp_report(symbol, direction, entry, tp1, 1, binance_coins, bybit_coins, mexc_coins)
                print(f"Отчет TP1 отправлен: {symbol}")
        else:
            if not sub.empty and (sub["high"].max() >= sl):
                continue
            hit_tp1_before = not sub.empty and (sub["low"].min() <= tp1)
            hit_tp2_before = not sub.empty and (sub["low"].min() <= tp2)

            if last_closed["high"] >= sl:
                continue
            if last_closed["low"] <= tp2 and not hit_tp2_before:
                send_tp_report(symbol, direction, entry, tp2, 2, binance_coins, bybit_coins, mexc_coins)
                print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["low"] <= tp1 and not hit_tp1_before:
                send_tp_report(symbol, direction, entry, tp1, 1, binance_coins, bybit_coins, mexc_coins)
                print(f"Отчет TP1 отправлен: {symbol}")


def analyze_market():
    tickers = exchange.fetch_tickers()
    binance_coins = get_binance_coins()
    bybit_coins = get_bybit_coins()
    mexc_coins = get_mexc_coins()

    send_morning_digest(tickers)

    symbols = get_top_symbols(tickers)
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

            check_past_signals_tp(df, symbol, binance_coins, bybit_coins, mexc_coins)

            last = df.iloc[-2]
            vol_ratio = last["volume"] / last["vol_ma20"]

            if vol_ratio < VOLUME_SPIKE_MULT:
                continue

            atr = last["atr"]
            entry = last["close"]

            if last["close"] > last["open"] and 45 < last["rsi"] < 72:
                direction = "LONG"
                sl = round(entry - (atr * 1.5), 6)
                tp1 = round(entry + (atr * 2.0), 6)
                tp2 = round(entry + (atr * 3.5), 6)
            elif last["close"] < last["open"] and 28 < last["rsi"] < 55:
                direction = "SHORT"
                sl = round(entry + (atr * 1.5), 6)
                tp1 = round(entry - (atr * 2.0), 6)
                tp2 = round(entry - (atr * 3.5), 6)
            else:
                continue

            generate_chart(df, symbol, entry, tp1, sl)
            send_telegram_signal(
                symbol, direction, entry, tp1, tp2, sl, vol_ratio, last["rsi"],
                binance_coins, bybit_coins, mexc_coins
            )
            print(f"Отправлен сигнал: {symbol}")
        except Exception:
            continue


if __name__ == "__main__":
    analyze_market()
