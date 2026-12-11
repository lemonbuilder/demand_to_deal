// 인증 준비: 목표 인증의 신청 조건(requirements.toml)을 카드와 비교 — capability/gap.py 를 옮긴 것
import { parseToml, parseDate, cardCert, today } from "./fit.js";

export const OK = "충족", NO = "미충족", ASK = "확인 필요", WAIT = "진행 중";
export const loadTargets = (text) => Object.fromEntries(parseToml(text).target.map((t) => [t.id, t]));
const going = (s) => s === "신청중" || s === "추진중";
const years = (ymd, now) => { const d = parseDate(ymd); return d ? (now - d) / 86400000 / 365.25 : null; };

function status(card, cat, id, product) {
  if (product && id in product.certs) return product.certs[id];
  const c = cat.find((x) => x.id === id);
  return (c && cardCert(cat, card, c)?.status) || "";
}

function evaluate(cond, card, cat, now, product) {
  const line = (result, detail = "", todo = cond.todo || "") => ({ text: cond.text, result, detail, todo: result === OK ? "" : todo });
  switch (cond.check) {
    case "cert": {
      const st = status(card, cat, cond.cert, product);
      return st === "보유" ? line(OK, "보유") : going(st) ? line(WAIT, st) : line(st === "확인필요" ? ASK : NO, st || "카드에 없음");
    }
    case "any_cert": {
      const name = (id) => cat.find((c) => c.id === id).name;
      const sts = cond.certs.map((id) => {
        let st = status(card, cat, id, product);
        for (const p of card.products) if (p.certs[id] && st !== "보유" && (p.certs[id] === "보유" || !st)) st = p.certs[id];
        return [id, st];
      });
      const held = sts.filter(([, s]) => s === "보유"), wait = sts.filter(([, s]) => going(s));
      return held.length ? line(OK, held.map(([id]) => name(id)).join(", ")) : wait.length ? line(WAIT, wait.map(([id, s]) => `${name(id)} ${s}`).join(", ")) : line(NO, "없음");
    }
    case "min_years": {
      const y = years(card.company.founded, now);
      return y === null ? line(ASK, "카드에 설립일 없음") : line(y >= cond.years ? OK : NO, `업력 ${y.toFixed(1)}년`);
    }
    case "patent_within": {
      if (!card.patents.length) return line(NO, "카드에 특허 없음");
      const regs = card.patents.filter((p) => p.status === "등록");
      const ok = regs.find((p) => (years(p.registered, now) ?? 99) <= cond.years);
      return ok ? line(OK, ok.title) : regs.length ? line(ASK, "등록 특허 있음 — 등록일 기록 필요") : line(WAIT, card.patents.map((p) => `${p.title} ${p.status}`).join(", "));
    }
    case "rd_within": {
      const ok = card.rd_projects.find((r) => r.status === "완료" && (years(r.ended, now) ?? 99) <= cond.years);
      if (ok) return line(OK, ok.title);
      const run = card.rd_projects.filter((r) => r.status === "진행중").map((r) => r.title);
      return line(NO, run.length ? "진행 중: " + run.join(", ") : "완료한 국가R&D 없음");
    }
    case "g2b": {
      const v = card.g2b_registered;
      return v ? line(OK, "등록") : v === false ? line(NO, "미등록") : line(ASK, "카드에 기록 없음");
    }
    case "product": {
      if (!product) return line(ASK, "제품 지정 필요");
      if (cond.field === "stage_ready") return line(["양산", "시제품"].includes(product.stage) ? OK : NO, product.stage || "단계 미기재");
      const v = product[cond.field];
      return v === undefined || v === "" ? line(ASK, "카드에 기록 없음") : v === false ? line(NO, "없음") : line(OK, v === true ? "있음" : String(v));
    }
    default: return line(ASK);   // manual: 사람이 확인
  }
}

/** 회사 목표 + 제품별 목표의 준비 상태 */
export function analyze(card, cat, targets, now = today()) {
  const plan = [...card.targets.map((id) => [id, null]), ...card.products.flatMap((p) => p.targets.map((id) => [id, p]))];
  return plan.filter(([id]) => targets[id]).map(([id, product]) => {
    const t = targets[id], st = t.track_status === false ? "" : status(card, cat, t.cert, product), extra = [];
    if (product) for (const m of t.el_candidates || [])
      if (m.match.some((k) => product.name.toLowerCase().includes(k.toLowerCase())))
        extra.push(`환경표지 후보 제품군: ${m.codes.join(", ")} — 인증기준 적합 여부 확인`);
    if (t.note) extra.push(t.note);
    return { id, cert: t.cert, name: t.name, product: product?.name || "", subject: product?.name || card.company.name,
             status: st === "보유" ? "보유" : going(st) ? "진행 중" : "미보유",
             lines: t.conditions.map((c) => evaluate(c, card, cat, now, product)), extra };
  });
}

/** 할 일 모음. ' — ' 앞이 같은 일은 하나로 묶는다(시험성적서 한 번으로 여러 인증 대응). 막힌 것 → 진행 중 → 확인 순, 걸린 목표가 많은 일 먼저 */
export function todos(gaps) {
  const rank = { [NO]: 0, [WAIT]: 1, [ASK]: 2 }, map = new Map();
  for (const g of gaps) {
    if (g.status === "보유") continue;
    for (const l of g.lines) {
      if (!l.todo) continue;
      const [head, ...rest] = l.todo.split(" — "), tail = rest.join(" — ");
      if (!map.has(head)) map.set(head, { head, result: l.result, for: [], notes: [] });
      const e = map.get(head), label = g.product ? `${g.name} · ${g.product}` : g.name;
      if (rank[l.result] < rank[e.result]) e.result = l.result;
      if (!e.for.includes(label)) e.for.push(label);
      if (tail && !e.notes.includes(tail)) e.notes.push(tail);
    }
  }
  return [...map.values()].sort((a, b) => rank[a.result] - rank[b.result] || b.for.length - a.for.length);
}
