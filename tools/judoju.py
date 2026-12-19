#!/usr/bin/env python3
"""주도주 사이클 대시보드 (한국·미국) — 데이터 수집 + 스캔 + 인사이트 + 대시보드 생성, 한 파일 버전.

규칙(한규범 '주도주 사이클 절대법칙'을 코드로 옮긴 후보 선별 도구, 매수 추천 아님):
  - 주봉 종가 기준 이동평균 4·13·26·52주
  - 정배열 진입: 4 > 13 > 26 > 52 가 처음 성립한 주 → 사이클 시작
  - 4-13 데드크로스: 4주선이 13주선 아래로 → 1차 경고 (다시 위로 올라오면 경고 해제)
  - 4-26 데드크로스: 4주선이 26주선 아래로 → 사이클 종료
  - 위험 구간: 사이클 지속 52주 이상
  - 공세종말점 체크(3개, 4-13 데드크로스 전 종목만): ① 델타 음전환(4주선 주간 변화 < 0)
    ② 4-13 이격 2주 연속 축소 ③ 13주선 상승폭이 4주 전보다 둔화

인사이트(과거 주를 같은 규칙으로 다시 계산해서 만듦):
  - 국면 판정: 정배열 비중(폭)·4주 순유입(진입-종료)·폭 4주 변화로 바닥 탈출/확산/과열권/냉각/침체/혼조
  - 규칙 성적표: 공세 n/3별 4주 내 경고 비율, 경고 후 8주 내 종료 비율, 국면별 진입 13주 성과, 사이클 생존율
  - 종목 변화 일지(최근 8주), 섹터 로테이션(26주), 주간 해설(data/commentary.json, 매주 Claude가 작성)

사용법:  python3 judoju.py                 (데이터 받기 + 계산 + output/ 생성)
         python3 judoju.py --no-download   (data/ 에 있는 파일로만 실행)
"""
import argparse, datetime as dt, json, os, subprocess, urllib.error, urllib.request
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("JUDOJU_DATA") or os.path.join(BASE, "data")     # PC 실행 때는 app.py가 드라이브 밖 폴더로 지정
OUT = os.environ.get("JUDOJU_OUT") or os.path.join(BASE, "output")
KR_MIN_MARCAP = 100e9          # 시가총액 1,000억 원 이상만
MIN_WEEKS = 60                 # 52주선 + 여유
KR_YEARS = 4                   # 한국 시세 몇 해치를 쓸지(이력 백필용)
US_WEEKS = 230                 # 미국 시세 몇 주치를 쓸지
TIMELINE_WEEKS = 52
LOG_WEEKS = 8
COMMENTARY = os.environ.get("JUDOJU_COMMENTARY") or os.path.join(DATA, "commentary.json")

# 한국 시세: 원본 FinanceData/marcap 저장소가 2026-12 사라짐 → 내 보관소(judoju-marcap-data)를 먼저,
# 안 되면 원본·복사본(fork) 순서로 시도
URL_MARCAP_LIST = [
    "https://raw.githubusercontent.com/Vahala-9778/judoju-marcap-data/master/data/marcap-{y}.parquet",
    "https://raw.githubusercontent.com/FinanceData/marcap/master/data/marcap-{y}.parquet",
    "https://raw.githubusercontent.com/hanjae9677-hub/marcap/master/data/marcap-{y}.parquet",
    "https://raw.githubusercontent.com/HyeonSooJ/marcap/master/data/marcap-{y}.parquet",
]
URL_MARCAP = URL_MARCAP_LIST[2]   # market.py(PC)가 이 이름을 씀 — 살아있는 복사본 주소
URL_KR_DESC = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/master/data/listing/desc/{d}.csv"
URL_KR_DAY = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/master/data/listing/krx/{d}.csv"  # KRX 전종목 일별 스냅숏(하루 몇 번 갱신)
URL_KR_DAY_COMMIT = "https://api.github.com/repos/FinanceData/fdr_krx_data_cache/commits?path=data/listing/krx/{d}.csv&per_page=1"
URL_KR_SECTOR = "https://raw.githubusercontent.com/FinanceData/stock_master/master/stock_master.csv.gz"  # 2018년 예비용
URL_US_PRICES = "https://github.com/Johnbrick123/sp500-data/releases/download/data/prices.parquet"
URL_SP500 = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"

