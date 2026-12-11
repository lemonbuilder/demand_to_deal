// B2G Radar 기업 연결 — 사이드 패널
// 페이지 → /api/company/analyze(유형 판단·추출) → 제안 승인(카드에 덧붙임) / 관련 공고 찾기(+ Fit Check)
// 카드·키·관심 프로필은 chrome.storage.local(이 브라우저)에만 저장한다.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const trim = (s) => (s || "").replace(/\/+$/, "");
const DEF = { server: "http://127.0.0.1:18765", token: "local", apiKey: "", card: "", cardName: "", domain: "", typeByHost: {}, profile: null };
const W = { A: 1.0, B: 0.8, C: 0.6, D: 0.5, E: 0.3 };       // 관심 프로필 무게(자료 유형별)
const V = { "Go": ["go", "가능"], "Go(등록 후)": ["go", "등록 후 가능"], "조건부 Go(컨소시엄)": ["cond", "조건부"],
  "조건부 Go(등록 후·컨소시엄)": ["cond", "조건부"], "No-Go": ["no", "불가"], "검토 필요": ["rev", "검토 필요"] };

const conf = async () => ({ ...DEF, ...(await chrome.storage.local.get(Object.keys(DEF))) });
const save = (o) => chrome.storage.local.set(o);

async function api(path, body) {
  const c = await conf();
  const res = await fetch(trim(c.server) + path, {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", "X-Radar-Token": c.token || "local", ...(c.apiKey ? { "X-Anthropic-Key": c.apiKey } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 404) throw new Error(`이 서버(${trim(c.server)})에는 기업 연결 기능이 없습니다. 예전 버전 서버일 수 있으니 [설정]에서 서버 주소를 확인해 주세요(관리자 PC: http://127.0.0.1:18765).`);
  if (!res.ok) { let m = res.status + ""; try { m = (await res.json()).detail || m; } catch {} throw new Error(m); }
  return res.json();
}

function cardCompany(card) {
  const m = /\[company\][\s\S]*?^name\s*=\s*"([^"]+)"/m.exec(card || "");
  return m ? m[1] : "";
}

async function ensurePerm(server) {
  const o = new URL(server).origin + "/*";
  if (/^(http:\/\/(127\.0\.0\.1|localhost))/.test(o)) return true;
  return (await chrome.permissions.contains({ origins: [o] })) || chrome.permissions.request({ origins: [o] });
}

