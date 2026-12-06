// 사이드 패널
//  - 첫 화면(설정): ① Claude API 키 ② 서버 주소 ③ 토큰. 키를 비우면 DEMO(서버·API 없이 저장된 예시 결과)
//  - live: 백그라운드가 읽어 둔 페이지 본문 → 서버 /api/page_brief(X-Anthropic-Key) → 3가지 측면 요약 + 측면별 공고
//          공고·측면을 누르면 B2G Radar 대시보드(서버 웹 화면)가 같은 조건으로 열린다.
//  - demo: 같은 화면을 DEMO 고정 데이터로 표시, 누르면 DEMO 페이지(demo.html)가 열린다.
import { conf, save, CLOUD_SERVER, LOCAL_SERVER } from "./config.js";
import { DEMO } from "./demo_data.js";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const won = (n) => (n == null ? "" : n >= 1e8 ? (n / 1e8).toFixed(1).replace(/\.0$/, "") + "억원" : n >= 1e4 ? Math.round(n / 1e4).toLocaleString() + "만원" : n.toLocaleString() + "원");
const trimSlash = (u) => (u || "").trim().replace(/\/+$/, "");
let busyKey = null;
let current = null;   // 지금 패널에 보이는 분석 결과(헤더의 'B2G Radar 열기'에 사용)
let mode = "live";

function dday(r) {
  if (mode === "demo") return [`마감 ${(r.deadline_at || "미상").slice(5, 16)}`, r.deadline_status === "closed" ? "closed" : ""];
  if (r.deadline_status === "closed") return ["마감", "closed"];
  if (r.days_left == null) return ["마감일 미상", ""];
  const d = Math.floor(r.days_left);
  return [d <= 0 ? `오늘 마감 ${(r.deadline_at || "").slice(11, 16)}` : `D-${d}`, r.deadline_status];
}

