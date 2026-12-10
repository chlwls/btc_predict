"""V9: the live -8% stop-loss and macro / flow risk-off filters on top of the frozen trend rule.

Pre-registered in README_v9.md before any result was seen.
Needs: btc_prediction_v8 data (download_v8.py) and data/ from download_v9.py.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
V8 = ROOT.parent / "btc_prediction_v8"
sys.path.insert(0, str(V8))
import btc_v8 as B  # noqa: E402  (also puts paper_trading, v4, v5 on the path)
import universe as U  # noqa: E402
from btc_v4 import metrics  # noqa: E402

DATA = ROOT / "data"
RESULT_DIR = ROOT / "results"
DEV_START, HOLD_START, END = B.DEV_START, B.HOLD_START, B.END
DEV_MID = pd.Timestamp("2022-06-14")
STOP_PCT = 0.08
CUT = 0.5


def log(msg):
    print(f"[V9] {msg}", flush=True)


# ------------------------------------------------------------- risk-off flags (daily, by decision date)

def asof(series, when):
    """Last value with index <= when (series sorted by date)."""
    s = series[series.index <= when]
    return s.iloc[-1] if len(s) else np.nan


def change_flag(series, days, lag_days, sign, dates):
    """flag[d] = sign * (x(d - lag) - x(d - lag - days)) > 0, using only observations available at d."""
    out = {}
    for d in dates:
        now = asof(series, d - pd.Timedelta(days=lag_days))
        then = asof(series, d - pd.Timedelta(days=lag_days + days))
        out[d] = np.nan if np.isnan(now) or np.isnan(then) else float(sign * (now - then) > 0)
    return pd.Series(out)


def load_flags(dates):
    def read(name, col="value", date_col="date"):
        d = pd.read_csv(DATA / name, parse_dates=[date_col])
        return d.set_index(date_col)[col].astype(float).sort_index()

    flags = pd.DataFrame(index=dates)
    flags["F_DOLLAR"] = change_flag(read("fred_DTWEXBGS.csv"), 60, 9, +1, dates)
    flags["F_RATES"] = change_flag(read("fred_DGS2.csv"), 60, 3, +1, dates)
    flags["F_STABLE"] = change_flag(read("stablecoins_total.csv", "total_usd"), 30, 1, -1, dates)

    cb = read("coinbase_btcusd_1d.csv", "close")
    bn = pd.read_csv(U.DAILY_DIR / "BTCUSDT.csv", usecols=["open_time", "close"], parse_dates=["open_time"])
    bn = bn.set_index("open_time")["close"].astype(float)
    prem = (cb / bn - 1).dropna()
    prem7 = prem.rolling("7D").mean()           # day t covers t-6..t; complete once day t closes
    cnt = prem.rolling("7D").count()
    prem7 = prem7[cnt >= 5]
    flags["F_CBPREM"] = [float(asof(prem7, d - pd.Timedelta(days=1)) < 0)
                         if not np.isnan(asof(prem7, d - pd.Timedelta(days=1))) else np.nan for d in dates]

    f = pd.read_csv(DATA / "funding_btcusdt.csv", parse_dates=["time"]).set_index("time")["rate"]
    fund = []
    for d in dates:
        past = f[(f.index < d) & (f.index >= d - pd.Timedelta(days=7))]
        fund.append(past.mean() if len(past) >= 15 else np.nan)
    fund7 = pd.Series(fund, index=dates)
    hist = fund7.shift(1).rolling(365, min_periods=365).quantile(0.90)  # strictly earlier days
    flags["F_FUNDING"] = (fund7 > hist).astype(float).where(hist.notna() & fund7.notna())
    return flags


def multipliers(flags):
    m = {name: 1.0 - CUT * flags[name].fillna(0.0) for name in flags.columns}
    share = flags.mean(axis=1, skipna=True).fillna(0.0)  # share of available flags that are on
    m["F_ALL"] = 1.0 - CUT * share
    return pd.DataFrame(m)


# ------------------------------------------------------------- stop-loss backtest

def load_ohl(symbols):
    """Hourly open / low aligned with btc_v8.load_panel (same gap rule)."""
    opens, lows = {}, {}
    for sym in symbols:
        d = pd.read_csv(U.HOURLY_DIR / f"{sym}_1h.csv", usecols=["open_time", "open", "low"],
                        parse_dates=["open_time"]).set_index("open_time")
        opens[sym] = B.clean_hourly(d["open"].astype(float))
        lows[sym] = B.clean_hourly(d["low"].astype(float))
    return pd.DataFrame(opens), pd.DataFrame(lows)


def pnl_with_stop(close, open_, low, W, start, end, stop=None, cost_mult=1.0):
    """Hourly pnl. W = target weights set at decision bars (held from the next bar).

    With stop: a coin held at weight w is sold for the rest of the day when a bar's low touches
    ref * (1 - stop), ref = close of the decision bar; fill = min(open, ref*(1-stop)).
    The strategy's own state is unchanged, so at the next decision it is bought back.
    """
    idx = close.index
    C, O, L = close.to_numpy(), open_.reindex(idx).to_numpy(), low.reindex(idx).to_numpy()
    H = W.shift(1).fillna(0.0).to_numpy(copy=True)         # weight held during each bar
    R = np.nan_to_num(C / np.vstack([np.full(C.shape[1], np.nan), C[:-1]]) - 1)
    n_stops = 0
    if stop is not None:
        dec = np.flatnonzero(idx.hour == B.S.DECISION_HOUR_UTC)
        for k, i in enumerate(dec):
            last = dec[k + 1] if k + 1 < len(dec) else len(idx) - 1
            ref = C[i]
            for j in np.flatnonzero(H[i + 1] > 0) if i + 1 < len(idx) else []:
                lvl = ref[j] * (1 - stop)
                if np.isnan(lvl):
                    continue
                for t in range(i + 1, last + 1):
                    if not np.isnan(L[t, j]) and L[t, j] <= lvl:
                        fill = min(O[t, j], lvl) if not np.isnan(O[t, j]) else lvl
                        R[t, j] = fill / C[t - 1, j] - 1
                        H[t + 1:last + 1, j] = 0.0
                        n_stops += 1
                        break
    costs = np.array([B.LOW_COST.get(c, B.DEFAULT_COST) * cost_mult for c in W.columns])
    dH = np.abs(np.diff(np.vstack([np.zeros(H.shape[1]), H]), axis=0))
    pnl = pd.Series((H * R).sum(axis=1) - (dH * costs).sum(axis=1), index=idx)
    expo = pd.Series(H.sum(axis=1), index=idx)
    m = (idx >= start) & (idx < end)
    return pnl[m], expo[m], n_stops


# ------------------------------------------------------------------ main

def main():
    RESULT_DIR.mkdir(exist_ok=True)
    vol = U.load_daily_volume()
    members = {t: s for t, s in U.monthly_members(vol).items() if t < END}
    syms = sorted({s for v in members.values() for s in v} | {"BTCUSDT"})
    panel = B.load_panel(syms)
    panel = panel[panel.index < END]
    opens, lows = load_ohl(syms)
    opens, lows = opens.reindex(panel.index), lows.reindex(panel.index)
    T = pd.DataFrame({s: B.segment_targets(panel[s]) for s in panel.columns}).where(panel.notna())

    dates = pd.date_range(DEV_START - pd.Timedelta(days=400), END, freq="D")
    flags = load_flags(dates)
    flags.to_csv(RESULT_DIR / "flags_v9.csv")
    mult = multipliers(flags)
    hourly_mult = mult.reindex(panel.index.normalize()).set_axis(panel.index)

    pit = B.membership_mask(members, panel.index, panel.columns)
    btc_mask = pd.DataFrame(False, index=panel.index, columns=panel.columns)
    btc_mask["BTCUSDT"] = True
    bases = {"BTC_TREND": (btc_mask, 1), "V8_PIT_TREND": (pit, B.N_SLOTS)}

    periods = {"dev": (DEV_START, HOLD_START), "dev_1st": (DEV_START, DEV_MID),
               "dev_2nd": (DEV_MID, HOLD_START), "holdout": (HOLD_START, END)}
    rows = []
    for base, (mask, n) in bases.items():
        variants = {"BASE": (T, None), "STOP8": (T, STOP_PCT)}
        for f in mult.columns:
            variants[f] = (T.mul(hourly_mult[f], axis=0), None)
        for var, (Tv, stop) in variants.items():
            W = B.positions(Tv, mask, n_slots=n)
            for per, (s, e) in periods.items():
                pnl, expo, n_stops = pnl_with_stop(panel, opens, lows, W, s, e, stop)
                m = metrics(pnl, expo)
                rows.append({"base": base, "variant": var, "period": per, "sharpe": m["sharpe"],
                             "cagr": m["cagr"], "max_drawdown": m["max_drawdown"],
                             "avg_exposure": m["avg_exposure"], "turnover_per_year": m["turnover_per_year"],
                             "stops": n_stops})
            log(f"{base:13s} {var:9s} done")
    res = pd.DataFrame(rows)
    res.to_csv(RESULT_DIR / "summary_v9.csv", index=False)

    verdict = []
    for base in bases:
        r = res[res.base == base].set_index(["variant", "period"])
        b = lambda p, k: r.loc[("BASE", p), k]  # noqa: E731
        for var in r.index.get_level_values(0).unique():
            if var == "BASE":
                continue
            v = lambda p, k: r.loc[(var, p), k]  # noqa: E731
            c1 = v("dev", "sharpe") > b("dev", "sharpe")
            c2 = abs(v("dev", "max_drawdown")) <= abs(b("dev", "max_drawdown"))
            c3 = v("dev_1st", "sharpe") > b("dev_1st", "sharpe") and v("dev_2nd", "sharpe") > b("dev_2nd", "sharpe")
            verdict.append({"base": base, "variant": var,
                            "d_sharpe_dev": v("dev", "sharpe") - b("dev", "sharpe"),
                            "d_mdd_dev": v("dev", "max_drawdown") - b("dev", "max_drawdown"),
                            "d_sharpe_1st": v("dev_1st", "sharpe") - b("dev_1st", "sharpe"),
                            "d_sharpe_2nd": v("dev_2nd", "sharpe") - b("dev_2nd", "sharpe"),
                            "d_sharpe_holdout": v("holdout", "sharpe") - b("holdout", "sharpe"),
                            "1_sharpe": c1, "2_mdd": c2, "3_both_halves": c3, "HELPS": c1 and c2 and c3})
    verdict = pd.DataFrame(verdict)
    verdict.to_csv(RESULT_DIR / "verdict_v9.csv", index=False)
    both = verdict.groupby("variant")["HELPS"].all()

    pd.set_option("display.width", 240)
    on = flags[(flags.index >= DEV_START) & (flags.index < HOLD_START)].mean()
    log("share of dev days each flag was on: " + ", ".join(f"{k} {v:.0%}" for k, v in on.items()))
    for base in bases:
        log(f"===== {base} =====")
        t = res[(res.base == base)].pivot(index="variant", columns="period", values="sharpe")
        t["mdd_dev"] = res[(res.base == base) & (res.period == "dev")].set_index("variant")["max_drawdown"]
        t["cagr_dev"] = res[(res.base == base) & (res.period == "dev")].set_index("variant")["cagr"]
        t["exposure_dev"] = res[(res.base == base) & (res.period == "dev")].set_index("variant")["avg_exposure"]
        t["stops_dev"] = res[(res.base == base) & (res.period == "dev")].set_index("variant")["stops"]
        print(t[["dev", "dev_1st", "dev_2nd", "holdout", "mdd_dev", "cagr_dev", "exposure_dev",
                 "stops_dev"]].round(3).to_string())
    log("===== VERDICT (vs BASE of the same strategy) =====")
    print(verdict.round(3).to_string(index=False))
    log("helps on BOTH base strategies: " + ", ".join(f"{k}={v}" for k, v in both.items()))
    stop_bad = not verdict[verdict.variant == "STOP8"]["1_sharpe"].any()
    log(f"pre-registered rule: turn off the live -8% stop-loss -> {stop_bad}")


if __name__ == "__main__":
    main()
