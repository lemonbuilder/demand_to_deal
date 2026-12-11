import { api, getConf, store, won, dday, esc, reasonLine, isWeak, queryLine, SOURCE_LABEL, DEFAULTS } from "./api.js";
import { initFit, fitCompany, saveFitCard, clearFitCard, fitBadge, fitPanel, fitTracks, inTrack, fitRank, trackLine, certView, marketView, fitsView } from "./fit_ui.js";

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let last = null;          // 마지막 검색 결과
let editingId = null;     // 저장 조건 수정 중
let lastUpdate = null;    // 마지막 공고 수집 시각
const DOC_LABEL = { pending: "첨부 처리 대기(제목으로만 일치)", fetched: "첨부 처리 중", extracted: "의미 검색 준비 중", indexed: "요소 추출 대기", error: "첨부 처리 오류" };

// ---------------- 화면 전환 ----------------
function route() {
  const h = location.hash.slice(1);
  if (h.startsWith("notice=")) { show("search"); openNotice(decodeURIComponent(h.slice(7))); return; }
  // 페이지 연결 익스텐션에서 넘어온 검색 조건: #q=<JSON>&n=<공고 cid>
  if (h.startsWith("q=")) {
    const p = new URLSearchParams(h);
    let q = null; try { q = JSON.parse(p.get("q")); } catch {}
    history.replaceState(null, "", "#search");
    show("search");
    // 클라우드: 익스텐션 설정의 개인 토큰을 함께 넘겨받아 이 웹 화면에도 저장(주소창의 # 뒤는 서버로 전송되지 않음)
    const ready = p.get("t") ? store.set({ token: p.get("t") }) : Promise.resolve();
    ready.then(() => {
      if (q) {
        fill(q); $("#judge").checked = false;   // 자동으로 Opus 판정을 돌리지 않음(필요하면 체크 후 다시 검색)
        run();
      }
      if (p.get("n")) openNotice(p.get("n"));
    });
    return;
  }
  show(h || "search");
}
function show(v) {
  $$("main > section").forEach((s) => s.classList.toggle("hidden", s.id !== "v-" + v));
  $$("nav a").forEach((a) => a.classList.toggle("on", a.dataset.v === v));
  ({ alerts: loadAlerts, saved: loadSaved, certs: loadCerts, fits: loadFits, market: loadMarket, status: loadStatus, settings: loadSettings })[v]?.();
}
window.addEventListener("hashchange", route);

// ---------------- 검색 ----------------
const split = (v) => v.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean);
function spec() {
  return {
    keywords: split($("#kw").value), keyword_mode: $("input[name=km]:checked").value,
    description: $("#desc").value.trim(), combine: $("input[name=cb]:checked").value,
    status: $$("input[name=st]:checked").map((x) => x.value),
    imminent_days: $("#imm").value ? Number($("#imm").value) : null,
    date_field: $("#dfield").value, date_from: $("#dfrom").value || null, date_to: $("#dto").value || null,
    budget_min: null, budget_max: null, org: $("#org").value.trim(),
    category: [], contract_method: "",
    sme_only: null, direct_production: null,
    license: $("#lic").value.trim(), region: $("#rg").value.trim(), exclude_keywords: split($("#exkw").value),
    work_type: $("#wt").value,
  };
}
function fill(s) {
  setTrack(null);
  $("#kw").value = (s.keywords || []).join(", "); $("#desc").value = s.description || "";
  $(`input[name=km][value=${s.keyword_mode || "any"}]`).checked = true;
  $(`input[name=cb][value=${s.combine || "or"}]`).checked = true;
  $$("input[name=st]").forEach((x) => (x.checked = (s.status || ["imminent", "open"]).includes(x.value)));
  $("#imm").value = s.imminent_days || ""; $("#dfield").value = s.date_field || "posted";
  $("#dfrom").value = s.date_from || ""; $("#dto").value = s.date_to || "";
  $("#org").value = s.org || ""; $("#wt").value = s.work_type || "";
  $("#lic").value = s.license || ""; $("#rg").value = s.region || ""; $("#exkw").value = (s.exclude_keywords || []).join(", ");
}

// ---------------- 집중 사업 분야(역량 카드의 tracks) ----------------
let track = null;         // 고른 분야 id
function setTrack(id) {
  track = id;
  $("#trackOnlyBox").classList.toggle("hidden", !id);
  $$("#tracks button").forEach((b) => { b.classList.toggle("on", b.dataset.track === id); b.setAttribute("aria-pressed", b.dataset.track === id); });
}
function drawTracks() {
  const ts = fitTracks();
  $("#trackRow").classList.toggle("hidden", !ts.length);
  $("#tracks").innerHTML = ts.map((t) => `<button type="button" data-track="${esc(t.id)}">${esc(t.name)}</button>`).join("");
  setTrack(ts.some((t) => t.id === track) ? track : null);
  $$("#tracks button").forEach((b) => b.onclick = () => {
    if (b.dataset.track === track) { setTrack(null); if (last) renderRows(false); return; }   // 다시 누르면 해제
    const t = ts.find((x) => x.id === b.dataset.track), s = spec();
    fill({ keywords: t.search, status: s.status, imminent_days: s.imminent_days, date_field: s.date_field, date_from: s.date_from, date_to: s.date_to });
    $("#judge").checked = false;   // 분야 버튼으로 유료 정밀 판정을 자동 실행하지 않음(필요하면 체크 후 찾기)
    setTrack(t.id);
    $("#trackOnly").checked = true;
    if (!$("#go").disabled) run();
  });
}
$("#trackOnly").onchange = () => last && renderRows(false);

