"""V8: the frozen trend rule on a point-in-time universe (monthly top-10 by 30-day quote volume).

Pre-registered in README_v8.md before any result was seen. Run download_v8.py first.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "paper_trading"))
sys.path.insert(0, str(ROOT.parent / "btc_prediction_v4"))
sys.path.insert(0, str(ROOT.parent / "btc_prediction_v5"))
import strategy_frozen as S  # noqa: E402
import portfolio_frozen as PF  # noqa: E402
from btc_v4 import metrics, bootstrap_sharpe, daily  # noqa: E402
from btc_v5 import GATE, losing_quarters  # noqa: E402
import universe as U  # noqa: E402

RESULT_DIR = ROOT / "results"
DEV_START = pd.Timestamp("2018-08-18")
HOLD_START = pd.Timestamp("2026-04-10")
END = pd.Timestamp("2026-12-01")
MAX_FILL_HOURS = 72
N_SLOTS = U.TOP_N
LOW_COST = {"BTCUSDT": 0.0015, "ETHUSDT": 0.0015}
DEFAULT_COST = 0.0020


def log(msg):
    print(f"[V8] {msg}", flush=True)


# ------------------------------------------------------------------ data

def clean_hourly(s):
    """Gap-free hourly series; gaps <= 72h forward-filled, longer gaps left NaN (= separate listings)."""
    s = s[~s.index.duplicated()].sort_index()
    full = s.reindex(pd.date_range(s.index[0], s.index[-1], freq="1h"))
    na = full.isna()
    run = (na != na.shift()).cumsum()
    run_len = na.groupby(run).transform("sum")
    long_gap = na & (run_len > MAX_FILL_HOURS)
    out = full.ffill()
    out[long_gap] = np.nan
    return out


def load_panel(symbols, hourly_dir=U.HOURLY_DIR):
    closes = {}
    for sym in symbols:
        p = hourly_dir / f"{sym}_1h.csv"
        if not p.exists():
            log(f"missing hourly data: {sym}")
            continue
        d = pd.read_csv(p, usecols=["open_time", "close"], parse_dates=["open_time"])
        closes[sym] = clean_hourly(d.set_index("open_time")["close"].astype(float))
    panel = pd.DataFrame(closes).sort_index()
    return panel.reindex(pd.date_range(panel.index[0], panel.index[-1], freq="1h"))


def segment_targets(close):
    """Frozen target computed separately on each contiguous run (a long gap restarts the signal)."""
    valid = close.notna()
    run = (valid != valid.shift()).cumsum()
    parts = [S.target_exposure(seg) for _, seg in close[valid].groupby(run[valid])]
    t = pd.concat(parts) if parts else pd.Series(dtype=float)
    return t.reindex(close.index)


def membership_mask(members, index, columns):
    """bool [hour x symbol]: True while the symbol is in that month's top-N list."""
    mask = pd.DataFrame(False, index=index, columns=columns)
    months = sorted(members)
    for i, t in enumerate(months):
        nxt = months[i + 1] if i + 1 < len(months) else index[-1] + pd.Timedelta("1h")
        rows = (index >= t) & (index < nxt)
        cols = [s for s in members[t] if s in columns]
        mask.loc[rows, cols] = True
    return mask


# ------------------------------------------------------------- positions

def positions(T, mask, n_slots=N_SLOTS, use_trend=True):
    """Per-coin weights (fraction of capital), changed only at the 00:00 UTC decision bar.

    T: frozen targets [hour x symbol] (NaN = no valid signal). mask: membership.
    Each member gets one of n_slots fixed slots; non-members and invalid signals are sold.
    """
    decision = T.index.hour == S.DECISION_HOUR_UTC
    tv, mv = T.to_numpy(), mask.to_numpy()
    w = np.zeros(T.shape)
    cur = np.zeros(T.shape[1])
    for i in range(len(T)):
        if decision[i]:
            for j in range(T.shape[1]):
                if not mv[i, j] or np.isnan(tv[i, j]):
                    cur[j] = 0.0
                elif use_trend:
                    cur[j] = S.next_position(cur[j], tv[i, j])
                else:
                    cur[j] = 1.0
        w[i] = cur / n_slots
    return pd.DataFrame(w, index=T.index, columns=T.columns)


