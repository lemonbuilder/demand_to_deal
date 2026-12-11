// '참여 가능 공고': 모든 사업 분야의 공고를 우리 카드로 판정해 낼 수 있는 순서로 나눈다
import { match } from "./fit.js";
import { tracksOf, screen } from "./tracks.js";

export const GROUPS = [
  { id: "go", name: "바로 준비할 공고", hint: "첨부에서 뽑은 요건을 카드로 확인했습니다. 남은 조건만 채우면 낼 수 있습니다." },
  { id: "check", name: "확인하면 낼 수 있는 공고", hint: "카드만으로 알 수 없는 요건이 있거나, 자격은 되지만 우리 분야와 겹침이 낮은 공고입니다. 원문에서 확인하세요." },
  { id: "look", name: "제목이 우리 분야인 공고", hint: "아직 첨부의 참가 자격을 뽑지 않았습니다. 제목만 본 1차 판정입니다." },
];
const FIT_MIN = 0.3;   // 제목이 우리 분야도 아니고 분야 겹침도 이보다 낮으면: 낼 수 있어도 '확인' 묶음으로 내리고, '검토 필요'는 뺀다

/** 마감 전 공고만. 반환: { groups: {go, check, look}, read: 요건까지 본 수, dropped: 요건을 보고 뺀 수, total } */
export function pickFits(results, card, cat) {
  const groups = { go: [], check: [], look: [] }, seen = new Set();
  let read = 0, dropped = 0, total = 0;
  for (const r of results) {
    if (r.deadline_status === "closed" || (r.kind || "").includes("취소") || seen.has(r.cid)) continue;
    seen.add(r.cid); total++;
    const tracks = tracksOf(r.title, card);
    if (!r.facts) {
      if (tracks.length && screen(r.title, card, r.budget).label === "관심") groups.look.push({ r, tracks });
      continue;
    }
    read++;
    const m = match(r.facts, card, cat), ours = tracks.length > 0 || m.fit >= FIT_MIN;
    if (/^(Go|조건부)/.test(m.verdict)) (ours ? groups.go : groups.check).push({ r, m, tracks });
    else if (m.verdict === "검토 필요" && ours) groups.check.push({ r, m, tracks });
    else dropped++;
  }
  for (const g of [groups.go, groups.check]) g.sort((a, b) => b.m.fit - a.m.fit);
  groups.look.sort((a, b) => (a.r.deadline_at || "9").localeCompare(b.r.deadline_at || "9"));
  return { groups, read, dropped, total };
}