async function run(e) {
  e?.preventDefault();
  const s = spec();
  if (!s.status.length) return status("마감 상태를 하나 이상 고르세요.");
  $("#go").disabled = true;
  if (track) s.max_results = 3000;   // 화면에서 분야로 거르므로 앞 200건에서 잘리지 않게
  const judge = $("#judge").checked && (s.keywords.length || s.description);
  status('<span class="spinner"></span> 검색 기간 중 아직 받지 않은 공고 수집 중…(처음 검색하는 기간은 몇 분 걸릴 수 있음)');
  try {
    const fr = await api("/api/refresh", { method: "POST", body: { spec: s } }).catch(() => null);
    status(`<span class="spinner"></span> 찾는 중…${fr && fr.read ? ` (새 공고 ${fr.read}건 첨부 읽음)` : ""}`);
    lastUpdate = fr?.last_update || lastUpdate;
    last = await api("/api/search", { method: "POST", body: { spec: { ...s, judge: false } } });
    renderRows(judge);
    if (judge && last.count && !last.llm_note) {
      last = await api("/api/search", { method: "POST", body: { spec: s, judge: true } });
      renderRows(false);
    }
  } catch (err) { status(`<span class="err">서버 연결 실패: ${esc(err.message)}</span>`); }
  finally { $("#go").disabled = false; }
}
function status(h) { $("#rstatus").innerHTML = h; }

function renderRows(pending) {
  const hide = $("#hideBad").checked;
  let list = last.results.filter((r) => !(hide && isWeak(r)));
  const nBad = last.results.length - list.length;
  const nAll = list.length;
  if (track) {
    if ($("#trackOnly").checked) list = list.filter((r) => inTrack(r, track));
    const rank = new Map(list.map((r) => [r, fitRank(r)]));
    list.sort((a, b) => rank.get(a) - rank.get(b));   // 같은 판정 안에서는 서버가 준 순서 유지
  }
  status(`${list.length < nAll ? `이 분야 ${list.length}건 / 전체 ` : ""}${last.count}건${nBad ? ` (관련 낮음·부적합 ${nBad}건 숨김)` : ""} · 기본 조건 통과 ${last.base_count.toLocaleString()}건 중` +
    (lastUpdate ? ` · ${lastUpdate.slice(5, 16)} 수집 기준` : "") +
    (pending && !last.llm_note ? ' · <span class="spinner"></span> 재순위·Opus 정밀 판정 중(1~3분)' : "") +
    (queryLine(last.query) ? `<div class="small muted">${esc(queryLine(last.query))}</div>` : "") +
    "");   // AI 단계 생략 안내(llm_note)는 화면에 표시하지 않음(2026-12-11 사용자 결정), 내부 판단에만 사용
  $("#rows").innerHTML = list.length ? list.map((r, i) => {
    const d = dday(r);
    return `<tr class="r" data-i="${last.results.indexOf(r)}">
      <td><div class="t">${esc(r.title)}</div><div class="why">${esc(reasonLine(r))}</div>${r.work_note ? `<div class="small" style="color:var(--warn,#b26b00)">${esc(r.work_note)}</div>` : ""}${trackLine(r)}
        <div class="small muted">${esc(r.org || "")}${r.demand_org && r.demand_org !== r.org ? ` · ${esc(r.demand_org)}` : ""}</div>
        <div class="small muted">${SOURCE_LABEL[r.source] || r.source} · ${esc(r.category || "")} · 공고 ${esc((r.posted_at || "").slice(0, 10))}${DOC_LABEL[r.doc_status] ? " · " + DOC_LABEL[r.doc_status] : ""}</div>
        <button type="button" class="ghost dbtn" data-detail="1">상세</button></td>
      <td class="num">${won(r.budget)}</td>
      <td><span class="badge ${d.cls}">${d.text}</span><div class="small muted">${esc((r.deadline_at || "").slice(5, 16))}</div></td>
      <td class="fit-col">${fitBadge(r) || '<a class="small" href="#settings">카드 등록</a>'}</td>
      <td>${r.verdict ? `<span class="badge v${r.verdict}">${r.verdict}</span>` : r.rerank != null ? `<span class="small muted">관련 ${Math.round(r.rerank)}</span>` : '<span class="muted small">—</span>'}</td></tr>`;
  }).join("") : `<tr><td colspan="5"><div class="empty">${list.length < nAll ? "제목이 이 분야인 공고가 없습니다. '이 분야만'을 끄면 첨부에만 나온 공고도 볼 수 있습니다." : "조건에 맞는 공고가 없습니다."}</div></td></tr>`;
  $$("#rows tr.r").forEach((tr) => tr.addEventListener("click", (e) => {
    const r = last.results[tr.dataset.i];
    if (e.target.closest("a")) return;                                     // '카드 등록' 링크
    if (e.target.closest("[data-detail]")) return openNotice(r.cid, r);   // '상세' 버튼: 기존 상세 창
    $$("#rows tr.r.sel").forEach((x) => x.classList.remove("sel")); tr.classList.add("sel");
    selectNotice(r);                                                       // 행 클릭: 특허 열만 바뀜
  }));
  if (patCid && !list.some((r) => r.cid === patCid)) patReset();
}
$("#hideBad").onchange = () => last && renderRows(false);
$("#f").addEventListener("submit", run);

