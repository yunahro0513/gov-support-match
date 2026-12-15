"""기업마당 API에서 지원사업 공고와 행사정보를 받아 data/ 아래 JSON으로 저장한다.

환경변수(GitHub Actions에서는 저장소 Secrets에 같은 이름으로 등록)
- BIZINFO_API_KEY       지원사업정보 API 인증키 → data/programs.json
- BIZINFO_EVENT_API_KEY 행사정보 API 인증키 → data/events.json (없으면 건너뜀)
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
EVENT_API = "https://www.bizinfo.go.kr/uss/rss/bizinfoEventApi.do"
KST = timezone(timedelta(hours=9))
DATA = os.path.join(os.path.dirname(__file__), "..", "data")
OUT = os.path.join(DATA, "programs.json")
EVENT_OUT = os.path.join(DATA, "events.json")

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


def fetch(key: str, url: str = API) -> list:
    q = urllib.parse.urlencode({"crtfcKey": key, "dataType": "json", "searchCnt": "1000"})
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "support-match-collector/1.0"})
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


def area(s: str):
    s = clean(s)
    if not s or "전국" in s:
        return "전국"
    for k, v in REGIONS.items():
        if k in s:
            return v
    return s[:10]


def span(s: str):
    d = re.findall(r"(20\d{2})-?(\d{2})-?(\d{2})", clean(s))
    d = [f"{a}-{b}-{c}" for a, b, c in d]
    return (d[0], d[-1]) if d else (None, None)


def normalize_event(it: dict, today: str):
    eid = clean(it.get("seq") or it.get("eventInfoId"))
    title = clean(it.get("title") or it.get("nttNm"))
    if not eid or not title:
        return None
    es, ee = span(it.get("eventPeriod") or it.get("BeginEndDe"))
    rs, re_ = span(it.get("rceptPd"))
    last = ee or re_
    if last and last < today:
        return None
    url = clean(it.get("bizinfoUrl")) or clean(it.get("originUrl") or it.get("originUrlAdres"))
    if url.startswith("/"):
        url = "https://www.bizinfo.go.kr" + url
    reg = clean(it.get("registDe"))
    return {
        "id": eid, "t": title, "type": clean(it.get("eventType") or it.get("eventInfoTyNm")) or "행사",
        "area": area(it.get("areaNm")), "org": clean(it.get("originOrg") or it.get("originEngnNm")),
        "cat": clean(it.get("lcategory") or it.get("pldirSportRealmLclasCodeNm")).replace("@", "·"),
        "es": es, "ee": ee, "rs": rs, "re": re_,
        "pd": f"{reg[:4]}-{reg[4:6]}-{reg[6:8]}" if re.fullmatch(r"20\d{6}", reg) else None,
        "u": url if url.startswith("http") else None,
    }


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
    os.makedirs(DATA, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "count": len(items), "items": items}, f, ensure_ascii=False, indent=0)
    print(f"받은 공고 {len(raw)}건 중 {len(items)}건 저장")

    ekey = os.environ.get("BIZINFO_EVENT_API_KEY")
    if not ekey:
        print("BIZINFO_EVENT_API_KEY 없음: 행사정보 수집 건너뜀")
        return
    eraw = fetch(ekey, EVENT_API)
    events, seen = [], set()
    for it in eraw:
        n = normalize_event(it, today)
        if n and n["id"] not in seen:
            seen.add(n["id"])
            events.append(n)
    events.sort(key=lambda e: e["es"] or e["rs"] or "9999")
    with open(EVENT_OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "count": len(events), "items": events}, f, ensure_ascii=False, indent=0)
    print(f"받은 행사 {len(eraw)}건 중 {len(events)}건 저장")


if __name__ == "__main__":
    main()
