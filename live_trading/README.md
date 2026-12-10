# 업비트 자동매매 (BTC 추세 추종)

모의매매와 **같은 고정 전략**(`paper_trading/strategy_frozen.py`)을 업비트 원화 마켓에서 매매한다.
- 신호: Binance USDT 1시간봉 (전략을 검증한 데이터)
- 주문: 업비트 원화 마켓 시장가
- 대상: `config.json`의 `"portfolio"`
  - `"BTC"` (기본, 2026-12-10부터): BTC 하나 (`portfolio_btc_frozen.py`). 모의매매 `paper_trade.py`와 같은 전략
  - `"MULTI"`: V6 코인 10개 (`portfolio_frozen.py`). 업비트 원화 마켓에 없는 코인의 몫은 현금
- BTC로 바꾼 이유: V8(생존 편향 없는 검증)에서 코인 여러 개(Sharpe 0.67)보다 BTC 하나(1.06)가 나았다. `btc_prediction_v8/README_v8.md`

### 2026-12-10 변경 (MULTI → BTC)
- `config.json`: `"portfolio": "BTC"`, `"kill_drawdown": 0.5` (BTC 추세의 백테스트 최대낙폭이 -43%라 36%면 정상적인 하락에도 멈춤)
- `guard_config.json`: `stop_loss`는 **알림만** (V9에서 -8% 손절 매도가 Sharpe를 낮춤. `btc_prediction_v9/README_v9.md`)
- 기존 장부(`dry_state.json`, `live_state.json`)에 BTC 말고 다른 코인이 있으면 봇이 멈추고 알려 준다. 그 코인은 앱에서 팔고 장부 파일을 지운 뒤 다시 실행한다. 현금과 BTC만 있으면 장부를 그대로 이어 쓴다

## 안전장치
| 장치 | 내용 |
|---|---|
| 기본값은 dry run | `--live`를 붙이지 않으면 주문 없이 계획만 출력한다 |
| 투자 한도 | `config.json`의 `capital_cap_krw`보다 많이 운용하지 않는다 |
| 봇 장부 | 봇은 자기가 산 코인과 자기 몫 원화만 장부(`live_state.json`의 `cash`, `holdings`)에 기록하고 그것만 사고판다. 계좌에 원래 있던 코인이나 한도 밖 원화는 건드리지 않는다 |
| 킬 스위치 | 봇 장부 기준 자산이 최고점 대비 50% 하락하면 모든 매매를 멈춘다. `live_state.json`에서 `"halted": true`를 지워야 다시 시작한다 |
| 데이터 누락 차단 | 바이낸스 시세가 한 코인이라도 안 받아지면 그날은 주문하지 않는다 (예전에는 그 코인을 팔았음) |
| 주문 실패 | 주문이 하나라도 실패하면 그 판단을 완료로 표시하지 않는다. 다시 실행하면 남은 차이만 주문한다 |
| 하루 1회 | 같은 판단 시점에는 한 번만 매매한다 (`--force`로 재실행 가능) |
| 오래된 데이터 차단 | 시세 데이터가 판단 시점보다 6시간 넘게 지났으면 매매하지 않는다 |
| 최소 주문 | 5,000원 미만 주문은 하지 않는다. 목표와 차이가 1칸(BTC는 한도 전체, MULTI는 한도/10)의 10% 미만이면 매매하지 않는다. 매도 수량은 소수 8자리에서 내림한다 |

