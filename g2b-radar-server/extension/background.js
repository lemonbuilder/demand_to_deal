// 백그라운드: 툴바 아이콘 → 사이드 패널, 15분마다 새 알림 확인 → 크롬 알림, 나라장터 화면 대조 중계
import { api, getConf } from "./api.js";

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

chrome.runtime.onInstalled.addListener(() => chrome.alarms.create("poll", { periodInMinutes: 15, delayInMinutes: 1 }));
chrome.runtime.onStartup.addListener(() => chrome.alarms.create("poll", { periodInMinutes: 15, delayInMinutes: 1 }));

async function poll() {
  let list;
  try { list = await api("/api/alerts?unseen=true&limit=100"); } catch { chrome.action.setBadgeText({ text: "!" }); return; }
  chrome.action.setBadgeBackgroundColor({ color: "#d92d20" });
  chrome.action.setBadgeText({ text: list.length ? String(Math.min(list.length, 99)) : "" });
  const { notified = [] } = await chrome.storage.local.get("notified");
  const fresh = list.filter((a) => !notified.includes(a.id));
  if (!fresh.length) return;
  const bySearch = {};
  fresh.forEach((a) => (bySearch[a.search_name] ||= []).push(a));
  for (const [name, items] of Object.entries(bySearch)) {
    chrome.notifications.create("alerts-" + Date.now() + name, {
      type: "list", iconUrl: "icons/128.png",
      title: `'${name}' 새 공고 ${items.length}건`,
      message: items[0].title,
      items: items.slice(0, 5).map((a) => ({ title: a.verdict, message: a.title })),
      priority: 1,
    });
  }
  await chrome.storage.local.set({ notified: [...notified, ...fresh.map((a) => a.id)].slice(-2000) });
}

chrome.alarms.onAlarm.addListener((a) => a.name === "poll" && poll());
chrome.notifications.onClicked.addListener(() => chrome.tabs.create({ url: chrome.runtime.getURL("dashboard.html#alerts") }));

// 나라장터 화면에서 본 공고번호를 서버로 보낸다(제공자 역할).
// 서명 시크릿이 있으면 Webhook(/webhooks/observed): 이벤트 ID + 보낸 시각 + HMAC 서명. 서버는 확인 후 수신함에 넣고 바로 200.
// 시크릿이 없으면 예전 방식(/api/observe)으로 보낸다(업데이트 전 설정 호환).
const NOTICE_RE = /R\d{2}[A-Z]{2}\d{8}/g;
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
async function sha256(text) { return hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))); }
async function hmac(secret, text) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(text)));
}
async function sendObserved(text) {
  const { server, secret } = await getConf();
  const nos = [...new Set(String(text || "").match(NOTICE_RE) || [])].sort().slice(0, 50);
  if (!nos.length) return { skipped: "공고번호 없음" };
  if (!secret) return api("/api/observe", { method: "POST", body: { url: "", text: nos.join("\n") } });
  const now = new Date();
  const day = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  // 이벤트 ID: 같은 날 같은 공고번호 묶음은 같은 ID → 서버가 중복으로 보고 처리하지 않음(팀원 구분은 서버가 토큰으로)
  const event_id = "obs-" + (await sha256(day + "|" + nos.join(","))).slice(0, 40);
  const body = JSON.stringify({ event_id, type: "notice.observed", notices: nos, sent_at: now.toISOString(),
                                ext_version: chrome.runtime.getManifest().version });
  const ts = String(Math.floor(Date.now() / 1000));
  const signature = "sha256=" + (await hmac(secret, ts + "." + body));
  return api("/webhooks/observed", { method: "POST", body, headers: { "X-Radar-Timestamp": ts, "X-Radar-Signature": signature } });
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg?.type === "observe") {
    sendObserved(msg.text).then(reply, (e) => reply({ error: e.message }));
    return true;
  }
  if (msg?.type === "poll") { poll().then(() => reply({ ok: true })); return true; }
});
