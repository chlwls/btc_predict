#!/usr/bin/env bash
# 설치 전후에 이 서버에서 바이낸스 시세·업비트·텔레그램에 접속되는지 확인한다 (주문 없음).
#   bash ~/btc_predict/live_trading/server/check_server.sh
ok() { echo "  [OK]   $1"; }
bad() { echo "  [실패] $1"; }
code() { curl -4 -s -o /dev/null -w '%{http_code}' --max-time 10 "$1"; }

echo "서버 공인 IPv4: $(curl -4 -s --max-time 5 https://checkip.amazonaws.com)  <- 업비트 키 허용 IP에 넣을 값"
c=$(code "https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=1")
[ "$c" = 200 ] && ok "바이낸스 api.binance.com" || bad "바이낸스 api.binance.com (HTTP $c) - 아래 예비 주소가 되면 괜찮음"
c=$(code "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=1")
[ "$c" = 200 ] && ok "바이낸스 예비 data-api.binance.vision" || bad "바이낸스 예비 data-api.binance.vision (HTTP $c)"
c=$(code "https://api.upbit.com/v1/ticker?markets=KRW-BTC")
[ "$c" = 200 ] && ok "업비트 시세" || bad "업비트 시세 (HTTP $c)"
c=$(code "https://api.upbit.com/v1/accounts")
[ "$c" = 401 ] && ok "업비트 계좌 API 응답 (키 없이 401이 정상)" || bad "업비트 계좌 API (HTTP $c, 401이어야 정상)"
c=$(code "https://api.telegram.org")
[ "$c" != 000 ] && ok "텔레그램" || bad "텔레그램"
if getent ahostsv6 api.upbit.com >/dev/null 2>&1; then
  if grep -q '^precedence ::ffff:0:0/96' /etc/gai.conf 2>/dev/null; then ok "업비트에 IPv4로 접속하도록 설정됨"
  else echo "  [주의] 업비트가 IPv6 주소도 있음. setup.sh를 실행하면 IPv4 우선으로 바뀜"; fi
fi
echo "시간대: $(timedatectl show -p Timezone --value)  현재: $(date '+%F %T')"
