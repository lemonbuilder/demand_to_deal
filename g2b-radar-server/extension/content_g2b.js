// 나라장터 화면 대조: 사용자가 연 화면에 보이는 공고번호를 서버로 보내 수집 누락이 있으면 API로 보완한다.
// 화면을 바꾸거나 자동 클릭하지 않으며, 읽기만 한다.
(() => {
  let timer = null, lastSig = "";
  const RE = /R\d{2}[A-Z]{2}\d{8}/g;
  function send() {
    const text = document.body?.innerText || "";
    const nos = [...new Set(text.match(RE) || [])];
    const sig = nos.sort().join(",");
    if (!nos.length || sig === lastSig) return;
    lastSig = sig;
    chrome.runtime.sendMessage({ type: "observe", url: location.href, text: nos.join("\n") }, () => void chrome.runtime.lastError);
  }
  const obs = new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(send, 2500); });
  obs.observe(document.documentElement, { childList: true, subtree: true });
  setTimeout(send, 3000);
})();
