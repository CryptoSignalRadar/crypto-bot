"""Стратегия из набора факторов.

Для каждого часа считаются факторы и то, чем закончилась бы сделка LONG и SHORT
(после издержек). Модель учится отличать прибыльные ситуации от убыточных.
Обучение всегда только на прошлом (каждый квартал заново).
Вариант выбирается на dev1+dev2, на final проверяется только ОДИН.

    python factors.py              # настоящий прогон
    python factors.py --selftest   # на случайных данных (не должен пройти)
Нужен research.py рядом (используются издержки, расчёт сделок и критерии).
"""
import io, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import HistGradientBoostingRegressor
import research as R

# Расширение до 30 монет: те же факторы, варианты и критерии.
# Список составлен сегодня, то есть из монет, доживших до сегодняшнего дня.
R.SYMBOLS = R.SYMBOLS + [c + "USDT" for c in
             "DOT BCH UNI ATOM NEAR FIL ETC TRX XLM AAVE ALGO SAND MANA CRV COMP SNX GRT DYDX AXS THETA".split()]
R.PERIODS.update(dev1=("2023-01-01", "2024-07-01"), dev2=("2024-07-01", "2025-09-01"))
HOLD = 48                       # максимум часов в сделке (стоп 2 ATR, цель 2R из research.py)
P = {"h": HOLD}
MODELS = ["linear", "boost"]
THRESHOLDS = [0.05, 0.10, 0.20, 0.30]    # входим, если прогноз (в R) выше порога
RATIOS = {"count_toptrader_long_short_ratio": "top_acc", "sum_toptrader_long_short_ratio": "top_pos",
          "count_long_short_ratio": "crowd", "sum_taker_long_short_vol_ratio": "taker_ls"}


# ---------------------------------------------------------------- данные
def read_klines(text):
    skip = 0 if text[0].isdigit() else 1
    d = pd.read_csv(io.StringIO(text), header=None, skiprows=skip).iloc[:, [0, 1, 2, 3, 4, 5, 9]]
    d.columns = ["ts", "open", "high", "low", "close", "vol", "buy"]
    d["ts"] = pd.to_datetime(d.ts, unit="us" if d.ts.iloc[0] > 1e14 else "ms").astype("datetime64[ns]")
    return d


def asof(k, extra, lag_min, tol):
    """Берёт последнее значение, известное за lag_min минут до закрытия свечи."""
    left = k.assign(t=(k.ts + pd.Timedelta(minutes=60 - lag_min)).astype("datetime64[ns]"))
    extra = extra.assign(t=extra.t.astype("datetime64[ns]")).sort_values("t")
    return pd.merge_asof(left, extra, on="t", direction="backward", tolerance=tol).drop(columns="t")


def load(symbol):
    s = requests.Session()
    months = pd.period_range(R.START, R.END, freq="M")
    days = pd.date_range(R.START, R.END, freq="D")
    with ThreadPoolExecutor(16) as ex:
        kl = list(ex.map(lambda m: R.fetch_csv(
            f"{R.BASE}/monthly/klines/{symbol}/1h/{symbol}-1h-{m}.zip", s), months))
        fu = list(ex.map(lambda m: R.fetch_csv(
            f"{R.BASE}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{m}.zip", s), months))
        mt = list(ex.map(lambda d: R.fetch_csv(
            f"{R.BASE}/daily/metrics/{symbol}/{symbol}-metrics-{d:%Y-%m-%d}.zip", s), days))
    k = pd.concat([read_klines(t) for t in kl if t], ignore_index=True)
    m = pd.concat([pd.read_csv(io.StringIO(t)) for t in mt if t], ignore_index=True)
    f = pd.concat([pd.read_csv(io.StringIO(t)) for t in fu if t], ignore_index=True)
    print(f"{symbol}: свечей {len(k)}, дней с OI {sum(1 for t in mt if t)}, "
          f"месяцев фандинга {sum(1 for t in fu if t)}", flush=True)
    return assemble(k, m, f)


def assemble(k, m, f):
    k = k.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    m = m.rename(columns={"sum_open_interest": "oi", **RATIOS})
    m["t"] = pd.to_datetime(m.create_time)
    for c in ["oi", *RATIOS.values()]:
        m[c] = pd.to_numeric(m[c], errors="coerce").where(lambda x: x > 0)
    f = pd.DataFrame(dict(t=pd.to_datetime(f.calc_time, unit="ms"), funding=f.last_funding_rate))
    k = asof(k, m[["t", "oi", *RATIOS.values()]], 5, pd.Timedelta(minutes=30))
    return asof(k, f, 0, pd.Timedelta(hours=9))


