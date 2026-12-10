"""Offline tests for live_trade.py: a fake exchange, no network, no keys.

  python test_live_trade.py
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_trade as L  # noqa: E402
import portfolio_frozen as P  # noqa: E402
import upbit_client as U  # noqa: E402
from upbit_client import volume_str  # noqa: E402

NOT_LISTED = {"BNBUSDT"}
PRICE = {"KRW-BTC": 140_000_000.0, "KRW-ETH": 5_000_000.0}


def make_panel(drop=()):
    idx = pd.date_range(end=pd.Timestamp("2026-12-01 02:00", tz="UTC"), periods=2000, freq="1h")
    trend = 100 * np.exp(0.0001 * np.arange(len(idx)))  # steady uptrend -> full exposure
    return pd.DataFrame({s: trend for s in P.UNIVERSE if s not in drop}, index=idx)


class FakeExchange:
    """Fills market orders instantly at a fixed price with Upbit's 0.05% fee."""

    def __init__(self, balances, price_mult=1.0):
        self.bal = dict(balances)
        self.mult = price_mult
        self.orders = []

    def krw_markets(self):
        return {L.market_of(s) for s in P.UNIVERSE if s not in NOT_LISTED}

    def prices(self, markets):
        return {m: PRICE.get(m, 1000.0) * self.mult for m in markets}

    def balances(self):
        return dict(self.bal)

    def buy_market_krw(self, market, krw):
        c, p = market[4:], self.prices([market])[market]
        assert krw * 1.0005 <= self.bal["KRW"] + 1e-6, "insufficient KRW"
        self.bal["KRW"] -= krw * 1.0005
        self.bal[c] = self.bal.get(c, 0.0) + krw / p
        self.orders.append(("bid", market, krw))
        return {"uuid": "x"}

    def sell_market(self, market, volume):
        c, p = market[4:], self.prices([market])[market]
        volume = float(volume_str(volume))
        assert volume <= self.bal.get(c, 0.0) + 1e-12, "insufficient coin"
        self.bal[c] -= volume
        self.bal["KRW"] += volume * p * 0.9995
        self.orders.append(("ask", market, volume * p))
        return {"uuid": "x"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        L.STATE, L.DRY_STATE, L.LOG = self.tmp / "live.json", self.tmp / "dry.json", self.tmp / "log.csv"
        L.CONFIG = self.tmp / "cfg.json"  # defaults, but the V6 10-coin portfolio these tests were written for
        L.CONFIG.write_text(json.dumps({"portfolio": "MULTI"}))
        L.time.sleep = lambda s: None
        self.panel = make_panel()
        L.fetch_all = lambda: self.panel
        self.ex = None

    def run_bot(self, *args, keys=True):
        L.load_keys = (lambda: ("a", "s")) if keys else (lambda: (None, None))
        self.ex = self.ex or FakeExchange({})
        L.UpbitClient = U.UpbitClient = lambda *a, **k: self.ex
        sys.argv = ["live_trade.py", *args]
        L.main()

    def state(self, live=True):
        return json.loads((L.STATE if live else L.DRY_STATE).read_text())


class Tests(Base):
    def test_dry_run_300k_without_keys(self):
        self.run_bot(keys=False)
        st = self.state(live=False)
        self.assertEqual(st["last_decision"], "2026-12-01 00:00:00+00:00")
        # 9 listed coins x 30,000 KRW bought, BNB's 30,000 stays cash
        self.assertAlmostEqual(st["cash"], 300_000 - 270_000 * 1.0005, delta=1)
        self.assertAlmostEqual(st["holdings"]["BTC"], 30_000 / PRICE["KRW-BTC"])
        self.assertNotIn("BNB", st["holdings"])
        # second run on the same decision does nothing
        self.run_bot(keys=False)
        self.assertEqual(self.state(live=False)["cash"], st["cash"])

    def test_existing_coins_are_not_sold(self):
        self.ex = FakeExchange({"KRW": 2_000_000, "BTC": 0.01})
        self.run_bot("--live")
        self.assertFalse([o for o in self.ex.orders if o[0] == "ask"])
        self.assertEqual(sum(o[2] for o in self.ex.orders), 270_000)
        self.assertAlmostEqual(self.ex.bal["BTC"], 0.01 + 30_000 / PRICE["KRW-BTC"])
        st = self.state()
        self.assertAlmostEqual(st["holdings"]["BTC"], 30_000 / PRICE["KRW-BTC"])

    def test_adopt_takes_existing_coins(self):
        self.ex = FakeExchange({"KRW": 500_000, "XRP": 30})  # 30,000 KRW of XRP = one full slot
        self.run_bot("--live", "--adopt")
        st = self.state()
        self.assertGreaterEqual(st["holdings"]["XRP"], 30)
        self.assertFalse([o for o in self.ex.orders if o[1] == "KRW-XRP"])  # already on target

    def test_missing_coin_data_blocks_trading(self):
        self.panel = make_panel(drop={"SOLUSDT"})
        self.ex = FakeExchange({"KRW": 300_000, "SOL": 30})
        self.run_bot("--live", "--adopt")
        self.assertEqual(self.ex.orders, [])
        self.assertFalse(L.STATE.exists())

    def test_kill_switch_sees_loss_despite_extra_krw(self):
        self.ex = FakeExchange({"KRW": 300_000})
        self.run_bot("--live")
        self.ex.bal["KRW"] += 5_000_000          # unrelated deposit
        self.ex.mult = 0.3                         # coins -70%
        self.panel = make_panel()
        self.panel.index = self.panel.index + pd.Timedelta("1D")
        n = len(self.ex.orders)
        self.run_bot("--live")
        self.assertTrue(self.state()["halted"])
        self.assertEqual(len(self.ex.orders), n)

    def test_failed_order_keeps_decision_open(self):
        self.ex = FakeExchange({"KRW": 300_000})
        real_buy = self.ex.buy_market_krw

        def flaky(m, k):
            if m == "KRW-ETH":
                raise RuntimeError("Upbit 429")
            return real_buy(m, k)
        self.ex.buy_market_krw = flaky
        self.run_bot("--live")
        self.assertIsNone(self.state()["last_decision"])
        self.ex.buy_market_krw = real_buy
        self.run_bot("--live")
        self.assertTrue([o for o in self.ex.orders if o[1] == "KRW-ETH"])
        self.assertIsNotNone(self.state()["last_decision"])

    def test_volume_rounds_down(self):
        self.assertEqual(volume_str(0.123456789), "0.12345678")
        self.assertEqual(volume_str(45), "45.00000000")


class BtcPortfolioTests(Base):
    """config.json "portfolio": "BTC" (the default since 2026-12-10)."""

    def setUp(self):
        super().setUp()
        L.CONFIG.write_text(json.dumps({"portfolio": "BTC"}))
        self.panel = self.panel[["BTCUSDT"]]

    def test_whole_capital_is_one_btc_slot(self):
        self.run_bot(keys=False)
        st = self.state(live=False)
        self.assertEqual(st["portfolio"], "BTC")
        w = st["units"]["BTCUSDT"]
        self.assertGreater(w, 0.9)                                   # steady uptrend -> ~full exposure
        self.assertAlmostEqual(st["holdings"]["BTC"] * PRICE["KRW-BTC"], 300_000 * w * (1 - 0.002), delta=300)
        self.assertEqual(set(st["holdings"]), {"BTC"})

    def test_only_btc_is_fetched_and_checked(self):
        self.panel = make_panel()[["BTCUSDT"]]                       # no altcoin data at all
        self.ex = FakeExchange({"KRW": 300_000})
        self.run_bot("--live")
        self.assertEqual({o[1] for o in self.ex.orders}, {"KRW-BTC"})

    def test_switch_from_multi_refuses_with_altcoins_in_ledger(self):
        L.CONFIG.write_text(json.dumps({"portfolio": "MULTI"}))
        self.panel = make_panel()
        self.run_bot(keys=False)                                     # V6 dry ledger with 9 coins
        L.CONFIG.write_text(json.dumps({"portfolio": "BTC"}))
        self.panel = make_panel()[["BTCUSDT"]]
        self.panel.index = self.panel.index + pd.Timedelta("1D")
        with self.assertRaises(SystemExit):
            self.run_bot(keys=False)

    def test_switch_from_multi_with_cash_only_keeps_ledger(self):
        L.DRY_STATE.write_text(json.dumps({"units": {"ETHUSDT": 0.0}, "last_decision": None, "peak": 300000.0,
                                           "halted": False, "frozen_hash": "old", "cash": 300000.0,
                                           "holdings": {}}))           # pre-2026-12-10 ledger, all cash
        self.run_bot(keys=False)
        st = self.state(live=False)
        self.assertEqual(st["portfolio"], "BTC")
        self.assertGreater(st["holdings"]["BTC"], 0)
        self.assertNotIn("ETHUSDT", st["units"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
