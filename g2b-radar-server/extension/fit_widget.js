// Fit Check 위젯: 대시보드 오른쪽 아래 버튼 → 선택한 공고의 참여 판단(capability 연동).
// - 기존 대시보드 코드와 분리된 독립 파일. 공고 행 선택은 클릭만 지켜본다(tr.r 의 data-cid).
// - 역량 카드(TOML)는 이 브라우저에만 저장하고 판정 요청 때만 서버로 보낸다(서버 비저장).
// - 버튼은 카드가 설정된 PC에서만 보인다. 처음 설정: 주소 끝에 ?fit=setup 또는 Alt+Shift+F.
import { api, esc, store } from "./api.js";

const V = {
  "Go": ["go", "참여 가능"], "Go(등록 후)": ["go", "참여 가능(나라장터 등록 후)"],
  "조건부 Go(컨소시엄)": ["cond", "조건부 참여(컨소시엄)"], "조건부 Go(등록 후·컨소시엄)": ["cond", "조건부 참여(등록 후·컨소시엄)"],
  "No-Go": ["no", "참여 불가"], "검토 필요": ["rev", "검토 필요"],
};
const R = { "충족": ["ok", "✓"], "부분": ["part", "△"], "미충족": ["bad", "✕"], "확인 필요": ["ask", "?"] };

let card = "", company = "", sel = null, open = false, available = false;
const el = (h) => { const d = document.createElement("div"); d.innerHTML = h.trim(); return d.firstChild; };

const btn = el(`<button type="button" class="fitw-btn" title="Fit Check" aria-label="Fit Check" hidden><span>✓</span><b>Fit</b></button>`);
const panel = el(`<section class="fitw-panel" hidden aria-label="Fit Check">
  <header><strong>Fit Check</strong><span class="fitw-co"></span><button type="button" class="fitw-x" aria-label="닫기">×</button></header>
  <div class="fitw-body"></div>
  <footer><button type="button" class="fitw-card">역량 카드</button></footer>
  <input type="file" accept=".toml,text/plain" hidden>
</section>`);
const body = panel.querySelector(".fitw-body"), file = panel.querySelector("input[type=file]");

function verdictInfo(v) {
  if (V[v]) return V[v];
  if (v.startsWith("조건부")) return ["cond", v];
  if (v.startsWith("Go")) return ["go", v];
  return ["rev", v];
}

function show() {
  btn.hidden = !(available && card);
  if (!btn.hidden || open) panel.querySelector(".fitw-co").textContent = company ? "· " + company : "";
}

function setupView(msg = "") {
  body.innerHTML = `<div class="fitw-note">이 PC의 기업 역량 카드(TOML)를 불러오면 공고별 참여 판단을 볼 수 있습니다. 카드는 이 브라우저에만 저장됩니다.</div>
    ${msg ? `<div class="fitw-err">${esc(msg)}</div>` : ""}
    <button type="button" class="fitw-primary" data-load>카드 파일 불러오기</button>
    ${card ? `<button type="button" class="fitw-ghost" data-del>카드 삭제</button>` : ""}`;
  body.querySelector("[data-load]").onclick = () => file.click();
  const del = body.querySelector("[data-del]");
  if (del) del.onclick = async () => { card = company = ""; await store.set({ fitCard: "", fitCompany: "" }); show(); setupView(); };
}

function idleView() {
  body.innerHTML = `<div class="fitw-note">공고를 선택하면 참여 판단 가능</div>`;
}

