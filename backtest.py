import os
import random
import time
from datetime import datetime, timezone

os.environ["ENABLE_OKX_AUTO_TRADE"] = "false"

import pandas as pd

import bot

DAYS = int(os.environ.get("BT_DAYS") or "180")
TOP_N = int(os.environ.get("BT_TOP_N") or "40")
FEE = float(os.environ.get("BT_FEE_PCT") or "0.05") / 100.0    # комиссия тейкера за одну сторону
SLIP = float(os.environ.get("BT_SLIP_PCT") or "0.03") / 100.0  # проскальзывание за одну сторону
BAR, HOUR = 900_000, 3_600_000


def fetch_history(symbol, timeframe, step_ms, since_ms):
    rows, since, now = [], since_ms, int(time.time() * 1000)
    while since < now - step_ms:
        batch = None
        for attempt in range(4):
            try:
                batch = bot.exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=100)
                break
            except Exception as e:
                print(f"  повтор {symbol} {timeframe}: {e}")
                time.sleep(2 * (attempt + 1))
        if batch is None:
            raise RuntimeError(f"не удалось загрузить {symbol}")
        if not batch:
            since += 100 * step_ms  # монеты тогда ещё не было
            continue
        rows += batch
        since = max(batch[-1][0] + step_ms, since + step_ms)
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates("timestamp").sort_values("timestamp")
    return df[df.timestamp + step_ms <= now].reset_index(drop=True)  # только закрытые свечи


def htf_states(df_1h):
    ema20 = df_1h.close.ewm(span=20, adjust=False).mean()
    ema50 = df_1h.close.ewm(span=50, adjust=False).mean()
    out = []
    for i, (ts, a, b) in enumerate(zip(df_1h.timestamp, ema20, ema50)):
        if i < 51:
            state = (None, "1H Context: insufficient data")
        elif a > b * 1.001:
            state = ("LONG", "1H Trend: Bullish (LONG)")
        elif a < b * 0.999:
            state = ("SHORT", "1H Trend: Bearish (SHORT)")
        else:
            state = ("FLAT", "1H Trend: Range / Chop")
        out.append((ts + HOUR, state))  # известно только после закрытия часа
    return out


def find_signals(symbol, df, df_1h):
    df = bot.enrich_indicators(df)
    htf, j, out = htf_states(df_1h), -1, []
    for i in range(60, len(df) - 2):
        if not bot.evaluate_row_filters(df.iloc[i]):
            continue
        close_ts = int(df.timestamp.iat[i]) + BAR
        while j + 1 < len(htf) and htf[j + 1][0] <= close_ts:
            j += 1
        if j < 0:
            continue
        cand = bot.analyze_symbol(df.iloc[i - 30:i + 2], symbol, htf_cache={symbol: htf[j][1]})
        if cand:
            cand.pop("df")
            cand["i"] = i
            out.append(cand)
    return df, out


def simulate(df, sig, flip=False):
    """Одна сделка: вход по открытию следующей свечи, внутри свечи стоп проверяется раньше тейка."""
    i, direction = sig["i"], sig["direction"]
    levels = [sig["sl"], sig["tp1"], sig["tp2"], sig["tp3"]]
    if flip:  # те же расстояния, обратное направление
        direction = "SHORT" if direction == "LONG" else "LONG"
        levels = [2 * sig["entry"] - x for x in levels]
    d = 1 if direction == "LONG" else -1
    entry = float(df.open.iat[i + 1])
    sl, tp1, tp2, tp3 = [x + entry - sig["entry"] for x in levels]
    max_dist = entry * max(0.8, bot.OKX_MAX_SL_PCT) / 100.0
    sl = max(sl, entry - max_dist) if d > 0 else min(sl, entry + max_dist)
    risk = abs(entry - sl) / entry
    targets = [(tp1, bot.OKX_TP1_CLOSE_RATIO), (tp2, bot.OKX_TP2_CLOSE_RATIO),
               (tp3, 1 - bot.OKX_TP1_CLOSE_RATIO - bot.OKX_TP2_CLOSE_RATIO)]
    left, taken, gross, cost = 1.0, 0, 0.0, FEE + SLIP

    def close(price, part):
        nonlocal gross, cost, left
        gross += d * (price - entry) / entry * part
        cost += (FEE + SLIP) * part * price / entry
        left -= part

    for k in range(i + 1, len(df)):
        o, h, l, c = df.open.iat[k], df.high.iat[k], df.low.iat[k], df.close.iat[k]
        if (l <= sl) if d > 0 else (h >= sl):
            close(min(sl, o) if d > 0 else max(sl, o), left)  # гэп исполняется по худшей цене
        else:
            while taken < 3 and ((h >= targets[taken][0]) if d > 0 else (l <= targets[taken][0])):
                close(targets[taken][0], min(left, targets[taken][1]))
                taken += 1
        if left <= 1e-9:
            net = gross - cost
            return {"symbol": sig["symbol"], "direction": direction, "open_ts": int(df.timestamp.iat[i]) + BAR,
                    "close_ts": int(df.timestamp.iat[k]) + BAR, "risk": risk, "gross": gross, "cost": cost,
                    "net": net, "r": net / risk, "tp": taken, "quality": sig["quality_score"]}
        if taken:  # новый стоп действует со следующей свечи
            if taken >= 2:
                new_sl = bot.calc_tp2_trail_stop_price(tp1, direction)
            else:
                new_sl = bot.calc_fee_protected_be_price(entry, direction)
            pad = bot.OKX_FALLBACK_SL_BUFFER_PCT / 100.0
            if d > 0 and new_sl >= c * 0.999:
                new_sl = c * (1 - pad)
            elif d < 0 and new_sl <= c * 1.001:
                new_sl = c * (1 + pad)
            sl = new_sl
    return None  # ещё не закрыта к концу данных