# ---------------------------------------------------------------- факторы
def features(d, btc):
    c = d.close
    prev = c.shift()
    tr = pd.concat([d.high - d.low, (d.high - prev).abs(), (d.low - prev).abs()], axis=1).max(axis=1)
    atr = tr.rolling(48).mean()
    x = {}
    for n in [1, 4, 12, 24, 72, 168]:
        x[f"ret{n}"] = (c - c.shift(n)) / (atr * np.sqrt(n))
    for n in [1, 4, 24, 72]:
        x[f"oi{n}"] = d.oi / d.oi.shift(n) - 1
    for n in [24, 168]:
        hi, lo = d.high.rolling(n).max(), d.low.rolling(n).min()
        x[f"pos{n}"] = (c - lo) / (hi - lo)
    share = d.buy / d.vol.replace(0, np.nan)
    for n in [1, 4, 24]:
        x[f"buy{n}"] = share.rolling(n).mean()
    x["volume"] = d.vol / d.vol.rolling(168).mean()
    x["atr_pct"] = atr / c
    x["atr_rel"] = atr / atr.rolling(720).mean()
    for name in RATIOS.values():
        x[name] = d[name]
        x[name + "_chg"] = d[name] - d[name].shift(24)
    x["funding"] = d.funding
    x["funding_avg"] = d.funding.rolling(72).mean()
    x["hour"] = d.ts.dt.hour
    b = btc.set_index("ts")
    for n in [4, 24, 168]:
        x[f"btc_ret{n}"] = (b.close / b.close.shift(n) - 1).reindex(d.ts).to_numpy()
    x["btc_oi24"] = (b.oi / b.oi.shift(24) - 1).reindex(d.ts).to_numpy()
    return pd.DataFrame(x).replace([np.inf, -np.inf], np.nan).astype("float32"), atr.to_numpy()


def prepare_all(raw):
    data, X = {}, {}
    for sym, d in raw.items():
        X[sym], atr = features(d, raw["BTCUSDT"])
        a = {c: d[c].to_numpy() for c in ["ts", "open", "high", "low", "close"]}
        a["atr"] = atr
        for side, name in [(1, "yl"), (-1, "ys")]:
            y = np.full(len(d), np.nan, dtype="float32")
            for i in range(len(d)):
                res = R.simulate(a, i, side, P)
                if res:
                    y[i] = res[0]
            a[name] = y
        data[sym] = a
    return data, X


# ---------------------------------------------------------------- обучение
def fit_predict(kind, Xtr, ytr, Xte):
    if kind == "boost":
        m = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                          min_samples_leaf=2000, l2_regularization=10.0,
                                          early_stopping=False, random_state=1)
        return m.fit(Xtr, ytr).predict(Xte), m
    mu, sd = np.nanmean(Xtr, axis=0), np.nanstd(Xtr, axis=0) + 1e-9
    z = lambda X: np.nan_to_num(np.clip((X - mu) / sd, -5, 5))
    A = z(Xtr).astype("float64")
    w = np.linalg.solve(A.T @ A + 1000 * np.eye(A.shape[1]), A.T @ (ytr - ytr.mean()))
    return z(Xte) @ w + ytr.mean(), None


def walk_forward(data, X, kind):
    syms = list(data)
    ts = np.concatenate([data[s]["ts"] for s in syms])
    Xa = np.concatenate([X[s].to_numpy() for s in syms])
    out, last = {}, {}
    for name in ["yl", "ys"]:
        y = np.concatenate([data[s][name] for s in syms])
        pred = np.full(len(y), np.nan)
        for start in pd.date_range("2023-01-01", R.END, freq="QS"):
            a, b = np.datetime64(start), np.datetime64(start + pd.DateOffset(months=3))
            # отступ: исход обучающей сделки должен быть известен до начала квартала
            train = (ts < a - np.timedelta64(HOLD + 2, "h")) & np.isfinite(y)
            test = (ts >= a) & (ts < b)
            if test.any():
                pred[test], model = fit_predict(kind, Xa[train], y[train], Xa[test])
                if start == pd.Timestamp("2025-07-01"):
                    last[name] = (model, Xa[test], y[test])
        out[name] = pred
    cut = np.cumsum([len(data[s]["ts"]) for s in syms])[:-1]
    return {s: (l, sh) for s, l, sh in zip(syms, np.split(out["yl"], cut), np.split(out["ys"], cut))}, last


def trades_from(data, preds, thr):
    rows = []
    for sym, a in data.items():
        pl, ps = preds[sym]
        best = np.fmax(pl, ps)
        busy = -1
        for i in np.flatnonzero(best > thr):
            if i <= busy:
                continue
            side = 1 if np.nan_to_num(pl[i], nan=-9) >= np.nan_to_num(ps[i], nan=-9) else -1
            res = R.simulate(a, i, side, P)
            if res is None:
                continue
            busy = res[1]
            rows.append((a["ts"][i + 1], a["ts"][res[1]] + np.timedelta64(1, "h"), sym, side, res[0]))
    t = pd.DataFrame(rows, columns=["entry", "exit", "sym", "side", "r"])
    return t.sort_values(["entry", "sym"]).reset_index(drop=True)


