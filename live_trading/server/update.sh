#!/usr/bin/env bash
# GitHub에서 최신 코드 ZIP을 받아 덮어쓴다 (git 불필요).
#   bash ~/btc_predict/live_trading/server/update.sh
# 키·장부·로그·bot_mode.env 는 ZIP에 없어서 그대로 남는다.
# config.json, guard_config.json 은 내가 고친 값을 지키기 위해 덮어쓰지 않고,
# 새 버전을 *.new 로 옆에 둔다 (다르면 알려 준다).
set -euo pipefail

main() {
  local BRANCH="${1:-claude/btc-chart-analysis-forecast-ktd78p}"
  local DIR REPO TMP SRC f
  DIR="$(cd "$(dirname "$0")/.." && pwd)"
  REPO="$(dirname "$DIR")"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT

  echo "== 내려받기 ($BRANCH)"
  curl -fsSL -o "$TMP/code.zip" "https://github.com/chlwls/btc_predict/archive/refs/heads/$BRANCH.zip"
  unzip -q "$TMP/code.zip" -d "$TMP/x"
  SRC="$(find "$TMP/x" -mindepth 1 -maxdepth 1 -type d | head -n1)"

  for f in config.json guard_config.json; do
    if [ -f "$DIR/$f" ]; then
      if ! cmp -s "$SRC/live_trading/$f" "$DIR/$f"; then
        cp "$SRC/live_trading/$f" "$DIR/$f.new"
        echo "   $f: 내 설정을 그대로 둠. 새 기본값은 $f.new (비교: diff $DIR/$f $DIR/$f.new)"
      fi
      rm "$SRC/live_trading/$f"
    fi
  done

  echo "== 감시 잠시 멈춤"
  sudo systemctl stop btc-guard.service || true
  cp -a "$SRC/." "$REPO/"
  echo "== 패키지·서비스 다시 설치"
  bash "$DIR/server/setup.sh"
}

# 이 파일 자신도 덮어쓰므로, 전부 읽은 뒤 실행하고 바로 끝낸다
main "$@"; exit
