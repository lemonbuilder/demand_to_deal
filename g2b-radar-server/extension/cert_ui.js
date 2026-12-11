// '인증 준비' 화면: 사업 분야별로 무엇을 먼저 해야 하는지, 제품별 인증 조건, 추가로 검토할 인증
import { esc } from "./api.js";
import { analyze, todos, OK, NO, ASK, WAIT } from "./gap.js";
import { certStatus } from "./tracks.js";

const ICON = { [OK]: "✅", [NO]: "❌", [ASK]: "🔎", [WAIT]: "⏳" };
const CLS = { 보유: "fit-go", 신청중: "fit-check", 추진중: "fit-check", "진행 중": "fit-check" };
export const certChip = (name, status, title = "") => `<span class="badge ${CLS[status] || "fit-no"}" title="${esc(title)}">${esc(name)} · ${esc(status)}</span>`;

/** tab: 사업 분야 id 또는 'company' / seen: 마지막 검색 결과에서 인증별로 언급된 공고 수(Map) */
export function certPage({ card, catalog, targets }, tab, seen) {
  const tabs = [...card.tracks.filter((t) => t.products.length || t.certs.length), { id: "company", name: "회사 공통", products: [], certs: [], targets: card.targets }];
  const t = tabs.find((x) => x.id === tab) || tabs.find((x) => x.certs.length) || tabs[0];
  const gaps = analyze(card, catalog, targets).filter((g) => (g.product ? t.products.includes(g.product) : t.targets.includes(g.id)));
  const planned = new Set(gaps.map((g) => g.cert));
  const more = t.certs.map((id) => catalog.find((c) => c.id === id)).filter((c) => c && !planned.has(c.id));
  const count = (c) => seen.get(c.name) || 0;
  const todo = todos(gaps).map((e, i) => `<li class="${i < 3 ? "top" : ""}"><span>${ICON[e.result]}</span><div><b>${esc(e.head)}</b>
      ${e.notes.map((x) => `<div class="small">${esc(x)}</div>`).join("")}<div class="small muted">걸린 목표 ${e.for.length}건: ${esc(e.for.join(", "))}</div></div></li>`).join("");
  const cards = gaps.map((g) => {
    const cert = catalog.find((c) => c.id === g.cert), done = g.lines.filter((l) => l.result === OK).length;
    return `<details class="card cert-card"><summary><span class="grow"><b>${esc(g.name)}</b><span class="small muted"> ${esc(g.subject)}</span></span>
        <span class="small muted">조건 ${done}/${g.lines.length}</span><span class="badge ${CLS[g.status] || "fit-no"}">${esc(g.status)}</span></summary>
      <ul class="fit-checks">${g.lines.map((l) => `<li><span>${ICON[l.result]} ${l.result}</span><div>${esc(l.text)}${l.detail ? ` <span class="muted">(${esc(l.detail)})</span>` : ""}${l.todo ? `<div class="small muted">할 일: ${esc(l.todo)}</div>` : ""}</div></li>`).join("")}</ul>
      ${cert?.effects?.length ? `<p class="small"><b>받으면 열리는 것</b> ${esc(cert.effects.join(" · "))}</p>` : ""}
      ${g.extra.map((x) => `<p class="small muted">${esc(x)}</p>`).join("")}</details>`;
  }).join("");
  const rows = more.map((c) => `<tr><td><b>${esc(c.name)}</b><div class="small muted">${esc(c.issuer || "")}</div></td>
      <td><span class="badge ${CLS[certStatus(c, card, catalog)] || "fit-no"}">${esc(certStatus(c, card, catalog))}</span></td>
      <td class="small">${esc((c.effects || []).join(" · "))}</td><td class="small">${esc(c.gate.text || "-")}</td><td class="num">${count(c) || "-"}</td></tr>`).join("");
  return `<div class="chips track-chips">${tabs.map((x) => `<button type="button" data-cert-tab="${esc(x.id)}" class="${x === t ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>
    <h2>먼저 할 일</h2>
    ${todo ? `<div class="card cert-todo"><ul>${todo}</ul></div>` : '<p class="muted">카드에 이 분야의 인증 목표가 없습니다.</p>'}
    ${cards ? `<h2>목표 인증별 조건</h2>${cards}` : ""}
    ${rows ? `<h2>추가로 검토할 인증</h2><div class="card" style="overflow:auto"><table><thead><tr><th>인증</th><th>우리 상태</th><th>받으면 열리는 것</th><th>신청 조건</th><th class="num" title="마지막 검색 결과에서 이 인증이 나온 공고 수">나온 공고</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
    <p class="small muted">2026년 12월에 조사한 조건표와 회사 카드를 비교한 결과입니다. 신청 전에 인증기관에서 최신 기준을 확인하세요.</p>`;
}