$("#csv").onclick = () => {
  if (!last) return;
  const head = ["판정", "공고명", "공고기관", "수요기관", "예산", "마감", "남은일", "업무구분", "계약방법", "판정이유", "링크"];
  const rows = last.results.map((r) => [r.verdict || "", r.title, r.org, r.demand_org, r.budget ?? "", r.deadline_at, r.days_left?.toFixed(1) ?? "",
    r.category, r.contract_method, reasonLine(r), r.url]);
  const csv = "﻿" + [head, ...rows].map((r) => r.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: `g2b-radar_${Date.now()}.csv` });
  a.click();
};

// 조건 저장(새로 / 수정)
$("#saveBtn").onclick = () => { $("#saveRow").classList.remove("hidden"); if (!$("#saveName").value) $("#saveName").value = spec().keywords.slice(0, 3).join(", ") || spec().description.slice(0, 20); $("#saveName").focus(); };
$("#saveOk").onclick = async () => {
  const name = $("#saveName").value.trim(); if (!name) return;
  if (editingId) await api(`/api/searches/${editingId}`, { method: "PUT", body: { name, spec: spec(), alert: true, email: false } });
  else await api("/api/searches", { method: "POST", body: { name, spec: spec(), alert: true, email: false } });
  $("#saveRow").classList.add("hidden"); editingId = null; status(`'${esc(name)}' 저장됨 — 새 공고 알림이 켜졌습니다.`);
};

