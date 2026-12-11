# B2G Radar

- 나라장터 용역 공고를 공고명뿐 아니라 첨부문서(공고서·제안요청서·과업지시서) 본문까지 읽어 찾는 검색 서버와 크롬 익스텐션
- 서버 한 대를 팀이 함께 쓰는 구성이 기준이며, 같은 코드로 개인 PC에서 단독 사용도 가능
- 설치 순서: 서버 설치(Setup 1~4) → 익스텐션 설치(Setup 5)
  - 서버 설치(1~4)는 서버를 운영하는 사람이 한 번만 진행
  - 이미 운영 중인 팀 서버를 쓰는 팀원은 Setup 5만 진행

```
[공공데이터포털 API] ──검색 요청 때 그 기간만 조회──▶ collector(수집·판독·색인) ── FastAPI :8765 ──▶ 대시보드·사이드 패널
                                                     SQLite(FTS5) + bge-m3 임베딩
[팀원 크롬 익스텐션] ──Webhook: 나라장터 화면에서 본 공고──▶ /webhooks/observed (서명 확인 → 중복 확인 → 수신함 → 200)
```

## How It Works
- **수집 시점**: 서버 시작이나 정해진 시각에 미리 받지 않음
  - 검색 요청이 오면 그 조건의 기간 중 아직 받지 않은 구간만 공공데이터포털에서 조회
  - 기간 없는 검색은 최근 30일 기준(`config.toml`의 `default_days`)
- **수집 기록**: 받은 구간은 DB의 `coverage` 표에 기록
  - 조회 중 오류가 난 구간은 기록하지 않아 다음 요청 때 다시 조회
- **첨부 범위**: 검색 조건의 기본 필터(기간·마감 상태·기관·예산·계약방법·업무 유형)를 통과한 마감 전 공고만 첨부를 내려받아 판독
  - 키워드는 기준에서 제외: 키워드로 미리 거르면 첨부에만 그 말이 나오는 공고를 놓치기 때문
- **AI 단계**: 질의 해석·재순위·정밀 판정·요소 추출에 Claude API 사용
  - 서버에는 키를 두지 않고, 사용자가 화면 설정에 넣은 개인 키를 요청마다 헤더(`X-Anthropic-Key`)로 받아 그 요청에만 사용
  - 키가 없으면 키워드·의미 검색만 수행
- **Webhook**: 익스텐션이 나라장터 화면에 보인 공고번호를 '공고 발견' 이벤트로 서버에 전송
  - 서버 처리 순서: HMAC 서명·보낸 시각(5분 이내) 확인 → 이벤트 ID로 중복 확인 → 수신함 표에 기록 → 200 응답
  - 모르는 공고의 조회·저장은 작업자가 비동기로 처리
  - 처리를 마친 기록은 24시간 뒤 삭제

## Folders
- `collector/radar/`: 서버 본체(Python 3.11 이상)
  - `server.py`(API), `scheduler.py`(검색 시점 수집·처리), `webhook.py`(Webhook 수신), `search.py`, `process.py`, `llm.py`, `cli.py`(명령)
- `collector/radar/sources/`: 공공데이터포털 수집(`g2b_api`), 화면 대조(`registry`)
- `extension/`: 크롬 익스텐션(MV3) — 대시보드, 사이드 패널, 알림, 나라장터 화면 공고번호 전송
- `extension_page/`: 웹 페이지 내용과 관련 공고를 잇는 보조 익스텐션
- `config.toml`: 기본 설정
  - 서버별 값은 같은 폴더의 `config.local.toml`(저장소 제외)에 적어 덮어쓰기
- `deploy/`: Docker·Caddy 클라우드 배포 예시
- `rfplens/`: 첨부문서 판독 엔진(RFPLens), 서버 설치 시 함께 설치하는 필수 구성요소
  - 저장소의 `service/`도 이 엔진을 사용
- 수집 DB·첨부·로그: `data/`(저장소 제외), 환경변수 `RADAR_DATA`로 위치 변경 가능

