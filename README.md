# btc_predict

BTC 차트 분석·예측 실험(`btc_prediction_v3`~`v6`)과, 그중 고정한 전략을 돌리는 봇 두 개.

| 폴더 | 내용 |
|---|---|
| `paper_trading/` | 실시간 모의매매 (돈은 쓰지 않음) |
| `live_trading/` | 업비트 자동매매 (기본값 dry run) |
| `btc_prediction_v*/` | 전략 연구·백테스트 |

## 설치 (venv, 한 번만)

저장소 루트에서 가상환경을 만들고 패키지를 설치한다. `run_paper.bat`, `run_live.bat`은 루트의 `.venv`가 있으면 자동으로 그 파이썬을 쓰므로, 작업 스케줄러에서도 따로 활성화할 필요가 없다.

Windows (명령 프롬프트):
```
cd C:\경로\btc_predict
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

macOS / Linux:
```
cd btc_predict
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

| 파일 | 용도 | 패키지 |
|---|---|---|
| `requirements.txt` | 모의매매·자동매매 실행 | numpy, pandas, requests, PyJWT |
| `requirements-verify.txt` | `--verify` (고정 코드 ↔ V5/V6 백테스트 비교) | 위 + matplotlib, lightgbm, scikit-learn |

`--verify`를 돌릴 때만 `python -m pip install -r requirements-verify.txt`를 추가로 실행한다.
`--verify`는 `btc_v4.py`/`btc_v5.py`/`btc_v6.py`를 불러오는데, 이 파일들이 첫 줄에서 matplotlib과 lightgbm을 import하기 때문이다.

설치 확인:
```
python -c "import numpy, pandas, requests, jwt; print('ok')"
```
`ModuleNotFoundError`가 나면 venv가 활성화되지 않은 창에서 실행한 것이다. `.venv\Scripts\activate`를 먼저 실행하거나 `.venv\Scripts\python.exe paper_trade.py`처럼 직접 지정한다.

각 연구 폴더(`btc_prediction_v3`, `v4`)의 `requirements_v*.txt`는 해당 버전 실험용이다.
