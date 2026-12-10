"""Offline checks for V8 building blocks (no network). python test_v8.py"""

import numpy as np
import pandas as pd

import universe as U
import btc_v8 as V


def test_candidates():
    bases = {"BTC", "BTCUP", "JUP", "ETH", "ETHDOWN", "USDC", "LUNA"}
    assert U.is_candidate("BTCUSDT", bases)
    assert not U.is_candidate("BTCUPUSDT", bases)      # leveraged token
    assert not U.is_candidate("ETHDOWNUSDT", bases)
    assert U.is_candidate("JUPUSDT", bases)            # real coin ending in UP
    assert not U.is_candidate("USDCUSDT", bases)       # stablecoin
    assert not U.is_candidate("BTCBUSD", bases)        # not a USDT pair


def test_gap_split_and_no_fake_return():
    idx = pd.date_range("2020-01-01", periods=24 * 200, freq="1h")
    s = pd.Series(1.0, index=idx)
    s.iloc[: 24 * 80] = 100.0                       # "old coin" ...
    s = s.drop(idx[24 * 80: 24 * 90])                # ... 10-day gap ...
    s.iloc[s.index >= idx[24 * 90]] = 5.0            # ... "new coin" at a very different price
    s = s.drop(idx[24 * 150: 24 * 150 + 5])          # short 5h maintenance gap
    c = V.clean_hourly(s)
    assert c[idx[24 * 85]] != c[idx[24 * 85]]        # long gap stays NaN
    assert c[idx[24 * 150 + 2]] == 5.0               # short gap filled
    r = (c / c.shift(1) - 1).fillna(0.0)
    assert r.abs().max() == 0.0                      # no -95% jump across the relisting
    t = V.segment_targets(c)
    # new segment: signal invalid until 1440h of its own history
    assert t[idx[24 * 90 + 100]] != t[idx[24 * 90 + 100]]


def test_segment_starts_daily():
    d = pd.date_range("2021-01-01", periods=100, freq="D")
    s = pd.Series(1.0, index=d).drop(d[40:50])
    st = U.segment_starts(s)
    assert st[d[30]] == d[0] and st[d[60]] == d[50]


def test_monthly_members_point_in_time():
    days = pd.date_range("2020-01-01", "2020-06-30", freq="D")
    vol = pd.DataFrame({
        "AAAUSDT": 100.0, "BBBUSDT": 50.0, "CCCUSDT": 10.0, "USDCUSDT": 1e9,
    }, index=days)
    vol.loc[days >= "2020-04-15", "CCCUSDT"] = 1000.0   # CCC jumps mid-April
    vol.loc[days >= "2020-05-20", "AAAUSDT"] = np.nan    # AAA delisted 20 May
    m = U.monthly_members(vol, start="2020-04-01", end="2020-06-01", top_n=2)
    assert m[pd.Timestamp("2020-04-01")] == ["AAAUSDT", "BBBUSDT"]   # stablecoin excluded
    assert m[pd.Timestamp("2020-05-01")] == ["CCCUSDT", "AAAUSDT"]   # uses only April data
    assert "AAAUSDT" not in m[pd.Timestamp("2020-06-01")]             # not trading yesterday


def test_positions_fixed_slots_and_exit():
    idx = pd.date_range("2021-01-01", periods=24 * 6, freq="1h")
    T = pd.DataFrame({"A": 1.0, "B": 0.5}, index=idx)
    mask = pd.DataFrame({"A": True, "B": True}, index=idx)
    mask.loc[idx >= idx[24 * 3], "A"] = False           # A leaves the list on day 3
    W = V.positions(T, mask, n_slots=10)
    assert W["A"].iloc[1] == 0.1 and W["B"].iloc[1] == 0.05
    assert W["A"].iloc[24 * 3] == 0.0                   # sold at that day's decision
    assert W.sum(axis=1).max() <= 1.0 + 1e-12


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
