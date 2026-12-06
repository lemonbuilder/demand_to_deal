# B2G Radar (g2b-radar-server)

- 나라장터 용역 공고를 공고명만이 아니라 첨부문서(공고서·제안요청서·과업지시서) 본문까지 읽어 찾는 검색 서버와 크롬 익스텐션이다.
- 서버 한 대를 팀이 함께 쓰는 구성을 기준으로 만들었으며, 같은 코드를 개인 PC에서 혼자 띄워 쓸 수도 있다.
- 쓰는 방법은 두 가지다. 팀 서버가 이미 있으면 익스텐션만 설치하면 되고(A), 서버를 직접 띄우려면 아래 B의 순서를 따른다.

```
[공공데이터포털 API] ──검색 요청 때 그 기간만 조회──▶ collector(수집·판독·색인) ── FastAPI :8765 ──▶ 대시보드·사이드 패널
                                                     SQLite(FTS5) + bge-m3 임베딩
[팀원 크롬 익스텐션] ──Webhook: 나라장터 화면에서 본 공고──▶ /webhooks/observed (서명 확인 → 중복 확인 → 수신함 → 200)
```

## 동작 원칙
- **수집 시점**: 서버를 켜거나 정해진 시각이 되어도 미리 받지 않는다. 검색 요청이 오면 그 조건의 기간 가운데 아직 받지 않은 구간만 공공데이터포털에서 조회한다. 기간을 주지 않은 검색은 최근 30일(`config.toml`의 `default_days`)을 기준으로 한다.
- **수집 기록**: 받은 구간은 DB의 `coverage` 표에 남긴다. 조회 중 오류가 난 구간은 남기지 않으므로 다음 요청 때 다시 받는다.
- **첨부 범위**: 검색 조건의 기본 필터(기간·마감 상태·기관·예산·계약방법·업무 유형)를 통과한 마감 전 공고만 첨부를 내려받아 읽는다. 키워드는 이 기준에 넣지 않는데, 키워드로 미리 거르면 첨부에만 그 말이 나오는 공고를 놓치기 때문이다.
- **AI 단계**: 질의 해석·재순위·정밀 판정·요소 추출은 Claude API를 쓴다. 서버에는 키를 두지 않고, 사용자가 화면 설정에 넣은 개인 키를 요청마다 헤더(`X-Anthropic-Key`)로 받아 그 요청에만 쓴다. 키가 없으면 키워드·의미 검색만 한다.
- **Webhook**: 익스텐션이 나라장터 화면에 보인 공고번호를 '공고 발견' 이벤트로 서버에 보낸다. 서버는 HMAC 서명과 보낸 시각(5분 이내)을 확인하고, 이벤트 ID로 중복을 거른 뒤 수신함 표에 기록하고 나서 200을 응답한다. 모르는 공고의 조회·저장은 작업자가 비동기로 처리하며, 처리를 마친 기록은 24시간 뒤 지운다.

## 폴더
- `collector/radar/`: 서버 본체(Python 3.11 이상)다. `server.py`(API), `scheduler.py`(검색 시점 수집·처리), `webhook.py`(Webhook 수신), `search.py`, `process.py`, `llm.py`, `cli.py`(명령)로 나뉜다.
- `collector/radar/sources/`: 공공데이터포털 수집(`g2b_api`)과 화면 대조(`registry`)를 맡는다.
- `extension/`: 크롬 익스텐션(MV3)으로, 대시보드·사이드 패널·알림·나라장터 화면 공고번호 전송을 담당한다.
- `extension_page/`: 웹 페이지 내용과 관련 공고를 잇는 보조 익스텐션이다.
- `config.toml`: 기본 설정이다. 서버마다 다른 값은 같은 폴더의 `config.local.toml`(저장소 제외)에 적으면 덮어쓴다.
- `deploy/`: Docker·Caddy를 쓰는 클라우드 배포 예시다.
- 문서 판독은 같은 저장소의 `../rfplens/`를 쓴다.
- 수집한 DB·첨부·로그는 `data/`(저장소 제외)에 쌓이며, 환경변수 `RADAR_DATA`로 위치를 바꿀 수 있다.

## A. 익스텐션 설치
- 서버를 설치할 필요가 없고, 교내망이나 VPN에 접속한 상태에서 익스텐션만 설치하면 된다.
- 크롬에서 `chrome://extensions`를 열고 개발자 모드를 켠 뒤, '압축해제된 확장 프로그램 로드'로 `extension/` 폴더를 고른다. 이 단계는 브라우저 화면에서 사람이 직접 해야 한다.
- 대시보드의 설정에 서버 주소, 개인 토큰, 서명 시크릿, 개인 Claude API 키를 넣고 저장한다. 서버 주소를 저장할 때 크롬이 접속 권한을 물으면 허용한다.
- 서버 주소·토큰·시크릿은 저장소에 없으며, 서버 관리자에게 따로 받는다.