## Setup
### Team Member Checklist
| 항목 | 필요 여부 |
|---|---|
| 크롬, 교내 Wi-Fi 또는 VPN | 필수 |
| 서버 주소, 팀 토큰, 서명 시크릿 | 필수 (서버 관리자에게 수령) |
| Claude API 키 | 선택 (AI 판정을 쓸 때) |
| 공공데이터포털 인증키 | 불필요 (서버에 설정되어 있음) |

### 1. Prerequisites
- **공공데이터포털 인증키**: data.go.kr에서 '조달청_나라장터 입찰공고정보서비스' 활용신청 후 승인 필요
  - 승인까지 시간이 걸릴 수 있음
- **Claude API 키**(선택, 사용자 각자): 서버 설치에는 불필요
  - 없어도 키워드 검색, 의미 검색, 첨부 본문 검색 가능
  - AI 단계(질의 해석·재순위·정밀 판정)를 쓸 때 필요
  - 발급: https://console.anthropic.com 가입 → Billing에서 크레딧 충전(선불, 사용량만큼 차감) → API Keys → Create Key(`sk-ant-…`, 생성 시 한 번만 표시)
  - Claude Pro·Max 구독과 별개라 구독 중이어도 크레딧 충전 필요
  - 키는 사용자 브라우저에만 저장, 서버에는 저장하지 않음

### 2. External Programs
- macOS: `brew install python@3.12 poppler ollama`, `brew install --cask libreoffice`
- Windows: `winget install Python.Python.3.12 Ollama.Ollama TheDocumentFoundation.LibreOffice`
  - pdftotext는 Git for Windows 포함본(`C:\Program Files\Git\mingw64\bin`)을 PATH에 추가하거나 poppler 별도 설치
- 설치 후 `ollama pull bge-m3`로 임베딩 모델 다운로드
  - Ollama가 `http://127.0.0.1:11434`에서 실행 중이어야 함
- Windows Smart App Control이 켜져 있으면 conda-forge 패키지와 tesseract 실행이 차단될 수 있음
  - 이 경우 python.org·winget 파이썬과 pip 패키지 사용, OCR 끄기(`RFPLENS_OCR=none`)
  - OCR을 끄면 스캔본 PDF만 판독 불가

### 3. Install and Run
- 받기: `git clone https://github.com/lemonbuilder/demand_to_deal.git` 후 `demand_to_deal/g2b-radar-server`로 이동
  - 이 폴더 안에 판독 엔진(`rfplens/`)까지 들어 있어 폴더만 따로 받아도 설치 가능
- 아래 명령은 이 폴더(`g2b-radar-server/`)에서 실행
- Windows는 `.venv/bin/python` 대신 `.venv\Scripts\python.exe`
```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r collector/requirements.txt
.venv/bin/python -m pip install -e rfplens
export DATAGOKR_KEY='<공공데이터포털 인증키>'          # macOS 는 키체인 항목 g2b-radar-datagokr 도 읽음
export RFPLENS_SOFFICE='<LibreOffice soffice 경로>'    # PATH 에서 찾지 못할 때만
cd collector && ../.venv/bin/python -m radar serve
```
- 실행 확인: `curl http://127.0.0.1:8765/api/ping` → `{"ok":true,...}`
  - 같은 PC에서는 토큰 없이 접속
- 대시보드: `http://127.0.0.1:8765/app/dashboard.html`
  - 익스텐션 기본 서버 주소도 `http://127.0.0.1:8765`
- 수집·처리 상태 확인: `collector` 폴더에서 `../.venv/bin/python -m radar status`

### 4. Team Server
- `config.local.toml`에 `[server]` 절과 `host = "0.0.0.0"` 기입
- 방화벽은 팀이 쓰는 대역에만 8765 포트 개방
- 다른 PC 접속에는 토큰 필요
  - 발급: `collector` 폴더에서 `python -m radar adduser <이름>` → 토큰과 Webhook 서명 시크릿 동시 발급
  - 시크릿만 재발급: `python -m radar secret <이름>`
- 창을 닫아도 서버를 유지하려면 macOS는 launchd, Windows는 작업 스케줄러에 실행 명령 등록
- 서버 주소·토큰·시크릿·인증키·개인 API 키는 저장소에 올리지 않음

