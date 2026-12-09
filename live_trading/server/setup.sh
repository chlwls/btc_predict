#!/usr/bin/env bash
# BTC 봇을 리눅스 서버(Ubuntu 22.04/24.04)에 설치한다. 여러 번 실행해도 된다.
#   bash live_trading/server/setup.sh
# 기본은 드라이런. 실전 전환은 live_trading/bot_mode.env 에서만 바꾼다.
set -euo pipefail

SERVER_DIR="$(cd "$(dirname "$0")" && pwd)"
DIR="$(dirname "$SERVER_DIR")"          # .../live_trading
REPO="$(dirname "$DIR")"                # repo root
PY="$REPO/.venv/bin/python"
USER_NAME="$(id -un)"

if [ "$USER_NAME" = "root" ]; then
  echo "root 말고 일반 사용자(ubuntu 등)로 실행하세요."; exit 1
fi

echo "== 1/6 패키지 설치"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip unzip curl >/dev/null

echo "== 2/6 서버 시간대를 한국 시간으로"
sudo timedatectl set-timezone Asia/Seoul

echo "   IPv4 우선 사용 (업비트 허용 IP는 IPv4라서, IPv6로 나가면 주문이 거절됨)"
grep -q '^precedence ::ffff:0:0/96' /etc/gai.conf 2>/dev/null || echo 'precedence ::ffff:0:0/96  100' | sudo tee -a /etc/gai.conf >/dev/null

echo "== 3/6 메모리가 작으면 스왑 1GB 추가"
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$MEM_MB" -lt 1500 ] && ! swapon --show | grep -q .; then
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  echo "   스왑 추가됨"
fi

echo "== 4/6 파이썬 가상환경 + 패키지"
[ -x "$PY" ] || python3 -m venv "$REPO/.venv"
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r "$REPO/requirements.txt"

echo "== 5/6 설정 파일"
[ -f "$DIR/bot_mode.env" ] || cp "$SERVER_DIR/bot_mode.env.example" "$DIR/bot_mode.env"
for f in upbit_keys.env guard_alert.env; do
  [ -f "$DIR/$f" ] && chmod 600 "$DIR/$f"
done
chmod +x "$SERVER_DIR"/*.sh

echo "== 6/6 systemd 등록 (매일 10:20 매매 + 급락 감시 상시 실행)"
render() { sed -e "s|__USER__|$USER_NAME|g" -e "s|__DIR__|$DIR|g" -e "s|__PY__|$PY|g" "$SERVER_DIR/$1"; }
for u in btc-live.service btc-live.timer btc-guard.service btc-fail@.service; do
  render "$u" | sudo tee "/etc/systemd/system/$u" >/dev/null
done
render logrotate.conf | sudo tee /etc/logrotate.d/btc-bot >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now btc-live.timer >/dev/null
sudo systemctl enable btc-guard.service >/dev/null
sudo systemctl restart btc-guard.service

echo
echo "설치 완료. 현재 모드:"
grep -E '^(LIVE_ARGS|GUARD_ARGS)=' "$DIR/bot_mode.env" | sed 's/^/   /'
grep -q -- '--live' "$DIR/bot_mode.env" && echo "   >>> 실전 모드입니다 (실제 주문이 나갑니다) <<<" || echo "   (드라이런: 실제 주문 없음)"
echo
echo "다음 실행 예정:"
systemctl list-timers btc-live.timer --no-pager | sed -n 1,2p
echo
echo "상태 확인: bash $SERVER_DIR/status.sh"
