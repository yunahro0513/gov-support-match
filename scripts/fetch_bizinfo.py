"""기업마당 지원사업정보 API에서 공고를 받아 data/programs.json으로 저장한다.

환경변수 BIZINFO_API_KEY 에 기업마당 인증키(crtfcKey)가 있어야 한다.
GitHub Actions에서는 저장소 Secrets에 같은 이름으로 등록한다.
"""
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do"
KST = timezone(timedelta(hours=9))
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "programs.json")

REGIONS = {
    "서울": "서울", "경기": "경기", "인천": "인천", "부산": "부산", "대구": "대구", "광주": "광주",
    "대전": "대전", "울산": "울산", "세종": "세종", "강원": "강원", "충북": "충북", "충남": "충남",
    "전북": "전북", "전남": "전남", "경북": "경북", "경남": "경남", "제주": "제주",
    "충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북",
    "전라남도": "전남", "경상북도": "경북", "경상남도": "경남", "강원특별자치도": "강원",
    "제주특별자치도": "제주", "서울특별시": "서울", "경기도": "경기",
}
EQUIP = re.compile(r"스마트공장|자동화|로봇|설비|공정|스마트제조|제조혁신")
CAT = {"금융": "자금", "인력": "인력", "수출": "수출", "기술": "R&D"}
TAGS = {"자금": ["loan"], "인력": ["hire"], "수출": ["export"], "R&D": ["rnd"], "설비": ["equip"], "컨설팅": ["consult"]}


def fetch(key: str) -> list:
    q = urllib.parse.urlencode({"crtfcKey": key, "dataType": "json", "searchCnt": "1000"})
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "support-match-collector/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read().decode("utf-8", "replace")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        sys.exit("응답이 JSON이 아닙니다. 인증키 또는 요청 형식을 확인하세요. 응답 앞부분: " + body[:300])
    if isinstance(data, dict) and data.get("reqErr"):
        sys.exit("API 오류: " + str(data["reqErr"]))
    items = data.get("jsonArray", data) if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = items.get("item", [items])
    if not isinstance(items, list):
        sys.exit("예상과 다른 응답 구조입니다: " + body[:300])
    return items


def clean(s) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))
    return re.sub(r"\s+", " ", s).strip()


def ymd(s: str):
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def normalize(it: dict, today: str):
    pid = it.get("pblancId") or ""
    title = clean(it.get("pblancNm"))
    if not pid or not title:
        return None
    target = clean(it.get("trgetNm"))
    # 기업이 아닌 대상(농업인·개인 등)만 있는 공고는 제외
    if target and "기업" not in target and "소공인" not in target:
        return None
    period = clean(it.get("reqstBeginEndDe"))
    dates = re.findall(r"(20\d{6})", period.replace("-", ""))
    st, end = "always", None
    if len(dates) >= 2:
        start, end = ymd(dates[0]), ymd(dates[1])
        if end < today:
            return None
        st = "soon" if start > today else "open"
    lclas = clean(it.get("pldirSportRealmLclasCodeNm"))
    cat = "설비" if EQUIP.search(title) else CAT.get(lclas, "컨설팅")
    reg = None
    m = re.match(r"\s*\[([^\]]+)\]", title)
    if m:
        head = m.group(1).split()[0]
        reg = REGIONS.get(head)
    url = clean(it.get("pblancUrl"))
    if url.startswith("/"):
        url = "https://www.bizinfo.go.kr" + url
    org = " · ".join(x for x in [clean(it.get("jrsdInsttNm")), clean(it.get("excInsttNm"))] if x)
    created = re.findall(r"20\d{2}-?\d{2}-?\d{2}", clean(it.get("creatPnttm")))
    pd = created[0].replace("-", "") if created else None
    out = {
        "id": pid, "t": title, "cat": cat, "org": org or "기업마당", "amt": "공고문 참조", "max": 0,
        "st": st, "tags": TAGS[cat], "gen": 1,
        "note": clean(it.get("bsnsSumryCn"))[:160],
        "src": [{"n": "기업마당 공고", "u": url or f"https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId={pid}"}],
    }
    if end:
        out["end"] = end
    else:
        out["when"] = period or "공고문 참조"
    if reg:
        out["reg"] = [reg]
    if target:
        out["extra"] = "지원대상: " + target
    if pd:
        out["pd"] = ymd(pd)
    return out


def main():
    key = os.environ.get("BIZINFO_API_KEY")
    if not key:
        sys.exit("BIZINFO_API_KEY 환경변수가 없습니다.")
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    raw = fetch(key)
    items, seen = [], set()
    for it in raw:
        n = normalize(it, today)
        if n and n["id"] not in seen:
            seen.add(n["id"])
            items.append(n)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "count": len(items), "items": items}, f, ensure_ascii=False, indent=0)
    print(f"받은 공고 {len(raw)}건 중 {len(items)}건 저장")


if __name__ == "__main__":
    main()