// ---------------- 공고 관련 특허정보 ----------------
let patCid = null, patItems = [];
const fmtApp = (n) => (n && n.length === 13 ? `${n.slice(0, 2)}-${n.slice(2, 6)}-${n.slice(6)}` : n || "");
const fmtDate = (d) => (d && d.length === 8 ? `${d.slice(0, 4)}.${d.slice(4, 6)}.${d.slice(6)}` : d || "");
// 특허 원문 링크: KIPRIS 상세 화면은 주소만으로 열리지 않아(검색 화면에서 넘겨받는 방식) Google Patents 로 연결
// 등록 특허: KR + 등록번호 앞 9자리 + B1, 공개 특허: KR + 공개번호(앞 '10' 제외) + A
const patentUrl = (p) => {
  const reg = (p.regno || "").replace(/\D/g, ""), op = (p.openno || "").replace(/\D/g, "");
  const id = reg.length >= 9 ? `KR${reg.slice(0, 9)}B1` : op.length === 13 ? `KR${op.slice(2)}A` : "";
  return id ? `https://patents.google.com/patent/${id}/ko` : "";
};
function patReset() { patCid = null; patItems = []; $("#patBody").className = "muted small"; $("#patBody").innerHTML = "공고를 선택하면 관련 특허정보 검색 가능"; }
async function selectNotice(r) {
  patCid = r.cid; patItems = [];
  const body = $("#patBody"); body.className = "";
  body.innerHTML = `<div class="pat-n">${esc(r.title)}</div><div class="muted small"><span class="spinner"></span></div>`;
  let d;
  try { d = await api("/api/patents/" + encodeURIComponent(r.cid)); } catch (err) { d = { state: "error", message: err.message }; }
  if (patCid !== r.cid) return;
  if (d.state === "done") return patRender(r, d);
  body.innerHTML = `<div class="pat-n">${esc(r.title)}</div><button type="button" class="primary" id="patGo">관련 특허정보 검색</button>`;
  $("#patGo").onclick = () => patSearch(r, false);
}
async function patSearch(r, force) {
  const body = $("#patBody");
  body.innerHTML = `<div class="pat-n">${esc(r.title)}</div><div class="muted small"><span class="spinner"></span> 관련 특허정보 검색 중…</div>`;
  let d;
  try { d = await api(`/api/patents/${encodeURIComponent(r.cid)}${force ? "?force=true" : ""}`, { method: "POST" }); }
  catch (err) { d = { state: "error", message: err.message }; }
  if (patCid !== r.cid) return;
  if (d.state === "error") {
    body.innerHTML = `<div class="pat-n">${esc(r.title)}</div><div class="err small">${esc(d.message || "검색 실패")}</div>
      <button type="button" class="ghost small" id="patGo" style="margin-top:8px">다시 시도</button>`;
    $("#patGo").onclick = () => patSearch(r, force);
    return;
  }
  patRender(r, d);
}
function coLine(p) {
  const cs = p.companies || [];
  if (!cs.length) return '<span class="muted">출원인 정보 없음</span>';
  return cs.map((c, j) => `<a data-co="${j}">${esc(c.name)}</a>`).join(", ");
}
function patDetail(p) {
  const reg = p.regno ? `등록 ${esc(fmtApp(p.regno))}${p.regdate ? ` (${esc(fmtDate(p.regdate))})` : ""}` : (p.openno ? `공개 ${esc(fmtApp(p.openno))}${p.opendate ? ` (${esc(fmtDate(p.opendate))})` : ""}` : "");
  return `<dl><dt>출원</dt><dd>${esc(fmtApp(p.appno))} (${esc(fmtDate(p.appdate))})</dd>
    ${p.status || reg ? `<dt>상태</dt><dd>${esc(p.status || "")}${reg ? ` · ${reg}` : ""}</dd>` : ""}
    <dt>출원인</dt><dd>${esc((p.applicant || "").split("|").join(", "))}</dd>
    <dt>IPC</dt><dd>${esc((p.ipc || "").split("|").join(", "))}</dd></dl>
    ${p.abstract ? `<div class="ab">${esc(p.abstract)}</div><a class="small" data-more="1">더보기</a> · ` : ""}
    ${patentUrl(p) ? `<a href="${patentUrl(p)}" target="_blank" rel="noopener">특허 원문 보기 ↗</a>` : '<span class="muted">원문 링크 없음(미공개)</span>'}`;
}
function coDetail(c) {
  const mine = patItems.filter((p) => (p.companies || []).some((x) => x.name === c.name));
  const ids = c.biz || c.corpno ? `<dt>사업자번호</dt><dd>${esc(c.biz || "—")}</dd><dt>법인번호</dt><dd>${esc(c.corpno || "—")}</dd>`
    : c.same_name ? `<dt>번호</dt><dd class="muted">같은 이름의 법인 ${c.same_name}곳 — 번호 확인 필요</dd>` : "";
  return `<dl><dt>기업</dt><dd><b>${esc(c.name)}</b></dd><dt>유형</dt><dd>${esc(c.type || "")}</dd>${ids}
    <dt>관련 특허</dt><dd>이 공고 결과 중 ${mine.length}건</dd></dl>
    <ul style="margin:0;padding-left:16px">${mine.map((p) => `<li>${esc(p.title)}</li>`).join("")}</ul>`;
}
function patRender(r, d) {
  patItems = d.items || [];
  const body = $("#patBody");
  const list = patItems.length ? patItems.map((p, i) => `<div class="pc" data-i="${i}">
      <span class="ty">${esc(p.ipc_label || "분류 없음")}</span>
      <div class="nm" data-open="1">${esc(p.title)}</div>
      <div class="co">${coLine(p)}</div>
      <div class="pd hidden"></div></div>`).join("")
    : `<div class="pc"><div class="muted">관련 특허정보를 찾지못함</div></div>`;
  body.innerHTML = `<div class="pat-n">${esc(r.title)}</div>${patItems.length ? `<div class="small muted" style="margin-top:6px">관련 특허 ${patItems.length}건</div>` : ""}${list}
    <div class="pat-foot"><span>${esc((d.searched_at || "").slice(0, 16))} 검색</span><a id="patRe" style="cursor:pointer">다시 검색</a></div>`;
  $("#patRe").onclick = () => patSearch(r, true);
  $$("#patBody .pc[data-i]").forEach((el) => el.addEventListener("click", (e) => {
    const p = patItems[el.dataset.i], pd = el.querySelector(".pd");
    if (e.target.closest("[data-more]")) { const ab = pd.querySelector(".ab"); ab.classList.toggle("full"); e.target.textContent = ab.classList.contains("full") ? "접기" : "더보기"; return; }
    if (e.target.closest("a[href]")) return;
    const co = e.target.closest("[data-co]");
    const want = co ? "co" + co.dataset.co : e.target.closest("[data-open]") ? "pat" : null;
    if (!want) return;
    if (!pd.classList.contains("hidden") && pd.dataset.v === want) { pd.classList.add("hidden"); return; }
    pd.dataset.v = want; pd.innerHTML = co ? coDetail(p.companies[co.dataset.co]) : patDetail(p); pd.classList.remove("hidden");
  }));
}

