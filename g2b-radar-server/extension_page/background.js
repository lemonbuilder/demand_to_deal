// 툴바 아이콘 클릭 → 사이드 패널 열기 + 현재 탭 본문 읽기(activeTab 권한은 아이콘을 누른 그 탭에만 주어짐)

function grab() {
  const sel = String(getSelection() || "");
  const main = document.querySelector("article, main, [role=main]");
  const text = (main && main.innerText.length > 500 ? main.innerText : document.body?.innerText) || "";
  const meta = document.querySelector('meta[name="description"], meta[property="og:description"]')?.content || "";
  return { url: location.href, title: document.title, text: (meta ? meta + "\n" : "") + text.slice(0, 200000), selection: sel.slice(0, 50000) };
}

async function capture(tab) {
  let page;
  try {
    const [r] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: grab });
    page = { ...r.result, tabId: tab.id, at: Date.now() };
  } catch (e) {
    page = { url: tab.url || "", title: tab.title || "", tabId: tab.id, at: Date.now(),
      error: "이 페이지는 본문을 읽을 수 없습니다(크롬 설정·웹스토어·PDF 뷰어 등). 일반 웹 페이지에서 다시 눌러 주세요." };
  }
  await chrome.storage.session.set({ page });
}

chrome.action.onClicked.addListener((tab) => {
  chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});  // 사용자 동작 안에서 바로 호출해야 열림
  capture(tab);
});

// 패널의 '다시 분석': 아이콘을 누른 뒤 같은 탭에 머물러 있으면 다시 읽을 수 있음
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg?.type === "recapture") {
    chrome.tabs.query({ active: true, lastFocusedWindow: true }).then(async ([tab]) => {
      if (!tab) return reply({ error: "활성 탭 없음" });
      try {
        const [r] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: grab });
        const page = { ...r.result, tabId: tab.id, at: Date.now(), force: !!msg.force };
        await chrome.storage.session.set({ page });
        reply({ ok: true });
      } catch {
        reply({ error: "이 탭은 아직 읽기 권한이 없습니다. 툴바의 아이콘을 한 번 눌러 주세요." });
      }
    });
    return true;
  }
});