def backtest(panel, W, start, end, cost_mult=1.0):
    m = (panel.index >= start) & (panel.index < end)
    R = (panel / panel.shift(1) - 1)[m].fillna(0.0)  # no return across NaN (gaps, listings)
    W = W[m]
    prev = W.shift(1).fillna(0.0)
    costs = pd.Series({c: LOW_COST.get(c, DEFAULT_COST) * cost_mult for c in W.columns})
    pnl = (prev * R).sum(axis=1) - ((W - prev).abs() * costs).sum(axis=1)
    return pnl, W.sum(axis=1)


def evaluate(pnl, expo):
    m = metrics(pnl, expo)
    m["sharpe_p05"], m["sharpe_p50"], m["sharpe_p95"] = bootstrap_sharpe(pnl)
    m["losing_quarters"], m["quarters"] = losing_quarters(pnl)
    return m


# ------------------------------------------------------------------ main

def main():
    RESULT_DIR.mkdir(exist_ok=True)
    vol = U.load_daily_volume()
    members = {t: s for t, s in U.monthly_members(vol).items() if t < END}
    members_up = {t: s for t, s in U.monthly_members(vol, allowed_bases=U.upbit_krw_bases()).items()
                  if t < END}
    U.members_table(members).to_csv(RESULT_DIR / "members_v8.csv", index=False)
    U.members_table(members_up).to_csv(RESULT_DIR / "members_upbit_v8.csv", index=False)

    syms = sorted({s for m in (members, members_up) for v in m.values() for s in v} | set(PF.UNIVERSE))
    panel = load_panel(syms)
    panel = panel[panel.index < END]
    log(f"{len(vol.columns)} USDT pairs ranked, {len(panel.columns)} hourly series, "
        f"{panel.index[0]} -> {panel.index[-1]}")
    ever = sorted({s for v in members.values() for s in v})
    log(f"{len(ever)} coins were ever in the monthly top {N_SLOTS}")

    T = pd.DataFrame({s: segment_targets(panel[s]) for s in panel.columns})
    alive = panel.notna()
    T = T.where(alive)
    v6 = [s for s in PF.UNIVERSE if s in panel.columns]
    v6_mask = pd.DataFrame(False, index=panel.index, columns=panel.columns)
    v6_mask[v6] = True

    def v6_positions():
        """V6 exactly: N = number of V6 coins with a valid signal at each decision."""
        decision = panel.index.hour == S.DECISION_HOUR_UTC
        tv = T[v6].to_numpy()
        w = np.zeros(tv.shape)
        cur = np.zeros(len(v6))
        n = 1
        for i in range(len(tv)):
            if decision[i]:
                valid = ~np.isnan(tv[i])
                n = max(int(valid.sum()), 1)
                for j in range(len(v6)):
                    cur[j] = S.next_position(cur[j], tv[i, j]) if valid[j] else 0.0
            w[i] = cur / n
        return pd.DataFrame(w, index=panel.index, columns=v6)

    pit = membership_mask(members, panel.index, panel.columns)
    up = membership_mask(members_up, panel.index, panel.columns)
    ones = pd.DataFrame(1.0, index=panel.index, columns=panel.columns).where(T.notna())
    btc = pd.DataFrame(0.0, index=panel.index, columns=panel.columns)
    btc_mask = btc.astype(bool)
    btc_mask["BTCUSDT"] = True
    strategies = {
        "BTC_BUY_HOLD": btc.assign(BTCUSDT=1.0),
        "BTC_TREND": positions(T, btc_mask, n_slots=1),
        "V6_FIXED_TREND": v6_positions().reindex(columns=panel.columns, fill_value=0.0),
        "V8_PIT_EW": positions(ones, pit, use_trend=False),
        "V8_PIT_TREND": positions(T, pit),
        "V8_UPBIT_TREND": positions(T, up),
    }

    periods = {"dev": (DEV_START, HOLD_START), "holdout": (HOLD_START, END)}
    rows, res = [], {}
    for per, (s, e) in periods.items():
        res[per] = {}
        for name, W in strategies.items():
            for mult in ([1.0, 2.0] if per == "dev" else [1.0]):
                m = evaluate(*backtest(panel, W, s, e, mult))
                label = name if mult == 1.0 else f"{name}@2xcost"
                if mult == 1.0:
                    res[per][name] = m
                rows.append({"period": per, "strategy": label, **m})
    summary = pd.DataFrame(rows)
    summary.to_csv(RESULT_DIR / "summary_v8.csv", index=False)

    dev = res["dev"]
    bh = dev["BTC_BUY_HOLD"]
    score = pd.DataFrame({n: {k: bool(fn(m, bh)) for k, fn in GATE.items()} for n, m in dev.items()}).T
    score["PASS(1-5)"] = score.all(axis=1)
    p, ew = dev["V8_PIT_TREND"], dev["V8_PIT_EW"]
    trend_effect = p["sharpe"] > ew["sharpe"] and abs(p["max_drawdown"]) <= 0.75 * abs(ew["max_drawdown"])
    bias = dev["V6_FIXED_TREND"]["sharpe"] - p["sharpe"]
    score.to_csv(RESULT_DIR / "scorecard_v8.csv")

    # Yearly returns (dev + holdout) and what the delisted / reused tickers contributed.
    yearly = {}
    for name, W in strategies.items():
        pnl, _ = backtest(panel, W, DEV_START, END)
        yearly[name] = (1 + daily(pnl)).resample("YE").prod() - 1
    yearly = pd.DataFrame(yearly)
    yearly.index = yearly.index.year
    yearly.to_csv(RESULT_DIR / "yearly_v8.csv")

    W = strategies["V8_PIT_TREND"]
    R = (panel / panel.shift(1) - 1).fillna(0.0)
    m = (panel.index >= DEV_START) & (panel.index < END)
    contrib = (W.shift(1).fillna(0.0) * R)[m].sum().sort_values()
    months_in = U.members_table(members).groupby("symbol").size()
    coin_table = pd.DataFrame({"months_in_top10": months_in, "sum_return_contrib": contrib}).dropna(
        subset=["months_in_top10"]).sort_values("sum_return_contrib")
    coin_table.to_csv(RESULT_DIR / "coin_contrib_v8.csv")

    fig, ax = plt.subplots(figsize=(12, 6))
    for name, Wn in strategies.items():
        pnl, _ = backtest(panel, Wn, DEV_START, END)
        ax.plot(pnl.index, (1 + pnl).cumprod(), label=name, lw=1.8 if name == "V8_PIT_TREND" else 1.0)
    ax.axvline(HOLD_START, color="grey", ls="--", lw=1)
    ax.set_yscale("log")
    ax.set_title("V8 - equity net of costs (log); dashed = holdout start")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(RESULT_DIR / "equity_v8.png", dpi=130)
    plt.close(fig)

    last = sorted(members)[-1]
    latest = {"month": str(last.date()), "top10": members[last],
              "upbit_top10": members_up.get(last, []),
              "weights_at_end": {k: round(float(v), 4) for k, v in W.iloc[-1].items() if v > 0}}
    (RESULT_DIR / "latest_v8.json").write_text(json.dumps(latest, indent=2))

    pd.set_option("display.width", 240)
    show = ["strategy", "total_return", "cagr", "sharpe", "sharpe_p05", "max_drawdown", "calmar",
            "avg_exposure", "turnover_per_year", "losing_quarters", "quarters"]
    for per in periods:
        log(f"===== {per.upper()} =====")
        print(summary[summary.period == per][show].round(3).to_string(index=False))
    log("===== SCORECARD (dev, vs BTC buy&hold) =====")
    print(score.to_string())
    log(f"trend effect (V8_PIT_TREND vs V8_PIT_EW: higher Sharpe and |MDD| <= 0.75x): {trend_effect}")
    log(f"survivorship bias estimate (V6_FIXED - V8_PIT Sharpe, dev): {bias:+.3f}")
    log("===== YEARLY =====")
    print(yearly.round(3).to_string())
    log("===== COINS: most negative / most positive contribution (V8_PIT_TREND) =====")
    print(pd.concat([coin_table.head(8), coin_table.tail(8)]).round(3).to_string())
    log("===== LATEST =====")
    print(json.dumps(latest, indent=2))


if __name__ == "__main__":
    main()
