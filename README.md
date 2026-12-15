# 우리회사 지원금 찾기

제조 중소기업이 회사 정보를 입력하면 받을 수 있는 정부지원사업·정책자금을 판정해 주는 페이지.

## 구성

- `index.html` 페이지 전체(매칭 + 중소기업 브리핑)
- `data/programs.json` 기업마당 지원사업정보 API에서 수집한 공고(자동 갱신)
- `data/events.json` 기업마당 행사정보 API에서 수집한 교육·세미나·전시회(자동 갱신)
- `data/extracted.json` 공고별 자격요건 AI 추출 결과(캐시, 한 번 처리한 공고는 다시 호출하지 않음)
- `scripts/fetch_bizinfo.py` 수집 스크립트
- `.github/workflows/collect.yml` 하루 2회(한국시간 08:00, 18:00) 자동 수집

페이지는 직접 정리한 공고(상시 지원, 자격요건 상세 포함)를 기본으로 보여 주고,
`data/programs.json`이 있으면 수집한 공고를 합쳐서 보여 준다. 같은 공고는 한 번만 표시된다.

## 설정

1. Settings → Secrets and variables → Actions → New repository secret
   - Name: `BIZINFO_API_KEY`
   - Secret: 지원사업정보 API 인증키
   - 같은 방법으로 `BIZINFO_EVENT_API_KEY` 에 행사정보 API 인증키 등록
   - `GEMINI_API_KEY` 에 Google AI Studio 무료 키 등록 → 자격요건 AI 추출(10건씩 묶어서, 한 번 실행에 최대 200건)
2. Settings → Pages → Source: Deploy from a branch, Branch: `main` / `(root)`
3. Actions 탭 → "공고 수집" → Run workflow 로 첫 수집 실행

## 정시 실행 (cron-job.org)

GitHub 예약 실행은 늦어질 수 있어서, cron-job.org가 정해진 시각에 워크플로를 호출한다.

- URL: `https://api.github.com/repos/<계정>/<저장소>/actions/workflows/collect.yml/dispatches`
- Method: POST
- Headers: `Authorization: Bearer <토큰>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`
- Body: `{"ref":"main"}`
- 토큰: GitHub Fine-grained token, 이 저장소만, Actions 권한 Read and write
- 성공 응답은 204
