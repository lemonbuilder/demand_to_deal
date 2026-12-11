// 집중 사업 분야(카드의 [[tracks]]): 공고 제목 분류, 1차 판정, 공고에 나온 인증과 우리 보유 상태
import { n, inText, quickScreen, cardCert, groupsIn, groupStatus, certNames } from "./fit.js";

/** 제목이 속하는 사업 분야. exclude 에 걸리면 아니고, 글자만 겹치는 말(ignore)은 지우고, title 의 묶음마다 하나씩 있어야 한다. */
export function tracksOf(title, card) {
  return card.tracks.filter((t) => {
    let s = n(title);
    if (t.exclude.some((x) => s.includes(n(x)))) return false;
    for (const x of t.ignore) s = s.split(n(x)).join("|");
    return t.title.length > 0 && t.title.every((group) => group.some((w) => s.includes(n(w))));
  });
}

/** 제목 1차 판정. quickScreen 은 '대행'·'운송' 같은 낱말로 제외하는데, 우리 사업 분야 제목('환경의 날 행사 대행')은 관심으로 둔다.
 *  카드의 제외 키워드(폐기물 처리·유지관리 등)에 걸린 것은 분야가 맞아도 제외 그대로. */
export function screen(title, card, budget = null) {
  const q = quickScreen(title, card, budget), tracks = tracksOf(title, card);
  if (!tracks.length || q.label === "관심") return q;
  if (q.label === "제외" && card.preferences.exclude_keywords.some((x) => n(title).includes(n(x)))) return q;
  if (budget && card.preferences.max_budget_krw && budget > card.preferences.max_budget_krw) return q;
  return { ...q, label: "관심", reason: `사업 분야: ${tracks.map((t) => t.name).join(", ")}` };
}

/** 공고에 나온 인증 → [{ name, where, status }]
 *  where: 요구(자격·면허) / 가점(평가) / 언급(첨부에서 검색어로 찾음, 필수인지는 원문 확인)
 *  status: 보유 / 신청중 / 추진중 / 없음 … ids 를 주면 그 인증만 본다. */
export function certMentions({ facts, title, keyword_hits }, card, cat, ids = null) {
  const pool = cat.filter((c) => (ids ? ids.includes(c.id) : c.category !== "기업 자격" && c.id !== "patent"));
  const sources = facts
    ? [["요구", [...(facts.licenses || []), ...(facts.eligibility || [])].join(" / ")], ["가점", facts.evaluation || ""]]
    : [["언급", [title || "", ...Object.keys(keyword_hits || {})].join(" / ")]];
  const out = [];
  const add = (name, where, status) => { if (!out.some((x) => x.name === name)) out.push({ name, where, status }); };
  for (const [where, text] of sources) {
    for (const g of groupsIn(cat, text)) {           // '녹색제품'처럼 묶음 이름으로 나오면 하나만 있어도 충족
      if (!pool.some((c) => c.groups.includes(g))) continue;
      const { held, pending } = groupStatus(cat, card, g);
      add(g, where, held.length ? "보유" : pending.length ? "추진중" : "없음");
    }
    for (const c of pool) if (certNames(c).some((x) => inText(x, text))) add(c.name, where, certStatus(c, card, cat));
  }
  return out;
}
export const certStatus = (cert, card, cat) => cardCert(cat, card, cert)?.status || "없음";
