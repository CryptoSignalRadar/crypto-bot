import io, sys, zipfile, itertools
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests

BASE = "https://data.binance.vision/data/futures/um"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
           "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "LTCUSDT"]
START, END = "2022-01-01", "2026-11-30"
PERIODS = {"train": ("2022-01-01", "2024-07-01"),
           "check": ("2024-07-01", "2025-09-01"),
           "final": ("2025-09-01", "2026-12-01")}

COST_SIDE = 0.0005 + 0.0003     # комиссия тейкера + проскальзывание
FUNDING_8H = 0.0001             # фандинг всегда считаем расходом (с запасом)
TARGET_R = 1.5
RISK = 0.01                     # 1% капитала на сделку
MAX_OPEN = 4

# k - окно часов, m - сила движения в ATR, d - падение OI, h - макс. часов в сделке
GRID = [dict(k=k, m=m, d=d, h=h) for k, m, d, h in
        itertools.product([4, 12], [1.5, 2.5], [0.03, 0.06], [24, 72])]


# ---------------------------------------------------------------- данные
def fetch_csv(url, session):
    for attempt in range(4):
        try:
            r = session.get(url, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            return z.read(z.namelist()[0]).decode()
        except Exception:
            if attempt == 3:
                raise


def parse_klines(text):
    skip = 0 if text[0].isdigit() else 1
    df = pd.read_csv(io.StringIO(text), header=None, skiprows=skip).iloc[:, :5]
    df.columns = ["ts", "open", "high", "low", "close"]
    unit = "us" if df.ts.iloc[0] > 1e14 else "ms"
    df["ts"] = pd.to_datetime(df.ts, unit=unit).astype("datetime64[ns]")
    return df


def load(symbol):
    s = requests.Session()
    months = pd.period_range(START, END, freq="M")
    days = pd.date_range(START, END, freq="D")
    with ThreadPoolExecutor(16) as ex:
        kl = list(ex.map(lambda m: fetch_csv(
            f"{BASE}/monthly/klines/{symbol}/1h/{symbol}-1h-{m}.zip", s), months))
        mt = list(ex.map(lambda d: fetch_csv(
            f"{BASE}/daily/metrics/{symbol}/{symbol}-metrics-{d:%Y-%m-%d}.zip", s), days))
    k = pd.concat([parse_klines(t) for t in kl if t], ignore_index=True)
    m = pd.concat([pd.read_csv(io.StringIO(t), usecols=["create_time", "sum_open_interest"])
                   for t in mt if t], ignore_index=True)
    print(f"{symbol}: свечей {len(k)}, дней с OI {sum(1 for t in mt if t)}/{len(days)}")
    return merge(k, m)


def merge(k, m):
    m = m.rename(columns={"sum_open_interest": "oi"})
    m["t"] = pd.to_datetime(m.create_time).astype("datetime64[ns]")
    m = m[m.oi > 0].sort_values("t")
    k = k.sort_values("ts").drop_duplicates("ts").copy()
    k["ts"] = k.ts.astype("datetime64[ns]")
    # OI берём не позже чем за 5 минут до закрытия свечи (без заглядывания вперёд)
    k["t"] = k.ts + pd.Timedelta(minutes=55)
    out = pd.merge_asof(k, m[["t", "oi"]], on="t", direction="backward",
                        tolerance=pd.Timedelta(minutes=30))
    return out.drop(columns="t").reset_index(drop=True)


# ---------------------------------------------------------------- стратегия
def prepare(df):
    prev = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - prev).abs(), (df.low - prev).abs()], axis=1).max(axis=1)
    a = {c: df[c].to_numpy() for c in ["ts", "open", "high", "low", "close"]}
    a["atr"] = tr.rolling(48).mean().to_numpy()
    for k in {p["k"] for p in GRID}:
        a[f"move{k}"] = ((df.close - df.close.shift(k)) / (tr.rolling(48).mean() * np.sqrt(k))).to_numpy()
        a[f"oi{k}"] = (df.oi / df.oi.shift(k) - 1).to_numpy()
        a[f"lo{k}"] = df.low.rolling(k).min().to_numpy()
        a[f"hi{k}"] = df.high.rolling(k).max().to_numpy()
    return a


def signals(a, p):
    k = p["k"]
    flush = a[f"oi{k}"] <= -p["d"]
    side = np.zeros(len(flush), dtype=int)
    side[flush & (a[f"move{k}"] <= -p["m"])] = 1
    side[flush & (a[f"move{k}"] >= p["m"])] = -1
    return side


def simulate(a, i, side, p):
    """Вход по открытию следующей свечи. Возвращает (R, индекс выхода) или None."""
    e = i + 1
    if e + p["h"] >= len(a["open"]) or not np.isfinite(a["atr"][i]):
        return None
    entry, atr, k = a["open"][e], a["atr"][i], p["k"]
    extreme = a[f"lo{k}"][i] if side == 1 else a[f"hi{k}"][i]
    stop = extreme - side * 0.25 * atr
    dist = side * (entry - stop)
    if dist < atr:
        dist = atr
        stop = entry - side * dist
    target = entry + side * TARGET_R * dist
    exit_price, j = None, e
    for j in range(e, e + p["h"]):
        o, h, l = a["open"][j], a["high"][j], a["low"][j]
        if (l <= stop) if side == 1 else (h >= stop):     # стоп проверяем первым
            exit_price = min(o, stop) if side == 1 else max(o, stop)
            break
        if (h >= target) if side == 1 else (l <= target):
            exit_price = target
            break
    if exit_price is None:
        exit_price = a["close"][j]
    hours = j - e + 1
    cost = entry * (2 * COST_SIDE + FUNDING_8H * hours / 8)
    return (side * (exit_price - entry) - cost) / dist, j


