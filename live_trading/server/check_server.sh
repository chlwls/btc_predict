#!/usr/bin/env bash
# 설치 전후에 이 서버에서 바이낸스 시세·업비트·텔레그램에 접속되는지 확인한다 (주문 없음).
#   bash live_trading/server/check_server.sh
ok() { echo "  [OK]   $1"; }
bad() { echo "  [실패] $1"; }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1"; }

echo "서버 공인 IP: $(curl -s --max-time 5 https://checkip.amazonaws.com)"
c=$(code "https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=1")
[ "$c" = 200 ] && ok "바이낸스 api.binance.com" || bad "바이낸스 api.binance.com (HTTP $c) - 아래 예비 주소가 되면 괜찮음"
c=$(code "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=1")
[ "$c" = 200 ] && ok "바이낸스 예비 data-api.binance.vision" || bad "바이낸스 예비 data-api.binance.vision (HTTP $c)"
c=$(code "https://api.upbit.com/v1/ticker?markets=KRW-BTC")
[ "$c" = 200 ] && ok "업비트 시세" || bad "업비트 시세 (HTTP $c)"
c=$(code "https://api.telegram.org")
[ "$c" != 000 ] && ok "텔레그램" || bad "텔레그램"
echo "시간대: $(timedatectl show -p Timezone --value)  현재: $(date '+%F %T')"
