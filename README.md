# 우리회사 지원금 찾기

제조 중소기업이 회사 정보를 입력하면 받을 수 있는 정부지원사업·정책자금을 판정해 주는 페이지.

## 구성

- `index.html` 페이지 전체(매칭 + 중소기업 브리핑)
- `data/programs.json` 기업마당 지원사업정보 API에서 수집한 공고(자동 갱신)
- `data/events.json` 기업마당 행사정보 API에서 수집한 교육·세미나·전시회(자동 갱신)
- `scripts/fetch_bizinfo.py` 수집 스크립트
- `.github/workflows/collect.yml` 하루 2회(한국시간 08:00, 18:00) 자동 수집

페이지는 직접 정리한 공고(상시 지원, 자격요건 상세 포함)를 기본으로 보여 주고,
`data/programs.json`이 있으면 수집한 공고를 합쳐서 보여 준다. 같은 공고는 한 번만 표시된다.

## 설정

1. Settings → Secrets and variables → Actions → New repository secret
   - Name: `BIZINFO_API_KEY`
   - Secret: 지원사업정보 API 인증키
   - 같은 방법으로 `BIZINFO_EVENT_API_KEY` 에 행사정보 API 인증키 등록
2. Settings → Pages → Source: Deploy from a branch, Branch: `main` / `(root)`
3. Actions 탭 → "공고 수집" → Run workflow 로 첫 수집 실행
