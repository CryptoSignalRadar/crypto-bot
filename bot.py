import os
import ccxt
import mplfinance as mpf
import pandas as pd
import pandas_ta as ta
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
REFERRAL_LINK = os.environ.get("REFERRAL_LINK", "https://www.bybit.com")

TIMEFRAME = "15m"
MIN_24H_VOLUME = 15_000_000
VOLUME_SPIKE_MULT = 3.0

exchange = ccxt.okx({"options": {"defaultType": "swap"}})


def get_top_symbols():
    tickers = exchange.fetch_tickers()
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
      style="charles",
      title=f"\n{symbol.replace(':USDT', '')} ({TIMEFRAME})",
      volume=True,
      hlines=hlines,
      savefig=dict(fname=filename, dpi=120, bbox_inches="tight"),
  )


def send_telegram_signal(
    symbol, direction, entry, tp1, tp2, sl, vol_ratio, rsi_val
):
  clean_symbol = symbol.replace("/USDT:USDT", "")
  emoji = "🟢" if direction == "LONG" else "🔴"

  caption = (
      f"{emoji} <b>СИГНАЛ: #{clean_symbol} ({direction})</b>\n\n"
      f"📊 <b>Аномалія обсягу:</b> x{vol_ratio:.1f} від середнього\n"
      f"📈 <b>RSI (14):</b> {rsi_val:.1f}\n\n"
      f"💰 <b>Вхід (Entry):</b> <code>{entry}</code>\n"
      f"🎯 <b>Ціль 1 (TP1):</b> <code>{tp1}</code>\n"
      f"🎯 <b>Ціль 2 (TP2):</b> <code>{tp2}</code>\n"
      f"🛑 <b>Стоп (SL):</b> <code>{sl}</code>\n\n"
      f"<i>⚠️ Дотримуйтесь ризик-менеджменту (1–2% на угоду).</i>"
  )

  reply_markup = {
      "inline_keyboard": [[{
          "text": f"⚡ Торгувати {clean_symbol} на Binance (-10% комісія)",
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


def analyze_market():
  symbols = get_top_symbols()
  print(f"Сканування {len(symbols)} монет...")

  for symbol in symbols:
    try:
      ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TIMEFRAME, limit=60)
      df = pd.DataFrame(
          ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]
      )
      df["vol_ma"] = df["volume"].rolling(20).mean()
      df["rsi"] = ta.rsi(df["close"], length=14)
      df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)

      last = df.iloc[-2]
      vol_ratio = last["volume"] / last["vol_ma"]

      if vol_ratio >= VOLUME_SPIKE_MULT:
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
        print(f"Відправлено сигнал: {symbol}")
    except Exception:
      continue


if __name__ == "__main__":
  analyze_market()
