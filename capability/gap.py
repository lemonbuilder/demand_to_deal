"""갭 분석: 목표 인증의 신청 조건 × 우리 회사 카드 → 충족·미충족·확인 필요 + 할 일.

  python -m capability.gap --card capability/cards/greenoceans.toml            # 카드의 targets 전부
  python -m capability.gap --card ... --target innobiz --target gr             # 골라서

목표는 카드의 `targets`(회사 단위)와 각 제품의 `targets`(제품 단위)에서 읽는다.
조건표는 requirements.toml. 카드로 가를 수 없는 조건(점수·평가)은 '확인 필요'와 준비할 일로 둔다.
"""
from __future__ import annotations

import argparse
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 이하: pip install tomli
    import tomli as tomllib
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from . import certs
from .card import CapabilityCard, Product, load_card

REQ = Path(__file__).with_name("requirements.toml")
OK, NO, ASK, WAIT = "충족", "미충족", "확인 필요", "진행 중"
ICON = {OK: "✅", NO: "❌", ASK: "❔", WAIT: "⏳"}


@lru_cache
def targets() -> dict[str, dict]:
    with open(REQ, "rb") as f:
        return {t["id"]: t for t in tomllib.load(f)["target"]}


@dataclass
class Line:
    text: str
    result: str
    detail: str = ""
    todo: str = ""


@dataclass
class Gap:
    target_id: str
    name: str
    subject: str                 # 회사명 또는 제품명
    status: str                  # 보유 · 진행 중 · 미보유
    lines: list[Line] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)

    @property
    def score(self) -> tuple[int, int]:
        auto = [l for l in self.lines if l.result in (OK, NO)]
        return sum(l.result == OK for l in self.lines), len(self.lines)


def _cert_status(card: CapabilityCard, cert_id: str, product: Product | None = None) -> str:
    if product and cert_id in product.certs:
        return product.certs[cert_id]
    c = next((x for x in certs.catalog() if x.id == cert_id), None)
    cr = certs.card_cert(card, c) if c else None
    return cr.status if cr else ""


def _years(ymd: str, today: date) -> float | None:
    try:
        return (today - date.fromisoformat(ymd)).days / 365.25
    except (TypeError, ValueError):
        return None


def _eval(cond: dict, card: CapabilityCard, today: date, product: Product | None) -> Line:
    ck, text, todo = cond["check"], cond["text"], cond.get("todo", "")
    if ck == "cert":
        st = _cert_status(card, cond["cert"], product)
        if st == "보유":
            return Line(text, OK, "보유")
        if st in ("신청중", "추진중"):
            return Line(text, WAIT, st, todo)
        return Line(text, ASK if st == "확인필요" else NO, st or "카드에 없음", todo)
    if ck == "any_cert":
        sts = {cid: _cert_status(card, cid, product) for cid in cond["certs"]}
        # 제품 단위 목표가 아니면 어느 제품이든 보유하면 인정
        for p in card.products:
            for cid in cond["certs"]:
                if p.certs.get(cid) and sts.get(cid) != "보유":
                    sts[cid] = p.certs[cid] if p.certs[cid] == "보유" or not sts.get(cid) else sts[cid]
        name = {c.id: c.name for c in certs.catalog()}
        held = [name[c] for c, s in sts.items() if s == "보유"]
        going = [f"{name[c]} {s}" for c, s in sts.items() if s in ("신청중", "추진중")]
        if held:
            return Line(text, OK, ", ".join(held))
        if going:
            return Line(text, WAIT, ", ".join(going), todo)
        return Line(text, NO, "없음", todo)
    if ck == "min_years":
        y = _years(card.company.founded, today)
        if y is None:
            return Line(text, ASK, "카드에 설립일 없음", todo)
        return Line(text, OK if y >= cond["years"] else NO, f"업력 {y:.1f}년", "" if y >= cond["years"] else todo)
    if ck == "patent_within":
        regs = [p for p in card.patents if p.status == "등록"]
        if not card.patents:
            return Line(text, NO, "카드에 특허 없음", todo)
        ok = [p for p in regs if (_years(p.registered, today) or 99) <= cond["years"]]
        if ok:
            return Line(text, OK, ok[0].title)
        if regs:
            return Line(text, ASK, "등록 특허 있음 — 등록일 기록 필요", todo)
        return Line(text, WAIT, ", ".join(f"{p.title} {p.status}" for p in card.patents), todo)
    if ck == "rd_within":
        done = [r for r in card.rd_projects if r.status == "완료" and (_years(r.ended, today) or 99) <= cond["years"]]
        if done:
            return Line(text, OK, done[0].title)
        going = [r.title for r in card.rd_projects if r.status == "진행중"]
        return Line(text, NO, ("진행 중: " + ", ".join(going)) if going else "완료한 국가R&D 없음", todo)
    if ck == "g2b":
        v = card.g2b_registered
        return Line(text, OK if v else NO if v is False else ASK, {True: "등록", False: "미등록", None: "카드에 기록 없음"}[v],
                    "" if v else todo)
    if ck == "product":
        if product is None:
            return Line(text, ASK, "제품 지정 필요", todo)
        f = cond["field"]
        if f == "stage_ready":
            ok = product.stage in ("양산", "시제품")
            return Line(text, OK if ok else NO, product.stage or "단계 미기재", "" if ok else todo)
        v = getattr(product, f)
        if v is None or v == "":
            return Line(text, ASK, "카드에 기록 없음", todo)
        if v is False:
            return Line(text, NO, "없음", todo)
        return Line(text, OK, str(v) if v is not True else "있음")
    return Line(text, ASK, "", todo)   # manual


