# judoju-marcap-data

주도주 사이클 대시보드용 한국 시세(marcap) 보관소.

원본 저장소인 `FinanceData/marcap`가 2026년 12월 사라져서, 이후로는 이 저장소에서
매주 자동으로 받아 쌓습니다 (judoju.py가 다운로드 → 여기로 push).

- `data/marcap-{연도}.parquet`: 한국 KRX 전종목 일별 시세 (FinanceData/marcap과 같은 형식: Code, Name, Close, ChangesRatio, Marcap, Market, Date 등)
- 매수 추천이 아니며, 투자 대시보드 코드(judoju.py)의 입력 자료로만 씁니다.