def backtest(data, p):
    trades = []
    for sym, a in data.items():
        side, busy = signals(a, p), -1
        for i in np.flatnonzero(side):
            if i <= busy:
                continue
            res = simulate(a, i, side[i], p)
            if res is None:
                continue
            r, j = res
            busy = j
            trades.append((a["ts"][i + 1], a["ts"][j] + np.timedelta64(1, "h"), sym, side[i], r))
    t = pd.DataFrame(trades, columns=["entry", "exit", "sym", "side", "r"])
    return t.sort_values(["entry", "sym"]).reset_index(drop=True)


def portfolio(t):
    """Не больше MAX_OPEN сделок сразу."""
    open_exits, keep = [], []
    for row in t.itertuples():
        open_exits = [x for x in open_exits if x > row.entry]
        keep.append(len(open_exits) < MAX_OPEN)
        if keep[-1]:
            open_exits.append(row.exit)
    return t[np.array(keep, dtype=bool)]


def stats(t, period):
    a, b = (pd.Timestamp(x) for x in PERIODS[period])
    t = portfolio(t[(t.entry >= a) & (t.entry < b)])
    if len(t) < 10:
        return dict(n=len(t), mean=0, pf=0, t=0, dd=0, growth=0)
    r = t.r.to_numpy()
    eq = np.cumprod(1 + RISK * t.sort_values("exit").r.to_numpy())
    peak = np.maximum.accumulate(np.maximum(eq, 1))
    # сделки одной недели зависимы (рынок падает весь сразу) -> t-статистика по неделям
    w = t.groupby(t.entry.dt.to_period("W")).r.agg(["sum", "count"])
    resid = w["sum"] - r.mean() * w["count"]
    se = np.sqrt((resid ** 2).sum()) / len(r)
    loss = -r[r < 0].sum()
    return dict(n=len(r), mean=r.mean(), pf=r[r > 0].sum() / loss if loss else 99,
                t=r.mean() / se if se else 0, dd=(1 - eq / peak).max(), growth=eq[-1] - 1)


def random_benchmark(data, p, t, period, runs=200):
    """Те же монеты, направления и выходы, но моменты входа случайные."""
    a_, b_ = (np.datetime64(x) for x in PERIODS[period])
    sel = t[(t.entry >= a_) & (t.entry < b_)]
    rng = np.random.default_rng(1)
    means = []
    for _ in range(runs):
        rs = []
        for (sym, side), g in sel.groupby(["sym", "side"]):
            a = data[sym]
            idx = np.flatnonzero((a["ts"] >= a_) & (a["ts"] < b_))
            for i in rng.choice(idx, len(g)):
                res = simulate(a, i, side, p)
                if res:
                    rs.append(res[0])
        means.append(np.mean(rs))
    return np.percentile(means, 95)


def show(s):
    return (f"сделок {s['n']:4d} | средняя {s['mean']:+.3f}R | PF {s['pf']:.2f} | "
            f"t {s['t']:+.2f} | просадка {s['dd']:.1%} | капитал {s['growth']:+.1%}")


def research(data):
    rows = []
    for p in GRID:
        t = backtest(data, p)
        tr, ch = stats(t, "train"), stats(t, "check")
        rows.append((p, t, tr, ch))
        print(p, "\n   train:", show(tr), "\n   check:", show(ch))
    ok = [x for x in rows if x[2]["n"] >= 100 and x[3]["n"] >= 40
          and x[2]["mean"] > 0 and x[3]["mean"] > 0]
    print(f"\nПлюс и на train, и на check: {len(ok)} из {len(GRID)}")
    if not ok:
        print("ИТОГ: НЕ ПРОЙДЕНО (нет кандидата). Final не открывался.")
        return False
    p, t, tr, ch = max(ok, key=lambda x: min(x[2]["t"], x[3]["t"]))
    f = stats(t, "final")
    rnd = random_benchmark(data, p, t, "final")
    print(f"\nВыбран: {p}\nFINAL: {show(f)}\nСлучайные входы (95-й процентиль): {rnd:+.3f}R")
    checks = {"сделок >= 60": f["n"] >= 60, "средняя > 0": f["mean"] > 0,
              "PF >= 1.2": f["pf"] >= 1.2, "t >= 1.65": f["t"] >= 1.65,
              "просадка <= 20%": f["dd"] <= 0.20, "лучше случайных входов": f["mean"] > rnd}
    for name, v in checks.items():
        print(f"  [{'OK' if v else '--'}] {name}")
    passed = all(checks.values())
    print("ИТОГ:", "ПРОЙДЕНО" if passed else "НЕ ПРОЙДЕНО")
    return passed


def synthetic(seed):
    rng = np.random.default_rng(seed)
    ts = pd.date_range(START, END, freq="h")
    n = len(ts)
    close = 100 * np.exp(np.cumsum(rng.standard_t(4, n) * 0.006))
    op = np.r_[100, close[:-1]]
    k = pd.DataFrame(dict(ts=ts, open=op, close=close,
                          high=np.maximum(op, close) * (1 + abs(rng.normal(0, 0.003, n))),
                          low=np.minimum(op, close) * (1 - abs(rng.normal(0, 0.003, n)))))
    oi = 1e6 * np.exp(np.cumsum(rng.standard_t(4, n) * 0.01))
    m = pd.DataFrame(dict(create_time=ts + pd.Timedelta(minutes=50), sum_open_interest=oi))
    return merge(k, m)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        data = {s: prepare(synthetic(n)) for n, s in enumerate(SYMBOLS)}
    else:
        data = {s: prepare(load(s)) for s in SYMBOLS}
    research(data)
