# Fit Check(참여 판단) 연동 설계

- 목적: 저장소 `capability/`(기업 역량 카드 × 공고 참여 판단)를 B2G Radar 화면에서 실행
- 원칙
  - `capability/` 코드는 고치지 않고 그대로 불러 씀
  - 변경은 B2G Radar 쪽 추가 중심, 기존 대시보드 변경은 최소(스크립트 연결 1줄, 공고 행 `data-cid` 속성 1개)
  - 사용 상황: 역량 카드가 미리 설정된 해당 기업 관계자용 PC

## 버전
- 연동 전 기준: 태그 `radar-v0.3.1`(capability·market 병합 직후 main)
- 연동 후: 태그 `radar-v0.4.0-fit`, 익스텐션 0.3.1 → 0.4.0
- 끄기: `config.toml` `[fit] enabled = false` → 연동 전과 같은 동작(위젯 미표시, API 404)

## 구성
| 위치 | 역할 |
|---|---|
| `collector/radar/fit.py` | 카드 검증(TOML·항목), 공고 요소 확인·1건 추출, `capability.match` 호출 |
| `server.py` | `GET /api/fit`(사용 가능 여부), `POST /api/fit/{cid}`(판정) |
| `config.toml` `[fit]` | `enabled`, `capability_path`(기본 `../capability`, 없으면 기능 자동 꺼짐) |
| `extension/fit_widget.js`·`.css` | 오른쪽 아래 Fit 버튼, 판단 패널, 카드 불러오기·삭제 |

## 처리 흐름
- 공고 행 클릭 → 위젯이 `data-cid`로 공고 기억(대시보드 코드 수정 없이 클릭만 관찰)
- Fit 버튼 → `POST /api/fit/{cid}` 본문 `{card}` + 헤더 `X-Anthropic-Key`(있으면)
- 서버
  - 공고 요소(facts) 있음 → 그대로 사용
  - 없음 + 개인 키 있음 → 그 공고 1건만 기존 단계로 추출(결과 저장, 다른 사용자도 재사용)
  - 키 오류(크레딧 부족 등) → 402와 원인 문구
  - 기본 필터 밖 공고(첨부 미수집) → `state: skipped`
- 응답: `capability` 판정 결과(`report`) 그대로, 위젯이 판정 배지·조건별 결과·공동수급·예산·추가 확인 항목으로 표시

## 보안
- 카드는 기업 PC 브라우저 저장소에만 보관, 서버는 판정에만 쓰고 저장·로그 기록 없음
- 카드 크기 100KB 제한, 형식 오류는 위치만 안내(값을 되돌려 보내지 않음)
- 인증은 기존 팀 토큰(`X-Radar-Token`) 그대로

## 검증(2026-12-11)
- `capability` 자동 점검 24개 통과
- 예시 공고 21건: API 판정이 `capability/examples/SUMMARY.md`와 21건 모두 일치
- 팀 서버 실제 공고: 요소 추출 단계까지 연결 확인(시험 키 크레딧 부족으로 실제 판정은 미확인)

## 다음 단계
- 검색 결과 목록 전체에 판정 배지(모든 공고 요소 추출 필요, 비용 검토 후)
