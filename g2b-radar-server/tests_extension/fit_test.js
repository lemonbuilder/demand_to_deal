// fit.js 시험: 파이썬 판정(capability/match.py)이 낸 결과(expected.json, make_expected.py 로 생성)와 비교한다.
// 실행(저장소 최상위, macOS 내장 엔진이라 설치할 것 없음):
//   /System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc -m g2b-radar-server/tests_extension/fit_test.js
import { tracksOf, screen, certMentions } from "../extension/tracks.js";
import { band, quantile, methodGroup, pickNotices, analyzeMarket } from "../extension/market.js";
import { pickFits } from "../extension/fits.js";
import { loadTargets, analyze, todos } from "../extension/gap.js";
import { parseToml, loadCard, loadCatalog, match, quickScreen, MET, PARTIAL, UNMET, UNKNOWN } from "../extension/fit.js";

const read = (p) => readFile(p);
const CAP = "capability/", NOW = new Date(Date.UTC(2026, 11, 9));
let fails = 0, passes = 0;
function ok(name, cond, detail = "") { if (cond) passes++; else { fails++; print(`실패: ${name}${detail ? "\n  " + detail : ""}`); } }
const eq = (name, a, b) => ok(name, JSON.stringify(a) === JSON.stringify(b), `결과 ${JSON.stringify(a)}\n  기대 ${JSON.stringify(b)}`);
function throws(name, fn, part) {
  try { fn(); } catch (e) { return ok(name, e.message.includes(part), e.message); }
  ok(name, false, "오류가 나야 하는데 나지 않음");
}

const CARD_TEXT = read(CAP + "cards/greenoceans.toml");
const CATALOG = loadCatalog(read("g2b-radar-server/extension/certs_catalog.toml"));
const card = (change) => { const c = loadCard(CARD_TEXT); c.g2b_registered = true; change?.(c); return c; };
const cert = (name, status) => (c) => { c.credentials.find((x) => x.name === name).status = status; };
const run = (f, c = card()) => match(f, c, CATALOG, NOW);

for (const f of ["certs_catalog.toml", "requirements.toml"]) ok(`확장 프로그램의 ${f} 가 원본과 같음`, read("g2b-radar-server/extension/" + f) === read(CAP + f));

// ---- 파이썬 결과와 비교: 예시 공고 × 나라장터 등록 상태 3가지, 제목 1차 판정 ----
// expected.json 이 아직 없으면(파이썬 3.11 이상에서 make_expected.py 실행 전) 이 비교만 건너뛰고 끝에 알린다.
let EXPECTED = null;
try { EXPECTED = JSON.parse(read("g2b-radar-server/tests_extension/expected.json")); } catch {}
EXPECTED ||= { cases: [], titles: [], missing: true };
for (const e of EXPECTED.cases) {
  const r = match(e.facts, card((c) => { c.g2b_registered = e.registered; }), CATALOG, NOW);
  const got = { ...r, matched: [...r.matched].sort(), missing: [...r.missing].sort(),
                checks: r.checks.map((c) => [c.item, c.kind, c.result, c.reason, c.blocker, c.fixable]) };
  for (const k of ["verdict", "why", "fit", "joint", "matched", "missing", "excluded", "checks", "partner_needs", "to_review", "notes", "summary"])
    eq(`${e.name}(등록 ${e.registered}) ${k}`, got[k], e[k]);
}
for (const e of EXPECTED.titles) {
  const q = quickScreen(e.title, card((c) => { c.preferences.max_budget_krw = e.limit; }), 200_000_000);
  eq(`1차 판정 '${e.title}'`, [q.label, [...q.keywords].sort(), q.label === "관심" ? null : q.reason], [e.label, e.keywords, e.reason]);
}

