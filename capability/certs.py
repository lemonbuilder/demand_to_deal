"""인증 카탈로그: 카드의 인증을 조달 효과·묶음(녹색제품·혁신형 중소기업 …)과 잇는다.

- 매칭: 공고가 '녹색제품', '혁신형 중소기업'처럼 묶음으로 요구하면 묶음 안의 인증 하나만 보유해도 충족
- 로드맵: 카드 기준으로 인증별 상태(보유·진행·미보유)와 그 인증이 여는 것, 신청 조건 충족 여부

  python -m capability.certs --card capability/cards/greenoceans.toml
"""
from __future__ import annotations

import argparse
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 이하: pip install tomli
    import tomli as tomllib
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from .card import CapabilityCard, Credential, load_card

CATALOG = Path(__file__).with_name("certs_catalog.toml")
CATEGORY_ORDER = ["기업 자격", "혁신 기업", "혁신 제품", "기술·품질", "친환경"]


@dataclass
class Cert:
    id: str
    name: str
    aliases: list[str]
    category: str
    subject: str
    groups: list[str] = field(default_factory=list)
    issuer: str = ""
    validity: str = ""
    gate: dict = field(default_factory=dict)
    effects: list[str] = field(default_factory=list)
    basis: str = ""

    def names(self) -> list[str]:
        return [self.name, *self.aliases]


def _n(s: str) -> str:
    return re.sub(r"[\s·ㆍ・\-_/()（）\[\]]", "", (s or "").lower())


@lru_cache
def catalog() -> list[Cert]:
    with open(CATALOG, "rb") as f:
        return [Cert(**c) for c in tomllib.load(f)["cert"]]


def find(text: str) -> Cert | None:
    """인증 이름 하나를 카탈로그 항목으로.
    1) 이름·별칭과 정확히 같으면 그 항목  2) 아니면 text 안에 들어 있는 가장 긴 이름의 항목
    (반대 방향 — 짧은 text가 긴 이름 안에 있는 경우 — 은 '중소기업'이 '중소기업 기술개발제품 성능인증'에 걸리므로 쓰지 않음)"""
    t = _n(text)
    for c in catalog():
        if any(_n(nm) == t for nm in c.names()):
            return c
    best, blen = None, 0
    for c in catalog():
        for nm in c.names():
            k = _n(nm)
            if len(k) >= 3 and k in t and len(k) > blen:
                best, blen = c, len(k)
    return best


def groups_in(text: str) -> list[str]:
    gs = {g for c in catalog() for g in c.groups}
    return [g for g in gs if _n(g) in _n(text)]


def card_cert(card: CapabilityCard, cert: Cert) -> Credential | None:
    """카드에 이 카탈로그 인증이 있으면 그 항목(이름·별칭 어느 쪽으로 적었든)."""
    for cr in card.credentials():
        if find(cr.name) is cert or any(find(a) is cert for a in cr.aliases):
            return cr
    return None


def group_status(card: CapabilityCard, group: str) -> tuple[str, list[str], list[str]]:
    """묶음 요건: (보유|진행|없음, 보유한 이름들, 진행 중 이름들)."""
    held, pending = [], []
    for c in catalog():
        if group in c.groups:
            cr = card_cert(card, c)
            if cr and cr.status == "보유":
                held.append(cr.name)
            elif cr and cr.status in ("신청중", "추진중"):
                pending.append(f"{cr.name} {cr.status}")
    return ("보유" if held else "진행" if pending else "없음"), held, pending


def gate_check(cert: Cert, card: CapabilityCard, today: date) -> str:
    g = cert.gate or {}
    if not g:
        return ""
    if "min_years" in g and card.company.founded:
        y = (today - date.fromisoformat(card.company.founded)).days / 365.25
        return f"{g['text']} — {'충족' if y >= g['min_years'] else '미충족'}(업력 {y:.1f}년)"
    if "requires" in g:
        dep = next((c for c in catalog() if c.id == g["requires"]), None)
        cr = card_cert(card, dep) if dep else None
        return f"{g['text']} — 선행 인증 {'보유' if cr and cr.status == '보유' else '없음'}"
    return g.get("text", "")


def roadmap(card: CapabilityCard, today: date | None = None) -> str:
    today = today or date.today()
    L = [f"# 인증 로드맵: {card.company.name}", "",
         "- 상태는 카드 기준. 효과는 조달에서 열리는 것(가점 점수는 심사기준마다 다름)",
         "- 신청 가능 여부는 제품군·인증기준이 있는지 인증기관 확인이 필요", ""]
    for cat in CATEGORY_ORDER:
        rows = [c for c in catalog() if c.category == cat]
        L += [f"## {cat}", "", "| 상태 | 인증 | 대상 | 여는 것 | 신청 조건 |", "|---|---|---|---|---|"]
        for c in rows:
            cr = card_cert(card, c)
            if c.id == "patent" and card.patents:
                p0 = card.patents[0]
                st = "✅ 보유" if any(p.status == "등록" for p in card.patents) else f"⏳ {p0.status}"
                L.append(f"| {st} | {c.name} | {c.subject} | {'<br>'.join(c.effects)} | {gate_check(c, card, today) or '-'} |")
                continue
            st = {"보유": "✅ 보유", "신청중": "⏳ 신청중", "추진중": "⏳ 추진중", "확인필요": "❔ 확인 필요", "만료": "❌ 만료"}.get(cr.status if cr else "", "· 없음")
            L.append(f"| {st} | {c.name} | {c.subject} | {'<br>'.join(c.effects)} | {gate_check(c, card, today) or '-'} |")
        L.append("")
    # 카드에 있는데 카탈로그에 없는 인증
    extra = [cr.name for cr in card.credentials() if not find(cr.name) and not any(find(a) for a in cr.aliases)]
    if extra:
        L += ["## 카탈로그에 없는 카드 인증", *[f"- {x}" for x in extra], ""]
    L += ["## 묶음 요건 현황", ""]
    for g in sorted({g for c in catalog() for g in c.groups}):
        st, held, pending = group_status(card, g)
        members = ", ".join(c.name for c in catalog() if g in c.groups)
        L.append(f"- **{g}** ({members}): " + (f"충족 — {', '.join(held)}" if st == "보유" else
                                                f"진행 중 — {', '.join(pending)}" if st == "진행" else "없음"))
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m capability.certs")
    ap.add_argument("--card", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    text = roadmap(load_card(a.card))
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
