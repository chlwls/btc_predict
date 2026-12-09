"""V7: intraday (short-term) strategies vs the frozen daily trend strategy.

  python intraday_v7.py                                  # 1h bars in the repo
  python intraday_v7.py --data data/BTCUSDT_15m.csv      # 15m bars (download_15m.py)

Design fixed BEFORE looking at results (see README_v7.md):
  * long-only spot (Upbit has no shorting), position 0 or 1, no leverage
  * signals use only closed bars; the trade fills at the next bar's open
    (approximated by the signal bar's close, which equals the next open on
    gap-free spot data). The volatility breakout fills at its trigger price.
  * cost per side = Upbit fee 0.05% + slippage 0.05% = 0.10%; stress 0.20%
  * walk-forward: pick the best parameter set of each family by Sharpe on the
    previous 730 days, trade it for the next 90 days, repeat. META picks the
    best family+params the same way. Only out-of-sample (OOS) returns count.
  * benchmark: the frozen daily strategy (paper_trading/strategy_frozen.py)
    and BTC buy & hold on exactly the same OOS days and costs.
  * intraday is "better" only if META beats the daily strategy on OOS Sharpe
    AND max drawdown, AND still has positive net return at 0.20%/side.
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "paper_trading"))
import strategy_frozen as daily  # noqa: E402

DEFAULT_DATA = ROOT.parent / "btc_prediction_v4" / "data" / "btc_usdt_1h_raw.csv"
RESULT_DIR = ROOT / "results"

TRAIN_DAYS = 730
TEST_DAYS = 90
BASE_COST = 0.0010
STRESS_COST = 0.0020


# ---------------------------------------------------------------- data
def load(path):
    df = pd.read_csv(path, usecols=["open_time", "open", "high", "low", "close", "volume"])
    df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
    df = df.drop_duplicates("open_time").set_index("open_time").sort_index()
    step = df.index.to_series().diff().mode().iloc[0]
    full = pd.date_range(df.index[0], df.index[-1], freq=step)
    df = df.reindex(full)
    df["close"] = df["close"].ffill()
    for c in ["open", "high", "low"]:
        df[c] = df[c].fillna(df["close"])
    df["volume"] = df["volume"].fillna(0)
    return df.astype(float), step


# ---------------------------------------------------------------- helpers
def state_machine(entry, exit_):
    """1 after an entry signal until an exit signal (both evaluated at bar close)."""
    e = entry.to_numpy(bool)
    x = exit_.to_numpy(bool)
    pos = np.zeros(len(e))
    p = 0.0
    for i in range(len(e)):
        if p == 0.0 and e[i]:
            p = 1.0
        elif p == 1.0 and x[i]:
            p = 0.0
        pos[i] = p
    return pd.Series(pos, index=entry.index)


def rsi(close, n):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def pos_returns(close, pos, cost):
    """Hourly/bar net returns of a position decided at bar close (held next bar)."""
    held = pos.shift(1).fillna(0)
    ret = close.pct_change().fillna(0)
    turnover = pos.diff().abs().fillna(pos.abs())
    return held * ret - turnover.shift(1).fillna(0) * cost, turnover


# ---------------------------------------------------------------- strategies
# Each returns (net_returns, turnover). Lengths are in HOURS, converted to bars.
def s_donchian(df, bph, cost, n):
    c = df["close"]
    nb, mb = n * bph, (n // 2) * bph
    entry = c > df["high"].rolling(nb).max().shift(1)
    exit_ = c < df["low"].rolling(mb).min().shift(1)
    return pos_returns(c, state_machine(entry, exit_), cost)


def s_ema(df, bph, cost, fast, slow):
    c = df["close"]
    pos = (c.ewm(span=fast * bph, adjust=False).mean()
           > c.ewm(span=slow * bph, adjust=False).mean()).astype(float)
    pos.iloc[: slow * bph] = 0
    return pos_returns(c, pos, cost)


def s_rsi(df, bph, cost, lo, hi, trend):
    c = df["close"]
    r = rsi(c, 14 * bph)
    entry = r < lo
    if trend:
        entry &= c > c.ewm(span=200 * bph, adjust=False).mean()
    return pos_returns(c, state_machine(entry, r > hi), cost)


def s_bband(df, bph, cost, n, k):
    c = df["close"]
    m = c.rolling(n * bph).mean()
    sd = c.rolling(n * bph).std()
    return pos_returns(c, state_machine(c < m - k * sd, c > m), cost)


def s_volbreak(df, bph, cost, k, ma_filter):
    """Volatility breakout on the Upbit day (00:00 UTC = 09:00 KST).
    Buy when price crosses today_open + k * yesterday_range, sell at the day's close."""
    day = df.index.floor("D")
    g = df.groupby(day)
    d = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(),
                      "low": g["low"].min(), "close": g["close"].last()})
    target = d["open"] + k * (d["high"] - d["low"]).shift(1)
    ok = target.notna()
    if ma_filter:
        ok &= d["open"] > d["close"].rolling(5).mean().shift(1)
    tgt = target.where(ok).reindex(day).to_numpy()
    o, h, c = df["open"].to_numpy(), df["high"].to_numpy(), df["close"].to_numpy()
    dayv = day.to_numpy()
    ret = np.zeros(len(df))
    turn = np.zeros(len(df))
    inpos = False
    done = False
    for i in range(len(df)):
        if i > 0 and dayv[i] != dayv[i - 1]:   # new day: position was sold at the previous close
            inpos = False
            done = False
        if inpos:
            ret[i] = c[i] / c[i - 1] - 1
        elif not done and not np.isnan(tgt[i]) and h[i] >= tgt[i]:
            done = True
            fill = max(tgt[i], o[i])
            ret[i] = c[i] / fill - 1 - cost
            turn[i] = 1
            inpos = True
        last_of_day = i == len(df) - 1 or dayv[i + 1] != dayv[i]
        if inpos and last_of_day:
            ret[i] -= cost
            turn[i] += 1
    return pd.Series(ret, index=df.index), pd.Series(turn, index=df.index)


