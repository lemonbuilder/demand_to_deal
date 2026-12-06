// DEMO 페이지: (기본) 예시 기사 / #a=<측면 번호> 측면별 공고 목록 / #n=<공고 cid> 공고 상세
import { DEMO } from "./demo_data.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const won = (n) => (n == null ? "미상" : n >= 1e8 ? (n / 1e8).toFixed(1).replace(/\.0$/, "") + "억원" : n >= 1e4 ? Math.round(n / 1e4).toLocaleString() + "만원" : n.toLocaleString() + "원");
const root = document.getElementById("root");

const ARTICLE = [
  "국토교통부는 위성영상과 인공지능을 활용해 전국 건축물 변화를 자동으로 탐지하는 체계를 구축한다고 밝혔다.",
  "국토위성 1호가 촬영한 고해상도 영상을 딥러닝 모델로 분석해 불법 건축물, 신축·멸실 건물을 찾아내고 지자체에 통보한다.",
  "올해 시범사업으로 3개 광역시에서 운영한 뒤 2028년까지 전국으로 확대할 계획이다.",
  "국토부는 이를 통해 건축물대장 정비와 재난 피해 조사 시간을 크게 줄일 수 있을 것으로 기대했다.",
];

function article() {
  document.title = "DEMO";
  root.innerHTML = `<h1>국토부, 위성·AI로 건축물 변화 자동 탐지</h1>
    <div class="by">DEMO 예시 기사 · 이 페이지는 실제 언론 기사가 아닙니다</div>
    <article>${ARTICLE.map((p) => `<p>${esc(p)}</p>`).join("")}</article>
    <div class="card tip">툴바의 <b>B2G Radar 페이지 연결</b> 아이콘을 누르면 왼쪽 패널에 이 기사의 3가지 측면 요약과 관련 공고(DEMO 결과)가 나옵니다.</div>`;
}

function row(cid) {
  const n = DEMO.notices[cid];
  return `<a class="result" href="#n=${encodeURIComponent(cid)}" style="display:block;color:inherit;text-decoration:none">
    <div class="t">${esc(n.title)}</div>
    <div class="m"><span>${esc(n.demand_org || n.org)}</span><span>${won(n.budget)}</span><span>마감 ${esc((n.deadline_at || "미상").slice(0, 16))}</span></div></a>`;
}

function aspect(i) {
  const a = DEMO.brief.aspects[i];
  if (!a) return article();
  document.title = `DEMO · ${a.name}`;
  root.innerHTML = `<a href="#">← 예시 기사</a>
    <h1>${i + 1}. ${esc(a.name)}</h1>
    <div class="card"><div>${esc(a.summary)}</div>
      <div class="tip" style="margin-top:8px">검색어: ${esc(a.keywords.join(", "))}<br>설명: ${esc(a.query)}</div></div>
    <div class="card list" style="padding:0">${a.results.map((r) => row(r.cid)).join("")}</div>
    <div class="tip">실제 사용 시에는 이 자리에서 B2G 레이더 대시보드가 열려 같은 조건으로 전체 결과를 보고, 조건을 바꿔 다시 검색할 수 있습니다.</div>`;
}

function notice(cid) {
  const n = DEMO.notices[cid];
  if (!n) return article();
  document.title = "DEMO · 공고 상세";
  const hit = DEMO.brief.aspects.filter((a) => a.results.some((r) => r.cid === cid)).map((a) => a.name);
  root.innerHTML = `<a href="#" id="back">← 뒤로</a>
    <div class="card notice"><span class="badge">나라장터 공고</span>
      <h2>${esc(n.title)}</h2>
      <dl class="kv">
        <dt>공고번호</dt><dd>${esc(n.notice_no)}</dd>
        <dt>공고기관</dt><dd>${esc(n.org)}</dd>
        <dt>수요기관</dt><dd>${esc(n.demand_org || "-")}</dd>
        <dt>추정 가격</dt><dd>${won(n.budget)}</dd>
        <dt>계약 방식</dt><dd>${esc(n.contract_method || "-")}</dd>
        <dt>게시일</dt><dd>${esc((n.posted_at || "").slice(0, 16))}</dd>
        <dt>마감</dt><dd>${esc((n.deadline_at || "미상").slice(0, 16))}</dd>
        <dt>관련 측면</dt><dd>${esc(hit.join(", "))}</dd>
      </dl>
      ${n.url ? `<a href="${esc(n.url)}" target="_blank" rel="noopener">나라장터 원문 보기 ↗</a>` : ""}
    </div>
    <div class="tip">DEMO 데이터 기준일 ${esc(DEMO.generated_at)}. 실제 사용 시에는 레이더 대시보드에서 첨부(제안요청서·과업지시서) 내용과 근거 문장까지 볼 수 있습니다.</div>`;
}

document.addEventListener("click", (e) => {
  if (e.target.id === "back") { e.preventDefault(); history.length > 1 ? history.back() : (location.hash = ""); }
});

function route() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.get("n")) notice(p.get("n"));
  else if (p.get("a") != null) aspect(Number(p.get("a")));
  else article();
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);
route();
