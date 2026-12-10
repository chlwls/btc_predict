"""Placebo for F_ALL (added AFTER seeing V9 results; diagnostic only).

Shift all flags together by a random number of days (circular, keeps how often and how
together they fire, breaks their timing). If F_ALL's gain is about timing, real >> placebo.
"""
import sys
import numpy as np
import pandas as pd
import btc_v9 as V
B, U = V.B, V.U
from btc_v4 import metrics

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
vol = U.load_daily_volume()
members = {t: s for t, s in U.monthly_members(vol).items() if t < V.END}
syms = sorted({s for v in members.values() for s in v} | {"BTCUSDT"})
panel = B.load_panel(syms); panel = panel[panel.index < V.END]
opens, lows = V.load_ohl(syms); opens, lows = opens.reindex(panel.index), lows.reindex(panel.index)
T = pd.DataFrame({s: B.segment_targets(panel[s]) for s in panel.columns}).where(panel.notna())
flags = pd.read_csv(V.RESULT_DIR / "flags_v9.csv", index_col=0, parse_dates=True)
pit = B.membership_mask(members, panel.index, panel.columns)
setups = {"BTC_TREND": (["BTCUSDT"], None, 1), "V8_PIT_TREND": (list(panel.columns), pit, B.N_SLOTS)}

def dev_sharpe(cols, mask, n, mult):
    hm = mult.reindex(panel.index.normalize()).set_axis(panel.index)
    Tv = T[cols].mul(hm, axis=0)
    mk = mask[cols] if mask is not None else pd.DataFrame(True, index=panel.index, columns=cols)
    W = B.positions(Tv, mk, n_slots=n)
    pnl, expo, _ = V.pnl_with_stop(panel[cols], opens[cols], lows[cols], W, V.DEV_START, V.HOLD_START)
    return metrics(pnl, expo)["sharpe"]

rng = np.random.default_rng(0)
for name, (cols, mask, n) in setups.items():
    reps = N if name == "BTC_TREND" else max(N // 4, 20)
    base = dev_sharpe(cols, mask, n, pd.Series(1.0, index=flags.index))
    real = dev_sharpe(cols, mask, n, V.multipliers(flags)["F_ALL"]) - base
    sims = []
    for _ in range(reps):
        k = int(rng.integers(180, len(flags) - 180))
        f = pd.DataFrame(np.roll(flags.to_numpy(), k, axis=0), index=flags.index, columns=flags.columns)
        sims.append(dev_sharpe(cols, mask, n, V.multipliers(f)["F_ALL"]) - base)
    sims = np.array(sims)
    print(f"{name}: real F_ALL dSharpe {real:+.3f} | placebo mean {sims.mean():+.3f}, 95th pct "
          f"{np.percentile(sims, 95):+.3f} | share of placebos >= real: {(sims >= real).mean():.2f} (n={reps})",
          flush=True)