async function run() {
  if (!sel) return idleView();
  const cid = sel.cid;
  body.innerHTML = `<div class="fitw-t">${esc(sel.title)}</div><div class="fitw-note"><span class="spinner"></span> 판단 중…</div>`;
  let d;
  try { d = await api("/api/fit/" + encodeURIComponent(cid), { method: "POST", body: { card } }); }
  catch (e) { if (sel?.cid === cid) body.innerHTML = `<div class="fitw-t">${esc(sel.title)}</div><div class="fitw-err">${esc(e.message)}</div>`; return; }
  if (sel?.cid !== cid) return;
  if (d.company && d.company !== company) { company = d.company; store.set({ fitCompany: company }); show(); }
  const t = `<div class="fitw-t">${esc(d.title || sel.title)}</div>` + (d.note ? `<div class="fitw-why">※ ${esc(d.note)}</div>` : "");
  if (!d.report) {
    const why = d.state === "skipped" ? "첨부를 받지 않은 공고라 판단에 필요한 정보가 없습니다." : "판단에 필요한 공고 정보가 아직 없습니다.";
    body.innerHTML = t + `<div class="fitw-note">${why}</div>`; return;
  }
  const r = d.report, [vc, vt] = verdictInfo(r.verdict);
  const checks = (r.checks || []).map((c) => {
    const [cls, ic] = R[c.result] || ["ask", "?"];
    return `<li class="fitw-c ${cls}"><i>${ic}</i><div><div>${esc(c.kind)} · ${esc(c.item)}</div><div class="fitw-why">${esc(c.reason)}</div></div></li>`;
  }).join("");
  const list = (title, xs) => xs && xs.length ? `<div class="fitw-h">${title}</div><ul class="fitw-l">${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  body.innerHTML = t + `<div class="fitw-v ${vc}">${esc(vt)}</div><div class="fitw-why">${esc(r.verdict_reason)}</div>
    <div class="fitw-fit">분야 적합도 ${Math.round((r.fit_score || 0) * 100)}%${r.matched_keywords?.length ? ` · ${esc(r.matched_keywords.slice(0, 6).join(", "))}` : ""}</div>
    ${checks ? `<div class="fitw-h">조건별 결과</div><ul class="fitw-cl">${checks}</ul>` : ""}
    ${list("공동수급으로 채울 것", r.partner_needs)}
    ${r.budget_note ? `<div class="fitw-h">예산·계약 경로</div><div class="fitw-why">${esc(r.budget_note)}</div>` : ""}
    ${list("추가로 확인할 것", r.to_review)}`;
}

function toggle(force) {
  open = force ?? !open;
  panel.hidden = !open;
  if (!panel.classList.contains("in-zone")) document.body.classList.toggle("fitw-open", open);
  btn.classList.toggle("on", open);
  if (!open) return;
  if (!card) return setupView();
  if (!sel) {   // 이미 골라 둔 공고 행이 있으면 바로 판단
    const tr = document.querySelector("#rows tr.r.sel");
    if (tr?.dataset.cid) sel = { cid: tr.dataset.cid, title: tr.querySelector(".t")?.textContent || "" };
  }
  run();
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && open) toggle(false); });

file.onchange = async () => {
  const f = file.files[0]; file.value = "";
  if (!f) return;
  if (f.size > 100_000) return setupView("카드 파일이 너무 큽니다(100KB 이하)");
  const text = await f.text();
  const m = text.match(/^\s*name\s*=\s*"([^"]+)"/m);
  card = text; company = m ? m[1] : "";
  await store.set({ fitCard: card, fitCompany: company });
  show(); toggle(true);
};

panel.querySelector(".fitw-x").onclick = () => toggle(false);
panel.querySelector(".fitw-card").onclick = () => setupView();
btn.onclick = () => toggle();

// 공고 행 선택 감지(대시보드 코드 수정 없이 클릭만 관찰)
document.addEventListener("click", (e) => {
  const tr = e.target.closest("#rows tr.r");
  if (!tr || !tr.dataset.cid || e.target.closest("[data-detail]")) return;
  sel = { cid: tr.dataset.cid, title: tr.querySelector(".t")?.textContent || "" };
  if (open && card) run();
});

// 처음 설정: ?fit=setup 또는 Alt+Shift+F
document.addEventListener("keydown", (e) => { if (available && e.altKey && e.shiftKey && e.code === "KeyF") toggle(true); });

(async () => {
  // 특허 열(.pat-zone) 안에 겹쳐 붙임: 평소엔 특허 열, Fit 버튼을 누르면 같은 자리에 Fit Check 열
  const zone = document.querySelector(".pat-zone");
  document.body.append(btn);
  if (zone) { panel.classList.add("in-zone"); zone.append(panel); } else document.body.append(panel);
  try { available = (await api("/api/fit")).available; } catch { available = false; }
  if (!available) return;
  const s = await store.get(["fitCard", "fitCompany"]);
  card = s.fitCard || ""; company = s.fitCompany || "";
  // 기업 연결 익스텐션에서 보낸 카드(#fitcard=…): 주소의 # 뒤라 서버로 전송되지 않음. 확인 후 이 브라우저에 저장
  const m = /(?:^#|&)fitcard=([^&]+)/.exec(location.hash);
  if (m) {
    try {
      const t = decodeURIComponent(escape(atob(decodeURIComponent(m[1]))));
      const nm = (/\[company\][\s\S]*?^name\s*=\s*"([^"]+)"/m.exec(t) || [])[1] || "";
      if (t.length <= 100_000 && confirm(`기업 연결에서 보낸 역량 카드(${nm || "회사명 없음"})로 Fit Check 카드를 바꿀까요?`)) {
        card = t; company = nm; await store.set({ fitCard: card, fitCompany: company });
      }
    } catch {}
    history.replaceState(null, "", location.pathname + location.search);
  }
  show();
  if (new URLSearchParams(location.search).get("fit") === "setup") toggle(true);
})();
