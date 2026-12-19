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
# 1-A. Chrome 확장으로 자동 페어링 등록 (권장)
valshop auth --listen
# 옵션: --port 18423 --bind 0.0.0.0 --timeout 300

# 1-B. 기존 수동 붙여넣기 등록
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

### `valshop auth --listen` 바인딩 정책 및 보안 주의
- 기본 바인딩은 `0.0.0.0:18423`(일회용 페어링 코드, 기본 5분 만료, 1회 등록 요청 처리 후 자동 종료)으로, Raspberry Pi나 홈 서버에서 같은 LAN 또는 Tailscale 내부망의 데스크톱 Chrome 확장이 바로 접속할 수 있도록 설정되어 있습니다.
- **보안 주의**: **신뢰할 수 있는 LAN 또는 Tailscale 내부망에서만 사용**하고, 방화벽/포트포워딩으로 **공인 인터넷에 절대 노출하지 마세요.** 특정 인터페이스로 제한하려면 `--bind <Tailscale_IP>` 또는 로컬 전용 `--bind 127.0.0.1`을 지정하세요.
- `ssid` 쿠키는 HTTP 응답, CLI 로그, 확장 UI·콘솔·스토리지에 일절 남기지 않습니다.

## Chrome 확장 (`extension/`) 설치 및 사용법

개발자 도구나 쿠키 복사 없이 라이엇 로그인만으로 `ssid`를 CLI에 전달하는 MV3 확장입니다.

### 설치 (개발자 모드 압축해제 로드)
1. Chrome 주소창에 `chrome://extensions`를 엽니다.
2. 우측 상단 **개발자 모드(Developer mode)**를 켭니다.
3. **압축해제된 확장 프로그램을 로드합니다(Load unpacked)**를 클릭하고 이 저장소의 `extension/` 디렉터리를 선택합니다.

### 사용 순서
1. 서버(예: Raspberry Pi)에서 `valshop auth --listen`을 실행하고 출력된 **접속 주소**와 **페어링 코드**를 확인합니다.
2. Chrome에서 `valshop` 확장 아이콘을 열어 **서버 주소**(최초 1회 입력 시 자동 저장)와 **페어링 코드**를 입력합니다.
3. **라이엇 로그인하고 등록** 버튼을 클릭하고, 해당 서버 주소 권한 요청을 허용합니다.
   - 브라우저에 이미 유효한 `auth.riotgames.com`의 `ssid` 쿠키가 있으면 즉시 전송됩니다.
   - 로그인되어 있지 않으면 라이엇 인증 탭이 자동으로 열리며, 로그인 완료 시 백그라운드 서비스 워커가 `ssid` 쿠키 생성을 감지해 자동 전송합니다(팝업이 닫혀 있어도 계속 동작합니다).
4. 확장 배지(`OK`) 및 팝업 상태 메시지와 CLI의 `인증 성공` 출력을 확인합니다.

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