// ---- 저장소의 예시 보고서 21건: 판단과 적합도 ----
const line = (md, head) => md.split("\n").find((l) => l.startsWith(head)) || "";
for (const id of "abcdefghijklmnopqrstu") {
  const md = read(`${CAP}examples/report_${id}.md`);
  const r = match(JSON.parse(read(`${CAP}examples/notices/${id}.json`)).facts, loadCard(CARD_TEXT), CATALOG, NOW);
  eq(`보고서 ${id} 판단`, r.verdict, /판단: (.*?)\*\*/.exec(line(md, "- **판단"))[1]);
  eq(`보고서 ${id} 적합도`, `${Math.trunc(r.fit * 100)}%`, line(md, "- 분야 적합도").split(": ")[1]);
}

// ---- capability/tests/test_match.py 의 데모 영상 시험 3개 ----
const V = JSON.parse(read(CAP + "examples/notice_v_video.json")), v = match(V.facts, loadCard(CARD_TEXT), CATALOG, NOW);
ok("근거 규정·제출 절차는 요건이 아님", !v.checks.some((c) => /공동계약운용요령|사본으로 제출/.test(c.item)) && v.notes.some((x) => x.includes("공동계약운용요령")));
ok("확인 필요는 한 줄 이하", v.checks.filter((c) => c.result === UNKNOWN).length <= 1);
ok("세 줄 요약", v.summary.length === 3 && v.summary[0].startsWith("결론:") && /경상국립대/.test(v.summary[2]) && /나라장터/.test(v.summary[2]), v.summary.join(" | "));
for (const [title, label] of [
  ["2027년 재활용사업소 설.추석 등 차량지원을 위한 재활용품 및 잔재물 운송 용역 단가계약", "제외"], ["화성직업훈련교도소 음식물류폐기물 처리 용역", "제외"],
  ["생활폐기물 수집·운반 대행 용역", "제외"], ["2027년 재활용품 선별·처리 대행 용역", "제외"], ["(긴급)2027년 RFID기반 생물학적 재활용시설(감량기) 유지보수 용역", "제외"],
  ["제2차 수산부산물 재활용 기본계획", "관심"], ["2027 해양환경 교육 체험 프로그램 운영", "관심"], ["청사 전기설비 정기점검", "보류"]]) {
  eq(`1차 판정(원본 규칙) ${title}`, quickScreen(title, card()).label, label);
  eq(`1차 판정(화면) ${title}`, screen(title, card()).label, label);
}
const boiler = match({ budget_krw: 50000000, tech_keywords: ["기념품"], domains: ["홍보"], eligibility: [
  "나. 「국가를 당사자로 하는 계약에 관한 법률」 제27조 및 동법 시행령 제76조에 의한 부정당업자로 입찰참가자격을 제한 받은 자는 제외",
  "❍ 공고일 기준으로 등록취소, 휴업, 폐업 등 행정처분을 받은 업체는 응모할 수 없으며",
  "입찰금액의 5/100에 해당하는 입찰 보증금을 납부하여야 함",
  "국가종합전자조달시스템 입찰참가자격등록규정에 따라 마감일 전일까지 나라장터에 등록한 자"] }, loadCard(CARD_TEXT), CATALOG, NOW);
eq("상투 문구는 막는 요건이 아님", [boiler.checks.filter((c) => c.blocker && c.result !== MET).map((c) => c.item), boiler.notes.length], [["나라장터 입찰참가자격 등록"], 4]);

