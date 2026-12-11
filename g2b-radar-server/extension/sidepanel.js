import { api, won, dday, esc, reasonLine, isWeak, queryLine, SOURCE_LABEL } from "./api.js";
import { initFit, fitBadge } from "./fit_ui.js";

const $ = (s) => document.querySelector(s);
const dash = (hash = "") => (globalThis.chrome?.tabs
  ? chrome.tabs.create({ url: chrome.runtime.getURL("dashboard.html") + hash })
  : window.open("dashboard.html" + hash, "_blank"));

// 탭 전환
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  for (const t of ["search", "alerts", "saved"]) $(`#tab-${t}`).classList.toggle("hidden", b.dataset.tab !== t);
  if (b.dataset.tab === "alerts") loadAlerts();
  if (b.dataset.tab === "saved") loadSaved();
}));
$("#openDash").onclick = () => dash();
$("#manage").onclick = () => dash("#saved");

function spec() {
  const split = (v) => v.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean);
  const man = (v) => (v ? Number(v) * 1e4 : null);
  return {
    keywords: split($("#kw").value), description: $("#desc").value.trim(),
    status: [...document.querySelectorAll("input[name=st]:checked")].map((x) => x.value),
    budget_min: man($("#bmin").value), budget_max: man($("#bmax").value),
    org: $("#org").value.trim(), exclude_keywords: split($("#exkw").value),
  };
}

function row(r) {
  const d = dday(r);
  const v = r.verdict ? `<span class="badge v${r.verdict}">${r.verdict}</span>` : r.rerank != null ? `<span class="small muted">관련 ${Math.round(r.rerank)}</span>` : "";
  return `<div class="result" data-cid="${esc(r.cid)}">
    <div class="t">${esc(r.title)}</div>
    <div class="m"><span class="badge ${d.cls}">${d.text}</span>${v}${fitBadge(r)}
      <span>${esc(r.org || "")}</span><span>${won(r.budget)}</span><span>${SOURCE_LABEL[r.source] || r.source}</span></div>
    <div class="why">${esc(reasonLine(r))}</div></div>`;
}

function bindRows(el) {
  el.querySelectorAll(".result").forEach((x) => x.addEventListener("click", () => dash("#notice=" + encodeURIComponent(x.dataset.cid))));
}

async function run(e) {
  e?.preventDefault();
  const s = spec();
  if (!s.keywords.length && !s.description) { $("#sstatus").textContent = "키워드나 설명을 입력하세요."; return; }
  if (!s.status.length) { $("#sstatus").textContent = "마감 상태를 하나 이상 고르세요."; return; }
  $("#go").disabled = true;
  await initFit();   // 대시보드에서 카드를 바꿨을 수 있으므로 검색할 때마다 다시 읽음
  const judge = $("#judge").checked;
  $("#sstatus").innerHTML = `<span><span class="spinner"></span> ${judge ? "후보를 찾고 Opus로 정밀 판정하는 중… (1~3분)" : "찾는 중…"}</span>`;
  $("#results").innerHTML = "";
  try {
    $("#sstatus").innerHTML = '<span><span class="spinner"></span> 검색 기간 중 아직 받지 않은 공고 수집 중…</span>';
    await api("/api/refresh", { method: "POST", body: { spec: s } }).catch(() => null);
    // 1차 결과를 먼저 보여 주고, 판정 결과로 갱신
    const quick = await api("/api/search", { method: "POST", body: { spec: { ...s, judge: false } } });
    render(quick, judge);
    if (judge && quick.count && !quick.llm_note) {
      const full = await api("/api/search", { method: "POST", body: { spec: s, judge: true } });
      render(full, false);
    }
  } catch (err) {
    $("#sstatus").innerHTML = `<span class="err">서버 연결 실패: ${esc(err.message)} — 로컬 서버가 켜져 있는지 확인하세요.</span>`;
  } finally { $("#go").disabled = false; }
}

