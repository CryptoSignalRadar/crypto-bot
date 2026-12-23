import math
import os
import time
from datetime import datetime, timezone

import ccxt
import numpy as np
import pandas as pd

LOOKBACKS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
START = "2019-01-01"           # загрузка данных; торговля начинается с TRADE_FROM
TRADE_FROM = "2020-01-01"
NEW_DATA = "2025-03-20"        # после конца данных авторов
COST = float(os.environ.get("BT_COST_PCT") or "0.10") / 100          # комиссия + проскальзывание
FUNDING = float(os.environ.get("BT_FUNDING_DAY_PCT") or "0.03") / 100  # допущение: фандинг в день
CANDIDATES = int(os.environ.get("BT_CANDIDATES") or "80")
DAY = 86_400_000
SKIP = {"USDC", "USDT", "DAI", "FDUSD", "TUSD", "USDG", "PYUSD", "USDE", "USDP", "BUSD", "EURT",
        "XAUT", "PAXG", "WBTC", "STETH", "WSTETH", "BETH", "OKSOL", "EURC", "USDS", "RLUSD"}

# название: (монет в корзине или список, целевая волатильность, макс. плечо, фильтр по BTC)
VARIANTS = {
    "A. Как в статье: топ-20": (20, 0.25, 2.0, False),
    "B. Как в статье: только BTC": (["BTC"], 0.25, 2.0, False),
    "C. BTC и ETH": (["BTC", "ETH"], 0.25, 2.0, False),
    "D. Моя: топ-10, риск 50%, фильтр BTC": (10, 0.50, 2.0, True),
    "E. Моя агрессивная: топ-10, риск 75%": (10, 0.75, 3.0, True),
}


def fetch_daily(ex, symbol):
    rows, since, now = [], ex.parse8601(START + "T00:00:00Z"), int(time.time() * 1000)
    while since < now - DAY:
        batch = None
        for attempt in range(4):
            try:
                batch = ex.fetch_ohlcv(symbol, "1d", since=since, limit=100)
                break
            except Exception as e:
                print(f"  повтор {symbol}: {e}")
                time.sleep(2 * (attempt + 1))
        if batch is None:
            raise RuntimeError("не загрузилось")
        if not batch:
            since += 100 * DAY  # монеты тогда ещё не было
            continue
        rows += batch
        since = max(batch[-1][0] + DAY, since + DAY)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df[df.ts + DAY <= now].drop_duplicates("ts").sort_values("ts")
    df.index = pd.to_datetime(df.ts, unit="ms").dt.normalize()
    return df[~df.index.duplicated()]


def trend_signal(close):
    """Доля из девяти моделей Дончиана, которые сейчас в позиции (0..1)."""
    px = close.to_numpy(float)
    total = np.zeros(len(px))
    for n in LOOKBACKS:
        hi = close.rolling(n).max().to_numpy()
        mid = (hi + close.rolling(n).min().to_numpy()) / 2
        inside, stop = False, 0.0
        for i in range(n - 1, len(px)):
            if inside:
                if px[i] < stop:
                    inside = False
                else:
                    stop = max(stop, mid[i])
                    total[i] += 1
            elif px[i] >= hi[i]:
                inside, stop = True, mid[i]
                total[i] += 1
    return pd.Series(total / len(LOOKBACKS), index=close.index)


def run(variant, close, dollar_vol, signals, vol):
    universe, target, cap, btc_filter = variant
    dates = close.index
    if isinstance(universe, int):
        listed = close.notna().cumsum() >= 365
        med = dollar_vol.rolling(30).median()
        eligible = listed & (med >= 2_000_000)
        monthly = med.where(eligible).groupby(dates.to_period("M")).last()
        members = pd.DataFrame(False, index=dates, columns=close.columns)
        month = dates.to_period("M")
        for prev, cur in zip(monthly.index[:-1], monthly.index[1:]):  # состав по прошлому месяцу
            top = monthly.loc[prev].dropna().nlargest(universe).index
            members.loc[month == cur, top] = True
        slots = universe
    else:
        members = pd.DataFrame(False, index=dates, columns=close.columns)
        members[universe] = True
        slots = len(universe)

    wanted = (signals * (target / vol).clip(upper=cap)).where(members, 0.0).fillna(0.0) / slots
    if btc_filter:
        btc_ok = close["BTC"] > close["BTC"].rolling(200).mean()
        alts = [c for c in wanted.columns if c != "BTC"]
        wanted.loc[~btc_ok, alts] = 0.0

    returns = close.pct_change(fill_method=None).fillna(0.0)
    held = np.zeros(len(close.columns))
    last_sig = np.zeros(len(close.columns))
    w, s, r = wanted.to_numpy(), signals.where(members, 0.0).fillna(0.0).to_numpy(), returns.to_numpy()
    daily, exposure, turnover = [], [], []
    for i in range(len(dates) - 1):
        new = held.copy()
        signal_changed = s[i] != last_sig
        drift = np.abs(w[i] - held) > 0.2 * np.maximum(held, 1e-12)
        update = signal_changed | drift | (w[i] == 0)
        new[update] = w[i][update]
        if new.sum() > cap:
            new *= cap / new.sum()
        traded = np.abs(new - held).sum()
        day_ret = float(new @ r[i + 1]) - traded * COST - new.sum() * FUNDING
        daily.append(day_ret)
        exposure.append(new.sum())
        turnover.append(traded)
        held = new * (1 + r[i + 1]) / max(1 + day_ret, 1e-9)
        last_sig = s[i]
    idx = dates[1:]
    return pd.Series(daily, idx), pd.Series(exposure, idx), pd.Series(turnover, idx)