def importance(last, names, top=8):
    """Насколько ухудшается прогноз, если перемешать фактор (данные до final)."""
    rng, score = np.random.default_rng(1), np.zeros(len(names))
    for model, X, y in last.values():
        ok = np.isfinite(y)
        X, y = X[ok], y[ok]
        base = np.mean((model.predict(X) - y) ** 2)
        for j in range(len(names)):
            Z = X.copy()
            Z[:, j] = rng.permutation(Z[:, j])
            score[j] += np.mean((model.predict(Z) - y) ** 2) - base
    return [(names[j], score[j]) for j in np.argsort(score)[::-1][:top]]


def research(data, X):
    rows = []
    for kind in MODELS:
        preds, last = walk_forward(data, X, kind)
        if kind == "boost" and last:
            names = list(next(iter(X.values())).columns)
            print("\nСамые значимые факторы:", ", ".join(n for n, v in importance(last, names) if v > 0))
        for thr in THRESHOLDS:
            t = trades_from(data, preds, thr)
            d1, d2 = R.stats(t, "dev1"), R.stats(t, "dev2")
            rows.append((kind, thr, t, d1, d2))
            print(f"{kind} порог {thr}\n   dev1: {R.show(d1)}\n   dev2: {R.show(d2)}", flush=True)
    ok = [x for x in rows if x[3]["n"] >= 100 and x[4]["n"] >= 40
          and x[3]["mean"] > 0 and x[4]["mean"] > 0]
    print(f"\nПлюс на dev1 и dev2 при достаточном числе сделок (>=100 и >=40): {len(ok)} из {len(rows)}")
    if not ok:
        print("ИТОГ: НЕ ПРОЙДЕНО (нет кандидата). Final не открывался.")
        return False
    kind, thr, t, d1, d2 = max(ok, key=lambda x: min(x[3]["t"], x[4]["t"]))
    f = R.stats(t, "final")
    print(f"\nВыбран: {kind}, порог {thr}\nFINAL: {R.show(f)}")
    if f["n"] < 10:
        print("ИТОГ: НЕ ПРОЙДЕНО (слишком мало сделок)")
        return False
    rnd = R.random_benchmark(data, P, t, "final")
    print(f"Случайные входы (95-й процентиль): {rnd:+.3f}R")
    checks = {"сделок >= 60": f["n"] >= 60, "средняя > 0": f["mean"] > 0,
              "PF >= 1.2": f["pf"] >= 1.2, "t >= 1.65": f["t"] >= 1.65,
              "просадка <= 20%": f["dd"] <= 0.20, "лучше случайных входов": f["mean"] > rnd}
    for name, v in checks.items():
        print(f"  [{'OK' if v else '--'}] {name}")
    passed = all(checks.values())
    print("ИТОГ:", "ПРОЙДЕНО" if passed else "НЕ ПРОЙДЕНО")
    return passed


def synthetic(seed, plant=0.0):
    """Случайные данные. plant > 0: соотношение 'толпы' предсказывает движение цены."""
    rng = np.random.default_rng(seed)
    ts = pd.date_range(R.START, R.END, freq="h")
    n = len(ts)
    crowd = pd.Series(rng.normal(0, 1, n)).ewm(span=24).mean()
    crowd = (crowd / crowd.std()).to_numpy()
    ret = rng.standard_t(4, n) * 0.006 - plant * np.r_[0, crowd[:-1]]
    close = 100 * np.exp(np.cumsum(ret))
    op = np.r_[100, close[:-1]]
    vol = rng.lognormal(5, 0.5, n)
    k = pd.DataFrame(dict(ts=ts, open=op, close=close,
                          high=np.maximum(op, close) * (1 + abs(rng.normal(0, 0.003, n))),
                          low=np.minimum(op, close) * (1 - abs(rng.normal(0, 0.003, n))),
                          vol=vol, buy=vol * rng.uniform(0.3, 0.7, n)))
    m = pd.DataFrame(dict(create_time=ts + pd.Timedelta(minutes=50),
                          sum_open_interest=1e6 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))))
    for col in RATIOS:
        m[col] = np.exp(0.2 * (crowd if col == "count_long_short_ratio" else rng.normal(0, 1, n)))
    f = pd.DataFrame(dict(calc_time=(ts[::8].astype("datetime64[ms]")).astype("int64"),
                          last_funding_rate=rng.normal(0.0001, 0.0002, len(ts[::8]))))
    return assemble(k, m, f)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raw = {s: synthetic(n) for n, s in enumerate(R.SYMBOLS)}
    else:
        raw = {s: load(s) for s in R.SYMBOLS}
    research(*prepare_all(raw))
