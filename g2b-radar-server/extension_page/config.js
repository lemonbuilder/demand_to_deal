// 서버 주소 기본값과 설정 저장(chrome.storage.local: 이 브라우저에만 저장)
export const CLOUD_SERVER = "https://b2gradar.kr";       // 클라우드 배포 주소(도메인 구매·서버 구성 후 사용)
export const LOCAL_SERVER = "http://127.0.0.1:8765";     // 내 PC 에서 레이더 서버를 돌릴 때
export const DEFAULTS = { server: LOCAL_SERVER, token: "local", apiKey: "", mode: "", setupDone: false };

export async function conf() {
  const c = await chrome.storage.local.get(Object.keys(DEFAULTS));
  return { ...DEFAULTS, ...Object.fromEntries(Object.entries(c).filter(([, v]) => v !== undefined && v !== null)) };
}
export const save = (o) => chrome.storage.local.set(o);
