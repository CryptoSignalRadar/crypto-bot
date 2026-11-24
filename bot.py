import os
from datetime import datetime, timezone
import ccxt
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
REFERRAL_LINK = os.environ.get("REFERRAL_LINK", "https://www.binance.com")

TIMEFRAME = "15m"
MIN_24H_VOLUME = 15_000_000
VOLUME_SPIKE_MULT = 3.0

exchange = ccxt.okx({"options": {"defaultType": "swap"}})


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


def send_telegram_signal(symbol, direction, entry, tp1, tp2, sl, vol_ratio, rsi_val):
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

    reply_markup = {
        "inline_keyboard": [[{
            "text": f"⚡ Торговать {clean_symbol} на Binance (-10% комиссия)",
            "url": REFERRAL_LINK,
        }]]
    }

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    with open("chart.png", "rb") as photo:
        payload = {
            "chat_id": CHANNEL_ID,
            "caption": caption,
            "parse_mode": "HTML",
            "reply_markup": str(reply_markup).replace("'", '"'),
        }
        requests.post(url, data=payload, files={"photo": photo})


def send_tp_report(symbol, direction, entry, target_price, tp_num):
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

    reply_markup = {
        "inline_keyboard": [[{
            "text": f"⚡ Открыть {clean_symbol} на Binance (-10% комиссия)",
            "url": REFERRAL_LINK,
        }]]
    }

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
        f"<i>Сканер работает 24/7. Ожидаем новые импульсы...</i>"
    )

    reply_markup = {
        "inline_keyboard": [[{
            "text": "⚡ Торговать на Binance (-10% комиссия)",
            "url": REFERRAL_LINK,
        }]]
    }

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": reply_markup
    })


def check_past_signals_tp(df, symbol):
    # Проверяем сигналы за последние 12 часов (от 48 до 2 свечей назад)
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

        # Проверяем историю после сигнала до текущей закрытой свечи
        sub = df.iloc[i + 1 : len(df) - 2]
        if direction == "LONG":
            if not sub.empty and (sub["low"].min() <= sl):
                continue  # Уже выбило по стопу ранее
            hit_tp1_before = not sub.empty and (sub["high"].max() >= tp1)
            hit_tp2_before = not sub.empty and (sub["high"].max() >= tp2)

            if last_closed["low"] <= sl:
                continue  # Выбило на текущей свече
            if last_closed["high"] >= tp2 and not hit_tp2_before:
                send_tp_report(symbol, direction, entry, tp2, 2)
                print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["high"] >= tp1 and not hit_tp1_before:
                send_tp_report(symbol, direction, entry, tp1, 1)
                print(f"Отчет TP1 отправлен: {symbol}")
        else:
            if not sub.empty and (sub["high"].max() >= sl):
                continue
            hit_tp1_before = not sub.empty and (sub["low"].min() <= tp1)
            hit_tp2_before = not sub.empty and (sub["low"].min() <= tp2)

            if last_closed["high"] >= sl:
                continue
            if last_closed["low"] <= tp2 and not hit_tp2_before:
                send_tp_report(symbol, direction, entry, tp2, 2)
                print(f"Отчет TP2 отправлен: {symbol}")
            elif last_closed["low"] <= tp1 and not hit_tp1_before:
                send_tp_report(symbol, direction, entry, tp1, 1)
                print(f"Отчет TP1 отправлен: {symbol}")


def analyze_market():
    tickers = exchange.fetch_tickers()
    send_morning_digest(tickers)

    symbols = get_top_symbols(tickers)
    print(f"Сканирование {len(symbols)} монет...")

    for symbol in symbols:
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=100)
            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])

            df["vol_ma20"] = df["volume"].rolling(20).mean()
            df["rsi"] = ta.rsi(df["close"], length=14)
            df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)

            # 1. Проверяем отработку целей TP1/TP2 по предыдущим сигналам
            check_past_signals_tp(df, symbol)

            # 2. Ищем новые сигналы на последней закрытой свече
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
                symbol, direction, entry, tp1, tp2, sl, vol_ratio, last["rsi"]
            )
            print(f"Отправлен сигнал: {symbol}")
        except Exception:
            continue


if __name__ == "__main__":
    analyze_market()