## B. 서버를 직접 띄우는 경우
### 1. 사람이 먼저 준비할 것
- **공공데이터포털 인증키**: data.go.kr에서 '조달청_나라장터 입찰공고정보서비스' 활용신청을 하고 승인을 받아야 한다. 승인에는 시간이 걸릴 수 있다.
- **Claude API 키**(선택): AI 단계를 쓰려면 각자 발급받아 익스텐션 설정에 넣는다. 서버 설치에는 필요하지 않다.

### 2. 외부 프로그램 설치
- macOS에서는 `brew install python@3.12 poppler ollama`와 `brew install --cask libreoffice`로 한 번에 설치한다.
- Windows에서는 `winget install Python.Python.3.12 Ollama.Ollama TheDocumentFoundation.LibreOffice`로 설치한다. pdftotext는 Git for Windows에 들어 있는 것(`C:\Program Files\Git\mingw64\bin`)을 PATH에 넣어 쓰거나 poppler를 따로 설치한다.
- 설치가 끝나면 `ollama pull bge-m3`로 임베딩 모델을 받는다. Ollama는 `http://127.0.0.1:11434`에서 떠 있어야 한다.
- Windows의 Smart App Control이 켜져 있으면 conda-forge 패키지와 tesseract 실행이 막힐 수 있다. 이 경우 python.org·winget의 파이썬과 pip 패키지를 쓰고, OCR은 끈다(`RFPLENS_OCR=none`). OCR을 끄면 스캔본 PDF만 읽지 못한다.

### 3. 설치와 실행
- 아래 명령은 이 폴더(`g2b-radar-server/`)에서 실행한다. Windows에서는 `.venv/bin/python`을 `.venv\Scripts\python.exe`로 바꿔 쓴다.
```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r collector/requirements.txt
.venv/bin/python -m pip install -e ../rfplens
export DATAGOKR_KEY='<공공데이터포털 인증키>'          # macOS 는 키체인 항목 g2b-radar-datagokr 도 읽는다
export RFPLENS_SOFFICE='<LibreOffice soffice 경로>'    # PATH 에서 찾지 못할 때만
cd collector && ../.venv/bin/python -m radar serve
```
- 서버가 뜨면 `curl http://127.0.0.1:8765/api/ping`이 `{"ok":true,...}`를 돌려준다. 같은 PC에서는 토큰 없이 접속된다.
- 대시보드는 브라우저에서 `http://127.0.0.1:8765/app/dashboard.html`로 열 수 있고, 익스텐션의 기본 서버 주소도 `http://127.0.0.1:8765`다.
- 현재 수집·처리 상태는 `collector` 폴더에서 `../.venv/bin/python -m radar status`로 확인한다.

### 4. 팀 서버로 열 때
- `config.local.toml`에 `[server]` 절과 `host = "0.0.0.0"`을 적고, 방화벽에서는 팀이 쓰는 대역에만 8765 포트를 연다.
- 다른 PC에서 접속하려면 토큰이 필요하다. `collector` 폴더에서 `python -m radar adduser <이름>`을 실행하면 토큰과 Webhook 서명 시크릿이 함께 나오고, 시크릿만 다시 발급할 때는 `python -m radar secret <이름>`을 쓴다.
- 창을 닫아도 서버가 계속 돌게 하려면 macOS는 launchd, Windows는 작업 스케줄러에 위 실행 명령을 등록한다.
- 서버 주소·토큰·시크릿·인증키·개인 API 키는 저장소에 올리지 않는다.

## LLM 에이전트(Claude Code 등)에게 설치를 맡길 때
- 에이전트는 B의 2~3단계(프로그램 설치, 가상환경, 패키지, 서버 실행, `/api/ping` 확인)를 이 문서만 보고 진행할 수 있다.
- 공공데이터포털 인증키 발급·승인, 크롬 익스텐션 로드, 방화벽처럼 관리자 권한이 필요한 설정은 사람이 하거나 승인해야 한다. 인증키는 대화창에 붙이지 말고 환경변수나 키체인으로 넘긴다.
- **설치 확인 단계에서 실제 수집을 돌리지 않는다.** `radar collect`나 기간 없는 검색을 시험 삼아 실행하면 최근 30일치 목록 약 2만 건을 받고, 이어서 첨부를 수 GB 내려받는다. 설치 확인은 `/api/ping`과 `radar status`로 끝내고, 첫 검색은 사람이 기간을 좁혀 직접 한다.
- 수집 중인 서버를 멈출 때는 파이썬 프로세스가 남지 않았는지 확인한다. Windows 작업 스케줄러는 작업을 멈춰도 자식 프로세스를 남길 수 있다.
