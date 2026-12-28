"""Разбор минутных колебаний: что цена делает после резкого рывка (в т.ч. на новостях).

Событие: за 5 минут цена прошла >= Z обычных отклонений при объёме >= 3x.
Считаем ход цены В СТОРОНУ рывка со следующей минуты: плюс = движение продолжается,
минус = откат. Подходящее правило ищем на 2022-2024, а 2025-2026 смотрим один раз
и только для него. Реальных ордеров нет.

    python research.py              # настоящие данные Binance USDT-M
    python research.py --selftest   # случайные данные (не должно пройти)
"""
import io, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd

BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
SYMBOLS = "BTCUSDT ETHUSDT SOLUSDT BNBUSDT XRPUSDT DOGEUSDT ADAUSDT AVAXUSDT LINKUSDT LTCUSDT".split()
START, SPLIT, END = "2022-01", "2025-01-01", "2026-11"
Z_LEVELS = [5, 8]
HORIZONS = [5, 15, 60, 240]     # минут в сделке
COOLDOWN = 240                  # минут между событиями по одной монете
COST = 2 * (0.0005 + 0.0005)    # вход и выход: комиссия + повышенное проскальзывание на рывке


def fetch(url, session):
    for attempt in range(4):
        try:
            r = session.get(url, timeout=120)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            data = z.read(z.namelist()[0])
            d = pd.read_csv(io.BytesIO(data), header=None, skiprows=0 if data[:1].isdigit() else 1,
                            usecols=[0, 1, 4, 5])
            d.columns = ["ts", "open", "close", "vol"]
            return d
        except Exception:
            if attempt == 3:
                raise


def load(symbol):
    import requests
    s = requests.Session()
    months = pd.period_range(START, END, freq="M")
    with ThreadPoolExecutor(8) as ex:
        parts = list(ex.map(lambda m: fetch(f"{BASE}/{symbol}/1m/{symbol}-1m-{m}.zip", s), months))
    d = pd.concat([p for p in parts if p is not None], ignore_index=True)
    d["ts"] = pd.to_datetime(d.ts, unit="us" if d.ts.iloc[0] > 1e14 else "ms")
    print(f"{symbol}: минутных свечей {len(d)}", flush=True)
    return d


def events(d, symbol):
    # полная минутная сетка: пропуски в данных не должны сдвигать время
    d = d.drop_duplicates("ts").set_index("ts").sort_index().asfreq("min")
    close, opn = d.close, d.open.to_numpy()
    r5 = close / close.shift(5) - 1
    sigma = r5.rolling(1440, min_periods=1000).std().shift(5)       # только прошлое
    vol5 = d.vol.rolling(5).sum()
    normal = d.vol.rolling(1440, min_periods=1000).mean().shift(5) * 5
    z, spike = (r5 / sigma).to_numpy(), (vol5 >= 3 * normal).to_numpy()
    rows = []
    for level in Z_LEVELS:
        last = -COOLDOWN
        for i in np.flatnonzero(spike & (np.abs(z) >= level)):
            if i - last < COOLDOWN or i + 1 + max(HORIZONS) >= len(d):
                continue
            last = i
            side = 1 if z[i] > 0 else -1
            entry = opn[i + 1]
            for h in HORIZONS:
                ret = side * (opn[i + 1 + h] / entry - 1)
                if np.isfinite(ret):
                    rows.append((symbol, d.index[i], level, "рост" if side > 0 else "падение", h, ret))
    return pd.DataFrame(rows, columns=["sym", "time", "z", "move", "h", "ret"])


def tstat(x, days):
    """t-статистика по дням: в один день монеты двигаются вместе."""
    n, mean = len(x), x.mean()
    g = pd.DataFrame(dict(x=x.to_numpy() - mean, d=days.to_numpy())).groupby("d").x.sum()
    se = np.sqrt((g ** 2).sum()) / n
    return mean / se if se > 0 else 0.0


def analyze(ev):
    old, new = ev[ev.time < SPLIT], ev[ev.time >= SPLIT]
    print(f"\n2022-2024. Ход в сторону рывка, до издержек (издержки {COST:.2%}):")
    found = []
    for key, g in old.groupby(["z", "move", "h"]):
        mean, t = g.ret.mean(), tstat(g.ret, g.time.dt.date)
        way = 1 if mean > 0 else -1             # по рывку или против
        net = way * mean - COST
        print(f"  Z>={key[0]} {key[1]:8s} {key[2]:3d} мин: событий {len(g):5d} | {mean:+.3%} | "
              f"t {t:+.2f} | после издержек {net:+.3%} ({'по рывку' if way > 0 else 'против'})")
        if len(g) >= 150 and net > 0 and abs(t) >= 3:
            found.append((net, key, way))
    if not found:
        print("\nИТОГ: НЕ НАЙДЕНО правила, которое покрывает издержки. 2025-2026 не открывались.")
        return False
    net, key, way = max(found)
    g = new[(new.z == key[0]) & (new.move == key[1]) & (new.h == key[2])]
    if len(g) < 50:
        print(f"\nИТОГ: НЕ ПОДТВЕРЖДЕНО, в 2025-2026 всего {len(g)} событий")
        return False
    res = way * g.ret - COST
    t = tstat(res, g.time.dt.date)
    print(f"\nВыбрано: Z>={key[0]}, после рывка ({key[1]}) {'по' if way > 0 else 'против'} движению, {key[2]} мин")
    print(f"2025-2026: сделок {len(res)} | средняя после издержек {res.mean():+.3%} | "
          f"прибыльных {(res > 0).mean():.0%} | t {t:+.2f} | худшая {res.min():+.1%}")
    passed = res.mean() > 0 and t >= 2
    print("ИТОГ:", "ПОДТВЕРЖДЕНО" if passed else "НЕ ПОДТВЕРЖДЕНО")
    return passed


def synthetic(seed, plant=0.0):
    rng = np.random.default_rng(seed)
    ts = pd.date_range(START, "2026-11-30 23:59", freq="min")
    n = len(ts)
    ret = rng.normal(0, 0.0008, n)
    vol = rng.lognormal(3, 0.3, n)
    for i in rng.choice(np.arange(2000, n - 500), 1200, replace=False):
        side = rng.choice([-1, 1])
        ret[i] += side * 0.03                           # рывок целиком в одну минуту
        vol[i] *= 40
        ret[i + 5:i + 65] += side * plant / 60          # заложенное продолжение движения
    close = 100 * np.exp(np.cumsum(ret))
    return pd.DataFrame(dict(ts=ts, open=np.r_[100, close[:-1]], close=close, vol=vol))


if __name__ == "__main__":
    test = "--selftest" in sys.argv
    plant = 0.008 if "--plant" in sys.argv else 0.0
    parts = []
    for n, s in enumerate(SYMBOLS):
        parts.append(events(synthetic(n, plant) if test else load(s), s))
    analyze(pd.concat(parts, ignore_index=True))