SECTOR_KO = {
    "Information Technology": "정보기술", "Health Care": "헬스케어", "Financials": "금융",
    "Consumer Discretionary": "경기소비재", "Communication Services": "커뮤니케이션",
    "Industrials": "산업재", "Consumer Staples": "필수소비재", "Energy": "에너지",
    "Utilities": "유틸리티", "Real Estate": "부동산", "Materials": "소재",
}
REGIME_NOTE = {
    "바닥 탈출": "정배열 비중이 15% 미만으로 낮지만 최근 4주 진입이 종료보다 많음",
    "확산": "최근 4주 진입이 종료보다 많고 정배열 비중도 늘어나는 중",
    "과열권": "정배열 비중 35% 이상. 과거 이 구간의 신규 진입은 성과가 나빴음",
    "냉각": "최근 4주 종료가 진입보다 많고 정배열 비중이 줄어드는 중",
    "침체": "정배열 비중 15% 미만이고 진입이 늘지 않음",
    "혼조": "뚜렷한 방향 없음",
}


def log(*a):
    print("[judoju]", *a, flush=True)


def fetch(url, path, min_bytes=1000, quiet=False):
    """파일 받기. 파이썬 기본 기능으로 받고, 실패하면 curl로 한 번 더 시도."""
    tmp = path + ".part"
    if not quiet:
        log("다운로드", url.split("/")[-1])
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "judoju-dashboard"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            total, got, mark = int(r.headers.get("Content-Length") or 0), 0, 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if not quiet and total > 50e6 and got * 10 // total > mark:
                    mark = got * 10 // total
                    log(f"  {got / 1e6:.0f}/{total / 1e6:.0f}MB")
    except urllib.error.HTTPError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    except Exception:
        subprocess.run(["curl", "-sLf" if quiet else "-sSLf", "--retry", "3", "-m", "900", "-o", tmp, url], check=True)
    if os.path.getsize(tmp) < min_bytes:
        raise RuntimeError(f"파일이 너무 작음: {url}")
    os.replace(tmp, path)


def download_all():
    os.makedirs(DATA, exist_ok=True)
    y = dt.date.today().year
    for yr in range(y - KR_YEARS + 1, y + 1):
        p = os.path.join(DATA, f"marcap-{yr}.parquet")
        if yr < y and os.path.exists(p) and os.path.getsize(p) > 1e6:
            continue  # 지난 해 파일은 바뀌지 않음
        for i, url in enumerate(URL_MARCAP_LIST):
            try:
                fetch(url.format(y=yr), p, 1e6)
                break
            except Exception as e:
                log("받기 실패, 다음 출처로", url.split("/")[3], type(e).__name__)
                if i == len(URL_MARCAP_LIST) - 1:
                    if os.path.exists(p):   # 전에 받아 둔 파일이 있으면 그걸로 계속(최근 며칠은 KRX 스냅숏이 메움)
                        log("모든 출처 실패 — 전에 받은 파일 사용", os.path.basename(p))
                    else:
                        raise
    p = os.path.join(DATA, "kr_sector.csv.gz")
    if not os.path.exists(p):
        fetch(URL_KR_SECTOR, p)
    for back in range(0, 60):  # KRX 업종 최신 스냅숏: 오늘부터 하루씩 거슬러 올라가며 찾기
        d = (dt.date.today() - dt.timedelta(days=back)).isoformat()
        try:
            fetch(URL_KR_DESC.format(d=d), os.path.join(DATA, "kr_desc.csv"), 100000, quiet=True)
            log("KRX 업종 스냅숏", d)
            open(os.path.join(DATA, "kr_desc_date.txt"), "w", encoding="utf-8").write(d)
            break
        except Exception:
            continue
    fetch(URL_US_PRICES, os.path.join(DATA, "us_prices.parquet"), 1e7)
    fetch(URL_SP500, os.path.join(DATA, "sp500.csv"))


# ───────────────────────── 최근 며칠 메우기 ─────────────────────────
KST = dt.timezone(dt.timedelta(hours=9))


