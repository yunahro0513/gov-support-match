"""기업마당 API에서 지원사업 공고와 행사정보를 받아 data/ 아래 JSON으로 저장한다.

환경변수(GitHub Actions에서는 저장소 Secrets에 같은 이름으로 등록)
- BIZINFO_API_KEY       지원사업정보 API 인증키 → data/programs.json
- BIZINFO_EVENT_API_KEY 행사정보 API 인증키 → data/events.json (없으면 건너뜀)
- GEMINI_API_KEY        Google AI Studio 무료 키. 새 공고의 자격요건을 10건씩 묶어 추출해 data/extracted.json에 쌓는다
- GEMINI_MODELS         (선택) 쓸 모델 순서, 기본 gemini-4-hydrogen,gemini-3.8-flash,gemini-3.5-flash-lite
                        앞 모델의 무료 한도가 차거나 모델이 없으면 다음 모델로 넘어간다
- AI_MAX_PER_RUN        (선택) 한 번 실행에 AI로 처리할 최대 공고 수, 기본 200
- ANTHROPIC_API_KEY     (선택, 유료) Gemini가 모두 막혔을 때 예비로 쓴다
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do"
EVENT_API = "https://www.bizinfo.go.kr/uss/rss/bizinfoEventApi.do"
KST = timezone(timedelta(hours=9))
DATA = os.path.join(os.path.dirname(__file__), "..", "data")
OUT = os.path.join(DATA, "programs.json")
EVENT_OUT = os.path.join(DATA, "events.json")
CACHE = os.path.join(DATA, "extracted.json")
AI_URL = "https://api.anthropic.com/v1/messages"
SHORT = set(["서울", "경기", "인천", "부산", "대구", "광주", "대전", "울산", "세종", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"])

REGIONS = {
    "서울": "서울", "경기": "경기", "인천": "인천", "부산": "부산", "대구": "대구", "광주": "광주",
    "대전": "대전", "울산": "울산", "세종": "세종", "강원": "강원", "충북": "충북", "충남": "충남",
    "전북": "전북", "전남": "전남", "경북": "경북", "경남": "경남", "제주": "제주",
    "충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북",
    "전라남도": "전남", "경상북도": "경북", "경상남도": "경남", "강원특별자치도": "강원",
    "제주특별자치도": "제주", "서울특별시": "서울", "경기도": "경기",
}
BTYPES = ["사회적기업", "마을기업", "장애인기업", "여성기업", "협동조합", "자활기업"]
EQUIP = re.compile(r"스마트공장|자동화|로봇|설비|공정|스마트제조|제조혁신")
CAT = {"금융": "자금", "인력": "인력", "수출": "수출", "기술": "R&D"}
TAGS = {"자금": ["loan"], "인력": ["hire"], "수출": ["export"], "R&D": ["rnd"], "설비": ["equip"], "컨설팅": ["consult"]}


class SourceDown(Exception):
    """기업마당 서버가 여러 번 시도해도 응답하지 않음."""


def fetch(key: str, url: str = API) -> list:
    q = urllib.parse.urlencode({"crtfcKey": key, "dataType": "json", "searchCnt": "0"})
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "support-match-collector/1.0"})
    body, last = None, None
    for attempt, wait in enumerate([0, 30, 90]):  # 일시 장애 대비: 총 3번, 간격을 늘려 가며 시도
        if wait:
            print(f"기업마당 응답 없음, {wait}초 뒤 재시도({attempt + 1}/3): {last}", flush=True)
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                body = r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:  # URLError보다 먼저 잡아야 한다
            if e.code < 500:
                raise
            last = e
        except (TimeoutError, urllib.error.URLError, ConnectionError) as e:
            last = e
    if body is None:
        raise SourceDown(f"{url} 응답 없음: {last}")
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
    btypes = [b for b in BTYPES if b in target]
    if btypes and "중소기업" not in target:
        out["btype"] = btypes  # 사회적기업 등 특정 기업 유형 전용
    elif target and target != "중소기업":
        out["extra"] = "지원대상: " + target
    if pd:
        out["pd"] = ymd(pd)
    tags = [t.strip() for t in clean(it.get("hashtags")).split(",") if t.strip()]
    out["_text"] = " / ".join(x for x in [title, "지원대상: " + target if target else "", clean(it.get("bsnsSumryCn"))] if x)[:2500]
    out["_tags"] = tags
    return out


INDS = ["제조 전반", "기계·금속", "전기·전자", "화학·소재", "식품", "화장품·생활용품", "섬유·의류", "뿌리산업",
        "문화·콘텐츠", "관광·레저", "농림수산", "외식·숙박", "도소매·유통", "IT·소프트웨어", "바이오·의료",
        "에너지·환경", "건설", "물류·운송", "사회적경제"]
# 제목에 이 단어가 있으면 그 업종 전용 공고로 본다(제조 관련 단어가 같이 있으면 제외)
IND_RULES = [
    ("문화·콘텐츠", r"문화산업|콘텐츠|웹툰|게임|영화|출판|애니메이션|공연"),
    ("관광·레저", r"관광|여행업|숙박업|레저|스포츠산업"),
    ("농림수산", r"농업|농식품|농가|농촌|귀농|어업|수산|어촌|축산|임업|산림|스마트팜|청년농"),
    ("외식·숙박", r"외식|음식점|요식"),
    ("바이오·의료", r"바이오|의료기기|제약|헬스케어|의료"),
    ("사회적경제", r"사회적기업|사회적경제|협동조합|마을기업"),
]
MFG_WORD = re.compile(r"제조|공장|뿌리|부품|소재|장비|설비|가공|금형|주조|용접")


def rule_extract(n: dict) -> dict:
    """공고 제목·대상·요약·해시태그에서 정규식으로 뽑을 수 있는 요건."""
    r, text = {}, n["_text"]
    regs = sorted({REGIONS[t] for t in n["_tags"] if t in REGIONS})
    if len(regs) == 1 and "reg" not in n:
        r["regT"] = regs  # 해시태그 기반 지역은 참고용(확인 필요)으로만 쓴다
    m = re.search(r"업력\s*(\d{1,2})\s*년\s*(이내|이하|미만)", text)
    if m:
        r["yMax"] = int(m.group(1)) + (0 if m.group(2) == "미만" else 1)
    m = re.search(r"업력\s*(\d{1,2})\s*년\s*이상", text)
    if m:
        r["yMin"] = int(m.group(1))
    m = re.search(r"매출(?:액)?\s*(\d{1,5})\s*억\s*원?\s*(이하|미만)", text)
    if m:
        r["rMax"] = int(m.group(1))
    m = re.search(r"매출(?:액)?\s*(\d{1,5})\s*억\s*원?\s*이상", text)
    if m:
        r["rMin"] = int(m.group(1))
    if "기업부설연구소" in text or "연구개발전담부서" in text:
        r["lab"] = 2
    if "뿌리기업" in text or "뿌리기술" in text:
        r["root"] = 1
    title = n["t"]
    if not MFG_WORD.search(title):
        hit = [name for name, pat in IND_RULES if re.search(pat, title)]
        if hit:
            r["inds"] = hit
    return r


PROMPT = """다음은 한국 정부지원사업 공고 목록입니다. 공고마다 신청 자격요건만 뽑아 JSON 배열 하나로만 답하세요.
공고에 없는 내용은 추측하지 말고 null로 두세요. 배열 순서와 개수는 입력과 같게, 각 원소에 입력의 id를 그대로 넣으세요.

