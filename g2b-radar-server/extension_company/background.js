// 툴바 아이콘 → 사이드 패널 열기 + 현재 탭 본문·메타 읽기(activeTab: 아이콘을 누른 그 탭에만 권한)

function grab() {
  const q = (s) => document.querySelector(s)?.content || "";
  const ld = [];
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const walk = (o) => { if (!o || typeof o !== "object") return; if (Array.isArray(o)) return o.forEach(walk);
        if (o["@type"]) ld.push(...[].concat(o["@type"]).map(String)); if (o["@graph"]) walk(o["@graph"]); };
      walk(JSON.parse(s.textContent));
    } catch {}
  }
  const main = document.querySelector("article, main, [role=main]");
  const text = (main && main.innerText.length > 800 ? main.innerText : document.body?.innerText) || "";
  const desc = q('meta[name="description"]') || q('meta[property="og:description"]');
  return {
    url: location.href, title: document.title,
    text: (desc ? desc + "\n" : "") + text.slice(0, 200000),
    meta: { ld_types: ld.slice(0, 20), og_type: q('meta[property="og:type"]'), og_site_name: q('meta[property="og:site_name"]'),
            author: q('meta[name="author"]'),
            published: q('meta[property="article:published_time"]') || q('meta[name="date"]') || q('meta[itemprop="datePublished"]') ||
                       (document.querySelector("time[datetime]")?.getAttribute("datetime") || "") },
  };
}

async function capture(tabId, extra = {}) {
  let page;
  try {
    const [r] = await chrome.scripting.executeScript({ target: { tabId }, func: grab });
    page = { ...r.result, tabId, at: Date.now(), ...extra };
  } catch {
    page = { tabId, at: Date.now(), error: "이 페이지는 본문을 읽을 수 없습니다(크롬 설정·웹스토어·PDF 뷰어 등). 일반 웹 페이지에서 다시 눌러 주세요." };
  }
  await chrome.storage.session.set({ page });
  return page;
}

chrome.action.onClicked.addListener((tab) => {
  chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});
  capture(tab.id);
});

chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg?.type === "recapture") {
    chrome.tabs.query({ active: true, lastFocusedWindow: true }).then(async ([tab]) => {
      if (!tab) return reply({ error: "활성 탭 없음" });
      const p = await capture(tab.id, { force: true });
      reply(p.error ? { error: "이 탭은 아직 읽기 권한이 없습니다. 툴바의 아이콘을 한 번 눌러 주세요." } : { ok: true });
    });
    return true;
  }
});
