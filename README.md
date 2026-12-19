# valshop

백엔드 서버 없이 리눅스 가정용 IP에서 동작하는 발로란트 개인 상점 CLI · 정적 PWA · `stdio` MCP 래퍼입니다.

- 수집 대상: 번들(`FeaturedBundle`), 일일 상점(`SkinsPanelLayout`), 야시장(`BonusStore`)
- 필수 외부 의존성: `curl_cffi` 1개 (선택: `mcp>=2.0.0,<3.0.0`, `pytest>=8.0`)

## 설치 (Python 3.11+ / 3.12 권장)

```bash
python3 -m venv .venv
source .venv/bin/activate

# 기본 CLI 설치
pip install -e .

# MCP 서버 및 테스트 도구 포함 설치
pip install -e ".[mcp,dev]"
```

## 환경변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `VALSHOP_DATA_DIR` | `data` | `ssid.txt`, `state.json`, `catalog.json`, `shop.json`, `history.db` 저장 경로 |
| `VALSHOP_SHARD` | `kr` | Riot 샤드 (`kr`, `ap`, `na`, `eu` 등) |
| `VALSHOP_LANGUAGE` | `ko-KR` | `valorant-api.com` 카탈로그 언어 |
| `VALSHOP_GIST_ID` | (선택) | 업로드 대상 GitHub Secret Gist ID |
| `VALSHOP_GIST_TOKEN` | (선택) | `gist` 권한이 있는 GitHub PAT |
| `VALSHOP_DISCORD_WEBHOOK` | (선택) | `ssid` 만료 시 경고 알림용 Discord 웹훅 URL |

## CLI 사용법

```bash
# 1. Riot ssid 쿠키 검증 및 저장 (data/ssid.txt, 권한 0600)
valshop auth
# 또는 비대화형 입력
valshop auth --ssid "<YOUR_SSID>"

# 2. 상점 동기화 (history.db + shop.json 갱신)
valshop sync
valshop sync --publish          # GitHub Secret Gist 업로드 (동일 UTC 사이클 중복 생략)
valshop sync --publish --force  # 동일 사이클이어도 강제 업로드

# 3. 오늘 상점 출력 (당일 UTC 캐시 우선)
valshop show
valshop show --json
valshop show --refresh

# 4. SQLite 출현 기록 검색
valshop history "리버" --days 30
valshop history --days 7 --json

# 5. MCP stdio 서버 실행 (pip install -e ".[mcp]" 필요)
valshop mcp
```

## 정적 PWA (`web/`)

`web/` 디렉터리를 GitHub Pages, Cloudflare Pages 등에 정적으로 올린 뒤:
1. `web/app.js` 상단의 `DEFAULT_SHOP_URL`을 GitHub Secret Gist의 `shop.json` Raw URL로 수정하거나,
2. 접속 시 `?src=<URL-인코딩된_shop.json_URL>` 쿼리 파라미터를 전달합니다.

## 자동화 템플릿 (`deploy/`)

- `deploy/valshop-sync.service` & `deploy/valshop-sync.timer`: systemd 사용자 타이머 예시
- `deploy/crontab.example`: cron 등록 예시

## 테스트 실행

```bash
pytest -v
```
