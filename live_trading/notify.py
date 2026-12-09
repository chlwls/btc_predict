"""Telegram messages for the bot (guard alerts, daily trade report, server errors).

Sends only when guard_config.json has "alerts": {"telegram": true} and guard_alert.env
holds TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID. Otherwise it does nothing.

  python notify.py "message"        # send a message (the server uses this when a job fails)
"""

import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
ALERT_ENV = ROOT / "guard_alert.env"
GUARD_CONFIG = ROOT / "guard_config.json"
MAX_LEN = 3800  # Telegram limit is 4096 characters


def read_env(path=None):
    path = path or ALERT_ENV
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def alerts_config():
    try:
        return json.loads(GUARD_CONFIG.read_text(encoding="utf-8")).get("alerts", {})
    except Exception:
        return {}


def telegram(text, env=None, log=print):
    """Send text to Telegram. Returns True if sent. Never raises."""
    env = read_env() if env is None else env
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        log("telegram is on but guard_alert.env has no TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
        return False
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN] + "\n...(생략)"
    try:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          data={"chat_id": chat, "text": text}, timeout=10)
        if r.status_code != 200:
            log(f"telegram failed: HTTP {r.status_code}")
            return False
        return True
    except Exception as e:
        log(f"telegram failed: {type(e).__name__}")
        return False


def send(title, msg, log=print):
    """Send if telegram is switched on in guard_config.json."""
    if not alerts_config().get("telegram"):
        return False
    return telegram(f"[{title}]\n{msg}", log=log)


if __name__ == "__main__":
    text = " ".join(sys.argv[1:]) or "알림 테스트"
    sys.exit(0 if send("BTC 봇", text) else 1)
