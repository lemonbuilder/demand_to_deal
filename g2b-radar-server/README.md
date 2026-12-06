# B2G Radar (g2b-radar-server)

나라장터 용역 공고를 공고명뿐 아니라 첨부문서(공고서·제안요청서·과업지시서)의 본문까지 읽어 찾는 검색 서버와 크롬 익스텐션이다. 서버 한 대를 팀이 함께 쓰는 구성을 기준으로 하며, 같은 코드를 개인 PC에서 혼자 쓸 수도 있다.

```
[공공데이터포털 API] ──검색 요청 때 그 기간만 조회──▶ collector(수집·판독·색인) ── FastAPI :8765 ──▶ 대시보드·사이드 패널
                                                     SQLite(FTS5) + bge-m3 임베딩
[팀원 크롬 익스텐션] ──Webhook: 나라장터 화면에서 본 공고──▶ /webhooks/observed (서명 확인 → 중복 확인 → 수신함 → 200)
```

## 동작 원칙
- 수집: 서버를 켜거나 정해진 시각이 되어도 미리 받지 않는다. 검색 요청이 오면 그 조건의 기간(기간을 주지 않으면 최근 30일, `default_days`) 가운데 아직 받지 않은 구간만 조회한다. 받은 구간은 `coverage` 표에 기록하며, 조회 중 오류가 난 구간은 기록하지 않아 다음 요청 때 다시 받는다.
- 첨부: 검색 조건의 기본 필터(기간·마감 상태·기관·예산·계약방법·업무 유형)를 통과한 마감 전 공고만 첨부를 내려받아 읽는다. 키워드는 기준에 넣지 않는데, 키워드로 미리 거르면 첨부에만 나오는 공고를 놓치기 때문이다.
- AI 단계(질의 해석·재순위·정밀 판정·요소 추출): 서버에는 API 키를 두지 않고, 사용자가 화면 설정에 넣은 개인 Claude API 키를 요청마다 헤더(`X-Anthropic-Key`)로 받아 그 요청에만 쓴다. 키가 없으면 키워드·의미 검색만 한다.
- Webhook: 익스텐션(제공자)이 나라장터 화면에 보인 공고번호를 '공고 발견' 이벤트로 보낸다. 서버는 HMAC 서명과 보낸 시각(5분 이내)을 확인하고, 이벤트 ID로 중복을 거른 뒤 수신함 표에 기록하고 나서 200을 응답한다. 처리(모르는 공고 조회·저장)는 작업자가 비동기로 한다. 처리를 마친 기록은 24시간 뒤 지운다.

## 폴더
| 경로 | 내용 |
|---|---|
| `collector/radar/` | 서버(Python 3.12): `server.py`(API), `scheduler.py`(검색 시점 수집·처리), `webhook.py`(Webhook 수신), `search.py`, `process.py`, `llm.py` |
| `collector/radar/sources/` | 공공데이터포털 수집(`g2b_api`), 대조(`registry`) |
| `extension/` | 크롬 익스텐션(MV3): 대시보드, 사이드 패널, 알림, 나라장터 화면 공고번호 전송 |
| `extension_page/` | 웹 페이지 내용과 관련 공고를 잇는 보조 익스텐션 |
| `config.toml` | 기본 설정. 서버별 값은 `config.local.toml`(저장소 제외)에 덮어쓴다 |
| `deploy/` | Docker·Caddy(클라우드 배포 예시) |

문서 판독은 같은 저장소의 `rfplens/`를 쓴다.

## 서버 설치
```bash
python -m venv .venv && .venv/bin/pip install -r collector/requirements.txt
.venv/bin/pip install -e ../rfplens
ollama pull bge-m3
export DATAGOKR_KEY='<공공데이터포털 인증키>'   # macOS 는 키체인 g2b-radar-datagokr 도 읽는다
cd collector && ../.venv/bin/python -m radar serve
```
- 외부 프로그램: pdftotext(poppler 또는 xpdf), LibreOffice(`RFPLENS_SOFFICE`로 경로 지정 가능), OCR은 선택(`RFPLENS_OCR=tesseract|none`).
- 공공데이터포털에서 입찰공고정보서비스 활용신청 승인이 필요하다.

## 팀 서버로 쓸 때
1. `config.local.toml`에 `[server]` `host = "0.0.0.0"`을 두고, 방화벽에서 팀이 쓰는 대역만 8765 포트를 연다.
2. 원격 접속에는 토큰이 필요하다. 발급(collector 폴더에서): `python -m radar adduser <이름>` → 토큰과 Webhook 서명 시크릿이 함께 나온다(시크릿만 다시 발급: `python -m radar secret <이름>`).
3. 서버 주소, 토큰, 시크릿, 개인 API 키는 저장소에 넣지 않는다.

## 익스텐션 설치(팀원)
1. 크롬 `chrome://extensions` → 개발자 모드 → 압축해제된 확장 프로그램 로드 → `extension/` 선택.
2. 대시보드 → 설정: 서버 주소(팀 서버 주소, 저장할 때 접속 권한 허용), 개인 토큰, 서명 시크릿, 개인 Claude API 키.