// ---------------- 공고 상세 ----------------
const snip = (s) => esc(s).replace(/«/g, "<mark>").replace(/»/g, "</mark>");
async function openNotice(cid, r = null) {
  const dr = $("#drawer");
  dr.classList.remove("hidden");
  dr.innerHTML = '<div class="empty"><span class="spinner"></span></div>';
  try {
    const n = await api("/api/notice/" + encodeURIComponent(cid));
    const f = n.facts; const d = dday(n);
    const ev = (r?.evidence || []).map((e) => `<div class="evi">${esc(e)}</div>`).join("");
    const kh = Object.entries(r?.keyword_hits || {}).map(([k, s]) => `<div class="evi"><b>${esc(k)}</b> · ${snip(s)}</div>`).join("");
    const li = (a) => (a && a.length ? a.map((x) => `<li>${esc(x)}</li>`).join("") : "<li class='muted'>없음</li>");
    dr.innerHTML = `
      <div class="row"><span class="fit"><span class="badge ${d.cls}">${d.text}</span> ${r?.verdict ? `<span class="badge v${r.verdict}">${r.verdict}</span>` : ""}</span>
        <span></span><button class="fit ghost" id="close">닫기 ✕</button></div>
      <h3>${esc(n.title)}</h3>
      <div class="muted small">${SOURCE_LABEL[n.source] || n.source} · ${esc(n.notice_no)}-${esc(n.notice_ord)} · ${esc(n.kind || "")}
        ${n.url ? ` · <a href="${esc(n.url)}" target="_blank">원문 공고 열기 ↗</a>` : ""}</div>
      ${r?.reason ? `<h2>판정 이유</h2><p>${esc(r.reason)}</p>${ev}` : ""}
      ${fitPanel(n)}
      ${kh ? `<h2>키워드가 나온 곳</h2>${kh}` : ""}
      <dl class="kv">
        <dt>공고기관</dt><dd>${esc(n.org || "")}</dd><dt>수요기관</dt><dd>${esc(n.demand_org || "")}</dd>
        <dt>예산</dt><dd>${won(n.budget)}${f?.budget_krw && f.budget_krw !== n.budget ? ` <span class="muted">(문서상 ${won(f.budget_krw)})</span>` : ""}</dd>
        <dt>공고일</dt><dd>${esc(n.posted_at || "")}</dd><dt>마감</dt><dd>${esc(n.deadline_at || "미상")}</dd>
        <dt>계약 방식</dt><dd>${esc(f?.contract_method || n.contract_method || "")}</dd>
        ${f ? `<dt>사업 기간</dt><dd>${esc(f.period)}</dd><dt>평가 방식</dt><dd>${esc(f.evaluation)}</dd>
        <dt>중소기업 제한</dt><dd>${f.sme_only == null ? "미확인" : f.sme_only ? "예" : "아니오"}</dd>
        <dt>직접생산확인</dt><dd>${f.direct_production == null ? "미확인" : f.direct_production ? "요구" : "없음"}</dd>
        <dt>지역 제한</dt><dd>${esc(f.region_limit || "없음/미확인")}</dd><dt>공동수급</dt><dd>${esc(f.joint_contract || "미확인")}</dd>` : ""}
      </dl>
      ${f ? `<h2>요약</h2><p>${esc(f.summary)}</p><h2>과업 범위</h2><p>${esc(f.task_scope)}</p>
        <h2>참가 자격</h2><ul>${li(f.eligibility)}</ul><h2>요구 면허·인증</h2><ul>${li(f.licenses)}</ul>
        <h2>기술 키워드</h2><div class="chips">${(f.tech_keywords || []).map((k) => `<span class="badge">${esc(k)}</span>`).join("")}</div>
        <h2>산출물</h2><ul>${li(f.deliverables)}</ul><h2>요구 인력</h2><ul>${li(f.personnel)}</ul>`
        : `<p class="muted">요소 추출 전입니다 (처리 상태: ${esc(n.doc_status)}).</p>`}
      <h2>첨부파일 (${n.attachments.length})</h2>
      <ul>${n.attachments.map((a) => `<li><a href="${esc(a.url)}" target="_blank">${esc(a.name || "파일 " + a.seq)}</a>
        <span class="muted small">${a.status === "ok" ? "" : esc(a.status)}</span></li>`).join("") || "<li class='muted'>없음</li>"}</ul>
      <h2>판독 결과</h2>
      <ul class="small">${n.docs.map((x) => `<li>${esc(x.name)} — ${esc(x.doctype)} · ${esc(x.kind)} · ${esc(x.status)} · ${x.chars.toLocaleString()}자</li>`).join("") || "<li class='muted'>없음</li>"}</ul>
      ${n.history.length > 1 ? `<h2>차수 이력</h2><ul class="small">${n.history.map((h) => `<li>${esc(h.notice_ord)} · ${esc(h.kind || "")} · ${esc(h.posted_at || "")}</li>`).join("")}</ul>` : ""}`;
    $("#close").onclick = () => { dr.classList.add("hidden"); if (location.hash.startsWith("#notice=")) history.replaceState(null, "", "#search"); };
  } catch (err) { dr.innerHTML = `<div class="err">불러오기 실패: ${esc(err.message)}</div>`; }
}
document.addEventListener("keydown", (e) => e.key === "Escape" && $("#drawer").classList.add("hidden"));

