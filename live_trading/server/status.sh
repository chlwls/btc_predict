#!/usr/bin/env bash
# 봇 상태와 최근 로그를 한 번에 본다.  bash live_trading/server/status.sh
DIR="$(cd "$(dirname "$0")/.." && pwd)"
echo "== 모드 (bot_mode.env)"
grep -E '^(LIVE_ARGS|GUARD_ARGS)=' "$DIR/bot_mode.env" 2>/dev/null | sed 's/^/   /'
echo
echo "== 매일 매매 타이머"
systemctl list-timers btc-live.timer --no-pager | sed -n 1,2p
echo "   마지막 실행 결과: $(systemctl show btc-live.service -p Result --value)"
echo
echo "== 급락 감시"
echo "   $(systemctl is-active btc-guard.service) (켜진 시각: $(systemctl show btc-guard.service -p ActiveEnterTimestamp --value))"
echo
echo "== 매매 로그 (live_console.log 마지막 25줄)"
tail -n 25 "$DIR/live_console.log" 2>/dev/null || echo "   아직 없음"
echo
echo "== 감시 로그 (guard_console.log 마지막 10줄)"
tail -n 10 "$DIR/guard_console.log" 2>/dev/null || echo "   아직 없음"
echo
echo "== 서버 공인 IP (업비트 키에 등록할 IP)"
echo "   $(curl -4 -s --max-time 5 https://checkip.amazonaws.com || echo 확인 실패)"
