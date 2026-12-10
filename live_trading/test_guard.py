"""Offline tests for guard.py: the fake exchange of test_live_trade.py, no network, no keys.

  python test_guard.py
"""

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard as G  # noqa: E402
import live_trade as L  # noqa: E402
from state_lock import file_lock  # noqa: E402
from test_live_trade import PRICE, Base, FakeExchange  # noqa: E402

T0 = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc)


class MovingExchange(FakeExchange):
    """FakeExchange whose price can move per market."""

    def __init__(self, balances):
        super().__init__(balances)
        self.move = {}

    def prices(self, markets):
        return {m: PRICE.get(m, 1000.0) * self.mult * self.move.get(m, 1.0) for m in markets}


class GuardBase(Base):
    def setUp(self):
        super().setUp()
        G.time.sleep = lambda s: None
        self.alerts = []
        self.gcfg = json.loads(json.dumps(G.DEFAULT_GUARD_CONFIG))
        # The default stop_loss only alerts since V9; these tests exercise the sell path.
        sl = next(r for r in self.gcfg["rules"] if r["name"] == "stop_loss")
        sl.update(action="sell", fraction=1.0)

    def enable(self, name):
        next(r for r in self.gcfg["rules"] if r["name"] == name)["enabled"] = True

    def guard(self, live):
        return G.Guard(live, self.ex, L.STATE if live else L.DRY_STATE,
                       self.tmp / ("g_live.json" if live else "g_dry.json"),
                       L.load_config(), self.gcfg, lambda t, m: self.alerts.append((t, m)),
                       lock_timeout=0.1)

    def btc(self, live=True):
        return self.state(live)["holdings"]["BTC"]


