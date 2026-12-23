import itertools
import os
import time
from datetime import datetime, timezone

os.environ["ENABLE_OKX_AUTO_TRADE"] = "false"

import numpy as np
import pandas as pd

import bot

DAYS = int(os.environ.get("OPT_DAYS") or "730")
TOP_N = int(os.environ.get("OPT_TOP_N") or "30")
TRAIN_SHARE = 2 / 3
FEE, SLIP = 0.0005, 0.0003  # за одну сторону
BAR, HOUR, DAY = 900_000, 3_600_000, 86_400_000
COLS = ["timestamp", "open", "high", "low", "close", "volume"]

# то, как бот настроен сейчас: цели заданы в долях стопа (1.65, 2.85 и 4.20 ATR)
CURRENT = {"tf": 15, "vol": 1.45, "adx": 16, "stop": 1.35,
           "targets": (1.65 / 1.35, 2.85 / 1.35, 4.20 / 1.35), "cap": 2.0}

GRID = [{"tf": tf, "vol": v, "adx": a, "stop": s, "targets": t, "cap": 6.0}
        for tf, v, a, s, t in itertools.product(
            (15, 60), (1.45, 2.0, 2.8), (16, 25), (1.35, 2.0, 3.0),
            ((1.2, 2.1, 3.1), (2.0, 3.5, 6.0)))]


def fetch(symbol, since):
    rows, now = [], int(time.time() * 1000)
    while since < now - BAR:
        batch = None
        for attempt in range(5):
            try:
                batch = bot.exchange.fetch_ohlcv(symbol, "15m", since=since, limit=100)
                break
            except Exception as e:
                print(f"  повтор {symbol}: {e}")
                time.sleep(3 * (attempt + 1))
        if batch is None:
            raise RuntimeError("не загрузилось")
        if not batch:
            since += 100 * BAR
            continue
        rows += batch
        since = max(batch[-1][0] + BAR, since + BAR)
    df = pd.DataFrame(rows, columns=COLS).drop_duplicates("timestamp").sort_values("timestamp")
    return df[df.timestamp + BAR <= now].reset_index(drop=True)


