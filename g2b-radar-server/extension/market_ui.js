// '시장 리포트' 화면
import { esc, won } from "./api.js";
import { analyzeMarket, pickNotices } from "./market.js";

const bar = (n, max) => `<span class="mk-bar"><i style="width:${n ? Math.max(2, Math.round((n / max) * 100)) : 0}%"></i></span>`;

/** 제안서에 옮겨 쓸 수 있는 문장 */
export function marketLines(a, name) {
  if (!a.count) return [];
  const L = [`${a.from}~${a.to} 나라장터에 올라온 '${name}' 용역 공고는 ${a.count}건, 공고 예산 합계 ${won(a.total)}입니다.`,
    `1건의 가운데 값은 ${won(Math.round(a.median))}이고, 지금 마감되지 않았거나 마감일이 안 적힌 공고는 ${a.open}건입니다.`];
  if (a.sole.count) L.push(`수의계약 공고는 ${a.sole.count}건(${Math.round((a.sole.count / a.count) * 100)}%)이며, 1건의 가운데 값은 ${won(Math.round(a.sole.median))}입니다.`);
  return L;
}

/** badge: 공고 → 참여 판단 배지 HTML, rank: 정렬 순서 */
export function marketReport(results, card, track, badge, rank) {
  const { notices, cancelled } = pickNotices(results, card, track.id), a = analyzeMarket(notices);
  if (!a.count) return `<div class="card"><div class="empty">서버에 모인 공고 중 제목이 '${esc(track.name)}'인 공고가 없습니다.</div></div>`;
  const mMax = Math.max(...a.methods.map((m) => m.count)), bMax = Math.max(...a.bands.map((b) => b.count));
  const open = notices.filter((r) => r.deadline_status !== "closed").map((r) => [rank(r), r]).sort((x, y) => x[0] - y[0]).slice(0, 8);
  const kpi = [["공고 수", `${a.count}건`], ["공고 예산 합계", won(a.total)], ["1건 가운데 값", won(Math.round(a.median))], ["수의계약", `${a.sole.count}건`]];
  return `<div class="mk-kpis">${kpi.map(([k, v]) => `<div class="card"><div class="small muted">${k}</div><b>${v}</b></div>`).join("")}</div>
    <div class="card mk-lines"><div class="row"><b>제안서에 쓸 문장</b><button type="button" id="mkCopy">복사</button></div><ul>${marketLines(a, track.name).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
    ${a.count < 30 ? `<p class="small muted">표본이 ${a.count}건으로 적습니다. 시장 전체 크기가 아니라 최근 흐름으로 보세요.</p>` : ""}
    <div class="mk-cols">
      <div class="card"><h3>사는 방식</h3><table>${a.methods.map((m) => `<tr><td>${esc(m.name)}</td><td>${bar(m.count, mMax)}</td><td class="num">${m.count}건</td><td class="num small muted">${won(m.amount)}</td></tr>`).join("")}</table></div>
      <div class="card"><h3>금액대</h3><table>${a.bands.map((b) => `<tr><td>${b.name}</td><td>${bar(b.count, bMax)}</td><td class="num">${b.count}건</td><td class="num small muted">수의 ${b.sole}</td></tr>`).join("")}</table>
        <p class="small muted">소액 수의계약 기준: 2천만 원 이하는 누구나, 2천만~5천만 원은 여성기업 등이면 단독 견적이 가능한 구간입니다.</p></div>
    </div>
    <div class="card"><h3>큰 손님 <span class="small muted">공고 예산 순</span></h3><table>${a.buyers.map((b) => `<tr><td>${esc(b.name)}</td><td class="num">${b.count}건</td><td class="num">${won(b.amount)}</td></tr>`).join("")}</table></div>
    <div class="card"><h3>이 시장에서 지금 볼 공고</h3><table>${open.length ? open.map(([, r]) => `<tr><td>${esc(r.title)}<div class="small muted">${esc(r.demand_org || r.org)}</div></td><td class="num">${won(r.budget)}</td><td>${badge(r)}</td></tr>`).join("") : '<tr><td class="muted">마감되지 않은 공고가 없습니다.</td></tr>'}</table></div>
    <p class="small muted">서버가 모은 나라장터 <b>용역 공고</b>의 제목으로 분야를 가렸습니다. 물품 구매와 공사 공고는 들어 있지 않습니다. 취소공고${cancelled ? ` ${cancelled}건` : ""}는 뺐고 재공고는 한 건으로 셌습니다. 금액은 공고 예산이며 계약·낙찰 금액이 아닙니다. 1년 계약 규모, 낙찰률, 참가업체 수는 공공데이터포털 인증키를 연결한 뒤 <code>market/</code> 리포트에서 볼 수 있습니다.</p>`;
}