class GuardTests(GuardBase):
    def test_default_stop_loss_only_alerts(self):
        self.gcfg = json.loads(json.dumps(G.DEFAULT_GUARD_CONFIG))
        self.ex = MovingExchange({})
        self.run_bot(keys=False)
        st = self.state(live=False)
        g = self.guard(live=False)
        g.step(T0)
        self.ex.move["KRW-BTC"] = 0.91                 # -9%
        g.step(T0 + timedelta(hours=3))
        self.assertEqual(self.state(live=False)["holdings"]["BTC"], st["holdings"]["BTC"])
        self.assertIn("stop_loss", self.alerts[-1][0])

    def test_dry_stop_loss_sells_virtual_ledger_once(self):
        self.ex = MovingExchange({})
        self.run_bot(keys=False)                       # dry daily run: virtual 300k
        st = self.state(live=False)
        self.assertEqual(st["ref_prices"]["KRW-BTC"], PRICE["KRW-BTC"])
        g = self.guard(live=False)
        g.step(T0)
        self.assertEqual(self.alerts, [])
        self.ex.move["KRW-BTC"] = 0.91                 # -9% < -8% stop loss
        g.step(T0 + timedelta(hours=3))
        self.assertEqual(self.btc(live=False), 0)
        self.assertGreater(self.state(live=False)["cash"], st["cash"] + 27_000)
        self.assertEqual(self.ex.orders, [])           # dry run: nothing reached the exchange
        self.assertIn("stop_loss", self.alerts[-1][0])
        n = len(self.alerts)
        g.step(T0 + timedelta(hours=4))
        self.assertEqual(len(self.alerts), n)          # fires once

    def test_live_take_profit_sells_half_and_updates_ledger(self):
        self.ex = MovingExchange({"KRW": 300_000, "BTC": 0.01})  # BTC 0.01 is not the bot's
        self.run_bot("--live")
        held = self.btc()
        self.enable("take_profit")
        g = self.guard(live=True)
        g.step(T0)
        self.ex.move["KRW-BTC"] = 1.16
        g.step(T0 + timedelta(hours=2))
        self.assertAlmostEqual(self.btc(), held / 2, places=8)
        self.assertAlmostEqual(self.ex.bal["BTC"], 0.01 + held / 2, places=8)  # user's BTC untouched
        self.assertEqual(self.ex.orders[-1][:2], ("ask", "KRW-BTC"))
        self.assertIn("GUARD_LIVE", L.LOG.read_text(encoding="utf-8"))

    def test_halted_only_alerts(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")
        st = self.state()
        st["halted"] = True
        L.STATE.write_text(json.dumps(st))
        n = len(self.ex.orders)
        g = self.guard(live=True)
        self.ex.move["KRW-ETH"] = 0.5
        g.step(T0)
        self.assertEqual(len(self.ex.orders), n)
        self.assertIn("킬 스위치", self.alerts[-1][1])

    def test_flash_crash_alert_only(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")
        n = len(self.ex.orders)
        g = self.guard(live=True)
        g.step(T0)
        self.ex.move["KRW-ETH"] = 1.03
        g.step(T0 + timedelta(minutes=5))
        self.ex.move["KRW-ETH"] = 0.97                 # -5.8% from the 15-min high, only -3% from ref
        g.step(T0 + timedelta(minutes=10))
        self.assertEqual(len(self.ex.orders), n)
        self.assertIn("flash_crash", self.alerts[-1][0])
        self.assertIn("알림만", self.alerts[-1][1])

    def test_busy_ledger_retries_later(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")
        g = self.guard(live=True)
        self.ex.move["KRW-BTC"] = 0.9
        with file_lock(L.STATE):                       # daily run in progress
            g.step(T0)
        self.assertGreater(self.btc(), 0)
        self.assertEqual(self.alerts, [])
        g.step(T0 + timedelta(seconds=5))
        self.assertAlmostEqual(self.btc(), 0, places=7)  # dust from rounding the volume down

    def test_failed_sell_retries_then_gives_up(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")

        def boom(m, v):
            raise RuntimeError("Upbit 401 (IP)")
        self.ex.sell_market = boom
        g = self.guard(live=True)
        self.ex.move["KRW-BTC"] = 0.9
        g.step(T0)
        g.step(T0 + timedelta(seconds=5))             # inside retry_sec: no new try
        self.assertEqual(len(self.alerts), 1)
        g.step(T0 + timedelta(seconds=61))
        g.step(T0 + timedelta(seconds=122))           # 3rd failure: gives up and marks fired
        g.step(T0 + timedelta(seconds=200))
        self.assertEqual(len(self.alerts), 3)
        self.assertIn("매도 실패", self.alerts[-1][1])

    def test_restart_keeps_fired_and_new_day_resets(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")
        self.enable("take_profit")
        self.ex.move["KRW-BTC"] = 1.2
        self.guard(live=True).step(T0)               # take profit: sells half
        held = self.btc()
        self.guard(live=True).step(T0 + timedelta(minutes=1))  # restarted process
        self.assertAlmostEqual(self.btc(), held)
        st = self.state()
        st["ref_time"] = "2026-12-10T00:10:00+00:00"   # next daily run
        st["ref_prices"]["KRW-BTC"] = PRICE["KRW-BTC"] * 1.2
        L.STATE.write_text(json.dumps(st))
        g = self.guard(live=True)
        g.step(T0 + timedelta(days=1))
        self.assertAlmostEqual(self.btc(), held)       # new reference: +0%
        self.assertEqual(g.gs["coins"]["BTC"]["fired"], {})

    def test_default_rules_only_react_to_drops(self):
        self.ex = MovingExchange({"KRW": 300_000})
        self.run_bot("--live")
        n = len(self.ex.orders)
        g = self.guard(live=True)
        g.step(T0)
        self.ex.move["KRW-BTC"] = 1.3                  # +30%: no take profit, no pump alert by default
        g.step(T0 + timedelta(minutes=5))
        self.assertEqual((len(self.ex.orders), self.alerts), (n, []))

    def test_trailing_stop_needs_arming(self):
        rule = next(r for r in self.gcfg["rules"] if r["name"] == "trailing_stop")
        cs = {"ref": 100.0, "peak": 105.0, "fired": {}}
        self.assertEqual(G.check_rules([dict(rule, enabled=True)], cs, 98.0, [], T0), [])
        cs["peak"] = 110.0
        self.assertEqual(len(G.check_rules([dict(rule, enabled=True)], cs, 103.0, [], T0)), 1)
        self.assertEqual(G.check_rules([rule], cs, 103.0, [], T0), [])  # disabled by default

    def test_config_validation(self):
        G.GUARD_CONFIG = self.tmp / "gc.json"
        G.GUARD_CONFIG.write_text(json.dumps({"rules": [{"name": "x", "type": "drop", "pct": 5}]}))
        with self.assertRaises(ValueError):
            G.load_guard_config()
        G.GUARD_CONFIG = Path(G.__file__).resolve().parent / "guard_config.json"
        self.assertEqual(G.load_guard_config()["rules"], G.DEFAULT_GUARD_CONFIG["rules"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
