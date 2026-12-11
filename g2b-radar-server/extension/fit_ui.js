// 참여 판단 화면 연결: 역량 카드 저장(이 브라우저에만, 서버로 보내지 않음), 배지, 상세 창 표시
import { store, esc, won, dday } from "./api.js";
import { loadCard, loadCatalog, match, MET, PARTIAL, UNMET, UNKNOWN } from "./fit.js";
import { tracksOf, screen, certMentions } from "./tracks.js";
import { loadTargets } from "./gap.js";
import { certPage, certChip } from "./cert_ui.js";
import { marketReport } from "./market_ui.js";
import { pickFits, GROUPS } from "./fits.js";

let card = null, catalog = null, targets = null;
const asset = async (name) => (await fetch(new URL(name, import.meta.url))).text();

/** 저장된 카드를 읽는다. 화면을 그리기 전에 한 번, 카드를 바꾼 뒤 한 번 부른다. */
export async function initFit() {
  const { fitCard } = await store.get(["fitCard"]);
  card = null;
  if (!fitCard) return;
  try {
    catalog ||= loadCatalog(await asset("certs_catalog.toml"));
    targets ||= loadTargets(await asset("requirements.toml"));
    card = loadCard(fitCard);
  } catch (e) { console.error("역량 카드를 읽지 못함", e); }
}
export const fitCompany = () => card?.company.name || "";
export const fitTracks = () => card?.tracks || [];
export const inTrack = (r, id) => !!card && tracksOf(r.title, card).some((t) => t.id === id);

/** 사업 분야로 볼 때의 순서: 참여 가능성이 높은 공고가 위로 */
const ORDER = ["Go", "조건부", "관심", "검토 필요", "보류", "제외", "No-Go"];
export function fitRank({ facts, title, budget }) {
  if (!card) return 0;
  const v = facts ? match(facts, card, catalog).verdict : screen(title, card, budget).label;
  return ORDER.findIndex((x) => v.startsWith(x));
}

/** 제목 아래 한 줄: 사업 분야와, 인증이 중요한 분야면 공고에 나온 인증과 우리 상태 */
export function trackLine(r) {
  if (!card) return "";
  const ts = tracksOf(r.title, card), ids = ts.flatMap((t) => t.certs);
  if (!ts.length) return "";
  const certs = ids.length ? certMentions(r, card, catalog, ids) : [];
  return `<div class="track-line">${ts.map((t) => `<span class="badge">${esc(t.name)}</span>`).join("")}${certs.map((c) => certChip(`${c.where} ${c.name}`, c.status,
    c.where === "언급" ? "첨부나 제목에 나온 인증입니다. 필수인지는 원문에서 확인하세요." : `공고의 ${c.where === "요구" ? "참가 자격" : "평가 가점"}에 나온 인증`)).join("")}</div>`;
}