def portfolio(trades, start_equity=100.0):
    """Те же ограничения, что у бота: число позиций, паузы, дневные лимиты."""
    equity, peak, max_dd = start_equity, start_equity, 0.0
    open_pos, taken, last_close = [], [], {}
    day, day_start, streak, batch_ts, batch_n = None, start_equity, 0, None, 0

    def settle(until):
        nonlocal equity, peak, max_dd, streak, day, day_start
        for p in sorted([p for p in open_pos if p["close_ts"] <= until], key=lambda p: p["close_ts"]):
            equity += p["pnl"]
            peak = max(peak, equity)
            max_dd = max(max_dd, (peak - equity) / peak * 100)
            streak = streak + 1 if p["tp"] == 0 else 0
            last_close[p["symbol"]] = p["close_ts"]
            open_pos.remove(p)

    for t in sorted(trades, key=lambda t: (t["open_ts"], -t["quality"])):
        now = t["open_ts"]
        settle(now)
        if now // 86_400_000 != day:
            day, day_start, streak = now // 86_400_000, equity, 0
        if now != batch_ts:
            batch_ts, batch_n = now, 0
        if datetime.fromtimestamp(now / 1000, timezone.utc).hour in bot.BLOCKED_HOURS_UTC:
            continue
        if batch_n >= bot.MAX_SIGNALS_PER_RUN or len(open_pos) >= 2:
            continue
        if sum(p["direction"] == t["direction"] for p in open_pos) >= bot.OKX_MAX_SAME_DIR_POSITIONS:
            continue
        if any(p["symbol"] == t["symbol"] for p in open_pos):
            continue
        if now - last_close.get(t["symbol"], -10**15) < bot.REENTRY_COOLDOWN_HOURS * HOUR:
            continue
        drawdown = max(0.0, (day_start - equity) / day_start * 100)
        if drawdown >= bot.OKX_MAX_DAILY_LOSS_PCT or streak >= bot.OKX_MAX_CONSECUTIVE_SL:
            continue
        mult = (0.8 if equity < bot.OKX_BASE_EQUITY_USD else 1.0) * (0.65 if streak else 1.0)
        if drawdown >= bot.OKX_MAX_DAILY_LOSS_PCT * 0.5:
            mult *= 0.7
        used = sum(p["margin"] for p in open_pos)
        size = bot.compute_dynamic_sizing(equity, 1.0, 1.0 - t["risk"], used, mult)
        if size["notional_usd"] <= 0:
            continue
        pos = dict(t, pnl=size["notional_usd"] * t["net"], margin=size["margin_usd"])
        open_pos.append(pos)
        taken.append(pos)
        batch_n += 1
    settle(10**15)
    return taken, equity, max_dd


