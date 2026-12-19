#!/usr/bin/env python3
"""한국 시세 보관소 갱신: data/marcap-{연도}.parquet 마지막 날 이후 거래일을
KRX 일별 스냅숏(FinanceData/fdr_krx_data_cache)으로 채워 넣는다.

- 새 날짜를 메우는 규칙은 대시보드 코드(tools/judoju.py의 kr_extend)를 그대로 씀
  (휴장일 파일 버리기, 마감 전 값은 다음 날 파일로 바로잡기).
- 바로잡을 기회를 주려고, 가장 마지막에 추가된 날은 저장하지 않고 다음 실행 때 저장함.
사용법: python3 update.py   (GitHub Actions가 평일 저녁 자동 실행)
"""
import os, sys, tempfile
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("JUDOJU_DATA", tempfile.mkdtemp(prefix="judoju_"))
sys.path.insert(0, os.path.join(HERE, "tools"))
import judoju  # noqa: E402

DATA = os.path.join(HERE, "data")


def main():
    files = sorted(f for f in os.listdir(DATA) if f.startswith("marcap-") and f.endswith(".parquet"))
    last_file = os.path.join(DATA, files[-1])
    cur = pd.read_parquet(last_file)
    if len(files) > 1 and cur["Date"].nunique() < 2:     # 새해 첫 파일이 거의 비었으면 작년 것도 붙여서 기준으로 씀
        cur = pd.concat([pd.read_parquet(os.path.join(DATA, files[-2])), cur], ignore_index=True)
    cur["Date"] = pd.to_datetime(cur["Date"])
    last = cur["Date"].max()
    ext, _ = judoju.kr_extend(cur, intraday=False)
    new = ext[ext["Date"] > last]
    days = sorted(new["Date"].unique())
    if len(days) < 2:
        print("[update] 저장할 새 날짜 없음 (마지막:", last.date(), ")")
        return
    keep = new[new["Date"] < days[-1]].copy()               # 마지막 날은 다음 실행 때 저장
    keep["Rank"] = keep.groupby("Date")["Marcap"].rank(ascending=False, method="first")
    for c, t in cur.dtypes.items():
        if c in keep.columns:
            try:
                keep[c] = keep[c].astype(t)
            except (ValueError, TypeError):
                pass
    keep = keep[[c for c in cur.columns if c in keep.columns]]
    for yr, part in keep.groupby(keep["Date"].dt.year):
        p = os.path.join(DATA, f"marcap-{yr}.parquet")
        old = pd.read_parquet(p) if os.path.exists(p) else part.iloc[0:0]
        old["Date"] = pd.to_datetime(old["Date"])
        out = pd.concat([old[old["Date"] < part["Date"].min()], part], ignore_index=True)
        out.to_parquet(p, index=False)
        print("[update]", os.path.basename(p), "추가", sorted({d.date().isoformat() for d in part["Date"]}))


if __name__ == "__main__":
    main()