// ---------------- 알림 ----------------
async function loadAlerts() {
  const list = await api("/api/alerts?limit=300");
  $("#alertRows").innerHTML = list.length ? list.map((a) => `<tr class="r" data-cid="${esc(a.cid)}">
    <td><div class="t">${a.seen ? "" : "● "}${esc(a.title)}</div><div class="why">${esc(a.reason)}</div><div class="small muted">${esc(a.org || "")} · 알림 ${esc(a.created.slice(5, 16))}</div></td>
    <td>${esc(a.search_name)}</td><td class="num">${won(a.budget)}</td><td>${esc((a.deadline_at || "").slice(5, 16))}</td>
    <td><span class="badge v${a.verdict}">${esc(a.verdict)}</span></td></tr>`).join("")
    : `<tr><td colspan="5"><div class="empty">아직 알림이 없습니다.</div></td></tr>`;
  $$("#alertRows tr.r").forEach((tr) => tr.addEventListener("click", () => openNotice(tr.dataset.cid)));
}
$("#allSeen").onclick = async () => { await api("/api/alerts/seen", { method: "POST", body: [] }); loadAlerts(); side(); };

// ---------------- 저장한 조건 ----------------
async function loadSaved() {
  const [list, st] = await Promise.all([api("/api/searches"), api("/api/status")]);
  $("#times").textContent = st.alert_times.join(", ");
  $("#savedList").innerHTML = list.length ? list.map((s) => `<div class="saved-item" data-id="${s.id}">
      <div class="grow"><div class="t" style="font-weight:600">${esc(s.name)}</div>
        <div class="small muted">${esc([s.spec.keywords?.length ? "키워드: " + s.spec.keywords.join(", ") : "", s.spec.description ? "설명: " + s.spec.description : ""].filter(Boolean).join(" · "))}</div></div>
      <label class="chk"><input type="checkbox" data-k="alert" ${s.alert ? "checked" : ""}>알림</label>
      <label class="chk"><input type="checkbox" data-k="email" ${s.email ? "checked" : ""}>이메일</label>
      <button data-a="run">검색</button><button data-a="edit">수정</button><button class="ghost" data-a="del">삭제</button></div>`).join("")
    : `<div class="empty">저장한 조건이 없습니다. 공고 검색에서 '조건 저장'을 누르세요.</div>`;
  $$("#savedList .saved-item").forEach((el) => {
    const s = list.find((x) => x.id == el.dataset.id);
    el.querySelectorAll("input[data-k]").forEach((cb) => cb.onchange = async () => {
      s[cb.dataset.k] = cb.checked;
      await api(`/api/searches/${s.id}`, { method: "PUT", body: { name: s.name, spec: s.spec, alert: !!s.alert, email: !!s.email } });
    });
    el.querySelector("[data-a=run]").onclick = () => { fill(s.spec); location.hash = "search"; run(); };
    el.querySelector("[data-a=edit]").onclick = () => { fill(s.spec); editingId = s.id; $("#saveName").value = s.name; location.hash = "search"; $("#saveRow").classList.remove("hidden"); };
    el.querySelector("[data-a=del]").onclick = async () => { if (el.dataset.confirm) { await api(`/api/searches/${s.id}`, { method: "DELETE" }); loadSaved(); } else { el.dataset.confirm = 1; el.querySelector("[data-a=del]").textContent = "정말 삭제"; } };
  });
}

// ---------------- 참여 가능 공고 ----------------
// AI 단계는 모두 끔: 키워드 검색만 하므로 비용이 들지 않음
const searchFree = (keywords, status) => api("/api/search", { method: "POST", body: { judge: false, spec: { keywords, description: "", status, judge: false, understand: false, rerank: false, opus: false, max_results: 5000 } } });
let fitsRun = 0;
async function loadFits() {
  const ts = fitTracks(), body = $("#fitsBody"), run = ++fitsRun;
  if (!ts.length) { body.innerHTML = '<div class="card"><div class="empty">설정에서 회사 역량 카드를 등록하면 참여할 수 있는 공고를 모아 볼 수 있습니다. <a href="#settings">카드 등록</a></div></div>'; return; }
  body.innerHTML = '<div class="card"><div class="empty">공고를 판정하는 중입니다. 1분쯤 걸릴 수 있습니다.</div></div>';
  try {
    const { results } = await searchFree([...new Set(ts.flatMap((t) => t.search))], ["imminent", "open"]);
    if (run !== fitsRun) return;
    body.innerHTML = fitsView(results);
    const by = new Map(results.map((r) => [r.cid, r]));
    $$("#fitsBody .ft-item").forEach((el) => {
      el.onclick = () => openNotice(el.dataset.cid, by.get(el.dataset.cid));
      el.onkeydown = (e) => e.key === "Enter" && el.onclick();
    });
  } catch (e) { if (run === fitsRun) body.innerHTML = `<div class="card"><div class="empty">공고를 불러오지 못했습니다: ${esc(e.message)}</div></div>`; }
}

