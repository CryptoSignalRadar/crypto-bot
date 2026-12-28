"""Перебор пересечений факторов за последние 12 месяцев. Реальных ордеров нет.

1. Для каждого часа по 30 монетам: факторы (низкий / высокий) и чем кончилась бы
   сделка LONG и SHORT (стоп 2 ATR, цель 2R, до 48 часов, после издержек).
2. Перебираются все сочетания до 3 условий; берётся ОДНО лучшее.
3. Тот же перебор на перемешанных исходах показывает, что "находит" чистая случайность.
4. Выбранное правило проверяется на декабре 2026, который в подборе не участвовал.

Когда правило зафиксировано (FROZEN), перебор не делается: считается только оно
на новых данных.
    python research.py              # настоящие данные
    python research.py --selftest   # случайные данные
"""
import io, json, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations_with_replacement
import numpy as np
import pandas as pd

BASE = "https://data.binance.vision/data/futures/um"
SYMBOLS = [c + "USDT" for c in
           ("BTC ETH SOL BNB XRP DOGE ADA AVAX LINK LTC DOT BCH UNI ATOM NEAR FIL ETC TRX XLM AAVE "
            "ALGO SAND MANA CRV COMP SNX GRT DYDX AXS THETA").split()]
WARMUP = "2025-10-01"
SEARCH_FROM, SEARCH_TO = "2025-12-01", "2026-12-01"
COST_SIDE, FUNDING_8H = 0.0008, 0.0001
HOLD, STOP_ATR, TARGET_R = 48, 2.0, 2.0
MIN_HOURS, MIN_TRADES = 1500, 150
SHUFFLES = 20
FROZEN = None        # сюда впишется выбранное правило после прогона
RATIOS = {"count_toptrader_long_short_ratio": "top_acc", "sum_toptrader_long_short_ratio": "top_pos",
          "count_long_short_ratio": "crowd", "sum_taker_long_short_vol_ratio": "taker_ls"}


# ---------------------------------------------------------------- данные
def fetch(url, session):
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


def read_klines(text):
    d = pd.read_csv(io.StringIO(text), header=None, skiprows=0 if text[0].isdigit() else 1).iloc[:, [0, 1, 2, 3, 4, 5, 9]]
    d.columns = ["ts", "open", "high", "low", "close", "vol", "buy"]
    d["ts"] = pd.to_datetime(d.ts, unit="us" if d.ts.iloc[0] > 1e14 else "ms")
    return d


def load(symbol):
    import requests
    s = requests.Session()
    last = pd.Timestamp.now("UTC").tz_localize(None).normalize() - pd.Timedelta(days=1)
    months = pd.period_range(WARMUP, "2026-11-30", freq="M")
    days = pd.date_range("2026-12-01", last)
    with ThreadPoolExecutor(16) as ex:
        kl = list(ex.map(lambda m: fetch(f"{BASE}/monthly/klines/{symbol}/1h/{symbol}-1h-{m}.zip", s), months))
        kl += list(ex.map(lambda d: fetch(
            f"{BASE}/daily/klines/{symbol}/1h/{symbol}-1h-{d:%Y-%m-%d}.zip", s), days))
        mt = list(ex.map(lambda d: fetch(
            f"{BASE}/daily/metrics/{symbol}/{symbol}-metrics-{d:%Y-%m-%d}.zip", s),
            pd.date_range(WARMUP, last)))
    k = pd.concat([read_klines(t) for t in kl if t], ignore_index=True)
    m = pd.concat([pd.read_csv(io.StringIO(t)) for t in mt if t], ignore_index=True)
    print(f"{symbol}: часов {len(k)}, дней с OI {sum(1 for t in mt if t)}", flush=True)
    return assemble(k, m)