각 원소 형식:
{"id": 입력 id,
 "mfg_only": 제조업만 신청 가능하면 true, 업종 무관이면 false, 알 수 없으면 null,
 "industries": 특정 업종만 신청 가능하면 그 업종 목록(아래 업종 목록에서만 고름), 업종 제한이 없으면 [],
 "years_min": 최소 업력(년) 정수 또는 null, "years_max": 업력 상한(년, 이 값 미만) 정수 또는 null,
 "revenue_min_eok": 최소 매출(억 원) 또는 null, "revenue_max_eok": 최대 매출(억 원) 또는 null,
 "regions": 신청 가능 시도 목록(서울,경기,인천,부산,대구,광주,대전,울산,세종,강원,충북,충남,전북,전남,경북,경남,제주 중에서), 전국이면 [],
 "needs_lab": 기업부설연구소·전담부서 필수면 true, 아니면 false, 모르면 null,
 "needs_export": 수출 실적 필수면 true, 아니면 false, 모르면 null,
 "needs_root": 뿌리기업 대상이면 true, 아니면 false,
 "amount_text": 지원 규모를 30자 이내로(예: "기업당 최대 5천만 원"), 모르면 null,
 "amount_max_manwon": 기업당 최대 지원금(만 원 단위 정수) 또는 null}

업종 목록: 제조 전반, 기계·금속, 전기·전자, 화학·소재, 식품, 화장품·생활용품, 섬유·의류, 뿌리산업, 문화·콘텐츠, 관광·레저, 농림수산, 외식·숙박, 도소매·유통, IT·소프트웨어, 바이오·의료, 에너지·환경, 건설, 물류·운송, 사회적경제
(제조업 전체가 대상이면 "제조 전반", 제조업 중 일부 업종만 대상이면 해당 제조 업종을 고르세요)