/** '참여 가능 공고' 화면. 첨부 요건을 본 공고는 막힌 것·해결 방법까지, 아닌 공고는 제목 판정만 */
export function fitsView(results) {
  const { groups, read, dropped, total } = pickFits(results, card, catalog);
  const item = ({ r, m, tracks }) => `<div class="card ft-item" data-cid="${esc(r.cid)}" tabindex="0" role="button">
      <div class="ft-head"><div><b>${esc(r.title)}</b><div class="small muted">${esc(r.demand_org || r.org)} · ${won(r.budget)} · ${esc(dday(r).text)}${tracks.length ? ` · ${esc(tracks.map((t) => t.name).join(", "))}` : ""}</div></div>
        <div class="ft-verdict">${fitBadge(r)}${m ? `<div class="small muted">분야 겹침 ${Math.round(m.fit * 100)}%</div>` : ""}</div></div>
      ${m ? `<ul class="fit-sum">${m.summary.slice(1).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`;
  const n = groups.go.length + groups.check.length + groups.look.length;
  const funnel = [["마감 전 검색된 공고", total], ["자격 요건까지 확인", read], ["요건을 보고 제외", dropped], ["우리가 볼 공고", n]];
  return `<div class="mk-kpis">${funnel.map(([k, v]) => `<div class="card"><div class="small muted">${k}</div><b>${v.toLocaleString()}건</b></div>`).join("")}</div>
    ${GROUPS.map((g) => `<h2>${g.name} <span class="muted small">${groups[g.id].length}건</span></h2><p class="small muted">${g.hint}</p>${groups[g.id].map(item).join("") || '<p class="muted">해당하는 공고가 없습니다.</p>'}`).join("")}
    <p class="small muted">회사 카드와 규칙으로 맞춰 본 결과입니다. 입찰 전에 원문 공고의 참가 자격을 확인하세요.</p>`;
}

export const marketView = (results, id) => marketReport(results, card, card.tracks.find((t) => t.id === id), fitBadge, fitRank);

export function certView(tab, results = []) {
  if (!card) return '<div class="card"><div class="empty">설정에서 회사 역량 카드를 등록하면 인증 준비 상태를 볼 수 있습니다. <a href="#settings">카드 등록</a></div></div>';
  const seen = new Map();
  for (const r of results) for (const c of certMentions(r, card, catalog)) seen.set(c.name, (seen.get(c.name) || 0) + 1);
  return certPage({ card, catalog, targets }, tab, seen);
}

/** 카드 파일 내용을 확인하고 저장. 형식이 틀리면 오류를 던지고 기존 카드를 그대로 둔다. */
export async function saveFitCard(text) {
  loadCard(text);
  await store.set({ fitCard: text });
  await initFit();
}
export async function clearFitCard() { await store.set({ fitCard: "" }); await initFit(); }

const CLS = (v) => (v.startsWith("Go") ? "fit-go" : v.startsWith("조건부") ? "fit-cond" : v === "No-Go" ? "fit-no" : "fit-check");

const PRE = { 관심: "fit-go", 제외: "fit-no", 보류: "" };
const preBadge = (q) => `<span class="badge fit-pre ${PRE[q.label]}" title="${esc(q.reason)}">${q.label}</span>`;

/** 결과 한 줄의 배지(r: 검색 결과의 공고). 카드가 없으면 빈 문자열.
 *  첨부에서 요건을 아직 뽑지 않은 공고는 제목만 본 1차 판정(점선 테두리)을 보여 준다. */
export function fitBadge({ facts, title, budget }) {
  if (!card) return "";
  if (!facts) return `${preBadge(screen(title, card, budget))} <span class="fit-sub small muted">제목만 봄</span>`;
  const r = match(facts, card, catalog);
  const [label, cond] = r.verdict.replace(")", "").split("(");
  return `<span class="badge ${CLS(r.verdict)}" title="${esc(r.why)}">${esc(label)}</span>${cond ? ` <span class="fit-sub small muted">${esc(cond)}</span>` : ""}`;
}

const ICON = { [MET]: "✅", [PARTIAL]: "🟡", [UNMET]: "❌", [UNKNOWN]: "🔎" };
/** 상세 창의 '참여 판단' 부분 */
export function fitPanel({ facts, title, budget }) {
  if (!card) return "";
  const head = `<h2>참여 판단 <span class="muted small">${esc(card.company.name)} 역량 카드 기준</span></h2>`;
  if (!facts) {
    const q = screen(title, card, budget);
    return `${head}<p>${preBadge(q)} ${esc(q.reason)}</p>
      <p class="small muted">제목만 본 1차 판정입니다. 첨부문서에서 참가 자격을 아직 뽑지 않아 참여 가능 여부는 알 수 없습니다. 원문의 참가 자격을 확인하세요.</p>`;
  }
  const r = match(facts, card, catalog);
  const list = (title, a) => (a.length ? `<h4>${title}</h4><ul>${a.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "");
  return `${head}
    <span class="badge ${CLS(r.verdict)}">${esc(r.verdict)}</span>
    <ul class="fit-sum">${r.summary.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
    ${r.checks.length ? `<ul class="fit-checks">${r.checks.map((c) => `<li><span>${ICON[c.result]} ${c.result}</span><div>${esc(c.item)}<div class="small muted">${esc(c.kind)} · ${esc(c.reason)}</div></div></li>`).join("")}</ul>`
      : '<p class="muted">공고에서 뽑힌 자격 요건이 없습니다.</p>'}
    <p class="small">분야 겹침 ${Math.round(r.fit * 100)}%${r.matched.length ? ` · 겹침: ${esc(r.matched.join(", "))}` : ""}${r.missing.length ? ` · 없음: ${esc(r.missing.join(", "))}` : ""}</p>
    ${list("컨소시엄 파트너 조건", r.partner_needs)}${list("직접 확인할 것", r.to_review)}
    ${r.notes.length ? `<details class="small muted"><summary>참고 ${r.notes.length}건 (요건 아님: 근거 규정·제출 절차)</summary><ul>${r.notes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}
    <p class="small muted">AI가 첨부에서 뽑은 요건을 규칙으로 맞춰 본 결과입니다. 입찰 전에 원문 공고의 참가 자격을 확인하세요.</p>`;
}