FAMILIES = {
    "DONCHIAN": (s_donchian, [dict(n=n) for n in (24, 48, 96, 168)]),
    "EMA_CROSS": (s_ema, [dict(fast=f, slow=s) for f, s in ((6, 24), (12, 48), (24, 96), (48, 192))]),
    "RSI_REVERT": (s_rsi, [dict(lo=lo, hi=hi, trend=t) for lo in (25, 30) for hi in (50, 60)
                           for t in (False, True)]),
    "BBAND_REVERT": (s_bband, [dict(n=n, k=k) for n in (20, 48) for k in (2.0, 2.5)]),
    "VOL_BREAKOUT": (s_volbreak, [dict(k=k, ma_filter=m) for k in (0.4, 0.5, 0.6) for m in (False, True)]),
}


def s_daily(df, cost):
    """Frozen daily strategy, re-run on this bar size with the same cost."""
    hourly = df["close"].resample("1h").last().ffill()
    target = daily.target_exposure(hourly)
    cur = 0.0
    dec = hourly.index.hour == daily.DECISION_HOUR_UTC
    t = target.to_numpy()
    out = np.zeros(len(t))
    for i in range(len(t)):
        if dec[i]:
            cur = daily.next_position(cur, t[i])
        out[i] = cur
    pos_h = pd.Series(out, index=hourly.index)
    # decided at the close of each hourly bar: on finer bars that is the last sub-bar of the hour
    step = df.index[1] - df.index[0]
    pos_h.index = pos_h.index + pd.Timedelta("1h") - step
    pos = pos_h.reindex(df.index.union(pos_h.index)).ffill().reindex(df.index).fillna(0)
    return pos_returns(df["close"], pos, cost)


# ---------------------------------------------------------------- metrics
def metrics(r, turn, bars_per_year, days):
    eq = (1 + r).cumprod()
    yrs = len(r) / bars_per_year
    cagr = eq.iloc[-1] ** (1 / yrs) - 1 if yrs > 0 else np.nan
    sd = r.std()
    sharpe = r.mean() / sd * np.sqrt(bars_per_year) if sd > 0 else np.nan
    mdd = (eq / eq.cummax() - 1).min()
    return {"CAGR": cagr, "Sharpe": sharpe, "MDD": mdd, "Total": eq.iloc[-1] - 1,
            "trades_per_day": turn.sum() / 2 / max(days, 1),
            "exposure": None}


def sharpe(r, bpy):
    sd = r.std()
    return r.mean() / sd * np.sqrt(bpy) if sd > 0 else -np.inf


