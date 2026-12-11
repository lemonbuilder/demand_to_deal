// 시장 리포트(공고 기준): 사업 분야의 실제 공고로 규모·사는 방식·금액대·큰 손님을 계산. 계산식은 market/report.py 와 같다.
// 계약·낙찰 결과(1년 규모, 낙찰률, 참가업체 수)는 공공데이터포털 인증키가 필요해 market/ 쪽에서 만든다.
import { tracksOf } from "./tracks.js";

const BANDS = [[20_000_000, "2천만 원 이하"], [50_000_000, "2천만~5천만 원"], [100_000_000, "5천만~1억 원"], [Infinity, "1억 원 초과"]];
/** 금액대: 부가세 포함 금액으로 보고 1.1로 나눈 추정가격 근사 */
export const band = (amount) => BANDS.find(([limit]) => amount / 1.1 <= limit)[1];
export function quantile(vals, p) {
  if (!vals.length) return null;
  const v = [...vals].sort((a, b) => a - b), k = (v.length - 1) * p, lo = Math.floor(k), hi = Math.min(lo + 1, v.length - 1);
  return v[lo] + (v[hi] - v[lo]) * (k - lo);
}
export function methodGroup(m = "") {
  m ||= "";
  return m.includes("수의") ? "수의계약" : m.includes("협상") ? "협상에 의한 계약" : m.includes("제한") ? "제한경쟁" : m.includes("지명") ? "지명경쟁" : /일반|경쟁/.test(m) ? "일반경쟁" : m || "기타";
}
/** 재공고·정정·긴급 같은 머리말을 떼어 같은 사업을 한 건으로 센다 */
const key = (r) => `${r.demand_org || r.org}|${r.title.replace(/[\[(【<][^\])】>]*(공고|긴급|입찰|협상|시담)[^\])】>]*[\])】>]/g, "").replace(/[^가-힣A-Za-z0-9]/g, "")}`;

/** 분야에 맞는 공고만 남기고, 취소공고는 빼고, 같은 사업은 가장 최근 공고 하나만 */
export function pickNotices(results, card, trackId) {
  const last = new Map(), cancelled = new Set();
  for (const r of [...results].sort((a, b) => (a.posted_at || "").localeCompare(b.posted_at || ""))) {
    if (!tracksOf(r.title, card).some((t) => t.id === trackId)) continue;
    const k = key(r);
    if ((r.kind || "").includes("취소")) { last.delete(k); cancelled.add(k); continue; }
    cancelled.delete(k); last.delete(k); last.set(k, r);
  }
  return { notices: [...last.values()].reverse(), cancelled: cancelled.size };
}

export function analyzeMarket(notices) {
  const amounts = notices.map((r) => r.budget).filter(Boolean), sum = (a) => a.reduce((x, y) => x + y, 0);
  const group = (f) => {
    const m = new Map();
    for (const r of notices) { const k = f(r), e = m.get(k) || { name: k, count: 0, amount: 0 }; e.count++; e.amount += r.budget || 0; m.set(k, e); }
    return [...m.values()];
  };
  const sole = notices.filter((r) => methodGroup(r.contract_method) === "수의계약" && r.budget).map((r) => r.budget);
  const dates = notices.map((r) => (r.posted_at || "").slice(0, 10)).filter(Boolean).sort();
  return {
    count: notices.length, total: sum(amounts), median: quantile(amounts, .5), from: dates[0] || "", to: dates[dates.length - 1] || "",
    open: notices.filter((r) => r.deadline_status !== "closed").length,
    methods: group((r) => methodGroup(r.contract_method)).sort((a, b) => b.count - a.count),
    bands: BANDS.map(([, name]) => ({ name, count: amounts.filter((a) => band(a) === name).length, sole: sole.filter((a) => band(a) === name).length })),
    buyers: group((r) => r.demand_org || r.org || "미상").sort((a, b) => b.amount - a.amount).slice(0, 8),
    sole: { count: sole.length, median: quantile(sole, .5), p25: quantile(sole, .25), p75: quantile(sole, .75) },
  };
}