function render(res, pending) {
  const list = res.results.filter((r) => !isWeak(r));   // 부적합·관련 낮음은 사이드 패널에서 숨김(대시보드에서 볼 수 있음)
  const hidden = res.results.length - list.length;
  const ql = queryLine(res.query);
  $("#sstatus").innerHTML = `<span>${list.length}건${hidden ? ` (관련 낮음 ${hidden}건 숨김)` : ""}${pending ? ' · <span class="spinner"></span> 재순위·정밀 판정 중' : ""}</span><span>${res.generated_at.slice(11, 16)} 기준</span>` +
    (ql ? `<div class="small muted" style="width:100%">${esc(ql)}</div>` : "");
  $("#results").innerHTML = list.length ? list.map(row).join("") : `<div class="empty">조건에 맞는 공고가 없습니다.</div>`;
  bindRows($("#results"));
  globalThis.chrome?.storage?.session?.set({ lastSpec: spec() });
}

$("#f").addEventListener("submit", run);
$("#save").onclick = () => {
  const s = spec();
  if (!s.keywords.length && !s.description) { $("#sstatus").textContent = "저장할 키워드나 설명을 입력하세요."; return; }
  $("#saveName").value = s.keywords.slice(0, 3).join(", ") || s.description.slice(0, 20);
  $("#saveRow").classList.remove("hidden"); $("#saveName").focus();
};
$("#saveOk").onclick = async () => {
  const name = $("#saveName").value.trim();
  if (!name) return;
  await api("/api/searches", { method: "POST", body: { name, spec: spec(), alert: true, email: false } });
  $("#saveRow").classList.add("hidden");
  $("#sstatus").textContent = `'${name}' 저장됨 — 새 공고가 올라오면 정해진 시각에 알려 드립니다.`;
};

async function loadAlerts() {
  const list = await api("/api/alerts?limit=100");
  $("#alerts").innerHTML = list.length ? list.map((a) => `<div class="result" data-cid="${esc(a.cid)}">
      <div class="t">${a.seen ? "" : "● "}${esc(a.title)}</div>
      <div class="m"><span class="badge v${a.verdict}">${esc(a.verdict)}</span><span>${esc(a.search_name)}</span>
        <span>${esc(a.org || "")}</span><span>${won(a.budget)}</span><span>${a.deadline_at ? "마감 " + a.deadline_at.slice(5, 16) : ""}</span></div>
      <div class="why">${esc(a.reason)}</div></div>`).join("")
    : `<div class="empty">아직 알림이 없습니다. 검색 조건을 저장하면 새 공고를 알려 드립니다.</div>`;
  bindRows($("#alerts"));
}
$("#markSeen").onclick = async () => { await api("/api/alerts/seen", { method: "POST", body: [] }); loadAlerts(); refreshCount(); };

async function loadSaved() {
  const list = await api("/api/searches");
  $("#saved").innerHTML = list.length ? list.map((s) => `<div class="result" data-id="${s.id}">
      <div class="t">${esc(s.name)} ${s.alert ? '<span class="badge open">알림</span>' : ""}</div>
      <div class="m">${esc([s.spec.keywords?.join(", "), s.spec.description].filter(Boolean).join(" · "))}</div></div>`).join("")
    : `<div class="empty">저장한 조건이 없습니다.</div>`;
  $("#saved").querySelectorAll(".result").forEach((x) => x.addEventListener("click", () => {
    const s = list.find((y) => y.id == x.dataset.id).spec;
    $("#kw").value = (s.keywords || []).join(", "); $("#desc").value = s.description || "";
    document.querySelector('.tabs button[data-tab="search"]').click(); run();
  }));
}

async function refreshCount() {
  try {
    const st = await api("/api/status");
    const n = st.unseen_alerts;
    $("#alertCount").textContent = n; $("#alertCount").classList.toggle("hidden", !n);
    $("#immHint").textContent = `(임박 = ${st.imminent_days}일 이내)`;
    if (!$("#results").innerHTML) $("#sstatus").innerHTML = `<span>마감 전 공고 ${st.open.toLocaleString()}건 수집됨</span><span>${st.busy.length ? "처리 중…" : ""}</span>`;
  } catch { $("#sstatus").innerHTML = `<span class="err">서버에 연결할 수 없습니다(교내 Wi-Fi 또는 VPN 접속, 서버 주소·토큰 확인).</span>`; }
}
refreshCount();