// ---------------- 시장 리포트 ----------------
let mkTrack = "", mkRun = 0;
async function loadMarket(id = mkTrack) {
  const ts = fitTracks(), body = $("#marketBody");
  mkTrack = typeof id === "string" && ts.some((t) => t.id === id) ? id : ts[0]?.id || "";
  $("#marketTabs").innerHTML = ts.map((t) => `<button type="button" data-mk="${esc(t.id)}" class="${t.id === mkTrack ? "on" : ""}">${esc(t.name)}</button>`).join("");
  $$("#marketTabs button").forEach((b) => b.onclick = () => loadMarket(b.dataset.mk));
  if (!mkTrack) { body.innerHTML = '<div class="card"><div class="empty">설정에서 회사 역량 카드를 등록하면 사업 분야별 시장 리포트를 볼 수 있습니다. <a href="#settings">카드 등록</a></div></div>'; return; }
  const run = ++mkRun, t = ts.find((x) => x.id === mkTrack);
  body.innerHTML = '<div class="card"><div class="empty">공고를 모으는 중입니다. 30초쯤 걸릴 수 있습니다.</div></div>';
  try {
    const d = await searchFree(t.search, ["closed", "imminent", "open"]);
    if (run !== mkRun) return;   // 그사이 다른 분야를 눌렀으면 버림
    body.innerHTML = marketView(d.results, t.id);
    const c = $("#mkCopy");
    if (c) c.onclick = async () => { await navigator.clipboard.writeText($$(".mk-lines li").map((x) => x.textContent).join("\n")); c.textContent = "복사됨"; };
  } catch (e) { if (run === mkRun) body.innerHTML = `<div class="card"><div class="empty">리포트를 만들지 못했습니다: ${esc(e.message)}</div></div>`; }
}

// ---------------- 인증 준비 ----------------
let certTab = "";
function loadCerts() {
  $("#certBody").innerHTML = certView(certTab, last?.results);
  $$("#certBody [data-cert-tab]").forEach((b) => b.onclick = () => { certTab = b.dataset.certTab; loadCerts(); });
}

// ---------------- 수집 상태 ----------------
async function loadStatus() {
  const st = await api("/api/status");
  const ds = st.queue || st.doc_status;  // 마감 전 공고 기준
  $("#stats").innerHTML = [
    ["수집한 공고(전체)", st.total], ["마감 전 공고", st.open], ["분석 완료(요소 추출까지)", ds.done || 0],
    ["의미 검색 가능(요소 추출 대기)", ds.indexed || 0], ["키워드 검색 가능(임베딩 대기)", ds.extracted || 0],
    ["문서 처리 대기", (ds.pending || 0) + (ds.fetched || 0)], ["오류", ds.error || 0],
  ].map(([k, v]) => `<div class="card stat"><span class="muted small">${k}</span><b>${Number(v).toLocaleString()}</b></div>`).join("");
  const opName = (k) => ({ getBidPblancListInfoFrgcptPPSSrch02: "나라장터 외자", getBidPblancListInfoAtchFileInfo02: "공고 첨부 전체(현장설명서 등)", ...Object.fromEntries(Object.entries({ getBidPblancListInfoServcPPSSrch: "나라장터 용역", getBidPblancListInfoThngPPSSrch: "나라장터 물품", getBidPblancListInfoCnstwkPPSSrch: "나라장터 공사",
    getBidPblancListInfoEtcPPSSrch: "나라장터 기타", getPrvtBidPblancListInfoServcPPSSrch: "누리장터 용역", getPrvtBidPblancListInfoThngPPSSrch: "누리장터 물품",
    getPrvtBidPblancListInfoCnstwkPPSSrch: "누리장터 공사", getPrvtBidPblancListInfoEtcPPSSrch: "누리장터 기타", getBidPblancListInfoEorderAtchFileInfo: "e발주 첨부(제안요청서)" }).flatMap(([a, b]) => [[a, b], [a + "02", b]])) }[k] || k);
  const ops = Object.entries(st.ops).map(([k, v]) => `<div class="op"><span>${opName(k)}</span><span class="${v.ok ? "ok" : "no"}">${v.ok ? `정상 · ${v.items ?? 0}건` : esc(v.error)}</span></div>`);
  const sites = Object.entries(st.sites || {}).map(([k, v]) => `<div class="op"><span>${SOURCE_LABEL[k] || k}</span><span class="${v.ok ? "ok" : "no"}">${v.ok ? `정상 · ${v.items ?? 0}건` : esc(v.error)}</span></div>`);
  $("#ops").innerHTML = [...ops, ...sites].join("") || '<div class="empty">아직 수집 기록이 없습니다.</div>';
  $("#recon").innerHTML = st.reconcile.map((r) => `<div class="op"><span>${esc(r.day)} · ${esc(r.source)}</span><span class="small">${esc(r.note || "")} · 확인 ${r.api_count ?? "-"} / 보완 ${JSON.parse(r.missing_in_api || "[]").length + JSON.parse(r.missing_in_web || "[]").length}</span></div>`).join("") || '<div class="empty">대조 점검 기록이 없습니다.</div>';
  const wh = st.webhook || { inbox: {}, since_start: {} }, ws = wh.since_start;
  $("#webhook").innerHTML = `<div class="op"><span>수신함</span><span class="small">대기 ${wh.inbox.queued || 0} · 처리 ${wh.inbox.done || 0} · 실패 ${wh.inbox.failed || 0} (최근 24시간)</span></div>` +
    `<div class="op"><span>서버 시작 이후</span><span class="small">받음 ${ws.accepted || 0} · 중복 ${ws.duplicate || 0} · 서명 거부 ${ws.rejected_signature || 0} · 형식 거부 ${ws.rejected_payload || 0}</span></div>`;
  // 서버 관리 기능은 서버 PC에서만(팀 토큰 사용자는 검색 서비스만)
  $("#runCollect").hidden = $("#runRecon").hidden = !st.admin;
  $("#runs").innerHTML = st.runs.map((r) => `<div class="op"><span>${esc(r.kind)} · ${esc(r.started)}</span><span class="${r.ok ? "ok" : "no"} small">${r.ok ? "완료" : "실패"} ${esc((r.detail || "").slice(0, 120))}</span></div>`).join("");
}
$("#runCollect").onclick = async () => { await api("/api/run/collect", { method: "POST" }); setTimeout(loadStatus, 3000); };
$("#runRecon").onclick = async () => { await api("/api/run/reconcile", { method: "POST" }); setTimeout(loadStatus, 5000); };