def metrics(ret):
    eq = (1 + ret).clip(lower=0).cumprod()
    years = len(ret) / 365
    cagr = eq.iloc[-1] ** (1 / years) - 1 if eq.iloc[-1] > 0 else -1.0
    dd = float((1 - eq / eq.cummax().clip(lower=1)).max())
    sharpe = ret.mean() / ret.std() * math.sqrt(365) if ret.std() > 0 else 0.0
    return {"mult": eq.iloc[-1], "cagr": cagr, "dd": dd, "sharpe": sharpe, "worst": ret.min()}


def table(results):
    lines = ["| Вариант | В год | Из 77 USDT стало бы | Макс. просадка | Sharpe | Худший день | Лет до 150 000 |",
             "|---|---|---|---|---|---|---|"]
    for name, ret in results.items():
        m = metrics(ret)
        need = f"{math.log(150000 / 77) / math.log(1 + m['cagr']):.0f}" if m["cagr"] > 0.001 else "никогда"
        lines.append(f"| {name} | {m['cagr'] * 100:+.1f}% | {77 * m['mult']:.0f} | {m['dd'] * 100:.0f}% | "
                     f"{m['sharpe']:.2f} | {m['worst'] * 100:.1f}% | {need} |")
    return lines


def main():
    ex = ccxt.okx({"enableRateLimit": True})
    markets = ex.load_markets()
    tickers = ex.fetch_tickers()
    pairs = [s for s, m in markets.items()
             if m.get("spot") and m.get("quote") == "USDT" and m.get("active") is not False
             and m.get("base") not in SKIP and s in tickers]
    pairs.sort(key=lambda s: float(tickers[s].get("quoteVolume") or 0), reverse=True)
    pairs = pairs[:CANDIDATES]
    for must in ("ETH/USDT", "BTC/USDT"):
        if must not in pairs:
            pairs.insert(0, must)

    data = {}
    for n, symbol in enumerate(pairs, 1):
        base = symbol.split("/")[0]
        try:
            df = fetch_daily(ex, symbol)
        except Exception as e:
            print(f"пропуск {symbol}: {e}")
            continue
        if len(df) < 366:
            print(f"{n}/{len(pairs)} {base}: мало истории")
            continue
        data[base] = df
        print(f"{n}/{len(pairs)} {base}: с {df.index[0].date()}, дней {len(df)}")

    close = pd.DataFrame({k: v.close for k, v in data.items()}).sort_index()
    close = close.asfreq("D").ffill(limit=3)
    dollar_vol = pd.DataFrame({k: v.close * v.volume for k, v in data.items()}).reindex(close.index)
    signals = pd.DataFrame({k: trend_signal(close[k].dropna()) for k in close}).reindex(close.index)
    vol = pd.DataFrame({k: close[k].pct_change(fill_method=None).rolling(90).std() * math.sqrt(365) for k in close})

    results, extra, curves = {}, [], {}
    for name, variant in VARIANTS.items():
        ret, exposure, turnover = run(variant, close, dollar_vol, signals, vol)
        ret = ret[TRADE_FROM:]
        results[name] = ret
        curves[name] = (1 + ret).cumprod() * 77
        extra.append(f"| {name} | {exposure[TRADE_FROM:].mean() * 100:.0f}% | "
                     f"{turnover[TRADE_FROM:].mean() * 365:.0f}x |")
    hold = close["BTC"].pct_change(fill_method=None)[TRADE_FROM:].dropna()
    results["Для сравнения: купил BTC и держу"] = hold

    new = {k: v[NEW_DATA:] for k, v in results.items()}
    lines = [f"## Дневной тренд, {TRADE_FROM} - {close.index[-1].date()}, монет в выборке: {len(data)}",
             f"Издержки {COST * 100:.2f}% с оборота, фандинг (допущение) {FUNDING * 100:.2f}% в день на позицию.",
             "", "### Весь период", "", *table(results),
             "", f"### Только новые данные, с {NEW_DATA} (главная проверка)", "", *table(new),
             "", "### Доходность по годам", "",
             "| Вариант | " + " | ".join(str(y) for y in sorted(set(hold.index.year))) + " |",
             "|---|" + "---|" * len(set(hold.index.year))]
    for name, ret in results.items():
        yearly = (1 + ret).groupby(ret.index.year).prod() - 1
        lines.append(f"| {name} | " + " | ".join(f"{v * 100:+.0f}%" for v in yearly) + " |")
    lines += ["", "| Вариант | Средняя позиция к депозиту | Оборот в год |", "|---|---|---|", *extra]

    base_new = metrics(new["Для сравнения: купил BTC и держу"])
    lines += ["", "### Проходной балл (задан заранее)",
              "На новых данных: прибыль выше нуля, Sharpe не ниже 0.8 и выше, чем у держания BTC, просадка меньше 40%.", ""]
    for name in VARIANTS:
        m = metrics(new[name])
        ok = m["cagr"] > 0 and m["sharpe"] >= 0.8 and m["sharpe"] > base_new["sharpe"] and m["dd"] < 0.40
        lines.append(f"- {name}: {'ПРОШЁЛ' if ok else 'не прошёл'}")
    lines += ["", "Оговорки: монеты взяты из торгуемых сегодня (исчезнувших нет, это завышает результат "
              "корзин); минимальный размер ордера не учтён, на 77 USDT корзину из 10-20 монет "
              "может не получиться исполнить. Прошлое не гарантирует будущее."]

    text = "\n".join(lines)
    print("\n" + text)
    pd.DataFrame(curves).to_csv("backtest_trades.csv")
    with open("backtest_report.md", "w", encoding="utf-8") as f:
        f.write(text + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
