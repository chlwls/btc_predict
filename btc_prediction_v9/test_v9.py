"""Offline checks for V9 (no network). python test_v9.py"""
import numpy as np
import pandas as pd

import btc_v9 as V


def frame(vals, idx):
    return pd.DataFrame({"X": vals}, index=idx)


def test_stop_fill_and_rebuy():
    idx = pd.date_range("2021-01-01", periods=72, freq="1h")      # decisions at 0, 24, 48
    close = np.full(72, 100.0)
    close[30:48] = 90.0                                           # drops on day 2
    low = close.copy()
    low[30] = 89.0                                                # touches 92 in bar 30 (open 100)
    opn = np.r_[100.0, close[:-1]]
    W = frame(np.full(72, 0.5), idx)
    C, O, L = frame(close, idx), frame(opn, idx), frame(low, idx)
    pnl0, _, n0 = V.pnl_with_stop(C, O, L, W, idx[0], idx[-1] + pd.Timedelta("1h"), None, 0)
    pnl1, expo1, n1 = V.pnl_with_stop(C, O, L, W, idx[0], idx[-1] + pd.Timedelta("1h"), 0.08, 0)
    assert n0 == 0 and n1 == 1
    assert abs(pnl0.iloc[30] - 0.5 * (90 / 100 - 1)) < 1e-12     # no stop: full -10%
    assert abs(pnl1.iloc[30] - 0.5 * (92 / 100 - 1)) < 1e-12     # stop fills at 92
    assert expo1.iloc[31:49].max() == 0.0                         # flat until next decision (bar 48)
    assert expo1.iloc[49] == 0.5                                  # bought back after it


def test_gap_down_fills_at_open():
    idx = pd.date_range("2021-01-01", periods=48, freq="1h")
    close = np.full(48, 100.0); close[5:] = 80.0
    opn = np.r_[100.0, close[:-1]]; opn[5] = 85.0                 # gaps below the stop
    W = frame(np.full(48, 1.0), idx)
    pnl, _, n = V.pnl_with_stop(frame(close, idx), frame(opn, idx), frame(close, idx), W,
                                idx[0], idx[-1] + pd.Timedelta("1h"), 0.08, 0)
    assert n == 1 and abs(pnl.iloc[5] - (85 / 100 - 1)) < 1e-12


def test_change_flag_uses_lag():
    s = pd.Series([1.0, 2.0], index=pd.to_datetime(["2020-12-01", "2021-03-05"]))
    d = pd.DatetimeIndex([pd.Timestamp("2021-03-07"), pd.Timestamp("2021-03-20")])
    f = V.change_flag(s, 60, 9, +1, d)
    assert f.iloc[0] == 0.0          # the March 5 value is not yet "published" on March 7
    assert f.iloc[1] == 1.0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