def resample(df, minutes):
    step = minutes * 60_000
    out = df.groupby(df.timestamp // step * step).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), n=("close", "size"))
    out = out[out.n == minutes // 15].drop(columns="n")  # только полные свечи
    return out.reset_index()[COLS]


def prepare(df15, tf):
    """Свечи с индикаторами и направление старшего тренда на момент закрытия каждой свечи."""
    base = df15 if tf == 15 else resample(df15, tf)
    base = bot.enrich_indicators(base).reset_index(drop=True)
    htf_min = 60 if tf == 15 else 240
    htf = resample(df15, htf_min)
    ema20 = htf.close.ewm(span=20, adjust=False).mean()
    ema50 = htf.close.ewm(span=50, adjust=False).mean()
    state = np.where(ema20 > ema50 * 1.001, 1, np.where(ema20 < ema50 * 0.999, -1, 0))
    state[:51] = 0
    known = htf.timestamp.to_numpy() + htf_min * 60_000
    pos = np.searchsorted(known, base.timestamp.to_numpy() + tf * 60_000, side="right") - 1
    base["htf"] = np.where(pos >= 0, state[np.clip(pos, 0, None)], 0)
    return base


def signals(df, p):
    """Те же фильтры, что в bot.py, сразу по всей истории."""
    o, h, l, c, v = (df[x].to_numpy(float) for x in COLS[1:])
    vol_ma, atr, rsi = (pd.to_numeric(df[x], errors="coerce").to_numpy(float) for x in ("vol_ma20", "atr", "rsi"))
    adx = pd.to_numeric(df["adx"], errors="coerce").to_numpy(float)
    rng = h - l
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = v / vol_ma
        ok = ((vol_ma > 0) & (c > 0) & (rng > 0) & (atr / c * 100 <= bot.MAX_ATR_PCT)
              & (np.isnan(adx) | (adx >= p["adx"])) & (ratio >= p["vol"])
              & (np.abs(c - o) / rng >= bot.MIN_BODY_RATIO))
        long_ = ok & (c > o) & (rsi > 45) & (rsi < bot.MAX_RSI_LONG) & ((h - np.maximum(o, c)) / rng <= bot.MAX_WICK_AGAINST_RATIO)
        short = ok & (c < o) & (rsi > bot.MIN_RSI_SHORT) & (rsi < 55) & ((np.minimum(o, c) - l) / rng <= bot.MAX_WICK_AGAINST_RATIO)
    htf = df["htf"].to_numpy()
    side = np.where(long_ & (htf == 1), 1, np.where(short & (htf == -1), -1, 0))
    fee_mult = 1 + (bot.FEE_BUFFER_PCT * 2 + bot.SLIPPAGE_BUFFER_PCT) / 100
    out = []
    for i in np.nonzero(side)[0]:
        if i < 60 or i >= len(df) - 2:
            continue
        d, entry = int(side[i]), c[i]
        dist = min(atr[i] * p["stop"], entry * p["cap"] / 100)
        levels = [entry - d * dist] + [entry + d * atr[i] * p["stop"] * k * fee_mult for k in p["targets"]]
        sl, tp1, tp2, _ = levels
        if not bot.has_valid_tp1_distance(entry, tp1):
            continue
        if bot.calc_rr(entry, sl, tp1) < bot.MIN_NET_RR_TP1 or bot.calc_rr(entry, sl, tp2) < bot.MIN_NET_RR_TP2:
            continue
        quality = bot.calc_signal_quality_score(
            {"vol_ratio": ratio[i], "adx": adx[i], "rsi": rsi[i], "entry": entry, "tp1": tp1})
        if quality >= bot.MIN_QUALITY_SCORE:
            out.append((int(i), d, entry, levels, quality))
    return out


def simulate(arr, sig, tf, symbol):
    ts, o, h, l, c = arr
    i, d, signal_entry, levels, quality = sig
    entry = o[i + 1]
    sl, *tps = [x + entry - signal_entry for x in levels]
    risk = abs(entry - sl) / entry
    parts = (bot.OKX_TP1_CLOSE_RATIO, bot.OKX_TP2_CLOSE_RATIO, 1.0)
    direction = "LONG" if d > 0 else "SHORT"
    left, taken, gross, cost = 1.0, 0, 0.0, FEE + SLIP
    pad = bot.OKX_FALLBACK_SL_BUFFER_PCT / 100
    for k in range(i + 1, len(ts)):
        if (l[k] <= sl) if d > 0 else (h[k] >= sl):
            price = min(sl, o[k]) if d > 0 else max(sl, o[k])
            gross += d * (price - entry) / entry * left
            cost += (FEE + SLIP) * left
            left = 0.0
        else:
            while taken < 3 and left > 1e-9 and ((h[k] >= tps[taken]) if d > 0 else (l[k] <= tps[taken])):
                part = min(left, parts[taken])
                gross += d * (tps[taken] - entry) / entry * part
                cost += (FEE + SLIP) * part
                left -= part
                taken += 1
        if left <= 1e-9:
            net = gross - cost
            return {"symbol": symbol, "direction": direction, "open_ts": int(ts[i]) + tf * 60_000,
                    "close_ts": int(ts[k]) + tf * 60_000, "risk": risk, "net": net, "r": net / risk,
                    "tp": taken, "quality": quality}
        if taken:
            new_sl = (bot.calc_tp2_trail_stop_price(tps[0], direction) if taken >= 2
                      else bot.calc_fee_protected_be_price(entry, direction))
            if d > 0 and new_sl >= c[k] * 0.999:
                new_sl = c[k] * (1 - pad)
            elif d < 0 and new_sl <= c[k] * 1.001:
                new_sl = c[k] * (1 + pad)
            sl = new_sl
    return None


def stats(trades):
    if len(trades) < 2:
        return {"n": len(trades), "win": 0, "r": 0.0, "ci": 0.0, "pf": 0.0, "t": -9.0}
    r = np.array([t["r"] for t in trades])
    losses = -r[r <= 0].sum()
    se = r.std(ddof=1) / len(r) ** 0.5
    return {"n": len(r), "win": (r > 0).mean() * 100, "r": r.mean(), "ci": 1.96 * se,
            "pf": r[r > 0].sum() / losses if losses else 99.0, "t": r.mean() / se if se else 0.0}


def portfolio(trades, start=77.0):
    equity = peak = day_start = start
    max_dd, open_pos, last_close, day, streak = 0.0, [], {}, None, 0

    def settle(until):
        nonlocal equity, peak, max_dd, streak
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
        if now // DAY != day:
            day, day_start, streak = now // DAY, equity, 0
        if len(open_pos) >= 2 or any(p["symbol"] == t["symbol"] or p["direction"] == t["direction"] for p in open_pos):
            continue
        if now - last_close.get(t["symbol"], -10**15) < bot.REENTRY_COOLDOWN_HOURS * HOUR:
            continue
        drawdown = max(0.0, (day_start - equity) / day_start * 100)
        if drawdown >= bot.OKX_MAX_DAILY_LOSS_PCT or streak >= bot.OKX_MAX_CONSECUTIVE_SL:
            continue
        mult = (0.8 if equity < bot.OKX_BASE_EQUITY_USD else 1.0) * (0.65 if streak else 1.0)
        size = bot.compute_dynamic_sizing(equity, 1.0, 1.0 - t["risk"], sum(p["margin"] for p in open_pos), mult)
        if size["notional_usd"] > 0:
            open_pos.append(dict(t, pnl=size["notional_usd"] * t["net"], margin=size["margin_usd"]))
    settle(10**15)
    return equity, max_dd


def name(p):
    t = "/".join(f"{x:.1f}" for x in p["targets"])
    return (f"свеча {p['tf']}м, объём x{p['vol']}, ADX {p['adx']}, стоп {p['stop']} ATR "
            f"(не дальше {p['cap']}%), цели {t} стопа")


def row(label, s, trades):
    equity, dd = portfolio(trades)
    return (f"| {label} | {s['n']} | {s['win']:.1f}% | {s['r']:+.3f} ± {s['ci']:.3f} | {s['pf']:.2f} | "
            f"{equity:.2f} | {dd:.1f}% |")


def main():
    markets = bot.exchange.load_markets()
    tickers = bot.exchange.fetch_tickers()
    symbols = [s for s in tickers if bot.is_valid_crypto_perp(s, markets.get(s), require_major=True)]
    symbols.sort(key=lambda s: bot.estimate_usdt_volume(tickers[s], markets.get(s)), reverse=True)
    symbols = symbols[:TOP_N]
    now = int(time.time() * 1000)
    start = (now - DAYS * DAY) // DAY * DAY
    split = start + int((now - start) * TRAIN_SHARE)

    variants = [CURRENT] + GRID
    trades = [[] for _ in variants]
    used = 0
    for n, symbol in enumerate(symbols, 1):
        try:
            df15 = fetch(symbol, start)
            if len(df15) < 3000:
                continue
            frames = {tf: prepare(df15, tf) for tf in (15, 60)}
        except Exception as e:
            print(f"пропуск {symbol}: {e}")
            continue
        used += 1
        arrays = {tf: tuple(f[x].to_numpy(float) for x in COLS[:5]) for tf, f in frames.items()}
        for j, p in enumerate(variants):
            for sig in signals(frames[p["tf"]], p):
                result = simulate(arrays[p["tf"]], sig, p["tf"], symbol)
                if result:
                    trades[j].append(result)
        print(f"{n}/{len(symbols)} {symbol}: свечей {len(df15)}")

    # подбор только по сделкам, закрытым до границы
    train = [[t for t in x if t["close_ts"] < split] for x in trades]
    test = [[t for t in x if t["open_ts"] >= split] for x in trades]
    candidates = [j for j in range(1, len(variants)) if len(train[j]) >= 200]
    best = max(candidates, key=lambda j: stats(train[j])["t"]) if candidates else 0

    day = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).date()
    head = ["| Вариант | Сделок | Прибыльных | Среднее, R | Profit factor | Из 77 USDT | Просадка |",
            "|---|---|---|---|---|---|---|"]
    s_test = stats(test[best])
    equity, dd = portfolio(test[best])
    passed = (best != 0 and s_test["n"] >= 80 and s_test["r"] >= 0.05 and s_test["pf"] >= 1.1
              and equity > 77 and dd < 20)
    positive = sum(1 for j in range(1, len(variants)) if stats(train[j])["r"] > 0)
    lines = [f"## Настройка стратегии, монет: {used}, вариантов: {len(GRID)}",
             f"Подбор: {day(start)} - {day(split)}. Проверка: {day(split)} - {day(now)}.",
             f"Комиссия {FEE * 100:.2f}% и проскальзывание {SLIP * 100:.2f}% за сторону, фандинг не учтён.",
             "", "### Подбор (старые данные)", "", *head,
             row("Текущие настройки", stats(train[0]), train[0]),
             row("Лучший вариант", stats(train[best]), train[best]),
             "", f"Прибыльных вариантов при подборе: {positive} из {len(GRID)}.",
             f"Лучший вариант: {name(variants[best])}.",
             "", "### Проверка (свежие данные, при подборе не использовались)", "", *head,
             row("Текущие настройки", stats(test[0]), test[0]),
             row("Лучший вариант", s_test, test[best]),
             "", "### Проходной балл (задан заранее)",
             "Не меньше 80 сделок, среднее не ниже +0.05 R, profit factor не ниже 1.1, счёт вырос, просадка меньше 20%.",
             "", f"**Итог: {'ПРОШЁЛ' if passed else 'не прошёл'}**",
             "", "Оговорка: монеты взяты из крупных сегодняшних, это завышает результат. "
             "Прошлое не гарантирует будущее."]
    text = "\n".join(lines)
    print("\n" + text)
    with open("optimize_report.md", "w", encoding="utf-8") as f:
        f.write(text + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
