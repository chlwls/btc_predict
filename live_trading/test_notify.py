"""Offline tests for notify.py (no network): python test_notify.py"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import notify


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = self.tmp / "guard_alert.env"
        self.cfg = self.tmp / "guard_config.json"
        self.env.write_text("# c\nTELEGRAM_BOT_TOKEN=abc\nTELEGRAM_CHAT_ID=42\n", encoding="utf-8")
        p1 = mock.patch.object(notify, "ALERT_ENV", self.env)
        p2 = mock.patch.object(notify, "GUARD_CONFIG", self.cfg)
        p1.start(), p2.start()
        self.addCleanup(p1.stop), self.addCleanup(p2.stop)

    def set_telegram(self, on):
        self.cfg.write_text(json.dumps({"alerts": {"telegram": on}}), encoding="utf-8")

    def test_off_sends_nothing(self):
        self.set_telegram(False)
        with mock.patch("notify.requests.post") as post:
            self.assertFalse(notify.send("t", "m", log=lambda *_: None))
        post.assert_not_called()

    def test_on_sends_and_truncates(self):
        self.set_telegram(True)
        with mock.patch("notify.requests.post") as post:
            post.return_value.status_code = 200
            self.assertTrue(notify.send("t", "x" * 5000, log=lambda *_: None))
        url, = post.call_args.args
        self.assertTrue(url.endswith("/botabc/sendMessage"))
        data = post.call_args.kwargs["data"]
        self.assertEqual(data["chat_id"], "42")
        self.assertLessEqual(len(data["text"]), notify.MAX_LEN + 20)

    def test_network_error_never_raises_or_leaks_token(self):
        self.set_telegram(True)
        logs = []
        with mock.patch("notify.requests.post", side_effect=OSError("https://api.telegram.org/botabc")):
            self.assertFalse(notify.send("t", "m", log=logs.append))
        self.assertFalse(any("abc" in s for s in logs))

    def test_missing_env(self):
        self.set_telegram(True)
        self.env.unlink()
        with mock.patch("notify.requests.post") as post:
            self.assertFalse(notify.send("t", "m", log=lambda *_: None))
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
