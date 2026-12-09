# 클라우드 서버에서 봇 24시간 자동 실행

PC와 VPN 없이 리눅스 서버 한 대에서 **매일 10:20 매매(`live_trade.py`)** 와 **급락 감시(`guard.py`)** 를 자동으로 돌린다.
서버가 재부팅돼도 자동으로 다시 켜지고, 결과와 오류는 텔레그램으로 받는다.

**기본은 드라이런(주문 없음)** 이다. 실전 주문은 `live_trading/bot_mode.env` 한 파일을 고쳐야만 나간다.

## 사람이 계속 해야 하는 일
- 텔레그램으로 오는 매일 결과·오류·급락 알림을 가끔 확인
- 업비트 API 키는 1년마다 다시 발급해서 바꿔 넣기 (서버 IP는 그대로)
- 서버 요금 결제 (월 약 7천~1만 원)

## 1. 서버 고르기 (2026년 12월 기준)

| 서비스 | 요금(월) | 사양 | 고정 IP | 메모 |
|---|---|---|---|---|
| **AWS Lightsail 서울 (추천)** | **$7** | 1GB RAM, 2 vCPU, 40GB SSD | 무료 (인스턴스에 붙어 있는 동안) | 화면이 쉽고 브라우저에서 바로 SSH 접속. 한국어 콘솔 |
| AWS Lightsail 서울 (최저가) | $5 | 0.5GB RAM | 무료 | 메모리가 빠듯함. `setup.sh`가 스왑 1GB를 자동으로 추가 |
| Vultr 서울 | $5 | 1GB RAM, 1 vCPU, 25GB | IPv4 포함 | 가격 대비 사양은 좋지만 영어 화면 |
| Oracle Cloud 무료(춘천/서울) | 0원 | ARM 최대 4코어 24GB | 무료 | 무료 자리가 자주 없어서 서버 만들기가 잘 안 됨. 초보자에게 비추천 |

- 업비트 API는 **허용 IP에 등록한 IP에서만** 주문·잔고 조회가 된다. 서버는 IP가 바뀌지 않으므로 **고정 IP(Static IP)를 꼭 붙인다**. Lightsail은 고정 IP를 따로 만들어 붙여야 하며, 인스턴스에 붙어 있으면 무료, 떼어 놓으면 시간당 요금이 붙는다.
- 바이낸스: 한국 IP는 바이낸스 접속 제한 국가가 아니다. 그래도 클라우드 IP가 막히는 경우를 대비해, 코드가 `api.binance.com`이 안 되면 바이낸스 공식 시세 전용 주소 `data-api.binance.vision`으로 자동 전환한다. 서버를 만든 뒤 `check_server.sh`로 실제 접속을 확인한다.
- 리전은 **서울(ap-northeast-2)** 이 가장 좋다. 시드니·도쿄·싱가포르도 된다 (매매가 하루 1번이라 거리 차이는 상관없음). **미국 리전은 바이낸스가 막으니 피한다.** 해외 리전이면 `check_server.sh`에서 업비트 두 줄이 `[OK]`인지 꼭 본다.
- Lightsail 서버에는 IPv6 주소도 붙는다. 업비트 허용 IP에는 **IPv4 고정 IP**만 넣고, `setup.sh`가 서버가 IPv4로 나가도록 맞춘다.

## 2. 서버 만들기 (Lightsail 기준, 직접 해야 하는 단계)
1. https://lightsail.aws.amazon.com 에서 AWS 계정 만들기 (카드 등록 필요)
2. **인스턴스 생성** → 위치 **서울** → 플랫폼 **Linux/Unix** → 블루프린트 **OS 전용 → Ubuntu 24.04 LTS** → 요금제 **$7** (또는 $5) → 이름 `btc-bot` → 생성
3. **네트워킹** 탭 → **고정 IP 생성** → 방금 만든 `btc-bot`에 연결. 화면에 나온 IP(예: `3.38.xxx.xxx`)를 적어 둔다
4. 인스턴스 화면의 **SSH를 사용하여 연결**(터미널 아이콘)을 누르면 브라우저에 검은 창이 열린다. 아래 명령은 전부 이 창에 붙여넣는다 (붙여넣기: `Ctrl+Shift+V` 또는 오른쪽 클릭)

## 3. 코드 받기 + 접속 확인
```bash
cd ~
sudo apt-get update && sudo apt-get install -y unzip
curl -fsSL -o code.zip https://github.com/chlwls/btc_predict/archive/refs/heads/claude/btc-chart-analysis-forecast-ktd78p.zip
unzip -q code.zip && mv btc_predict-* btc_predict && rm code.zip
bash ~/btc_predict/live_trading/server/check_server.sh
```
`[OK]`가 바이낸스(둘 중 하나 이상)·업비트·텔레그램에 다 뜨면 된다. 첫 줄의 **서버 공인 IP**가 3번에서 적은 고정 IP와 같은지 본다.