# ---------------------------------------------------------------- main
def run(df, step, cost, label):
    bph = int(pd.Timedelta("1h") / step)
    bpy = bph * 24 * 365
    print(f"\n===== {label}: cost {cost:.2%}/side, {bph} bars/hour =====", flush=True)

    rets, turns = {}, {}
    for fam, (fn, grid) in FAMILIES.items():
        for prm in grid:
            key = f"{fam}|" + ",".join(f"{k}={v}" for k, v in prm.items())
            r, t = fn(df, bph, cost, **prm)
            rets[key], turns[key] = r, t
    rets_daily, turn_daily = s_daily(df, cost)
    R = pd.DataFrame(rets)
    T = pd.DataFrame(turns)

    start = df.index[0] + pd.Timedelta(days=TRAIN_DAYS + 120)  # 120d indicator warm-up
    oos = {f: [] for f in list(FAMILIES) + ["META"]}
    oos_t = {f: [] for f in oos}
    picks = []
    t0 = start
    while t0 + pd.Timedelta(days=30) < df.index[-1]:
        t1 = min(t0 + pd.Timedelta(days=TEST_DAYS), df.index[-1] + step)
        tr = (R.index >= t0 - pd.Timedelta(days=TRAIN_DAYS)) & (R.index < t0)
        te = (R.index >= t0) & (R.index < t1)
        sh = R[tr].apply(lambda s: sharpe(s, bpy))
        for fam in FAMILIES:
            best = sh[[k for k in sh.index if k.startswith(fam + "|")]].idxmax()
            oos[fam].append(R.loc[te, best])
            oos_t[fam].append(T.loc[te, best])
        best = sh.idxmax()
        oos["META"].append(R.loc[te, best])
        oos_t["META"].append(T.loc[te, best])
        picks.append({"test_start": t0.date(), "meta_pick": best, "train_sharpe": round(sh.max(), 2)})
        t0 = t1

    rows = []
    oos_idx = pd.concat(oos["META"]).index
    days = (oos_idx[-1] - oos_idx[0]).days
    for name in oos:
        r = pd.concat(oos[name]); t = pd.concat(oos_t[name])
        rows.append({"strategy": name, **metrics(r, t, bpy, days)})
    for name, r, t in [("DAILY_TREND (frozen)", rets_daily, turn_daily),
                       ("BTC_BUY_HOLD", df["close"].pct_change().fillna(0), pd.Series(0.0, index=df.index))]:
        rows.append({"strategy": name, **metrics(r.loc[oos_idx], t.loc[oos_idx], bpy, days)})
    res = pd.DataFrame(rows).drop(columns="exposure")
    # gross check: how much did intraday make before costs?
    pd.set_option("display.width", 160)
    print(f"OOS period: {oos_idx[0].date()} -> {oos_idx[-1].date()} ({days} days)")
    print(res.to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
    return res, pd.DataFrame(picks), (R, T, rets_daily, oos, bpy)


def yearly(oos_meta, daily_r, bh):
    m = pd.concat(oos_meta)
    out = pd.DataFrame({
        "META_intraday": (1 + m).groupby(m.index.year).prod() - 1,
        "DAILY_TREND": (1 + daily_r.loc[m.index]).groupby(m.index.year).prod() - 1,
        "BTC_BUY_HOLD": (1 + bh.loc[m.index]).groupby(m.index.year).prod() - 1,
    })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    a = ap.parse_args()
    df, step = load(a.data)
    tag = f"{int(step / pd.Timedelta('1min'))}m"
    print(f"data: {a.data}\n{len(df):,} bars of {step}, {df.index[0]} -> {df.index[-1]}")
    RESULT_DIR.mkdir(exist_ok=True)

    base, picks, (R, T, daily_r, oos, bpy) = run(df, step, BASE_COST, "BASE")
    stress, _, _ = run(df, step, STRESS_COST, "STRESS")
    zero, _, _ = run(df, step, 0.0, "NO COST (gross, for reference)")

    yr = yearly(oos["META"], daily_r, df["close"].pct_change().fillna(0))
    print("\n===== Calendar-year OOS returns (base cost) =====")
    print(yr.to_string(float_format=lambda x: f"{x:+.1%}"))
    print("\n===== META picks per 90-day window =====")
    print(picks.to_string(index=False))

    base.to_csv(RESULT_DIR / f"wf_base_{tag}.csv", index=False)
    stress.to_csv(RESULT_DIR / f"wf_stress_{tag}.csv", index=False)
    zero.to_csv(RESULT_DIR / f"wf_gross_{tag}.csv", index=False)
    picks.to_csv(RESULT_DIR / f"wf_picks_{tag}.csv", index=False)
    yr.to_csv(RESULT_DIR / f"wf_yearly_{tag}.csv")

    b = base.set_index("strategy")
    s = stress.set_index("strategy")
    m, d = b.loc["META"], b.loc["DAILY_TREND (frozen)"]
    better = (m["Sharpe"] > d["Sharpe"]) and (m["MDD"] > d["MDD"]) and (s.loc["META", "Total"] > 0)
    print("\n===== VERDICT =====")
    print(f"META intraday  Sharpe {m['Sharpe']:.2f}  MDD {m['MDD']:.1%}  CAGR {m['CAGR']:.1%}  "
          f"trades/day {m['trades_per_day']:.2f}")
    print(f"DAILY_TREND    Sharpe {d['Sharpe']:.2f}  MDD {d['MDD']:.1%}  CAGR {d['CAGR']:.1%}  "
          f"trades/day {d['trades_per_day']:.2f}")
    print(f"META at 0.20%/side total return: {s.loc['META', 'Total']:.1%}")
    print("Intraday BETTER than daily -> consider a dry-run bot" if better
          else "Intraday NOT better than daily -> keep the daily strategy")


if __name__ == "__main__":
    main()