// ---------------- 설정 ----------------
function showCard(msg = "") {
  const name = fitCompany();
  $("#fitName").textContent = name ? `${name} 카드 사용 중` : "등록된 카드 없음";
  $("#fitClear").hidden = !name;
  $("#fitMsg").textContent = msg;
  drawTracks();
  if (last) renderRows(false);   // 이미 나온 검색 결과의 배지도 새 카드로 다시 그림
}
$("#fitPick").onclick = () => $("#fitFile").click();
$("#fitFile").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";           // 같은 파일을 고친 뒤 다시 골라도 동작하게
  if (!file) return;
  try { await saveFitCard(await file.text()); showCard("저장했습니다."); }
  catch (err) { showCard(`카드를 읽지 못했습니다: ${err.message}`); }
};
$("#fitClear").onclick = async () => { await clearFitCard(); showCard("카드를 지웠습니다."); };

let ADMIN = false;
async function loadSettings() {
  showCard();
  const st = await api("/api/status").catch(() => null);
  const c = await getConf();
  $("#server").value = c.server; $("#token").value = c.token; $("#apiKey").value = c.apiKey; $("#secret").value = c.secret;
  if (st) { $("#t1").value = st.alert_times[0] || ""; $("#t2").value = st.alert_times[1] || ""; $("#immSet").value = st.imminent_days; }
  ADMIN = !!(st && st.admin);
  for (const id of ["t1", "t2", "immSet", "emailOn", "emailTo"]) $("#" + id).disabled = !ADMIN;
}
$("#saveSet").onclick = async () => {
  const srv = $("#server").value.trim() || DEFAULTS.server;
  // 익스텐션은 기본으로 이 PC(127.0.0.1)에만 접속 권한이 있다. 다른 서버 주소는 저장할 때 접속 권한을 요청한다.
  if (typeof chrome !== "undefined" && chrome.permissions && !/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(srv)) {
    try {
      const origin = new URL(srv).origin + "/*";
      if (!(await chrome.permissions.contains({ origins: [origin] })) && !(await chrome.permissions.request({ origins: [origin] }))) {
        $("#setMsg").textContent = "서버 접속 권한을 허용해야 저장됩니다."; return;
      }
    } catch { $("#setMsg").textContent = "서버 주소 형식이 올바르지 않습니다."; return; }
  }
  await store.set({ server: srv, token: $("#token").value.trim(), apiKey: $("#apiKey").value.trim(), secret: $("#secret").value.trim() });
  side();
  if (!ADMIN) { $("#setMsg").textContent = "저장했습니다. (알림 시각 등 서버 설정은 서버 관리자만 바꿀 수 있습니다)"; return; }
  try {
    await api("/api/prefs", { method: "PUT", body: { alert_times: [$("#t1").value, $("#t2").value].filter(Boolean),
      imminent_days: Number($("#immSet").value) || null, email: $("#emailOn").checked, email_to: $("#emailTo").value.trim() || null } });
    $("#setMsg").textContent = "저장했습니다.";
  } catch (e) { $("#setMsg").textContent = "서버 저장 실패: " + e.message; }
};

async function side() {
  try {
    const st = await api("/api/status");
    const { apiKey } = await getConf();
    const keyOk = /^sk-ant-[A-Za-z0-9_\-]{20,}$/.test(apiKey || "");   // Claude API 키 형식일 때만 On
    $("#sideStatus").innerHTML = `마감 전 공고 ${st.open.toLocaleString()}건<br>분석 완료 ${(st.doc_status.done || 0).toLocaleString()}건<br>${st.busy.length ? "● 처리 중" : "대기"}` +
      `<div class="ai-lamp ${keyOk ? "on" : ""}" title="${apiKey && !keyOk ? "설정의 Claude API 키 형식이 올바르지 않음" : ""}"><i></i>Claude API ${keyOk ? "On" : "Off"}</div>`;
    $("#navAlert").textContent = st.unseen_alerts; $("#navAlert").classList.toggle("hidden", !st.unseen_alerts);
    if (!$("#imm").value) $("#imm").placeholder = st.imminent_days;
  } catch { $("#sideStatus").innerHTML = '<span class="err">로컬 서버 연결 안 됨</span>'; }
}
side(); setInterval(side, 60000);
await initFit();
drawTracks();
route();