def assemble(k, m):
    k = k.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    k["ts"] = k.ts.astype("datetime64[ns]")
    m = m.rename(columns={"sum_open_interest": "oi", **RATIOS})
    m["t"] = pd.to_datetime(m.create_time).astype("datetime64[ns]")
    for c in ["oi", *RATIOS.values()]:
        m[c] = pd.to_numeric(m[c], errors="coerce").where(lambda x: x > 0)
    # значения, известные за 5 минут до закрытия свечи
    k["t"] = (k.ts + pd.Timedelta(minutes=55)).astype("datetime64[ns]")
    out = pd.merge_asof(k, m[["t", "oi", *RATIOS.values()]].sort_values("t"), on="t",
                        direction="backward", tolerance=pd.Timedelta(minutes=30))
    return out.drop(columns="t")


# ---------------------------------------------------------------- факторы и исходы
def features(d, btc):
    c = d.close
    prev = c.shift()
    tr = pd.concat([d.high - d.low, (d.high - prev).abs(), (d.low - prev).abs()], axis=1).max(axis=1)
    atr = tr.rolling(48).mean()
    x = {}
    for n in [1, 4, 24, 72, 168]:
        x[f"ret{n}"] = (c - c.shift(n)) / (atr * np.sqrt(n))
    for n in [4, 24, 72]:
        x[f"oi{n}"] = d.oi / d.oi.shift(n) - 1
    for n in [24, 168]:
        hi, lo = d.high.rolling(n).max(), d.low.rolling(n).min()
        x[f"pos{n}"] = (c - lo) / (hi - lo)
    share = d.buy / d.vol.replace(0, np.nan)
    for n in [1, 24]:
        x[f"buy{n}"] = share.rolling(n).mean()
    x["volume"] = d.vol / d.vol.rolling(168).mean()
    x["atr_rel"] = atr / atr.rolling(720).mean()
    for name in RATIOS.values():
        x[name] = d[name]
        x[name + "_chg"] = d[name] - d[name].shift(24)
    b = btc.set_index("ts")
    for n in [4, 24, 168]:
        x[f"btc_ret{n}"] = (b.close / b.close.shift(n) - 1).reindex(d.ts).to_numpy()
    x["btc_oi24"] = (b.oi / b.oi.shift(24) - 1).reindex(d.ts).to_numpy()
    return pd.DataFrame(x).replace([np.inf, -np.inf], np.nan), atr.to_numpy()


def simulate(a, i, side):
    e = i + 1
    if e + HOLD >= len(a["open"]) or not np.isfinite(a["atr"][i]):
        return None
    entry, dist = a["open"][e], STOP_ATR * a["atr"][i]
    stop, target = entry - side * dist, entry + side * TARGET_R * dist
    price, j = None, e
    for j in range(e, e + HOLD):
        o, h, l = a["open"][j], a["high"][j], a["low"][j]
        if (l <= stop) if side == 1 else (h >= stop):
            price = min(o, stop) if side == 1 else max(o, stop)
            break
        if (h >= target) if side == 1 else (l <= target):
            price = target
            break
    if price is None:
        price = a["close"][j]
    cost = entry * (2 * COST_SIDE + FUNDING_8H * (j - e + 1) / 8)
    return (side * (price - entry) - cost) / dist, j


def prepare(raw):
    data = {}
    for sym, d in raw.items():
        X, atr = features(d, raw["BTCUSDT"])
        a = {c: d[c].to_numpy() for c in ["ts", "open", "high", "low", "close"]}
        a["atr"], a["X"] = atr, X
        for side, name in [(1, "yl"), (-1, "ys")]:
            y = np.full(len(d), np.nan)
            for i in np.flatnonzero(a["ts"] >= np.datetime64(SEARCH_FROM)):
                res = simulate(a, i, side)
                if res:
                    y[i] = res[0]
            a[name] = y
        data[sym] = a
    return data


# ---------------------------------------------------------------- перебор
def condition_matrix(X, cuts):
    cols = []
    for name, (lo, hi) in cuts.items():
        v = X[name].to_numpy()
        cols += [v <= lo, v >= hi]
    return np.column_stack(cols)