// ---------------- 첫 화면(설정) ----------------
async function ping(server, token) {
  const res = await fetch(trimSlash(server) + "/api/ping", { headers: { "X-Radar-Token": token || "local" } });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

async function showSetup() {
  const c = await conf();
  $("#apiKey").value = c.apiKey; $("#server").value = c.server; $("#token").value = c.token;
  $("#ping").textContent = ""; $("#startNote").textContent = "";
  $("#setup").classList.remove("hidden"); $("#main").classList.add("hidden");
  $("#apiKey").focus();
}

$("#showKey").onclick = () => { const k = $("#apiKey"); k.type = k.type === "password" ? "text" : "password"; $("#showKey").textContent = k.type === "password" ? "보기" : "숨기기"; };
document.querySelectorAll(".pick button").forEach((b) => (b.onclick = () => {
  $("#server").value = b.dataset.s === "cloud" ? CLOUD_SERVER : LOCAL_SERVER;
  if (b.dataset.s === "local" && !$("#token").value) $("#token").value = "local";
}));
$("#test").onclick = async () => {
  $("#ping").innerHTML = '<span class="spinner"></span> 확인 중…';
  try {
    const r = await ping($("#server").value, $("#token").value.trim());
    $("#ping").innerHTML = `<span class="okc">연결됨.</span> ${r.server_llm ? "이 서버는 API 키 없이도 요약할 수 있습니다(서버 관리자 설정)." : "이 서버에서 요약하려면 API 키가 필요합니다."}`;
  } catch (e) {
    $("#ping").innerHTML = `<span class="noc">연결 실패: ${esc(/fetch/i.test(e.message) ? "서버에 닿지 않습니다(주소·서버 상태 확인)" : e.message)}</span>`;
  }
};

$("#start").onclick = async () => {
  const apiKey = $("#apiKey").value.trim(), server = trimSlash($("#server").value) || LOCAL_SERVER, token = $("#token").value.trim() || "local";
  if (apiKey && !apiKey.startsWith("sk-ant-")) { $("#startNote").innerHTML = '<span class="noc">API 키 형식이 아닙니다(sk-ant- 로 시작).</span>'; return; }
  let m = apiKey ? "live" : "demo";
  if (!apiKey) {   // 키가 없으면 DEMO. 단, 서버가 자체 요약을 허용하면(내 PC 관리자) 키 없이 실제 사용
    try { if ((await ping(server, token)).server_llm) m = "live"; } catch {}
  }
  await save({ apiKey, server, token, mode: m, setupDone: true });
  if (m === "demo") openDemo("");
  await showMain();
};
$("#demo").onclick = async () => {
  await save({ mode: "demo", setupDone: true, apiKey: $("#apiKey").value.trim(), server: trimSlash($("#server").value) || LOCAL_SERVER, token: $("#token").value.trim() || "local" });
  openDemo("");
  await showMain();
};

// ---------------- 결과 화면 ----------------
function openDemo(h) { chrome.tabs.create({ url: chrome.runtime.getURL("demo.html") + (h ? "#" + h : "") }); }

async function openRadar(spec, cid, aspectIdx) {
  if (mode === "demo") return openDemo(cid ? "n=" + encodeURIComponent(cid) : aspectIdx != null ? "a=" + aspectIdx : "");
  const { server, token } = await conf();
  let h = "";
  if (spec) h = "#q=" + encodeURIComponent(JSON.stringify(spec)) + (cid ? "&n=" + encodeURIComponent(cid) : "") + (token && token !== "local" ? "&t=" + encodeURIComponent(token) : "");
  chrome.tabs.create({ url: `${server}/app/dashboard.html${h}` });
}

// 페이지 전체 조건: 세 측면의 검색어를 모두 쓰고(하나라도 일치), 설명은 한 줄 요약
function pageSpec(d) {
  const kws = [...new Set(d.aspects.flatMap((a) => a.keywords))];
  return { keywords: kws, description: d.page_summary, combine: "or", keyword_mode: "any", status: ["imminent", "open"] };
}

function render(data) {
  current = data;
  const out = $("#out");
  out.innerHTML = (mode === "demo" ? '<div class="demo-note">DEMO · 보고 있는 페이지와 관계없이 예시 기사의 저장된 결과입니다. 실제 분석은 [설정]에서 API 키를 넣어 주세요.</div>' : "")
    + `<div class="card lead"><b>한 줄 요약</b>${data.used_selection ? ' <span class="badge">선택한 부분</span>' : ""}<div class="sum">${esc(data.page_summary)}</div></div>`;
  data.aspects.forEach((a, i) => {
    const el = document.createElement("div");
    el.className = "card asp";
    const rows = (a.results || []).map((r, j) => {
      const [dt, cls] = dday(r);
      return `<div class="result" data-j="${j}"><div class="t">${esc(r.title)}</div>
        <div class="m"><span class="badge ${cls}">${esc(dt)}</span><span>${esc(r.demand_org || r.org || "")}</span>${r.budget ? `<span>${won(r.budget)}</span>` : ""}</div>
        ${r.hits?.length ? `<div class="why">일치: ${esc(r.hits.join(", "))}</div>` : ""}</div>`;
    }).join("");
    el.innerHTML = `<div class="hd"><h2><span>${i + 1}. ${esc(a.name)}</span><span class="badge">${(a.count ?? 0) >= 100 ? "100건+" : (a.count ?? 0) + "건"}</span></h2>
        <div class="sum">${esc(a.summary)}</div>
        <div class="kw">${a.keywords.map((k) => `<span>${esc(k)}</span>`).join("")}</div></div>
      ${a.error ? `<div class="err">검색 실패: ${esc(a.error)}</div>` : rows || '<div class="empty small">진행 중 공고 중 관련 공고 없음</div>'}
      <a class="more">${mode === "demo" ? "DEMO: 이 측면 공고 모두 보기 →" : "B2G Radar에서 이 측면 더 자세히 검색 →"}</a>`;
    el.querySelectorAll(".result").forEach((row) => (row.onclick = () => openRadar(a.spec, a.results[row.dataset.j].cid)));
    el.querySelector(".more").onclick = () => openRadar(a.spec, null, i);
    out.appendChild(el);
  });
  const foot = document.createElement("div");
  foot.className = "small muted";
  foot.style.padding = "0 4px";
  foot.textContent = mode === "demo" ? `DEMO 데이터 기준일 ${DEMO.generated_at}.`
    : `${data.cached ? "이전 요약 재사용 · " : ""}진행 중(마감 전) 공고 대상 1차 검색 결과 상위 8건. 정밀 판정은 레이더에서.`;
  out.appendChild(foot);
}

async function analyze(page) {
  if (mode === "demo") return;
  $("#page").textContent = page.title || page.url;
  $("#page").title = page.url;
  if (page.error) { $("#out").innerHTML = `<div class="err">${esc(page.error)}</div>`; return; }
  const key = page.at;
  const { result } = await chrome.storage.session.get("result");
  if (!page.force && result?.at === key) return render(result.data);
  if (busyKey === key) return;
  busyKey = key;
  current = null;   // 새 분석 중에는 이전 페이지 조건으로 열지 않음
  $("#out").innerHTML = '<div class="empty"><span class="spinner"></span> 페이지를 3가지 측면으로 요약하고 관련 공고를 찾는 중…<br><span class="small">보통 20~60초</span></div>';
  $("#again").disabled = true;
  try {
    const { server, token, apiKey } = await conf();
    const headers = { "Content-Type": "application/json", "X-Radar-Token": token };
    if (apiKey) headers["X-Anthropic-Key"] = apiKey;
    const res = await fetch(server + "/api/page_brief", {
      method: "POST", headers,
      body: JSON.stringify({ url: page.url, title: page.title, text: page.text, selection: page.selection, force: !!page.force }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || res.status);
    await chrome.storage.session.set({ result: { at: key, data: body } });
    if (busyKey === key) render(body);
  } catch (e) {
    const msg = String(e.message || e);
    $("#out").innerHTML = `<div class="err">${esc(/fetch/i.test(msg) ? "B2G Radar 서버에 연결할 수 없습니다. [설정]에서 서버 주소를 확인해 주세요." : msg)}</div>`;
  } finally {
    if (busyKey === key) busyKey = null;
    $("#again").disabled = false;
  }
}

async function showMain() {
  const c = await conf();
  mode = c.mode === "demo" ? "demo" : "live";
  $("#setup").classList.add("hidden"); $("#main").classList.remove("hidden");
  $("#modeBadge").textContent = mode === "demo" ? "DEMO" : c.apiKey ? "내 API 키" : "서버 요약";
  $("#modeBadge").className = "badge" + (mode === "demo" ? " demo" : "");
  $("#again").classList.toggle("hidden", mode === "demo");
  if (mode === "demo") {
    $("#page").textContent = DEMO.page.title;
    render(DEMO.brief);
    return;
  }
  current = null;
  $("#out").innerHTML = '<div class="empty">웹 페이지에서 툴바 아이콘을 눌러 주세요.<br><span class="small">페이지 일부를 드래그해 선택한 뒤 누르면 그 부분만 요약합니다.</span></div>';
  const { page } = await chrome.storage.session.get("page");
  if (page) analyze(page);
}

$("#gear").onclick = showSetup;
$("#again").onclick = async () => {
  const r = await chrome.runtime.sendMessage({ type: "recapture", force: true });
  if (r?.error) $("#out").innerHTML = `<div class="err">${esc(r.error)}</div>`;
};
$("#radar").onclick = () => (mode === "demo" ? openDemo("") : openRadar(current ? pageSpec(current) : null));

chrome.storage.session.onChanged.addListener((ch) => ch.page?.newValue && !$("#main").classList.contains("hidden") && analyze(ch.page.newValue));
// 처음 열 때: 이 PC의 레이더 서버가 키 없이 요약을 허용하면(관리자 본인 PC) 설정 화면 없이 바로 실제 분석으로 시작
async function boot() {
  const c = await conf();
  if (!c.setupDone || c.mode === "demo") {
    try {
      const r = await ping(c.server || LOCAL_SERVER, c.token || "local");
      if (r.server_llm) { await save({ server: trimSlash(c.server || LOCAL_SERVER), token: c.token || "local", mode: "live", setupDone: true }); return showMain(); }
    } catch {}
    if (!c.setupDone) return showSetup();
  }
  showMain();
}
boot();