// ---- 집중 사업 분야 ----
const ids = (title) => tracksOf(title, card()).map((t) => t.id).join();
for (const [title, want, label] of [
  ["2027년 업무용 다이어리 제작", "goods", "관심"], ["창립기념 기념품 제작 및 납품 용역", "goods", "관심"], ["2027년 수첩·플래너 디자인 및 제작", "goods", "관심"],
  ["환경의 날 기념행사 운영 대행 용역", "event", "관심"], ["해양환경 체험교육 프로그램 위탁운영", "event", "관심"], ["탄소중립 시민 캠페인 운영", "event", "관심"],
  ["기후위기 대응 박람회 홍보관 운영 대행", "event", "관심"], ["바다의 날 행사 대행 및 기념품 제작", "goods,event", "관심"],
  ["청사 로비 친환경 마감재 교체", "building", "관심"], ["보행로 투수블록 제작 설치", "building", "관심"], ["공원 벤치 및 플랜터 제작", "building", "관심"],
  ["직원 헤어스타일 교육", "", null], ["블록체인 기반 서비스 구축", "", null], ["타 기관 벤치마킹 연구", "", null], ["교육환경 개선 컨설팅", "", null], ["작업환경 측정 용역", "", null],
  ["제16회 지방공무원 체육행사 대행", "", "제외"], ["환경교육 정보시스템 유지관리", "", "제외"], ["자원순환 교육장 청소 용역", "", "제외"], ["환경교육 프로그램 수집·운반", "event", "제외"]]) {
  eq(`분야 '${title}'`, ids(title), want);
  if (label) eq(`분야 1차 판정 '${title}'`, screen(title, card()).label, label);
}
eq("예산 상한은 분야보다 우선", screen("환경의 날 기념행사 운영 대행 용역", card((c) => { c.preferences.max_budget_krw = 1e8; c.keywords = ["없는말하나"]; }), 2e8).label, "제외");
eq("분야 없는 카드", tracksOf("다이어리 제작", loadCard('[company]\nname = "빈 카드"')), []);
eq("분야의 제품 이름이 카드에 있음", card().tracks.flatMap((t) => t.products).filter((p) => !card().products.some((x) => x.name === p)), []);
eq("분야의 인증이 카탈로그에 있음", card().tracks.flatMap((t) => t.certs).filter((id) => !CATALOG.some((c) => c.id === id)), []);

// 2026-12-11 실제 공고에서 잘못 잡히던 제목
for (const t of ["원주(신)중블록 노후상수관망 정비사업 관망관리 및 누수탐사 용역", "하남교산 A1블록 공공주택 건설사업 감독권한대행 등 건설사업관리용역", "2027년 해양생태과학관 전시생물 및 시설관리용역",
  "[재공고] 파워플래너 Web/App 리뉴얼 개발 인력지원", "녹색건축실 그린리모델링 사업 관련 사무기기 임차(노트북, 복합기)", "양평군 환경교육선 운영 사업(선박건조) 책임감리용역"]) eq(`분야 아님 '${t}'`, ids(t), "");
eq("물의 날 행사", ids("2027년 세계 물의 날 기념행사 운영사업"), "event");

// ---- 시장 리포트 ----
eq("금액대", [22_000_000, 22_000_001, 55_000_000, 110_000_000, 110_000_001].map(band), ["2천만 원 이하", "2천만~5천만 원", "2천만~5천만 원", "5천만~1억 원", "1억 원 초과"]);
eq("중간값", [quantile([1, 2, 3, 4], .5), quantile([5], .25), quantile([], .5)], [2.5, 5, null]);
eq("계약방법 묶음", ["수의계약(소액)", "제한경쟁", "협상에 의한 계약", "", null].map(methodGroup), ["수의계약", "제한경쟁", "협상에 의한 계약", "기타", "기타"]);
const nt = (title, posted_at, x = {}) => ({ title, posted_at, org: "가", budget: 1e7, contract_method: "수의계약", kind: "등록공고", deadline_status: "open", ...x });
const mk = pickNotices([nt("2027년 다이어리 제작", "2026-12-01"), nt("(재공고)2027년 다이어리 제작", "2026-12-05", { budget: 3e7, kind: "재공고" }), nt("업무수첩 제작", "2026-12-02"),
  nt("업무수첩 제작", "2026-12-03", { kind: "취소공고" }), nt("청사 청소 용역", "2026-12-04"), nt("2027년 다이어리 제작", "2026-12-04", { org: "나", contract_method: "제한경쟁", deadline_status: "closed" })], card(), "goods");
eq("재공고는 한 건, 취소는 제외", [mk.notices.map((r) => [r.org, r.budget]), mk.cancelled], [[["가", 3e7], ["나", 1e7]], 1]);
const am = analyzeMarket(mk.notices);
eq("시장 계산", [am.count, am.total, am.open, am.median, am.sole.count, am.methods.map((m) => m.name), am.buyers[0].name], [2, 4e7, 1, 2e7, 1, ["제한경쟁", "수의계약"].sort(), "가"]);