def week_sums(B, y, week, nweeks):
    """S[i,j,k,w] - сумма y по часам недели w, где выполнены условия i, j, k."""
    m = B.shape[1]
    S = np.zeros((m, m, m, nweeks), dtype="float32")
    for w in range(nweeks):
        Bw, yw = B[week == w], y[week == w].astype("float32")
        for i in range(m):
            sel = Bw[:, i]
            F = Bw[sel].astype("float32")
            S[i, :, :, w] = (F * yw[sel, None]).T @ F
    return S


def scores(S, N, idx):
    s, n = S[idx].astype("float64"), N[idx].astype("float64")
    total = n.sum(axis=1)
    ok = total >= MIN_HOURS
    mean = np.where(ok, s.sum(axis=1) / np.maximum(total, 1), 0)
    se = np.sqrt(((s - mean[:, None] * n) ** 2).sum(axis=1)) / np.maximum(total, 1)
    return np.where(ok & (se > 0), mean / np.maximum(se, 1e-12), -99), mean, total


def trades(data, rule, cuts_all, start, stop):
    rows = []
    for sym, a in data.items():
        mask = (a["ts"] >= np.datetime64(start)) & (a["ts"] < np.datetime64(stop))
        for name, level, value in rule["conditions"]:
            v = a["X"][name].to_numpy()
            mask &= (v <= value) if level == "низкий" else (v >= value)
        busy = -1
        for i in np.flatnonzero(mask):
            if i <= busy:
                continue
            res = simulate(a, i, rule["side"])
            if res:
                busy = res[1]
                rows.append((a["ts"][i], res[0]))
    return pd.DataFrame(rows, columns=["time", "r"])


def line(t):
    if len(t) == 0:
        return "сделок 0"
    loss = -t.r[t.r < 0].sum()
    return (f"сделок {len(t)} | средняя {t.r.mean():+.3f}R | прибыльных {(t.r > 0).mean():.0%} | "
            f"PF {t.r[t.r > 0].sum() / loss if loss else 99:.2f}")


