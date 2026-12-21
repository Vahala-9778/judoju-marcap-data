# judoju-marcap-data

주도주 사이클 대시보드용 한국 시세(marcap) 보관소.

원본 저장소인 `FinanceData/marcap`가 2026년 12월 사라져서, 이후로는 이 저장소에서
매주 자동으로 받아 쌓습니다 (judoju.py가 다운로드 → 여기로 push).

- `data/marcap-{연도}.parquet`: 한국 KRX 전종목 일별 시세 (FinanceData/marcap과 같은 형식: Code, Name, Close, ChangesRatio, Marcap, Market, Date 등)
- 매수 추천이 아니며, 투자 대시보드 코드(judoju.py)의 입력 자료로만 씁니다.

## 자동 갱신
- `.github/workflows/update.yml`: 월~토 20:30(한국 시간)에 `update.py` 실행 → 새 거래일을 붙여 커밋.
- `update.py`는 `tools/judoju.py`(대시보드 코드 사본)의 `kr_extend` 규칙으로 KRX 일별 스냅숏을 붙임.
  가장 마지막 날은 다음 날 파일로 종가를 바로잡을 수 있게 한 번 미뤄서 저장.
- 손으로 돌리기: GitHub 저장소 → Actions → "한국 시세 갱신" → Run workflow.

## 액티브 ETF 자료 (2026-12-21 추가)
- `collect_etf.py`: 네이버 증권에서 이름에 '액티브'가 들어간 ETF 전부(약 340개)와 비교용 KODEX 200·TIGER 미국S&P500을 받아
  `data/etf/{연도}/etf-{날짜}.json.gz`로 저장. 로그인 필요 없음.
  ETF마다 가격·NAV·순자산, 운용사·보수, 기간 수익률, 자금 유입, 자산·국가·업종 비중, **상위 10종목과 보유 주식 수**.
- `data/etf/index.json`: 저장된 날짜 목록(`dates`, `latest`).
- `.github/workflows/etf.yml`: 월~금 18:30·23:30(한국 시간) 자동 실행(이미 받은 날은 건너뜀, 장 마감 전에는 저장 안 함). 손으로 돌리기: Actions → "액티브 ETF 자료 모으기" → Run workflow.
- 매일 쌓인 상위 10종목 주식 수를 비교해 매니저가 사고판 종목을 봅니다(전체 구성종목이 아니라 상위 10개만이라는 점 주의).