공고 목록:
"""

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 성능 좋은 순. 앞 모델의 무료 한도가 차면 다음 모델로 넘어간다.
GEMINI_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_MODELS", "gemini-4-hydrogen,gemini-3.8-flash,gemini-3.5-flash-lite").split(",") if m.strip()]
BATCH = int(os.environ.get("AI_BATCH", "10"))
PAUSE = float(os.environ.get("AI_PAUSE_SEC", "13"))  # 무료 분당 호출 한도(약 5회) 대응
CALL_TIMEOUT = int(os.environ.get("AI_CALL_TIMEOUT_SEC", "75"))


class SkipModel(Exception):
    """한도 초과·모델 없음 등으로 이 모델은 이번 실행에서 더 못 쓴다."""


class Busy(Exception):
    """서버 혼잡(503). 잠깐 기다렸다 한 번 더 시도하고, 그래도 안 되면 다른 모델로 넘긴다."""


class Slow(Exception):
    """응답 시간 초과. 같은 모델로 다시 기다리지 않고 바로 다른 모델로 넘긴다."""


def call_gemini(prompt: str, model: str, key: str) -> str:
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    req = urllib.request.Request(GEMINI_URL.format(model=model), data=json.dumps(body).encode(),
                                 headers={"x-goog-api-key": key, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        msg = " ".join(e.read()[:200].decode("utf-8", "replace").split())
        if e.code in (404, 429, 403) or (e.code == 400 and "model" in msg.lower()):
            raise SkipModel(f"{model}: HTTP {e.code} {msg[:120]}")
        if e.code in (500, 502, 503, 504):
            raise Busy(f"{model}: HTTP {e.code}")
        raise RuntimeError(f"{model}: HTTP {e.code} {msg[:120]}")
    except (TimeoutError, urllib.error.URLError) as e:
        raise Slow(f"{model}: 응답 {CALL_TIMEOUT}초 초과")
    parts = ((res.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts)


def call_anthropic(prompt: str, key: str) -> str:
    body = {"model": os.environ.get("AI_MODEL") or "claude-haiku-5-5", "max_tokens": 4000,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(AI_URL, data=json.dumps(body).encode(), headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        res = json.loads(r.read())
    return "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")


def to_fields(d: dict) -> dict:
    out = {}
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None
    if d.get("mfg_only") is True:
        out["mfg"] = 1
    if num(d.get("years_min")):
        out["yMin"] = int(d["years_min"])
    if num(d.get("years_max")):
        out["yMax"] = int(d["years_max"])
    if num(d.get("revenue_min_eok")):
        out["rMin"] = float(d["revenue_min_eok"])
    if num(d.get("revenue_max_eok")):
        out["rMax"] = float(d["revenue_max_eok"])
    regs = [r for r in d.get("regions") or [] if r in SHORT] if isinstance(d.get("regions"), list) else []
    if regs:
        out["reg"] = regs
    inds = [x for x in d.get("industries") or [] if x in INDS] if isinstance(d.get("industries"), list) else []
    if inds:
        out["inds"] = inds
    if d.get("needs_lab") is True:
        out["lab"] = 1
    if d.get("needs_export") is True:
        out["ex"] = 1
    if d.get("needs_root") is True:
        out["root"] = 1
    if isinstance(d.get("amount_text"), str) and d["amount_text"].strip():
        out["amt"] = d["amount_text"].strip()[:40]
    if num(d.get("amount_max_manwon")):
        out["max"] = int(d["amount_max_manwon"])
    out["ai"] = 1
    out["v"] = 2
    return out


def parse_batch(txt: str, ids: set) -> dict:
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return {}
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    return {d["id"]: to_fields(d) for d in arr if isinstance(d, dict) and d.get("id") in ids}


def enrich(items: list):
    """규칙 추출은 매번, AI 추출은 캐시에 없는 공고만 묶어서 실행해 결과를 합친다."""
    try:
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        cache = {}
    gkey, akey = os.environ.get("GEMINI_API_KEY"), os.environ.get("ANTHROPIC_API_KEY")
    limit = int(os.environ.get("AI_MAX_PER_RUN") or "200")
    done, used = 0, {}
    if gkey or akey:
        todo = [n for n in items if n["id"] not in cache or cache[n["id"]].get("v") != 2]
        todo.sort(key=lambda n: ({"open": 0, "soon": 1, "always": 2}[n["st"]], -int((n.get("pd") or "0").replace("-", "") or 0)))
        todo = todo[:limit]
        models = list(GEMINI_MODELS) if gkey else []
        start, budget = time.time(), float(os.environ.get("AI_TIME_BUDGET_SEC", "480"))
        fails = 0
        for i in range(0, len(todo), BATCH):
            if time.time() - start > budget:
                print("AI 처리 시간 한도 도달: 남은 공고는 다음 실행에서 처리", flush=True)
                break
            chunk = todo[i:i + BATCH]
            prompt = PROMPT + "\n".join(json.dumps({"id": n["id"], "text": n["_text"][:1500]}, ensure_ascii=False) for n in chunk)
            txt = None
            for model in list(models):
                for attempt in range(2):  # 혼잡하면 한 번 더 기다렸다 시도, 그래도 안 되면 다음 모델
                    try:
                        txt = call_gemini(prompt, model, gkey)
                        used[model] = used.get(model, 0) + 1
                        break
                    except SkipModel as e:
                        print("모델 제외(한도·없음):", e, flush=True)
                        models.remove(model)
                        break
                    except Busy as e:
                        print(f"혼잡 {attempt + 1}회:", e, flush=True)
                        if attempt == 0:
                            time.sleep(10)
                    except Slow as e:
                        print("응답 지연, 다음 모델로:", e, flush=True)
                        break
                    except Exception as e:
                        print("AI 호출 실패:", e, flush=True)
                        break
                if txt is not None:
                    break
                if model in models and models[-1] != model:
                    models.remove(model)  # 계속 혼잡한 모델은 다음 묶음부터 뒤로 미룬다
                    models.append(model)
            if txt is None and akey:
                try:
                    txt = call_anthropic(prompt, akey)
                    used["claude"] = used.get("claude", 0) + 1
                except Exception as e:
                    print("Claude 호출 실패:", e, flush=True)
            if txt is None:
                if gkey and not models and not akey:
                    print("오늘 무료 한도 소진: 남은 공고는 다음 실행에서 처리", flush=True)
                    break
                fails += 1
                if fails >= 3:
                    print("연속 3묶음 실패(서버 혼잡): 남은 공고는 다음 실행에서 처리", flush=True)
                    break
                continue
            fails = 0
            got = parse_batch(txt, {n["id"] for n in chunk})
            cache.update(got)
            done += len(got)
            if i + BATCH < len(todo):
                time.sleep(PAUSE)
        live = {n["id"] for n in items}
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in cache.items() if k in live}, f, ensure_ascii=False, indent=0)
    ai_n = 0
    for n in items:
        n.update(rule_extract(n))
        if n["id"] in cache:
            c = cache[n["id"]]
            if c.get("v") == 2 and "inds" not in c:
                n.pop("inds", None)  # AI가 업종 제한 없다고 본 공고는 제목 규칙보다 AI를 따른다
            n.update(c)
            n.pop("gen", None)
            if "reg" in c:
                n.pop("regT", None)
            if n.get("extra"):
                n["note"] = (n.pop("extra") + " · " + n.get("note", "")).strip(" ·")
            ai_n += 1
        n.pop("_text", None)
        n.pop("_tags", None)
    if gkey or akey:
        print(f"AI 추출: 이번 실행 {done}건 (호출 {used}), 누적 반영 {ai_n}건, 남은 공고 {len(items) - ai_n}건")
    else:
        print("AI 키 없음: 규칙 기반 추출만 적용")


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


def run_events(now, today):
    ekey = os.environ.get("BIZINFO_EVENT_API_KEY")
    if not ekey:
        print("BIZINFO_EVENT_API_KEY 없음: 행사정보 수집 건너뜀")
        return
    try:
        eraw = fetch(ekey, EVENT_API)
    except SourceDown as e:
        print(f"::warning::기업마당 행사정보 API 접속 실패, 기존 데이터를 유지합니다. {e}", flush=True)
        return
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


def main():
    sys.stdout.reconfigure(line_buffering=True)  # Actions 로그에 실시간으로 찍히게
    key = os.environ.get("BIZINFO_API_KEY")
    if not key:
        sys.exit("BIZINFO_API_KEY 환경변수가 없습니다.")
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    try:
        raw = fetch(key)
    except SourceDown as e:
        print(f"::warning::기업마당 지원사업 API 접속 실패, 기존 데이터를 유지합니다. {e}", flush=True)
        raw = None
    if raw is None:
        run_events(now, today)
        return
    items, seen = [], set()
    for it in raw:
        n = normalize(it, today)
        if n and n["id"] not in seen:
            seen.add(n["id"])
            items.append(n)
    os.makedirs(DATA, exist_ok=True)
    enrich(items)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": now.strftime("%Y-%m-%d %H:%M"), "count": len(items), "items": items}, f, ensure_ascii=False, indent=0)
    print(f"받은 공고 {len(raw)}건 중 {len(items)}건 저장")

    run_events(now, today)


if __name__ == "__main__":
    main()