def search(data):
    syms = list(data)
    ts = np.concatenate([data[s]["ts"] for s in syms])
    X = pd.concat([data[s]["X"] for s in syms], ignore_index=True)
    yl = np.concatenate([data[s]["yl"] for s in syms])
    ys = np.concatenate([data[s]["ys"] for s in syms])
    owner = np.concatenate([np.full(len(data[s]["ts"]), n) for n, s in enumerate(syms)])
    use = (ts >= np.datetime64(SEARCH_FROM)) & (ts < np.datetime64(SEARCH_TO) - np.timedelta64(HOLD + 1, "h")) \
          & np.isfinite(yl) & np.isfinite(ys)
    X, yl, ys, owner = X[use], yl[use], ys[use], owner[use]
    week = ((ts[use] - np.datetime64(SEARCH_FROM)) // np.timedelta64(7, "D")).astype(int)
    nweeks = week.max() + 1
    # границы "низкий/высокий" = нижние и верхние 20% за год подбора
    cuts = {c: (float(X[c].quantile(0.2)), float(X[c].quantile(0.8))) for c in X.columns}
    B = condition_matrix(X, cuts)
    names = [(n, lvl) for n in cuts for lvl in ("низкий", "высокий")]
    m = len(names)
    triples = np.array([t for t in combinations_with_replacement(range(m), 3)])
    # сочетания с повтором (i,i,j) и (i,j,j) - это одна и та же пара
    triples = triples[~((triples[:, 1] == triples[:, 2]) & (triples[:, 0] != triples[:, 1]))]
    idx = tuple(triples.T)
    N = week_sums(B, np.ones(len(yl)), week, nweeks)
    print(f"\nЧасов в подборе {len(yl)}, сочетаний проверяется {2 * len(triples)}")

    results = []
    for side, y in [(1, yl), (-1, ys)]:
        t, mean, total = scores(week_sums(B, y, week, nweeks), N, idx)
        for j in np.argsort(t)[::-1][:300]:
            if mean[j] > 0:
                results.append((t[j], mean[j], int(total[j]), side, sorted(set(triples[j]))))
    results.sort(key=lambda x: -x[0])

    best, shown = None, 0
    print("\nЛучшие сочетания за год подбора:")
    for t, mean, total, side, conds in results:
        rule = {"side": side, "conditions": [[names[c][0], names[c][1],
                round(cuts[names[c][0]][0 if names[c][1] == "низкий" else 1], 6)] for c in conds]}
        tr = trades(data, rule, cuts, SEARCH_FROM, SEARCH_TO)
        if len(tr) < MIN_TRADES or tr.r.mean() <= 0:
            continue
        text = " + ".join(f"{n} {l}" for n, l, _ in rule["conditions"])
        print(f"  {'LONG ' if side == 1 else 'SHORT'} {text}: {line(tr)} | t {t:.2f}")
        best = best or (rule, t)
        shown += 1
        if shown == 5:
            break

    # контроль случайности: исходы каждой монеты сдвигаются во времени на 4-40 недель
    rng = np.random.default_rng(1)
    lucky = []
    for _ in range(SHUFFLES):
        shift = int(rng.integers(4, 40)) * 168
        top = -99
        for y in (yl, ys):
            z = y.copy()
            for n in range(len(syms)):
                z[owner == n] = np.roll(y[owner == n], shift)
            top = max(top, scores(week_sums(B, z, week, nweeks), N, idx)[0].max())
        lucky.append(top)
    print(f"\nПеремешанные данные (без связи с факторами), лучшее t: обычно {np.median(lucky):.2f}, "
          f"в 95% случаев не выше {np.percentile(lucky, 95):.2f}")
    if best is None:
        print("ИТОГ: прибыльного сочетания с достаточным числом сделок нет даже на годе подбора")
        return None
    rule, t = best
    beats = t > np.percentile(lucky, 95)
    print(f"Наше лучшее t: {t:.2f} -> " + ("СИЛЬНЕЕ случайности" if beats else "НЕ ОТЛИЧАЕТСЯ от случайности"))
    print("\nДекабрь 2026 (в подборе не участвовал):", line(trades(data, rule, cuts, SEARCH_TO, "2100-01-01")))
    print("\nПРАВИЛО:", json.dumps(rule, ensure_ascii=False))
    return rule


def synthetic(seed):
    rng = np.random.default_rng(seed)
    ts = pd.date_range(WARMUP, "2026-12-26 23:00", freq="h")
    n = len(ts)
    close = 100 * np.exp(np.cumsum(rng.standard_t(4, n) * 0.006))
    op = np.r_[100, close[:-1]]
    vol = rng.lognormal(5, 0.5, n)
    k = pd.DataFrame(dict(ts=ts, open=op, close=close,
                          high=np.maximum(op, close) * (1 + abs(rng.normal(0, 0.003, n))),
                          low=np.minimum(op, close) * (1 - abs(rng.normal(0, 0.003, n))),
                          vol=vol, buy=vol * rng.uniform(0.3, 0.7, n)))
    m = pd.DataFrame(dict(create_time=ts + pd.Timedelta(minutes=50),
                          sum_open_interest=1e6 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))))
    for col in RATIOS:
        m[col] = np.exp(pd.Series(rng.normal(0, 0.1, n)).ewm(span=24).mean())
    return assemble(k, m)


if __name__ == "__main__":
    test = "--selftest" in sys.argv
    raw = {s: synthetic(n) if test else load(s) for n, s in enumerate(SYMBOLS)}
    data = prepare(raw)
    if FROZEN:
        print("Зафиксированное правило на новых данных:", line(trades(data, FROZEN, None, SEARCH_TO, "2100-01-01")))
    else:
        search(data)