## 준비 (한 번만)
1. 패키지 설치: 저장소 루트에서 venv를 만들고 `python -m pip install -r requirements.txt` (루트 [README](../README.md#설치-venv-한-번만) 참고)
2. 업비트 → 마이페이지 → Open API 관리에서 키 발급
   - 권한은 **자산조회, 주문조회, 주문하기**만. **출금은 절대 체크하지 않는다**
   - 허용 IP에 본인 PC의 공인 IP를 등록한다 (집 IP가 바뀌면 다시 등록)
3. `upbit_keys.env.example`을 복사해 `upbit_keys.env`를 만들고 키를 넣는다
   (git에 올라가지 않는다. 채팅에도 붙여넣지 말 것)

## 단계별 시작 계획
| 단계 | 기간 | 실행 | `config.json` 한도 | 다음 단계 조건 |
|---|---|---|---|---|
| 1 | 2~4주 | `python live_trade.py` (dry run). 출력된 주문을 **업비트 앱에서 직접** 넣는다 | 300000 | 계산이 매번 상식적이고 실제 체결이 계획과 맞음 |
| 2 | 2주 | 첫날만 `python live_trade.py --live --adopt`, 이후 `python live_trade.py --live`. 매일 업비트 앱으로 체결 확인 | 300000 (그대로) | 주문 오류 0건, 체결이 계획과 일치 |
| 3 | 이후 | `run_live.bat`에 `--live`를 붙여 작업 스케줄러로 자동 실행 | 300000 | 킬 스위치에 걸리지 않음 |

- 1단계 dry run은 계획대로 체결됐다고 가정하고 `dry_state.json`에 가상 장부를 쌓는다. 그래서 다음 날 계획이 실전과 같은 방식으로 나온다. 계획대로 주문을 넣지 못한 날이 있으면 `dry_state.json`을 지우고 다시 시작한다.
- 2단계 첫 실행의 `--adopt`는 계좌에 있는 대상 코인(1단계에서 직접 산 것)을 봇 몫으로 넘긴다. 1단계 포지션 없이 시작하면 `--adopt` 없이 실행한다. `--adopt`는 장부가 처음 만들어질 때만 쓸 수 있다.
- 2단계에서 한도를 낮추지 않는다. 낮추면 1단계 포지션 중 한도를 넘는 만큼을 바로 판다.

## 클라우드 서버에서 24시간 돌리기
PC·VPN 없이 리눅스 서버(AWS Lightsail 서울 등, 월 약 7천~1만 원)에서 매일 매매와 급락 감시를 자동으로 돌리고 텔레그램으로 결과를 받는 방법: [server/README_SERVER.md](server/README_SERVER.md)

## 매일 자동 실행 (작업 스케줄러)
판단에 쓰는 바이낸스 UTC 00시 1시간봉은 **한국 시간 10:00에 마감**된다. 그 전에 돌리면 어제 데이터라 매매하지 않으므로 매일 **10:20**에 실행한다.

관리자 PowerShell에서 한 번:
```powershell
cd $HOME\Desktop\btc_predict\live_trading
powershell -ExecutionPolicy Bypass -File .\install_live_task.ps1
```
- 기본은 dry run(주문 없음). 실제 주문은 `run_live.bat`의 `python live_trade.py` 뒤에 ` --live`를 붙여야 나간다 (2·3단계)
- PC가 꺼져 있어 놓친 날은 켜질 때 한 번 실행된다. 절전 중이면 깨워서 실행한다
- 바로 시험: `Start-ScheduledTask -TaskName BTC_Live` 후 `Get-Content .\live_console.log -Tail 30`
- 삭제: `Unregister-ScheduledTask -TaskName BTC_Live -Confirm:$false`

## 급변 감시 (guard.py)
매일 매매(10:20) 뒤에도 봇이 가진 코인의 업비트 가격을 5초마다 확인하고, 가격이 너무 떨어지면 바로 알린다. 기본 설정은 **하락 알림만** 보내고 팔지 않는다 (V9: 장중 손절 매도는 성과를 낮췄다. 매도 규칙은 설정으로 켤 수 있다).

- **기준가**: 그날 `live_trade.py`가 매매할 때 쓴 가격(장부의 `ref_prices`). 다음 날 매매가 끝나면 새 기준가로 바뀌고 규칙도 다시 켜진다
- **기본은 dry run**: `--live`가 없으면 실제 주문 없이 알림만 보내고 `dry_state.json` 가상 장부에서만 판 것으로 기록한다
- **봇 장부만**: 장부(`holdings`)에 있는 코인만 보고, 판 만큼 장부에 반영한다. 계좌의 다른 코인은 건드리지 않는다
- **충돌 방지**: 매일 매매와 감시가 장부를 동시에 쓰지 않도록 잠근다(`*.lock`). 매일 매매 중에는 감시 매도를 잠깐 미룬다
- **킬 스위치**: `halted` 상태면 감시는 알림만 보낸다
- **한 번만**: 같은 규칙은 코인마다 하루 한 번만 동작한다. 감시를 껐다 켜도 기억한다(`guard_state.json`). 급변(창) 규칙은 창 길이마다 한 번
- 감시가 판 코인은 다음 날 아침 매매에서 전략 신호가 여전히 보유면 다시 산다 (전략은 그대로)

### 규칙 바꾸기: `guard_config.json`
기본값:

| 이름 | 종류(`type`) | 기준 | 대응 |
|---|---|---|---|
| `stop_loss` | `drop_from_ref` | 기준가 대비 **-8%** | 알림만 (V9 결과로 매도 끔. 다시 켜려면 `"action": "sell", "fraction": 1.0`) |
| `take_profit` | `rise_from_ref` | 기준가 대비 +15% | 절반 매도 (기본 꺼짐) |
| `flash_crash` | `drop_in_window` | **15분** 안에 고점 대비 **-5%** | 알림만 |
| `flash_pump` | `rise_in_window` | 15분 안에 저점 대비 +7% | 알림만 (기본 꺼짐) |
| `trailing_stop` | `drop_from_peak` | 기준가 대비 +8%(`arm_pct`)까지 오른 뒤 장중 고점 대비 -6% | 전량 매도 (기본 꺼짐) |

꺼진 규칙은 `"enabled": false`. 켜려면 그 줄을 지우거나 `true`로 바꾼다.

- `pct`: 퍼센트 숫자 (8 = 8%)
- `action`: `"alert"`(알림만) 또는 `"sell"`(매도). `fraction`: 팔 비율 (1.0 전량, 0.5 절반). 남는 금액이 5,000원 미만이면 전량 판다
- 규칙을 더 넣거나 빼도 된다. 같은 `type`을 여러 개 둘 수 있다 (예: -5% 절반, -10% 전량)
- `poll_sec`: 확인 간격(초). `heartbeat_min`: 정상 동작 로그 간격(분)
- 바꾼 뒤에는 감시를 다시 시작해야 적용된다

### 알림
- 기본: Windows 알림(작업 표시줄 풍선)과 `guard_console.log`
- 휴대폰으로 받으려면 텔레그램: `guard_alert.env.example`을 `guard_alert.env`로 복사해 봇 토큰과 chat id를 넣고 `guard_config.json`의 `"telegram": true`
- 시험: `python guard.py --test-alert`
- 텔레그램을 켜면 매일 매매(`live_trade.py`) 결과와 오류도 같은 채팅으로 온다

### 실행 (PowerShell)
```powershell
cd $HOME\Desktop\btc_predict\live_trading
..\.venv\Scripts\python.exe guard.py --once    # 한 번 확인하고 종료
..\.venv\Scripts\python.exe guard.py           # 계속 감시 (Ctrl+C로 종료)
```
감시 모드는 매일 매매와 맞춘다. 1단계(dry run)면 `guard.py`, 2·3단계(`--live`)면 `guard.py --live`.

### PC에서 항상 켜 두기
관리자 PowerShell에서 한 번:
```powershell
cd $HOME\Desktop\btc_predict\live_trading
powershell -ExecutionPolicy Bypass -File .\install_guard_task.ps1
```
- 로그인하면 `run_guard.bat`이 자동으로 켜지고, 꺼지면 다시 켠다 (bat 자체도 30초 뒤 재시작)
- 실제 매도로 바꾸려면 `run_guard.bat`의 `set GUARD_ARGS=`를 `set GUARD_ARGS=--live`로 바꾼다
- 확인: `Get-ScheduledTask -TaskName BTC_Guard` / 로그: `Get-Content .\guard_console.log -Tail 20 -Wait`
- 끄기: `Stop-ScheduledTask -TaskName BTC_Guard` / 삭제: `Unregister-ScheduledTask -TaskName BTC_Guard -Confirm:$false`
- PC가 절전에 들어가면 감시도 멈춘다. 전원이 연결된 동안 절전을 끄려면 `powercfg /change standby-timeout-ac 0`
- VPN이 끊겨 IP가 바뀌면 업비트 주문 API가 거절한다. 감시는 시세로 계속 동작하고, 매도 실패를 알린 뒤 60초 간격으로 3번까지 다시 시도한다
- 오프라인 테스트: `python test_guard.py`

## ZIP으로 새 버전 받을 때
GitHub에서 ZIP을 받아 덮어쓸 때 아래 파일은 **내 PC에만 있으니 지우지 말고 그대로 둔다** (ZIP에는 없다):
`upbit_keys.env`, `guard_alert.env`, `live_state.json`, `dry_state.json`, `guard_state.json`, `dry_guard_state.json`, `live_log.csv`, `*.log`.
덮어쓰기 전에 작업을 멈추고(`Stop-ScheduledTask -TaskName BTC_Guard`), 덮어쓴 뒤 다시 켠다(`Start-ScheduledTask -TaskName BTC_Guard`).
`guard_config.json`, `config.json`을 직접 고쳤다면 덮어쓰기 전에 따로 복사해 둔다.

## 주의
- 봇은 장부에 적힌 만큼만 자기 것으로 본다. 그래도 봇이 산 코인을 앱에서 따로 팔면 장부가 줄어든 잔고에 맞춰지고, 킬 스위치는 그걸 손실로 본다. 봇 몫은 손대지 말 것
- 원화를 출금해 계좌 원화가 봇 장부 현금보다 적어지면 역시 손실로 계산된다
- 신호는 Binance 가격, 체결은 업비트 원화 가격이라 김치 프리미엄이나 환율에 따라 결과가 조금 다를 수 있다
- 업비트 수수료 0.05%는 백테스트 가정(0.15~0.20%)보다 낮다
- 이 코드는 업비트 실제 API에 연결해 시험하지 못했다(개발 환경에서 접속 차단). 주문 로직은 가짜 거래소로 300일 시뮬레이션해 검증했다
- 기록: `live_log.csv`(주문, 감시 매도는 mode `GUARD_LIVE`/`GUARD_DRY`), `live_console.log`(실행 출력), `live_state.json`(실전 상태·장부), `dry_state.json`(dry run 상태·가상 장부)
- 오프라인 테스트: `python test_live_trade.py` (가짜 거래소, 네트워크·키 불필요), `python test_notify.py`