## 4. PC에서 장부 옮기기 (드라이런 기록 이어가기)
**순서가 중요하다.** PC와 서버가 동시에 돌면 장부가 두 개로 갈라진다. 그날 10:20 매매가 끝난 뒤에 옮긴다.

### 4-1. PC 봇 끄기 (관리자 PowerShell)
```powershell
Stop-ScheduledTask -TaskName BTC_Guard
Disable-ScheduledTask -TaskName BTC_Guard
Disable-ScheduledTask -TaskName BTC_Live
```
(서버가 잘 돌면 나중에 `Unregister-ScheduledTask -TaskName BTC_Live -Confirm:$false` 로 지운다. `BTC_Guard`도 같은 방법)

### 4-2. 옮길 파일
`live_trading` 폴더에서 **있는 것만**: `dry_state.json`, `dry_guard_state.json`, `live_log.csv`, `live_state.json`, `guard_state.json`.
`config.json`, `guard_config.json`을 직접 고쳤다면 그것도.
`upbit_keys.env`는 옮기지 않는다 (서버 IP로 새로 발급, 5번).

### 4-3. 옮기는 방법 A: scp (한 번에, 추천)
1. Lightsail **계정 → SSH 키**에서 서울 리전 **기본 키 다운로드** (`LightsailDefaultKey-ap-northeast-2.pem`)
2. PowerShell (일반 권한):
```powershell
$KEY = "$HOME\Downloads\LightsailDefaultKey-ap-northeast-2.pem"
icacls $KEY /inheritance:r /grant:r "$($env:USERNAME):(R)"
cd $HOME\Desktop\btc_predict\live_trading
$IP = "여기에_고정IP"
scp -i $KEY dry_state.json dry_guard_state.json live_log.csv "ubuntu@${IP}:~/btc_predict/live_trading/"
```
없는 파일 이름은 빼고 입력한다. 처음 접속 때 `yes`를 입력한다.

### 4-3. 옮기는 방법 B: 복사·붙여넣기 (scp가 어려우면)
PowerShell에서 `Get-Content .\dry_state.json -Raw | Set-Clipboard` 로 내용을 복사하고, 서버 창에서
```bash
nano ~/btc_predict/live_trading/dry_state.json
```
을 열어 붙여넣은 뒤 `Ctrl+O`, `Enter`, `Ctrl+X`로 저장한다. 다른 파일도 같은 방법으로 (`live_log.csv`는 길면 생략해도 매매에는 영향 없음).

## 5. 업비트 API 키 (직접 해야 하는 단계)
PC의 `live_console.log`에서 최근 줄의 `keys=yes` / `keys=no`를 먼저 본다.
- **`keys=yes`** (지금 키를 쓰는 중): 서버에도 키가 필요하다. 업비트 → 마이페이지 → Open API 관리에서 **새 키 발급**
  - 권한: **자산조회, 주문조회, 주문하기**만. **출금은 절대 체크하지 않는다**
  - 허용 IP: **서버 고정 IP** (3번에서 확인한 IP)
  - 서버에서 키 파일 만들기:
    ```bash
    cd ~/btc_predict/live_trading
    cp upbit_keys.env.example upbit_keys.env
    nano upbit_keys.env      # 두 줄에 키 입력 후 Ctrl+O, Enter, Ctrl+X
    chmod 600 upbit_keys.env
    ```
  - 서버가 잘 돌면 업비트에서 PC(VPN IP)용 옛 키는 삭제한다
- **`keys=no`** (가상 30만 원으로 드라이런 중): 지금은 키를 넣지 않는다. 드라이런 도중 키를 넣으면 가상 장부 대신 실제 계좌 잔고를 읽어서, 가상으로 산 코인이 실제 잔고에 맞춰 줄어든다. 키는 실전 전환 직전(8번)에 넣는다.

키는 이 서버 안에만 둔다. 채팅·GitHub·메신저에 붙여넣지 않는다.

## 6. 텔레그램 알림 켜기
1. 텔레그램에서 **@BotFather** → `/newbot` → 이름 정하기 → **봇 토큰**(`123456:ABC...`)을 받는다
2. 만든 봇과의 대화방을 열고 아무 말이나 보낸다
3. 서버에서 chat id 확인 (토큰을 넣어 실행):
   ```bash
   curl -s "https://api.telegram.org/bot여기에_토큰/getUpdates" | grep -o '"chat":{"id":[-0-9]*'
   ```
   나온 숫자가 chat id다
4. 파일 만들기:
   ```bash
   cd ~/btc_predict/live_trading
   cp guard_alert.env.example guard_alert.env
   nano guard_alert.env       # 토큰과 chat id 입력
   chmod 600 guard_alert.env
   nano guard_config.json     # 맨 아래 "telegram": false 를 true 로
   ```
   서버에서는 Windows 알림이 안 뜨므로 `"windows_toast"`는 그대로 둬도 된다