def analyze(card: CapabilityCard, today: date | None = None, only: list[str] | None = None) -> list[Gap]:
    today = today or date.today()
    T = targets()
    out: list[Gap] = []
    plan = [(tid, None) for tid in card.targets] + [(tid, p) for p in card.products for tid in p.targets]
    for tid, prod in plan:
        if only and tid not in only:
            continue
        t = T.get(tid)
        if not t:
            continue
        st = _cert_status(card, t["cert"], prod) if t.get("track_status", True) else ""
        g = Gap(tid, t["name"], prod.name if prod else card.company.name,
                "보유" if st == "보유" else "진행 중" if st in ("신청중", "추진중") else "미보유")
        g.lines = [_eval(c, card, today, prod) for c in t["conditions"]]
        if t.get("el_candidates") and prod:
            for m in t["el_candidates"]:
                if any(k.lower() in prod.name.lower() for k in m["match"]):
                    g.extra.append("환경표지 후보 제품군: " + ", ".join(m["codes"]) + " — 인증기준 적합 여부 확인")
        if t.get("note"):
            g.extra.append(t["note"])
        out.append(g)
    return out


def render(card: CapabilityCard, gaps: list[Gap]) -> str:
    L = [f"# 인증 갭 분석: {card.company.name}", "",
         "- 목표 인증의 신청 조건을 카드와 비교. ✅ 충족 · ⏳ 진행 중 · ❌ 미충족 · ❔ 확인 필요(점수·평가·서류는 사람이 확인)",
         "- 조건표: `capability/requirements.toml` (2026-12 조사, 공고마다 세부 요건이 바뀔 수 있음)", "",
         "## 한눈에", "", "| 목표 | 대상 | 지금 | 충족 조건 | 막힌 조건 |", "|---|---|---|---|---|"]
    for g in gaps:
        ok, n = g.score
        blocked = [l.text for l in g.lines if l.result == NO]
        L.append(f"| {g.name} | {g.subject} | {g.status} | {ok}/{n} | {', '.join(blocked) or '-'} |")
    # 할 일 모음: ' — ' 앞부분이 같은 일은 하나로 묶음(예: 시험성적서 한 번에 여러 인증 대응)
    order = {NO: 0, WAIT: 1, ASK: 2}
    groups: dict[str, dict] = {}
    for g in gaps:
        if g.status == "보유":
            continue
        for l in g.lines:
            if not l.todo or l.result == OK:
                continue
            head, _, tail = l.todo.partition(" — ")
            e = groups.setdefault(head, {"rank": 3, "for": [], "notes": []})
            e["rank"] = min(e["rank"], order.get(l.result, 3))
            label = f"{g.name} · {g.subject}" if g.subject != card.company.name else g.name
            if label not in e["for"]:
                e["for"].append(label)
            if tail and tail not in e["notes"]:
                e["notes"].append(tail)
    L += ["", "## 업데이트할 내역 (할 일)", "",
          "❌ 지금 막힌 것 → ⏳ 진행 중인 것 → ❔ 확인·준비할 것 순. 같은 등급 안에서는 걸린 목표가 많은 일 먼저", ""]
    for head, e in sorted(groups.items(), key=lambda kv: (kv[1]["rank"], -len(kv[1]["for"]))):
        L.append(f"- {['❌', '⏳', '❔', '·'][e['rank']]} **{head}** — 관련 {len(e['for'])}건: {', '.join(e['for'])}")
        for n in e["notes"]:
            L.append(f"  - {n}")
    L += ["", "## 목표별 상세", ""]
    for g in gaps:
        L += [f"### {g.name} — {g.subject} ({g.status})", "", "| | 조건 | 카드 기준 | 할 일 |", "|---|---|---|---|"]
        for l in g.lines:
            L.append(f"| {ICON[l.result]} | {l.text} | {l.detail or '-'} | {l.todo if l.result != OK else '-'} |")
        for x in g.extra:
            L.append(f"\n- {x}")
        L.append("")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m capability.gap")
    ap.add_argument("--card", required=True)
    ap.add_argument("--target", action="append", help="목표 id (여러 번). 없으면 카드의 targets 전부")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    card = load_card(a.card)
    text = render(card, analyze(card, only=a.target))
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