### 5. Extension Setup
- 팀 서버를 쓰는 팀원은 이 단계만 진행, 교내망 또는 VPN 접속 상태에서 진행
- 크롬 `chrome://extensions` → 개발자 모드 켜기 → '압축해제된 확장 프로그램 로드' → `extension/` 폴더 선택
  - 브라우저 화면에서 사람이 직접 해야 하는 단계
- 대시보드 설정에 서버 주소, 개인 토큰, 서명 시크릿, 개인 Claude API 키 입력 후 저장
  - 서버 주소 저장 시 크롬이 접속 권한을 물으면 허용
- 서버 주소·토큰·시크릿은 서버 관리자에게 수령(4단계에서 발급한 값, 저장소에 없음)
  - 같은 PC의 서버에 접속할 때는 서버 주소 기본값(`http://127.0.0.1:8765`) 그대로, 토큰·시크릿은 비워 둠
- 개인 Claude API 키는 각자 브라우저(익스텐션 저장소)에만 저장, 한 번 입력하면 크롬을 다시 켜도 유지, 서버에는 저장하지 않음
  - 키가 없으면 AI 단계(질의 해석·재순위·정밀 판정)만 건너뛰고 나머지 검색은 그대로 동작
- **참여 판단 배지**(선택): 대시보드 설정에서 회사 역량 카드(`capability/cards/*.toml`)를 선택하면 검색 결과와 상세 창에 Go/조건부 Go/No-Go/검토 필요 표시
  - 카드는 이 브라우저에만 저장, 서버로 보내지 않음. 파일을 고치면 다시 선택해야 반영
  - 요소 추출(facts)이 끝난 공고는 요건까지 판단, 나머지는 제목만 본 1차 판정(관심/제외/보류, 점선 테두리)을 표시. 둘 다 AI 호출 없음
  - 규칙은 `capability/match.py`를 옮긴 `extension/fit.js`. `match.py`를 고치면 `fit.js`도 고치고 `tests_extension/make_expected.py` → `fit_test.js` 순서로 실행(방법은 각 파일 첫머리). `certs_catalog.toml`은 원본을 복사
- **카드를 선택하면 쓸 수 있는 화면**(서버 변경 없음, AI 호출 없음)
  - 참여 가능 공고: 마감 전 공고를 카드로 판단해 '바로 준비할 공고 / 확인하면 낼 수 있는 공고 / 제목이 우리 분야인 공고'로 묶고 막힌 조건과 해결 방법을 표시
  - 시장 리포트: 수집된 공고로 분야별 건수·예산·금액대·계약 방식·발주기관을 요약. 금액은 공고 예산이며 계약·낙찰 금액이 아님
  - 인증 준비: 카드의 제품·목표와 `requirements.toml`을 비교해 부족한 서류와 먼저 할 일을 표시
  - 사업 분야 버튼: 카드의 `[[tracks]]`(검색어·제목 조건·제외어)로 공고 검색을 분야별로 좁힘
  - 한계: 서버가 용역 공고만 수집하므로 물품 구매·공사 공고는 나오지 않음
- 업데이트는 같은 폴더에서 `git pull` 후 `chrome://extensions`에서 새로고침
  - 익스텐션 폴더를 옮기거나 지우고 다시 받으면 새 익스텐션으로 인식되어 설정값(키·토큰)을 다시 입력해야 함

## Using an LLM Agent
- 에이전트가 이 문서만으로 진행 가능한 범위: Setup 2~3단계(프로그램 설치, 가상환경, 패키지, 서버 실행, `/api/ping` 확인)
- 사람이 하거나 승인해야 하는 단계: 공공데이터포털 인증키 발급·승인, 크롬 익스텐션 로드, 방화벽 등 관리자 권한 설정
  - 인증키는 대화창에 붙이지 말고 환경변수나 키체인으로 전달
- **설치 확인 단계에서 실제 수집 금지**
  - `radar collect`나 기간 없는 검색을 시험 삼아 실행하면 최근 30일치 목록 약 2만 건과 첨부 수 GB를 내려받음
  - 설치 확인은 `/api/ping`과 `radar status`까지, 첫 검색은 사람이 기간을 좁혀 직접 실행
- 수집 중인 서버를 멈출 때 파이썬 프로세스가 남았는지 확인
  - Windows 작업 스케줄러는 작업을 멈춰도 자식 프로세스를 남길 수 있음
