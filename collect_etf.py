#!/usr/bin/env python3
"""액티브 ETF 자료 모으기 (네이버 증권, 로그인 없음)

하루에 한 번 실행하면 그날의 자료를 data/etf/{연도}/etf-{날짜}.json.gz 로 저장합니다.
- 이름에 '액티브'가 들어간 국내 상장 ETF 전부 + 비교용 ETF(KODEX 200, TIGER 미국S&P500)
- ETF마다: 가격·NAV·시가총액·순자산, 운용사·상장일·보수, 기간 수익률, 자금 유입,
  자산·국가·업종 비중, 상위 10종목(종목코드·이름·보유 주식 수·비중)
- data/etf/index.json 에 저장된 날짜 목록을 적어 둡니다(대시보드가 이걸 보고 받을 파일을 고름).

표준 라이브러리만 씁니다.  사용법: python3 collect_etf.py   (GitHub Actions가 평일 밤 자동 실행)
"""
import datetime as dt, gzip, json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "etf")
API = os.environ.get("NAVER_API", "https://m.stock.naver.com/api")
BENCH = ["069500", "360750"]          # KODEX 200, TIGER 미국S&P500
KST = dt.timezone(dt.timedelta(hours=9))


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def num(s):
    """'1,234' '6,322억' '2조 3,400억' '-1조 5억' '7.53%' '-' → 숫자(없으면 None)"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return s
    s = str(s).replace(",", "").replace("%", "").replace(" ", "").strip()
    m = re.fullmatch(r"([-+]?)(?:([\d.]+)조)?(?:([\d.]+)억)?", s)
    if m and (m.group(2) or m.group(3)):
        v = float(m.group(2) or 0) * 1e12 + float(m.group(3) or 0) * 1e8
        return -v if m.group(1) == "-" else v
    try:
        return float(s)
    except ValueError:
        return None


def etf_list():
    out, page = [], 1
    while True:
        d = get(f"{API}/stocks/etf?page={page}&pageSize=100")
        s = d.get("stocks") or []
        out += s
        if not s or len(out) >= (d.get("totalCount") or 0):
            return out
        page += 1


def detail(code):
    a = get(f"{API}/stock/{code}/etfAnalysis")
    per = lambda lst: {i["periodTypeCode"]: i.get("value") for i in (lst or [])}
    pw = lambda lst: {i["detailTypeCode"]: i.get("weight") for i in (lst or [])}
    flow = a.get("cumulativeNetInflowList") or {}
    return {
        "issuer": a.get("issuerName"), "listed": a.get("listedDate"), "base_index": a.get("etfBaseIndex"),
        "fee": a.get("totalFee"), "aum": num(a.get("totalNav")), "mktcap": num(a.get("marketValueRaw")),
        "nav": a.get("nav"),
        "ret_date": a.get("returnPerformanceReferenceDate"), "ret": per(a.get("returnPerformanceList")),
        "nav_ret": per(a.get("navPerformanceList")),
        "flow_date": flow.get("referenceDate"),
        "flow": {k.replace("cumulativeNetInflow", "").lower(): num(v) for k, v in flow.items() if k != "referenceDate"},
        "asset": pw(a.get("assetPortfolioList")), "country": pw(a.get("countryPortfolioList")),
        "sector": pw(a.get("sectorPortfolioList")),
        "top10": [{"code": t.get("itemCode") or "", "name": t.get("itemName"), "shares": num(t.get("stockCount")),
                   "weight": num(t.get("etfWeight"))} for t in (a.get("etfTop10MajorConstituentAssets") or [])],
    }


def main():
    rows = etf_list()
    if len(rows) < 500:
        sys.exit(f"[etf] ETF 목록이 너무 적음({len(rows)}개) — 네이버 응답이 이상해서 저장 안 함")
    traded = max((r.get("localTradedAt") or "")[:10] for r in rows if r.get("itemCode") in BENCH)
    day = traded or dt.datetime.now(KST).strftime("%Y-%m-%d")
    now = dt.datetime.now(KST)
    if day >= now.strftime("%Y-%m-%d") and now.hour < 16:
        print("[etf] 장 마감 전이라 오늘 자료가 아직 아님 — 저장 안 함 (네이버는 아침부터 날짜를 오늘로 바꿈)")
        return
    path = os.path.join(OUT, day[:4], f"etf-{day}.json.gz")
    if os.path.exists(path) and "--force" not in sys.argv:
        print("[etf] 이미 저장된 날짜:", day)
        return
    pick = [r for r in rows if "액티브" in r.get("stockName", "") or r.get("itemCode") in BENCH]
    print(f"[etf] {day} ETF {len(rows)}개 중 {len(pick)}개 받는 중")

    def one(r):
        code = r["itemCode"]
        base = {"code": code, "name": r.get("stockName"), "isin": r.get("isinCode"),
                "close": num(r.get("closePriceRaw") or r.get("closePrice")), "chg": num(r.get("fluctuationsRatio")),
                "volume": num(r.get("accumulatedTradingVolumeRaw")), "value": num(r.get("accumulatedTradingValueRaw")),
                "bench": code in BENCH}
        try:
            base.update(detail(code))
        except Exception as e:
            base["error"] = str(e)[:200]
        time.sleep(0.15)
        return base

    with ThreadPoolExecutor(4) as ex:
        etfs = list(ex.map(one, pick))
    bad = sum(1 for e in etfs if "error" in e)
    if bad > len(etfs) * 0.2:
        sys.exit(f"[etf] 실패가 너무 많음({bad}/{len(etfs)}) — 저장 안 함")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = {"date": day, "fetched": dt.datetime.now(KST).isoformat(timespec="seconds"), "source": "naver",
           "n_etf_total": len(rows), "etfs": etfs}
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    idx_p = os.path.join(OUT, "index.json")
    idx = json.load(open(idx_p, encoding="utf-8")) if os.path.exists(idx_p) else {"dates": []}
    idx["dates"] = sorted(set(idx["dates"]) | {day})
    idx["latest"] = idx["dates"][-1]
    json.dump(idx, open(idx_p, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"[etf] 저장 {os.path.relpath(path, HERE)} ({os.path.getsize(path)//1024}KB, 실패 {bad}개)")


if __name__ == "__main__":
    main()