// ---- 참여 가능 공고: 상세 화면의 판정과 같은 기준으로 나뉘는지 ----
const samples = [..."abcdefghijklmnopqrstu"].map((id) => ({ ...JSON.parse(read(`${CAP}examples/notices/${id}.json`)), deadline_status: "open", kind: "등록공고" }));
const pf = pickFits([...samples, samples[0], { ...samples[0], cid: "마감", deadline_status: "closed" }, { ...samples[0], cid: "취소", kind: "취소공고" },
  { cid: "T1", title: "2027년 다이어리 제작", deadline_status: "open" }, { cid: "T2", title: "청사 청소 용역", deadline_status: "open" }], loadCard(CARD_TEXT), CATALOG);
eq("중복·마감·취소 제외", [pf.total, pf.read], [23, 21]);
ok("첫 묶음은 Go·조건부이면서 우리 분야", pf.groups.go.length > 0 && pf.groups.go.every((x) => /^(Go|조건부)/.test(x.m.verdict) && (x.tracks.length || x.m.fit >= 0.3)));
eq("Go·조건부는 빠지지 않음", [...pf.groups.go, ...pf.groups.check].filter((x) => x.m.verdict !== "검토 필요").length,
  samples.filter((r) => /^(Go|조건부)/.test(match(r.facts, loadCard(CARD_TEXT), CATALOG).verdict)).length);
ok("No-Go 는 어디에도 없음", [...pf.groups.go, ...pf.groups.check].every((x) => x.m.verdict !== "No-Go"));
eq("빠짐없이 나뉨", pf.groups.go.length + pf.groups.check.length + pf.dropped, pf.read);
eq("제목만 본 공고", pf.groups.look.map((x) => x.r.cid), ["T1"]);

// ---- 공고에 나온 인증 ----
const B = card().tracks.find((t) => t.id === "building").certs, cm = (r, c = card()) => certMentions(r, c, CATALOG, B).map((x) => [x.where, x.name, x.status]);
eq("요구 인증", cm({ facts: { licenses: ["환경마크 인증"], evaluation: "신인도: GR, 성능인증" } }),
  [["요구", "환경표지 인증", "없음"], ["가점", "성능인증(EPC)", "없음"], ["가점", "GR 우수재활용제품 인증", "추진중"]]);
eq("묶음 인증", cm({ facts: { licenses: ["녹색제품"] } }), [["요구", "녹색제품", "추진중"]]);
eq("첨부에서 찾은 검색어", cm({ title: "마감재 교체", keyword_hits: { "환경표지": "…", "타일": "…" } }), [["언급", "환경표지 인증", "없음"]]);
eq("인증 없는 공고", cm({ facts: { licenses: [], evaluation: null } }), []);

// ---- 인증 준비: capability/examples/GAP_greenoceans.md 와 비교 ----
const gapMd = read(CAP + "examples/GAP_greenoceans.md"), gaps = analyze(loadCard(CARD_TEXT), CATALOG, loadTargets(read(CAP + "requirements.toml")), NOW);
const G = { 충족: "✅", 미충족: "❌", "확인 필요": "❔", "진행 중": "⏳" };
eq("인증별 조건", gaps.flatMap((g) => [`### ${g.name} — ${g.subject} (${g.status})`, ...g.lines.map((l) => `| ${G[l.result]} | ${l.text} | ${l.detail || "-"} | ${l.todo || "-"} |`), ...g.extra.map((x) => "- " + x)]),
  gapMd.split("## 목표별 상세")[1].split("\n").filter((l) => l && !l.startsWith("| | 조건") && !l.startsWith("|---")));
eq("할 일 묶음", todos(gaps).flatMap((e) => [`- ${G[e.result]} **${e.head}** — 관련 ${e.for.length}건: ${e.for.join(", ")}`, ...e.notes.map((x) => "  - " + x)]),
  gapMd.split("먼저\n")[1].split("## 목표별 상세")[0].split("\n").filter(Boolean));