def stats(name, trades):
    if not trades:
        return f"| {name} | 0 | - | - | - | - |"
    r = pd.Series([t["r"] for t in trades])
    wins, losses = r[r > 0].sum(), -r[r <= 0].sum()
    ci = 1.96 * r.std() / len(r) ** 0.5 if len(r) > 1 else float("nan")
    return (f"| {name} | {len(r)} | {(r > 0).mean() * 100:.1f}% | {r.mean():+.3f} ± {ci:.3f} | "
            f"{wins / losses if losses else float('inf'):.2f} | {sum(t['net'] for t in trades) * 100:+.1f}% |")


def report(trades, inverse, rnd, symbols, start_ms):
    mid = start_ms + (int(time.time() * 1000) - start_ms) // 2
    taken, equity, max_dd = portfolio(trades)
    head = ["| Вариант | Сделок | Прибыльных | Среднее, R | Profit factor | Сумма |", "|---|---|---|---|---|---|"]
    lines = [f"## Проверка стратегии: {DAYS} дней, монет: {len(symbols)}",
             f"Комиссия {FEE * 100:.2f}% и проскальзывание {SLIP * 100:.2f}% за сторону, фандинг не учтён.",
             "", "R - результат сделки в долях риска до стопа. Выше нуля - прибыль после издержек.", "", *head,
             stats("Все сигналы", trades),
             stats("Первая половина периода", [t for t in trades if t["open_ts"] < mid]),
             stats("Вторая половина периода", [t for t in trades if t["open_ts"] >= mid]),
             stats("Только LONG", [t for t in trades if t["direction"] == "LONG"]),
             stats("Только SHORT", [t for t in trades if t["direction"] == "SHORT"]),
             stats("Для сравнения: наоборот", inverse),
             stats("Для сравнения: случайная сторона", rnd),
             stats("С ограничениями бота", taken)]
    if trades:
        g = pd.Series([t["gross"] / t["risk"] for t in trades]).mean()
        c = pd.Series([t["cost"] / t["risk"] for t in trades]).mean()
        lines += ["", f"Средняя сделка до издержек: {g:+.3f} R, издержки: {c:.3f} R."]
    lines += ["", f"Счёт 100 USDT с правилами бота: итог **{equity:.2f} USDT**, максимальная просадка {max_dd:.1f}%.",
              "", "Оговорка: монеты отобраны по сегодняшнему объёму, это может искажать результат. "
              "Прошлый результат не гарантирует будущий."]
    return "\n".join(lines)


def main():
    markets = bot.exchange.load_markets()
    tickers = bot.exchange.fetch_tickers()
    symbols = bot.get_top_symbols(tickers, markets=markets)
    symbols.sort(key=lambda s: bot.estimate_usdt_volume(tickers[s], markets.get(s)), reverse=True)
    symbols = symbols[:TOP_N]
    start = (int(time.time() * 1000) - DAYS * 86_400_000) // BAR * BAR

    btc = fetch_history(bot.BTC_FILTER_SYMBOL, "15m", BAR, start)
    btc_move = dict(zip(btc.timestamp + BAR, btc.close.pct_change() * 100))

    rng = random.Random(1)
    trades, inverse, rnd, used = [], [], [], []
    for n, symbol in enumerate(symbols, 1):
        try:
            df = fetch_history(symbol, "15m", BAR, start)
            df_1h = fetch_history(symbol, "1h", HOUR, start - 60 * HOUR)
            if len(df) < 200:
                continue
            df, signals = find_signals(symbol, df, df_1h)
        except Exception as e:
            print(f"пропуск {symbol}: {e}")
            continue
        used.append(symbol)
        for sig in signals:
            move = btc_move.get(int(df.timestamp.iat[sig["i"]]) + BAR, 0.0)
            regime = ("BTC_PUMP" if move >= bot.MAX_BTC_IMPULSE_PCT_15M
                      else "BTC_DUMP" if move <= -bot.MAX_BTC_IMPULSE_PCT_15M else "NEUTRAL")
            if not bot.is_btc_regime_compatible(sig["direction"], regime):
                continue
            for bucket, flip in ((trades, False), (inverse, True), (rnd, rng.random() < 0.5)):
                result = simulate(df, sig, flip=flip)
                if result:
                    bucket.append(result)
        print(f"{n}/{len(symbols)} {symbol}: сигналов {len(signals)}")

    text = report(trades, inverse, rnd, used, start)
    print("\n" + text)
    pd.DataFrame(trades).to_csv("backtest_trades.csv", index=False)
    with open("backtest_report.md", "w", encoding="utf-8") as f:
        f.write(text + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