def snap_time(day):
    """그 날짜 스냅숏 파일이 마지막으로 갱신된 시각(KST). 못 알아내면 None."""
    try:
        req = urllib.request.Request(URL_KR_DAY_COMMIT.format(d=day.isoformat()),
                                     headers={"User-Agent": "judoju-dashboard", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            c = json.loads(r.read().decode("utf-8"))
        return dt.datetime.fromisoformat(c[0]["commit"]["committer"]["date"].replace("Z", "+00:00")).astimezone(KST)
    except Exception:
        return None


def kr_extend(d, intraday=False):
    """marcap은 하루 반쯤 늦게 올라옴 → 그 뒤 거래일을 KRX 일별 스냅숏(fdr_krx_data_cache)으로 메움.
    d: marcap 원본 DataFrame(Code, Date, Close, ChangesRatio… ). intraday=True면 오늘 장중 스냅숏도 넣음.
    반환: (늘린 DataFrame, {날짜문자열: "장중 HH:MM"} — 장 마감 전 스냅숏인 날만)
    주의: KRX 종가는 시간외 거래가 끝나는 18시 무렵에야 확정됨. 그 전 스냅숏이 그날의 마지막 파일이면
    다음 날 파일의 '전일 종가'(종가−대비)로 종가를 바로잡음."""
    d = d.copy()
    d["Date"] = pd.to_datetime(d["Date"])
    last = d["Date"].max().date()
    now = dt.datetime.now(KST)
    folder = os.path.join(DATA, "kr_days")
    os.makedirs(folder, exist_ok=True)
    dates = sorted(d["Date"].unique())
    prev = d[d["Date"] == dates[-1]].set_index("Code")["Close"]
    prev2 = d[d["Date"] == dates[-2]].set_index("Code")["Close"] if len(dates) > 1 else prev
    added, partial = [], {}          # added: [(날짜, 그날 DataFrame(원본 열 전부), 파일 경로)]
    day = last + dt.timedelta(days=1)
    while day <= now.date():
        if day.weekday() >= 5:
            day += dt.timedelta(days=1)
            continue
        p = os.path.join(folder, f"{day.isoformat()}.csv")
        done, t = os.path.exists(p + ".final"), None
        try:
            if not done:
                fetch(URL_KR_DAY.format(d=day.isoformat()), p, 100000, quiet=True)
                t = snap_time(day)   # 깃허브 API(PC에서는 됨). 모르면: 지난 날은 저녁 수집분이 있다고 보고 마감으로 침
                done = t >= dt.datetime.combine(day, dt.time(18, 5), KST) if t else day < now.date()
                if done and (t or day < now.date() - dt.timedelta(days=1)):
                    open(p + ".final", "w").close()
            x = pd.read_csv(p, dtype={"Code": str}).rename(columns={"ChagesRatio": "ChangesRatio"})
        except Exception:
            day += dt.timedelta(days=1)
            continue
        for c in ("Close", "Open", "High", "Low", "Volume", "Amount", "Marcap", "Changes", "ChangesRatio", "Stocks"):
            if c in x.columns:   # 장 시작 전 스냅숏은 가격 칸이 '-' → 숫자로 바꾸고 못 바꾸면 빈칸(2026-10-26 오류 수정)
                x[c] = pd.to_numeric(x[c], errors="coerce")
        x = x[(x["Close"] > 0) & (x["Volume"] > 0)].drop_duplicates("Code")
        base = (x["Close"] - x["Changes"]).set_axis(x["Code"])          # 이 파일이 말하는 '전일 종가'
        match = lambda ref: ((base.reindex(ref.index).dropna() - ref.reindex(base.index).dropna()).abs() < 1).mean()
        ok = match(prev)
        if ok <= 0.8 and added:
            # 휴장일 파일(전 거래일 내용 그대로)인지, 직전 날 파일이 마감 전 값이었는지 구분
            px = added[-1][1].set_index("Code")
            px = px.astype({c: float for c in ("Close", "Marcap", "ChangesRatio") if c in px.columns})
            same = (x.set_index("Code")["Volume"].reindex(px.index) == px["Volume"]).mean()
            if same < 0.5:                                   # 휴장일이 아님 → 직전 날을 이 파일 기준으로 바로잡기
                pday, _, pp = added[-1]
                fix = base.reindex(px.index).dropna()
                r = fix / px.loc[fix.index, "Close"]
                px.loc[fix.index, "Close"] = fix
                if "Marcap" in px.columns:
                    px.loc[fix.index, "Marcap"] = px.loc[fix.index, "Marcap"] * r
                ref = prev2.reindex(fix.index)
                px.loc[fix.index, "ChangesRatio"] = ((fix / ref - 1) * 100).round(2).where(ref.notna(), px.loc[fix.index, "ChangesRatio"])
                added[-1] = (pday, px.reset_index(), pp)
                partial.pop(pday.isoformat(), None)
                if os.path.exists(pp + ".final"):
                    os.remove(pp + ".final")               # 다음에 다시 받기
                prev = px["Close"]
                ok = match(prev)
                log("KRX 스냅숏 바로잡음", pday.isoformat(), "(마감 전 값 → 다음 날 기준 전일 종가)")
        if len(base) > 500 and ok > 0.8:                     # 전날 종가와 이어지는 진짜 그날 시세
            if not done:
                if not intraday:
                    break
                partial[day.isoformat()] = f"장중 {t:%H:%M}" if t else "장중"
            x["Date"] = pd.Timestamp(day)
            added.append((day, x, p))
            prev2, prev = prev, x.set_index("Code")["Close"]
        day += dt.timedelta(days=1)
    for day_, x, _ in added:
        log("KRX 스냅숏으로 추가", day_.isoformat(), partial.get(day_.isoformat(), "마감"))
    if added:
        d = pd.concat([d] + [x[[c for c in d.columns if c in x.columns]] for _, x, _ in added], ignore_index=True)
    return d, partial


# ───────────────────────── 주봉 만들기 ─────────────────────────
def to_weekly(df, today):
    """df: code,date,close. 금요일 마감 주봉. 아직 끝나지 않은 주는 버림."""
    df = df.sort_values(["code", "date"])
    df["wk"] = df["date"].dt.to_period("W-FRI").dt.end_time.dt.normalize()
    w = df.groupby(["code", "wk"], sort=True).agg(close=("close", "last")).reset_index()
    last_wk = w["wk"].max()
    if pd.Timestamp(today) < last_wk:  # 이번 주가 아직 진행 중
        w = w[w["wk"] < last_wk]
    return w


def kr_load(today):
    yrs = sorted(f for f in os.listdir(DATA) if f.startswith("marcap-"))[-KR_YEARS:]
    cols = ["Code", "Name", "Close", "ChangesRatio", "Marcap", "Market", "Date"]
    d = pd.concat([pd.read_parquet(os.path.join(DATA, f), columns=cols) for f in yrs])
    d, _ = kr_extend(d)                                            # marcap 이후 마감된 날 메우기
    d = d[d["Market"].isin(["KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"])]
    d = d[d["Code"].str.match(r"^\d{5}0$")]                       # 보통주만
    d = d[~d["Name"].str.contains("스팩|리츠|SPAC", regex=True)]
    d = d[d["Close"] > 0].rename(columns={"Code": "code", "Date": "date", "Close": "close"})
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values(["code", "date"])
    # 수정주가: KRX 등락률은 권리락·액면분할이 반영된 기준가 대비 → 기준가/전일종가 비율로 소급 조정
    base = d["close"] / (1 + d["ChangesRatio"].fillna(0) / 100)
    prev = d.groupby("code")["close"].shift(1)
    f = (base / prev).where(prev.notna(), 1.0)
    f = f.where((np.log(f).abs() > 0.05), 1.0)                    # 반올림 오차 무시
    rev = f.iloc[::-1].groupby(d["code"].iloc[::-1]).cumprod().iloc[::-1]
    d["close"] = d["close"] * (rev / f)
    last = d.groupby("code").tail(1).set_index("code")
    meta = pd.DataFrame({"name": last["Name"], "market": last["Market"].str.replace(" GLOBAL", ""),
                         "marcap": last["Marcap"], "last_date": last["date"]})
    meta = meta[(meta["marcap"] >= KR_MIN_MARCAP) & (meta["last_date"] == d["date"].max())]
    sec = pd.read_csv(os.path.join(DATA, "kr_sector.csv.gz"), dtype=str).set_index("Symbol")["Sector"]
    meta["prod"] = ""
    pd_ = os.path.join(DATA, "kr_desc.csv")
    if os.path.exists(pd_):
        desc = pd.read_csv(pd_, dtype=str).drop_duplicates("Code").set_index("Code")
        sec = desc["Industry"].combine_first(sec)
        meta["prod"] = desc["Products"].reindex(meta.index).fillna("")
    meta["sector"] = sec.reindex(meta.index).fillna("미분류")
    over = os.path.join(DATA, "kr_sector_override.csv")          # 직접 고친 업종(선택)
    if os.path.exists(over):
        o = pd.read_csv(over, dtype=str).set_index("code")["sector"]
        meta.loc[meta.index.intersection(o.index), "sector"] = o
    w = to_weekly(d[d["code"].isin(meta.index)][["code", "date", "close"]], today)
    return w, meta, d["date"].max()


def us_load(today):
    sp = pd.read_csv(os.path.join(DATA, "sp500.csv"), dtype=str)
    sp["code"] = sp["Symbol"].str.replace(".", "-", regex=False)
    import pyarrow.parquet as pq
    start = pd.Timestamp(today) - pd.Timedelta(weeks=US_WEEKS)
    t = pq.read_table(os.path.join(DATA, "us_prices.parquet"), columns=["date", "ticker", "adj_close", "close"],
                      filters=[("date", ">=", start)]).to_pandas()
    t["ticker"] = t["ticker"].str.replace(".", "-", regex=False)
    t = t[t["ticker"].isin(sp["code"])].rename(columns={"ticker": "code"})
    t["close"] = t["adj_close"].fillna(t["close"])
    t = t.dropna(subset=["close"])
    last = t["date"].max()
    m = sp.set_index("code")
    meta = pd.DataFrame({"name": m["Security"], "market": "S&P500",
                         "sector": m["GICS Sector"].map(SECTOR_KO).fillna(m["GICS Sector"]),
                         "prod": m["GICS Sub-Industry"], "marcap": np.nan})
    live = t.groupby("code")["date"].max()
    meta = meta[meta.index.isin(live[live >= last - pd.Timedelta(days=7)].index)]
    w = to_weekly(t[t["code"].isin(meta.index)][["code", "date", "close"]], today)
    return w, meta, last


# ───────────────────────── 사이클 상태 (모든 주) ─────────────────────────
def next_dist(evs, kind):
    """각 주에서 다음 kind 이벤트까지 남은 주 수(없으면 큰 값)."""
    out = np.full(len(evs), 10**6)
    nxt = None
    for i in range(len(evs) - 1, -1, -1):
        out[i] = (nxt - i) if nxt is not None else 10**6
        if evs[i] == kind:
            nxt = i
    return out


def analyze(w, meta):
    """종목별로 모든 주의 사이클 상태를 계산. 반환: 상태표(주×종목), 현재 종목 기록, 주 목록."""
    w = w.copy()
    g = w.groupby("code")["close"]
    for n in (4, 13, 26, 52):
        w[f"m{n}"] = g.transform(lambda s, n=n: s.rolling(n, min_periods=n).mean())
    weeks = sorted(w["wk"].unique())
    rows, stocks = [], []
    for code, s in w.groupby("code", sort=False):
        if len(s) < MIN_WEEKS or code not in meta.index:
            continue
        c, m4, m13, m26, m52 = (s[k].to_numpy() for k in ("close", "m4", "m13", "m26", "m52"))
        wk = s["wk"].to_numpy()
        al = (m4 > m13) & (m13 > m26) & (m26 > m52)
        n = len(s)
        act = np.zeros(n, bool); warn = np.zeros(n, bool); age = np.zeros(n, int); cn = np.zeros(n, int)
        evs = [""] * n
        active, start, wflag = False, None, False
        for i in range(5, n):
            if np.isnan(m52[i]) or np.isnan(m52[i - 1]):
                continue
            if not active:
                if al[i] and not al[i - 1]:
                    active, start, wflag, evs[i] = True, i, False, "entry"
            elif m4[i] < m26[i]:
                active, evs[i] = False, "end"
                age[i] = i - start + 1
            elif m4[i] < m13[i] and m4[i - 1] >= m13[i - 1]:
                wflag, evs[i] = True, "warn"
            elif m4[i] >= m13[i] and wflag:
                wflag, evs[i] = False, "clear"
            if active:
                act[i], warn[i], age[i] = True, wflag, i - start + 1
                if m4[i] >= m13[i]:
                    sp = lambda j: m4[j] / m13[j]
                    cn[i] = int(m4[i] < m4[i - 1]) + int(sp(i) < sp(i - 1) < sp(i - 2)) + \
                        int((m13[i] - m13[i - 1]) < (m13[i - 4] - m13[i - 5]))
        nw, ne = next_dist(evs, "warn"), next_dist(evs, "end")
        f4 = np.r_[c[4:] / c[:-4] - 1, [np.nan] * 4]
        f8 = np.r_[c[8:] / c[:-8] - 1, [np.nan] * 8]
        f13 = np.r_[c[13:] / c[:-13] - 1, [np.nan] * 13]
        valid = ~np.isnan(m52)
        rows.append(pd.DataFrame({"code": code, "wk": wk, "al": al, "act": act, "warn": warn, "age": age, "cn": cn,
                                  "ev": evs, "nw": nw, "ne": ne, "f4": f4, "f8": f8, "f13": f13,
                                  "idx": np.arange(n), "n": n})[valid])
        i = n - 1
        rec = {"code": code, "name": meta.at[code, "name"], "sector": meta.at[code, "sector"],
               "prod": meta.at[code, "prod"], "close": float(c[i]),
               "marcap": None if pd.isna(meta.at[code, "marcap"]) else float(meta.at[code, "marcap"]),
               "aligned": bool(al[i]), "active": bool(act[i]), "warn": bool(warn[i]),
               "spread": float((m4[i] / m13[i] - 1) * 100), "ev": evs[i],
               "ended_wk": next((str(pd.Timestamp(wk[j]).date()) for j in range(n - 1, max(0, n - LOG_WEEKS) - 1, -1) if evs[j] == "end"), None)}
        if act[i]:
            st = i - age[i] + 1
            rec.update({"weeks": int(age[i]), "entry_wk": str(pd.Timestamp(wk[st]).date()),
                        "ret": float((c[i] / c[st] - 1) * 100), "dd": float((c[i] / c[st:i + 1].max() - 1) * 100),
                        "climax": [bool(m4[i] >= m13[i] and m4[i] < m4[i - 1]),
                                   bool(m4[i] >= m13[i] and m4[i] / m13[i] < m4[i - 1] / m13[i - 1] < m4[i - 2] / m13[i - 2]),
                                   bool(m4[i] >= m13[i] and (m13[i] - m13[i - 1]) < (m13[i - 4] - m13[i - 5]))],
                        "climax_n": int(cn[i]),
                        "stage": "위험" if age[i] >= 52 else "후기" if age[i] >= 26 else "중기" if age[i] >= 13 else "초기"})
            k = min(n, 60)
            rec["spark"] = [round(float(x), 4) for x in c[-k:]]
            rec["spark13"] = [None if np.isnan(x) else round(float(x), 4) for x in m13[-k:]]
            rec["spark_start"] = int(max(0, st - (n - k)))
        stocks.append(rec)
    S = pd.concat(rows, ignore_index=True)
    S["sector"] = S["code"].map(meta["sector"])
    return S, stocks, weeks


# ───────────────────────── 인사이트 ─────────────────────────
def regime_of(b, b4, net4):
    if b >= 35:
        return "과열권"
    if net4 > 0 and b < 15:
        return "바닥 탈출"
    if net4 > 0 and b - b4 > 0:
        return "확산"
    if net4 < 0 and b - b4 < 0:
        return "냉각"
    if b < 15:
        return "침체"
    return "혼조"


def timeline(S):
    t = S.groupby("wk").agg(breadth=("al", "mean"), active=("act", "sum"),
                            entries=("ev", lambda x: int((x == "entry").sum())),
                            warns=("ev", lambda x: int((x == "warn").sum())),
                            ends=("ev", lambda x: int((x == "end").sum())))
    t["breadth"] *= 100
    t["net4"] = (t["entries"] - t["ends"]).rolling(4).sum()
    t["b4"] = t["breadth"].shift(4)
    t["regime"] = [regime_of(b, b4, n) if not (np.isnan(b4) or np.isnan(n)) else None
                   for b, b4, n in zip(t["breadth"], t["b4"], t["net4"])]
    return t


def pct(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x) * 100, 1)


def scorecard(S, t):
    ok4, ok8 = S["f4"].notna(), S["f8"].notna()
    live = S["act"] & ~S["warn"] & (S["ev"] != "end")
    climax = []
    for k in range(4):
        x = S[live & ok4 & (S["cn"] == k)]
        climax.append({"n": k, "count": int(len(x)), "p_warn4": pct((x["nw"] <= 4).mean()), "med_f4": pct(x["f4"].median())})
    wv = S[(S["ev"] == "warn") & ok8]
    warn = {"count": int(len(wv)), "p_end8": pct((wv["ne"] <= 8).mean()), "med_f8": pct(wv["f8"].median())}
    ent = S[(S["ev"] == "entry") & S["f13"].notna()].copy()
    ent["regime"] = ent["wk"].map(t["regime"])
    reg = []
    for r in REGIME_NOTE:
        x = ent[ent["regime"] == r]
        if len(x) >= 10:
            reg.append({"regime": r, "count": int(len(x)), "med_f13": pct(x["f13"].median()), "win": pct((x["f13"] > 0).mean())})
    ends = S[S["ev"] == "end"]
    surv = []
    for a in (13, 26, 39):
        x = ends[ends["age"] >= a]
        if len(x):
            surv.append({"age": a, "count": int(len(x)), "p52": pct((x["age"] >= 52).mean())})
    allent = S[S["ev"] == "entry"]
    return {"from": str(pd.Timestamp(S["wk"].min()).date()), "to": str(pd.Timestamp(S["wk"].max()).date()),
            "climax": climax, "warn": warn, "entry_regime": reg, "survival": surv,
            "cycles": int(len(ends)), "entries": int(len(allent)),
            "med_cycle": float(ends["age"].median()) if len(ends) else None}


def change_log(S, weeks, names):
    recent = set(weeks[-LOG_WEEKS:])
    x = S[S["wk"].isin(recent)].copy()
    out = []
    lab = {"entry": "정배열 진입", "warn": "4-13 경고", "clear": "경고 해제", "end": "사이클 종료"}
    for r in x[x["ev"].isin(list(lab))].itertuples():
        out.append({"wk": str(pd.Timestamp(r.wk).date()), "code": r.code, "kind": r.ev, "label": lab[r.ev], "age": int(r.age)})
    for r in x[x["act"] & x["age"].isin([13, 26, 52]) & (x["ev"] == "")].itertuples():
        out.append({"wk": str(pd.Timestamp(r.wk).date()), "code": r.code, "kind": "stage",
                    "label": {13: "중기 진입(13주)", 26: "후기 진입(26주)", 52: "위험 구간(52주)"}[r.age], "age": int(r.age)})
    x = x.sort_values(["code", "wk"])
    prev = S[S["wk"] == weeks[-LOG_WEEKS - 1]].set_index("code")["cn"] if len(weeks) > LOG_WEEKS else pd.Series(dtype=int)
    for code, s in x.groupby("code"):
        p = prev.get(code, 0)
        for r in s.itertuples():
            if r.cn == 3 and p < 3:
                out.append({"wk": str(pd.Timestamp(r.wk).date()), "code": code, "kind": "climax", "label": "공세종말 3/3", "age": int(r.age)})
            p = r.cn
    for o in out:
        o["name"] = names.get(o["code"], o["code"])
    order = {"entry": 0, "stage": 1, "climax": 2, "warn": 3, "clear": 4, "end": 5}
    out.sort(key=lambda o: (o["wk"], -order[o["kind"]]), reverse=True)
    return out


def sector_table(S, weeks):
    recent = weeks[-26:]
    x = S[S["wk"].isin(recent)]
    p = x.groupby(["sector", "wk"])["al"].mean().unstack().reindex(columns=recent) * 100
    n = x[x["wk"] == recent[-1]].groupby("sector")["al"].agg(["size", "sum"])
    rows = []
    for sec, r in p.iterrows():
        if sec not in n.index or n.at[sec, "size"] < 5:
            continue
        v = r.to_numpy()
        rows.append({"sector": sec, "n": int(n.at[sec, "size"]), "k": int(n.at[sec, "sum"]),
                     "pct": round(float(v[-1]), 1), "d1": round(float(v[-1] - v[-2]), 1),
                     "d4": round(float(v[-1] - v[-5]), 1),
                     "trend": [None if np.isnan(z) else round(float(z), 1) for z in v]})
    rows.sort(key=lambda z: -z["pct"])
    return rows


def facts(label, t, sc, sectors, stocks, sm):
    """데이터에서 바로 나오는 사실 문장(해설의 재료)."""
    L = t.iloc[-1]
    out = [f"국면은 '{L.regime}'입니다. 정배열 비중 {L.breadth:.1f}% (4주 전 {L.b4:.1f}%), 최근 4주 진입-종료 {int(L.net4):+d}."]
    reg = next((r for r in sc["entry_regime"] if r["regime"] == L.regime), None)
    if reg:
        out.append(f"과거 '{L.regime}' 국면에서 정배열에 진입한 종목은 13주 뒤 수익률 중앙값 {reg['med_f13']:+.1f}%, 오른 비율 {reg['win']:.0f}%였습니다 ({reg['count']}건).")
    streak, r0 = 0, L.regime
    for r in reversed(t["regime"].tolist()):
        if r != r0:
            break
        streak += 1
    out.append(f"'{r0}' 국면이 {streak}주째 이어지고 있습니다.")
    c3 = sc["climax"][3]
    if sm["climax3"]:
        out.append(f"공세종말 3/3 종목 {len(sm['climax3'])}개. 과거 이 상태에서 4주 안에 4-13 경고가 나온 비율은 {c3['p_warn4']:.0f}%였습니다.")
    hot = sorted([s for s in sectors if s["n"] >= 8], key=lambda z: -z["d4"])[:2]
    if hot and hot[0]["d4"] > 0:
        out.append("정배열 비중이 4주간 가장 빨리 늘어난 섹터: " + ", ".join(f"{h['sector']} ({h['d4']:+.0f}%p, 현재 {h['pct']:.0f}%)" for h in hot if h["d4"] > 0) + ".")
    near = [s for s in stocks if s.get("active") and 48 <= s.get("weeks", 0) < 52]
    if near:
        out.append("곧 52주 위험 구간에 들어가는 종목: " + ", ".join(s["name"] for s in near[:6]) + ".")
    return out


def market_block(label, w, meta, last_date):
    S, stocks, weeks = analyze(w, meta)
    t = timeline(S)
    sc = scorecard(S, t)
    sectors = sector_table(S, weeks)
    names = {s["code"]: s["name"] for s in stocks}
    act = [s for s in stocks if s["active"]]
    for s in act:  # 종목별 '다음 신호' 과거 비율
        if s["warn"]:
            s["next"] = {"label": "8주 내 종료", "p": sc["warn"]["p_end8"]}
        else:
            s["next"] = {"label": "4주 내 경고", "p": sc["climax"][s["climax_n"]]["p_warn4"]}
    sm = {
        "universe": len(stocks), "aligned": sum(s["aligned"] for s in stocks), "active": len(act),
        "new_entry": [s["code"] for s in stocks if s["ev"] == "entry"],
        "new_warn": [s["code"] for s in stocks if s["ev"] == "warn"],
        "new_end": [s["code"] for s in stocks if s["ev"] == "end"],
        "risk": [s["code"] for s in act if s["weeks"] >= 52],
        "climax3": [s["code"] for s in act if s["climax_n"] == 3],
        "hot_sectors": [x["sector"] for x in sorted(sectors, key=lambda x: -x["d4"]) if x["d4"] >= 10 and x["n"] >= 8][:5],
    }
    keep = [s for s in stocks if s["active"] or s["ended_wk"]]
    tl = t.tail(TIMELINE_WEEKS)
    timeline_out = [{"wk": str(pd.Timestamp(k).date()), "b": round(float(r.breadth), 1), "e": int(r.entries),
                     "w": int(r.warns), "x": int(r.ends), "a": int(r.active), "r": r.regime} for k, r in tl.iterrows()]
    L = t.iloc[-1]
    return {"label": label, "week": str(pd.Timestamp(weeks[-1]).date()), "prev_week": str(pd.Timestamp(weeks[-2]).date()),
            "data_date": str(pd.Timestamp(last_date).date()), "summary": sm, "stocks": keep, "sectors": sectors,
            "timeline": timeline_out, "regime": {"name": L.regime, "note": REGIME_NOTE[L.regime]},
            "score": sc, "log": change_log(S, weeks, names), "facts": facts(label, t, sc, sectors, stocks, sm)}


# ───────────────────────── 보고서 ─────────────────────────
def report(res):
    lines = []
    c = res.get("commentary")
    if c:
        lines += [f"### 이번 주 해설 ({c['week']})", c["text"], ""]
    for key in ("kr", "us"):
        m = res.get(key)
        if not m:
            continue
        sm, by = m["summary"], {s["code"]: s for s in m["stocks"]}
        nm = lambda codes, n=12: ", ".join(f"{by[c]['name']}({c})" for c in codes[:n]) + (f" 외 {len(codes)-n}개" if len(codes) > n else "") if codes else "없음"
        lines += [f"## {m['label']} — {m['week']} 주 마감 기준 (데이터 {m['data_date']})",
                  f"- 국면: {m['regime']['name']} — {m['regime']['note']}",
                  f"- 대상 {sm['universe']}종목 · 현재 정배열 {sm['aligned']} · 사이클 진행 중 {sm['active']}",
                  f"- ① 신규 정배열 진입 {len(sm['new_entry'])}: {nm(sm['new_entry'])}",
                  f"- ② 새 4-13 데드크로스 경고: {len(sm['new_warn'])}종목",
                  f"- ③ 새 4-26 데드크로스(사이클 종료): {len(sm['new_end'])}종목",
                  f"- ④ 위험 구간(52주 이상): {len(sm['risk'])}종목",
                  f"- ⑤ 공세종말점 임박(3/3) {len(sm['climax3'])}: {nm(sm['climax3'])}",
                  f"- ⑥ 정배열 비중 급증 섹터(4주 +10%p 이상): " +
                  (", ".join(f"{x['sector']} {x['pct']:.0f}% ({x['d4']:+.0f}%p)" for x in m["sectors"] if x["sector"] in sm["hot_sectors"]) or "없음"),
                  "- 데이터로 본 사실:"] + [f"  · {f}" for f in m["facts"]] + [""]
    lines.append("※ 한규범 '주도주 사이클' 규칙을 옮긴 후보 선별 도구이며 매수 추천이 아닙니다.")
    return "\n".join(lines)


def load_commentary(res):
    if not os.path.exists(COMMENTARY):
        return
    allc = json.load(open(COMMENTARY, encoding="utf-8"))
    wks = sorted(allc, reverse=True)
    if not wks:
        return
    res["commentary_history"] = [{"week": k, "text": allc[k]} for k in wks[:12]]
    week = res.get("kr", res.get("us", {})).get("week")
    if wks[0] == week:
        res["commentary"] = {"week": week, "text": allc[week]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--skip-us", action="store_true")
    a = ap.parse_args()
    today = dt.date.today()
    if not a.no_download:
        download_all()
    os.makedirs(OUT, exist_ok=True)
    res = {"generated": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")}
    w, meta, last = kr_load(today)
    log("한국 주봉", w.shape, "종목", len(meta))
    res["kr"] = market_block("한국", w, meta, last)
    if not a.skip_us:
        w, meta, last = us_load(today)
        log("미국 주봉", w.shape, "종목", len(meta))
        res["us"] = market_block("미국", w, meta, last)
    load_commentary(res)
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    md = report(res)
    with open(os.path.join(OUT, "summary.md"), "w", encoding="utf-8") as f:
        f.write(md)
    tpl = os.path.join(BASE, "template.html")
    if os.path.exists(tpl):
        html = open(tpl, encoding="utf-8").read().replace("/*__DATA__*/null", json.dumps(res, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
        with open(os.path.join(OUT, "dashboard.html"), "w", encoding="utf-8") as f:
            f.write(html)
        with open(os.path.join(OUT, "dashboard_standalone.html"), "w", encoding="utf-8") as f:  # 내 컴퓨터에서 열어볼 용도
            f.write('<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body>' + html + "</body></html>")
        log("대시보드 생성 완료", os.path.getsize(os.path.join(OUT, "dashboard.html")) // 1024, "KB")
    print(md)


if __name__ == "__main__":
    main()