// ---- capability/tests/test_match.py 에서 옮긴 것(예시 공고에 없는 경우) ----
const A = JSON.parse(read(CAP + "examples/notices/a.json")).facts;
eq("등록 후에는 Go", run(A).verdict, "Go");
eq("확인서 확인 필요면 검토", run(A, card(cert("중소기업확인서", "확인필요"))).verdict, "검토 필요");
const small = run({ eligibility: ["소기업·소상공인"], sme_only: true, tech_keywords: ["홍보물"] });
eq("소기업 제한은 한 번만 판정", small.checks.map((c) => c.result), [MET]);
const women = run({ licenses: ["여성기업확인서"], tech_keywords: ["굴패각"], joint_contract: null });
eq("신청중은 충족 아님", [women.checks[0].result, women.verdict], [PARTIAL, "검토 필요"]);
const empty = match({ region_limit: "경상남도", sme_only: true, tech_keywords: ["굴패각"] }, loadCard('[company]\nname = "빈 카드"'), CATALOG, NOW);
ok("빈 카드는 추측하지 않음", empty.checks.every((c) => c.result === UNKNOWN) && empty.verdict !== "Go");
eq("지역 줄임말", run({ region_limit: "부산·울산·경남", tech_keywords: ["굴패각"] }).checks[0].result, MET);
eq("창업 3년 이내", run({ eligibility: ["공고일 기준 창업 3년 이내 기업"] }).checks[0].result, UNMET);
eq("업력 3년 초과 7년 이내", run({ eligibility: ["업력 3년 초과 7년 이내 기업"] }).checks[0].result, MET);
const st = run({ eligibility: ["중소기업창업 지원법에 따른 창업기업(창업기업확인서 제출)"] }, card(cert("창업기업확인서", "확인필요"))).checks[0];
ok("창업기업 기한 안내", st.result === UNKNOWN && st.reason.includes("2028-11-01"), st.reason);
const green = { licenses: ["녹색제품(환경표지·GR·저탄소) 인증 제품"], tech_keywords: ["재활용"], joint_contract: "공동수급 허용" };
eq("묶음 인증 추진중", run(green).checks[0].result, PARTIAL);
eq("묶음 인증 하나 보유", run(green, card(cert("GR 우수재활용제품 인증", "보유"))).checks[0].result, MET);
const inno = run({ eligibility: ["혁신형 중소기업(벤처·이노비즈·메인비즈)"], tech_keywords: ["굴패각"], joint_contract: "공동수급 허용" });
eq("혁신형 중소기업은 파트너로 대신 못 함", [inno.checks[0].fixable, inno.verdict], [false, "검토 필요"]);
ok("서버가 빈 칸을 null 로 줘도 동작", !!run({ eligibility: null, licenses: null, tech_keywords: null, domains: null, personnel: null, deliverables: null }).verdict);

// ---- TOML 읽기 ----
eq("TOML 기본", parseToml('a = 1_000 # 주석\n"한글" = ["x#y", \'z\',\n # 줄\n]\n[t]\nb = true\nc = { d = "e\\n", f = [1] }\n[[l]]\nk = -1.5\n[[l]]\n[l.sub]\nz = 2'),
  { a: 1000, "한글": ["x#y", "z"], t: { b: true, c: { d: "e\n", f: [1] } }, l: [{ k: -1.5 }, { sub: { z: 2 } }] });
eq("TOML 윈도 줄바꿈", parseToml('﻿a = "b"\r\n[c]\r\nd = 1\r\n'), { a: "b", c: { d: 1 } });
throws("TOML 오류 줄 번호", () => parseToml('a = 1\nb = 보유\n'), "2번째 줄");
throws("TOML 따옴표", () => parseToml('a = "x\n'), "1번째 줄");
throws("TOML 중복", () => parseToml("a = 1\na = 2\n"), "두 번");
throws("카드 상태 오타", () => loadCard(CARD_TEXT.replace('status = "신청중"', 'status = "신청 중"')), "신청 중");
throws("카드가 아닌 파일", () => loadCard("[server]\nport = 1"), "company");

print(`${passes}개 통과, ${fails}개 실패`);
if (EXPECTED.missing) print("건너뜀: expected.json 없음 — make_expected.py 를 실행하면 파이썬 결과와 직접 비교합니다.");
if (fails) quit(1);