// ---------------- 설정 ----------------
async function showSetup() {
  const c = await conf();
  $("#server").value = c.server; $("#token").value = c.token; $("#apiKey").value = c.apiKey; $("#domain").value = c.domain;
  $("#cardName").textContent = c.cardName ? `${c.cardName} (${cardCompany(c.card) || "회사명 없음"})` : "없음";
  $("#setup").classList.remove("hidden"); $("#main").classList.add("hidden");
}
$("#cardLoad").onclick = () => $("#cardFile").click();
$("#cardFile").onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  if (f.size > 100000) { $("#cardName").textContent = "100KB 이하 파일만 가능합니다"; return; }
  const t = await f.text(); await save({ card: t, cardName: f.name });
  $("#cardName").textContent = `${f.name} (${cardCompany(t) || "회사명 없음"})`;
};
$("#test").onclick = async () => {
  const s = trim($("#server").value.trim());
  try {
    if (!(await ensurePerm(s))) throw new Error("서버 접속 권한을 허용해 주세요");
    const r = await fetch(s + "/api/ping", { headers: { "X-Radar-Token": $("#token").value.trim() || "local" } });
    $("#ping").innerHTML = r.ok ? '<span class="okc">연결됨</span>' : `<span class="noc">연결 실패: ${r.status}</span>`;
  } catch (e) { $("#ping").innerHTML = `<span class="noc">연결 실패: ${esc(e.message)}</span>`; }
};
$("#start").onclick = async () => {
  const s = trim($("#server").value.trim()) || DEF.server;
  await ensurePerm(s).catch(() => {});
  await save({ server: s, token: $("#token").value.trim() || "local", apiKey: $("#apiKey").value.trim(),
               domain: $("#domain").value.trim().replace(/^https?:\/\//, "").replace(/\/.*$/, "") });
  $("#setup").classList.add("hidden"); $("#main").classList.remove("hidden"); run();
};
$("#gear").onclick = showSetup;

// ---------------- 분석 ----------------
let cur = null;   // { page, res }

async function run(override = "") {
  const { page } = await chrome.storage.session.get("page");
  const c = await conf();
  $("#who").textContent = cardCompany(c.card) || "카드 없음";
  if (!page) { $("#out").innerHTML = '<div class="card sec">툴바의 아이콘을 눌러 주세요.</div>'; return; }
  $("#page").textContent = page.title || page.url || "";
  if (page.error) { $("#out").innerHTML = `<div class="card sec err">${esc(page.error)}</div>`; return; }
  const host = (() => { try { return new URL(page.url).host; } catch { return ""; } })();
  const type = override || c.typeByHost[host] || "";
  $("#out").innerHTML = '<div class="card sec muted">분석 중…</div>';
  try {
    const res = await api("/api/company/analyze", { url: page.url, title: page.title, text: page.text, meta: page.meta,
      my: { name: cardCompany(c.card), domain: c.domain }, type_override: type, card: c.card });
    cur = { page, res, host };
    render();
  } catch (e) {
    $("#out").innerHTML = `<div class="card sec err">${esc(/fetch/i.test(e.message) ? "서버에 연결할 수 없습니다. [설정]에서 주소를 확인해 주세요." : e.message)}</div>`;
  }
}

function render() {
  const { res } = cur, cl = res.classification;
  const chips = Object.entries(res.types).map(([k, v]) => `<button data-t="${k}" class="${k === cl.type ? "on" : ""}">${esc(v)}</button>`).join("");
  const conf = cl.overridden ? "직접 지정" : cl.uncertain ? `판단 확신 낮음(${Math.round(cl.confidence * 100)}%) — 맞지 않으면 눌러서 바꾸세요` : `판단 근거: ${esc(cl.signals.slice(0, 3).join(", "))}`;
  const mine = cl.mine === true ? "우리 회사 자료" : cl.mine === false ? "우리 회사 자료 아님" : "";
  const head = `<div class="card sec"><h2>자료 유형<span class="muted2">${esc(mine)}</span></h2><div class="chips" id="chips">${chips}</div>
    <div class="muted2" style="margin-top:6px">${conf}</div>
    ${res.company_name ? `<div class="line"><b>${esc(res.company_name)}</b>${res.published ? ` · ${esc(res.published)}` : ""}</div>` : ""}
    ${res.stale ? `<div class="warn">이전 자료(3년 초과) — 반영 비중을 낮춥니다</div>` : ""}
    ${res.summary ? `<div class="line">${esc(res.summary)}</div>` : ""}
    ${res.event ? `<div class="line">사건: ${esc(res.event)}${res.orgs?.length ? " · " + esc(res.orgs.join(", ")) : ""}</div>` : ""}
    <div class="muted2">AI 추출: ${res.ai === "used" ? "사용(Claude)" : res.ai === "off" ? "끔(규칙만)" : "실패, 규칙만 사용"}</div></div>`;
  // ① 추출된 키워드·구문을 먼저 보여 주고, 고른 것만으로 B2G Radar 검색
  const uniq = (a) => [...new Set(a.map((x) => String(x || "").trim()).filter(Boolean))];
  const kws = uniq([...(res.keywords || []), ...(res.technologies || []), ...(res.products || [])]).slice(0, 24);
  const phrases = uniq((res.sentences || []).map((x) => x.length > 70 ? x.slice(0, 68) + "…" : x)).slice(0, 6);
  const pre = new Set(kws.slice(0, res.ai === "used" ? 5 : 4));
  const aiNote = res.ai === "used" ? `<div class="ainote ok">Claude로 추출</div>`
    : res.ai === "off" ? `<div class="ainote">Claude 키가 없어 규칙으로 추출(정확도 낮음) · [설정]에서 Claude API 키를 넣으세요</div>`
    : `<div class="ainote">Claude 추출 실패(${esc(String(res.ai).replace(/^failed: /, ""))}) · 규칙으로 대신 추출</div>`;
  const topic = `<div class="card sec pick"><h2>추출된 키워드·구문<span class="muted2">눌러서 고르기</span></h2>${aiNote}
    <div class="sub">키워드</div>
    <div class="chips" id="kwChips">${kws.map((k) => `<button data-k="${esc(k)}" class="${pre.has(k) ? "on" : ""}">${esc(k)}</button>`).join("") || '<span class="muted2">추출된 키워드 없음</span>'}</div>
    <div class="addk"><input id="kwAdd" placeholder="키워드 직접 추가 후 Enter" spellcheck="false"></div>
    ${phrases.length ? `<div class="sub">구문 <span class="muted2">(고르면 뜻으로 비슷한 공고까지 찾음)</span></div>
    <div class="phr" id="phChips">${phrases.map((x) => `<button data-p="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : ""}
    <div class="bar"><button id="find" class="primary">선택한 내용으로 공고 찾기</button><span id="selN" class="muted2"></span></div>
    <div id="found"></div></div>`;
  const props = res.proposals.length ? `<div class="card sec"><h2>카드 반영 제안<span class="muted2">승인한 항목만 추가</span></h2>
    ${res.proposals.map((p) => `<label class="prop"><input type="checkbox" data-p="${p.id}"><div><b>${esc(p.kind)}</b> ${esc(p.value)}<small>${esc(p.why)}${p.stale ? " · 이전 자료" : ""}</small></div></label>`).join("")}
    <div class="bar"><button id="apply">선택 항목 카드에 반영</button></div><div id="applyMsg" class="muted2"></div></div>`
    : (cl.type === "E" ? "" : `<div class="card sec muted2">${cl.mine === false ? "우리 회사 자료가 아니라 카드 제안이 없습니다." : "카드에 새로 넣을 항목이 없습니다."}</div>`);
  const partner = res.partner ? `<div class="card sec"><h2>공동수급 후보</h2><div class="line"><b>${esc(res.partner.name)}</b> · ${esc(res.partner.covers.join(", "))}</div>
    <div class="bar"><button id="addPartner">후보로 메모</button></div><div id="partnerMsg" class="muted2"></div></div>` : "";
  const more = `<details class="card sec more"><summary>자료 유형 · 카드 반영 제안 · 관심 프로필</summary>${head}${props}${partner}
    <div class="bar"><button id="addProfile">관심 프로필에 추가</button></div></details>`;
  $("#out").innerHTML = topic + more;
  const selCount = () => { const n = document.querySelectorAll("#kwChips .on, #phChips .on").length; $("#selN").textContent = n ? `${n}개 선택` : "하나 이상 고르세요"; $("#find").disabled = !n; };
  $("#kwChips").onclick = (e) => { const b = e.target.closest("button"); if (b) { b.classList.toggle("on"); selCount(); } };
  if ($("#phChips")) $("#phChips").onclick = (e) => { const b = e.target.closest("button"); if (b) { b.classList.toggle("on"); selCount(); } };
  $("#kwAdd").onkeydown = (e) => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    const b = document.createElement("button"); b.className = "on"; b.dataset.k = e.target.value.trim(); b.textContent = b.dataset.k;
    $("#kwChips").append(b); e.target.value = ""; selCount();
  };
  selCount();
  $("#chips").onclick = async (e) => {
    const t = e.target.dataset?.t; if (!t) return;
    const c = await conf(); c.typeByHost[cur.host] = t; await save({ typeByHost: c.typeByHost });   // 이 사이트의 유형으로 기억
    run(t);
  };
  $("#find").onclick = () => {
    const k = [...document.querySelectorAll("#kwChips .on")].map((x) => x.dataset.k);
    const ph = [...document.querySelectorAll("#phChips .on")].map((x) => x.dataset.p.replace(/…$/, ""));
    find({ keywords: k, description: ph.join(" ") }, "#found");
  };
  $("#addProfile").onclick = addProfile;
  if ($("#apply")) $("#apply").onclick = applyCard;
  if ($("#addPartner")) $("#addPartner").onclick = addPartner;
}

async function find(q, target) {
  const c = await conf();
  $(target).innerHTML = '<div class="muted2" style="margin-top:6px">공고 찾는 중…</div>';
  try {
    const r = await api("/api/company/match", { ...q, card: c.card, fit_top: 5 });
    const spec = encodeURIComponent(JSON.stringify(r.spec));
    const link = (cid) => `${trim(c.server)}/app/dashboard.html#q=${spec}&n=${encodeURIComponent(cid)}`;
    $(target).innerHTML = `<div class="muted2" style="margin-top:6px">${r.count}건 중 상위 ${r.results.length}건${c.card ? " · 위 5건은 Fit Check(빠른 판단)" : ""}</div>` +
      r.results.map((x) => {
        const v = x.fit ? (V[x.fit.verdict] || ["rev", x.fit.verdict]) : null;
        return `<a class="res" target="_blank" href="${esc(link(x.cid))}">${v ? `<span class="vb ${v[0]}">${esc(v[1])}</span>` : ""}${esc(x.title)}
          <div class="m">${esc(x.org || "")}${x.deadline_at ? " · 마감 " + esc(x.deadline_at.slice(0, 10)) : ""}${x.budget ? " · " + Math.round(x.budget / 1e4).toLocaleString() + "만원" : ""}</div></a>`;
      }).join("");
  } catch (e) { $(target).innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}

async function applyCard() {
  const ids = [...document.querySelectorAll("[data-p]:checked")].map((i) => i.dataset.p);
  const blocks = cur.res.proposals.filter((p) => ids.includes(p.id)).map((p) => p.block);
  if (!blocks.length) { $("#applyMsg").textContent = "반영할 항목을 고르세요."; return; }
  const c = await conf();
  if (!c.card) { $("#applyMsg").textContent = "먼저 [설정]에서 역량 카드를 불러오세요."; return; }
  try {
    const r = await api("/api/company/card", { card: c.card, blocks });
    await save({ card: r.card });
    const url = URL.createObjectURL(new Blob([r.card], { type: "text/plain" }));
    const b64 = btoa(unescape(encodeURIComponent(r.card)));
    $("#applyMsg").innerHTML = `${blocks.length}개 항목을 반영했습니다. <a href="${url}" download="${esc(c.cardName || "card.toml")}">카드 파일 저장</a> · ` +
      `<a target="_blank" href="${esc(trim(c.server))}/app/dashboard.html#fitcard=${encodeURIComponent(b64)}">대시보드 Fit Check로 보내기</a>`;
  } catch (e) { $("#applyMsg").textContent = "반영 실패: " + e.message; }
}

// ---------------- 관심 프로필(여러 페이지 누적) ----------------
async function addProfile() {
  const c = await conf();
  const p = c.profile || { kw: {}, sentences: [], pages: [], partners: [] };
  const t = cur.res.classification.type, w = (W[t] || 0.5) * (cur.res.stale ? 0.5 : 1);
  cur.res.keywords.forEach((k, i) => { p.kw[k] = +((p.kw[k] || 0) + w * (1 - i * 0.05)).toFixed(3); });
  p.sentences = [...cur.res.sentences.slice(0, 2), ...p.sentences].slice(0, 10);
  p.pages = [{ url: cur.page.url, title: cur.page.title, type: t, at: new Date().toISOString().slice(0, 10) },
             ...p.pages.filter((x) => x.url !== cur.page.url)].slice(0, 30);
  await save({ profile: p });
  $("#addProfile").textContent = `추가됨(${p.pages.length}개 페이지)`;
}
async function addPartner() {
  const c = await conf();
  const p = c.profile || { kw: {}, sentences: [], pages: [], partners: [] };
  p.partners = [{ ...cur.res.partner, at: new Date().toISOString().slice(0, 10) }, ...p.partners.filter((x) => x.name !== cur.res.partner.name)].slice(0, 30);
  await save({ profile: p });
  $("#partnerMsg").textContent = `메모함 (후보 ${p.partners.length}곳) — 카드에는 넣지 않습니다`;
}
$("#profileBtn").onclick = async () => {
  const c = await conf(), p = c.profile;
  if (!p || !p.pages.length) { $("#out").innerHTML = '<div class="card sec muted2">아직 모은 페이지가 없습니다. 페이지 분석 후 [관심 프로필에 추가]를 누르세요.</div>'; return; }
  const top = Object.entries(p.kw).sort((a, b) => b[1] - a[1]).slice(0, 12).map(([k]) => k);
  $("#out").innerHTML = `<div class="card sec"><h2>관심 프로필<span class="muted2">${p.pages.length}개 페이지</span></h2>
    <div class="kw">${top.map((k) => `<span>${esc(k)}</span>`).join("")}</div>
    <div class="bar"><button id="pfind" class="primary">프로필로 공고 찾기</button><button id="preset">프로필 비우기</button></div><div id="pfound"></div></div>
    <div class="card sec"><h2>모은 페이지</h2>${p.pages.map((x) => `<div class="muted2">[${esc(x.type)}] ${esc(x.title || x.url)}</div>`).join("")}</div>
    ${p.partners.length ? `<div class="card sec"><h2>공동수급 후보</h2>${p.partners.map((x) => `<div class="line"><b>${esc(x.name)}</b> · ${esc((x.covers || []).join(", "))}</div>`).join("")}</div>` : ""}`;
  $("#pfind").onclick = () => find({ keywords: top.slice(0, 8), description: p.sentences[0] || "" }, "#pfound");
  $("#preset").onclick = async () => { await save({ profile: null }); $("#out").innerHTML = '<div class="card sec muted2">비웠습니다.</div>'; };
};

$("#again").onclick = () => chrome.runtime.sendMessage({ type: "recapture" }, (r) => { if (r?.error) $("#out").innerHTML = `<div class="card sec err">${esc(r.error)}</div>`; });
$("#radar").onclick = async () => { const c = await conf(); chrome.tabs.create({ url: trim(c.server) + "/app/dashboard.html" }); };
chrome.storage.session.onChanged.addListener((ch) => { if (ch.page && !$("#main").classList.contains("hidden")) run(); });

(async () => {
  const c = await conf();
  const set = await chrome.storage.local.get("server");
  if (!set.server || location.hash === "#setup") return showSetup();   // #setup: 설정 화면 바로 열기
  $("#main").classList.remove("hidden"); run();
})();
