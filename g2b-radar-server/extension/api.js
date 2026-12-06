// 서버 연결 공통 모듈 (사이드 패널·대시보드·백그라운드 공용)
export const DEFAULTS = { server: "http://127.0.0.1:8765", token: "" };  // 팀 서버를 쓰면 설정 화면에서 그 주소와 발급받은 토큰을 입력

// 익스텐션 밖(서버가 제공하는 /app 웹 화면)에서도 동작하도록 chrome.storage 가 없으면 localStorage 사용
const hasChrome = typeof chrome !== "undefined" && chrome.storage?.local;
export const store = {
  async get(keys) {
    if (hasChrome) return chrome.storage.local.get(keys);
    const o = {}; for (const k of keys) { try { const v = localStorage.getItem("radar." + k); if (v != null) o[k] = JSON.parse(v); } catch {} }
    return o;
  },
  async set(obj) {
    if (hasChrome) return chrome.storage.local.set(obj);
    for (const [k, v] of Object.entries(obj)) { try { localStorage.setItem("radar." + k, JSON.stringify(v)); } catch {} }
  },
};

export async function getConf() {
  const c = await store.get(["server", "token", "apiKey", "secret"]);
  const sameOrigin = !hasChrome && location.protocol.startsWith("http") ? location.origin : null;
  return { server: c.server || sameOrigin || DEFAULTS.server, token: c.token || DEFAULTS.token, apiKey: c.apiKey || "", secret: c.secret || "" };
}

export async function api(path, opts = {}) {
  const { server, token, apiKey } = await getConf();
  const res = await fetch(server + path, {
    ...opts,
    // 개인 Claude API 키는 이 브라우저에만 저장하고 요청마다 헤더로 보낸다(서버는 저장·기록하지 않음)
    headers: { "Content-Type": "application/json", "X-Radar-Token": token, ...(apiKey ? { "X-Anthropic-Key": apiKey } : {}), ...(opts.headers || {}) },
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  if (!res.ok) {
    let msg = res.status + "";
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

export const won = (n) => {
  if (n == null) return "예산 미상";
  if (n >= 1e8) return (n / 1e8).toFixed(n >= 1e10 ? 0 : 1).replace(/\.0$/, "") + "억원";
  if (n >= 1e4) return Math.round(n / 1e4).toLocaleString() + "만원";
  return n.toLocaleString() + "원";
};

export function dday(r) {
  if (r.deadline_status === "closed") return { text: "마감", cls: "closed" };
  if (r.days_left == null) return { text: "마감일 미상", cls: "unknown" };
  const d = Math.floor(r.days_left);
  const text = d <= 0 ? `오늘 마감 ${r.deadline_at.slice(11, 16)}` : `D-${d}`;
  return { text, cls: r.deadline_status };
}

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const LV_LABEL = { title: "제목", core: "과업 내용", body: "본문", mention: "본문 언급" };
export function reasonLine(r) {
  if (r.reason) return r.reason;
  const parts = [];
  if (r.rerank_why) parts.push(`관련도 ${Math.round(r.rerank)} · ${r.rerank_why}`);
  const lv = r.keyword_levels || {};
  const kws = Object.keys(r.keyword_hits || {});
  if (kws.length) parts.push(`키워드: ${kws.map((k) => (lv[k] ? `${k}(${LV_LABEL[lv[k]] || lv[k]})` : k)).join(", ")}`);
  if (!r.rerank_why && r.facts?.summary) parts.push(r.facts.summary.split(/(?<=다\.)\s/)[0]);
  return parts.join(" · ") || "조건 일치";
}

// 부적합(Opus) 또는 재순위 30 미만(판정 전)
export const isWeak = (r) => r.verdict === "부적합" || (!r.verdict && r.rerank != null && r.rerank < 30);

export function queryLine(q) {
  if (!q) return "";
  const ex = (q.expansions || []).map((e) => e.term);
  const ff = (q.false_friends || []).map((e) => e.term);
  const kt = (q.key_terms || []).slice(0, 6);
  const out = [];
  if (ex.length) out.push(`함께 찾은 표현: ${ex.slice(0, 8).join(", ")}`);
  else if (kt.length) out.push(`핵심어: ${kt.join(", ")}`);
  if (ff.length) out.push(`다른 뜻이라 제외: ${ff.slice(0, 5).join(", ")}`);
  return out.join(" · ");
}

export const SOURCE_LABEL = { g2b: "나라장터", nuri: "누리장터", d2b: "국방전자조달" };