5. 시험: `cd ~/btc_predict/live_trading && ../.venv/bin/python guard.py --test-alert`

받는 알림:
- 매일 10:20 매매 결과 (드라이런이면 계획, 실전이면 체결 결과)
- 매매 중 오류, 데이터 누락, 킬 스위치
- 급락 감시 규칙이 걸렸을 때 (`guard_config.json` 규칙)
- 서버 작업이 실패했을 때 (`서버 작업 실패: ...`)

## 7. 설치 (자동 실행 등록)
```bash
bash ~/btc_predict/live_trading/server/setup.sh
```
하는 일: 파이썬 패키지 설치, 서버 시간대를 한국 시간으로, 메모리가 작으면 스왑 추가, 매일 10:20 매매 타이머와 급락 감시 서비스 등록·시작, 로그 자동 정리(주 1회, 8주 보관).
마지막에 `(드라이런: 실제 주문 없음)`과 다음 실행 시각이 나오면 끝이다.

### 확인
```bash
bash ~/btc_predict/live_trading/server/status.sh          # 모드, 다음 실행, 최근 로그, 서버 IP
tail -f ~/btc_predict/live_trading/guard_console.log      # 감시 로그 실시간 (Ctrl+C로 나가기)
sudo systemctl start btc-live                             # 매매를 지금 한 번 실행 (오늘 이미 했으면 "already handled")
journalctl -u btc-live -u btc-guard --since today         # 서비스 기록 (실패 원인 볼 때)
```

## 8. 실전 전환 (1~2주 드라이런 뒤)
업비트 키가 서버에 있어야 한다 (5번). 실전 단계 설명은 [live_trading/README.md](../README.md)의 "단계별 시작 계획"을 따른다.

**실전 첫날** (10:20 드라이런이 끝난 뒤, 예: 10:30)
1. 1단계에서 앱으로 직접 산 코인을 봇에 넘기려면 한 번만 직접 실행 (넘길 코인이 없으면 `--adopt`를 뺀다):
   ```bash
   cd ~/btc_predict/live_trading
   ../.venv/bin/python live_trade.py --live --adopt
   ```
   출력과 업비트 앱의 체결을 확인한다.
2. 다음 날부터 자동으로 실전이 되도록 `bot_mode.env`를 바꾼다:
   ```bash
   nano bot_mode.env
   ```
   ```
   LIVE_ARGS=--live
   GUARD_ARGS=--live
   ```
   ```bash
   sudo systemctl restart btc-guard
   bash server/status.sh        # 실전 모드인지 확인
   ```
   10:20 타이머가 `--adopt` 없이 먼저 실전으로 돌면 장부가 원화만으로 시작하므로, 1번을 먼저 하고 2번을 한다.

- 드라이런으로 되돌리기: `bot_mode.env`의 두 줄을 다시 비우고 `sudo systemctl restart btc-guard`

## 9. 새 버전 받기
```bash
bash ~/btc_predict/live_trading/server/update.sh
```
키, 장부, 로그, `bot_mode.env`는 그대로 남는다. `config.json`, `guard_config.json`도 내 설정을 지키고, 새 기본값이 다르면 `*.new` 파일로 옆에 둔다고 알려 준다.

## 10. 비상 정지 / 삭제
```bash
sudo systemctl stop btc-live.timer btc-guard           # 지금 멈춤 (재부팅하면 다시 켜짐)
sudo systemctl disable --now btc-live.timer btc-guard  # 재부팅해도 안 켜지게
```
다시 켜기: `sudo systemctl enable --now btc-live.timer btc-guard`.
업비트 앱에서 API 키를 삭제하면 서버가 어떤 상태든 주문은 나가지 않는다.
서버를 아예 없앨 때는 Lightsail에서 인스턴스와 **고정 IP를 둘 다** 삭제해야 요금이 멈춘다.

## 파일 정리
| 파일 | 내용 |
|---|---|
| `setup.sh` | 설치·재설치 (여러 번 실행해도 됨) |
| `check_server.sh` | 바이낸스·업비트·텔레그램 접속 확인 |
| `status.sh` | 상태와 최근 로그 |
| `update.sh` | GitHub ZIP으로 새 버전 받기 |
| `btc-live.service` / `btc-live.timer` | 매일 10:20(한국 시간) 매매. 서버가 꺼져 있어 놓치면 켜질 때 한 번 실행 |
| `btc-guard.service` | 급락 감시. 꺼지면 30초 뒤 자동 재시작 |
| `btc-fail@.service` | 위 작업이 실패하면 텔레그램 알림 |
| `bot_mode.env.example` | 드라이런/실전 선택 (`../bot_mode.env`로 복사됨) |
