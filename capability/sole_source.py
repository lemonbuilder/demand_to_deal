"""수의계약 경로: 금액 × 기업 자격 → 기관이 입찰 없이 우리와 계약할 수 있는 길.

물품(제조·구매·임차)·용역 기준. 공사는 금액 구간이 달라 다루지 않는다.
근거: 국가계약법 시행령 제26조제1항제5호가목·제30조, 지방계약법 시행령 제25조·제30조 (2026-12 확인)
- 추정가격 2천만원 이하: 누구나 수의계약, 1인 견적 가능
- 2천만원 초과 1억원 이하: 소기업·소상공인, 여성기업·장애인기업·사회적기업 등과 수의계약 가능
- 1인 견적 상한: 일반 2천만원, 여성기업·장애인기업·(요건 갖춘) 사회적기업 등은 5천만원
  → 5천만원 초과 1억원 이하는 위 자격이 있어도 2인 이상 견적(전자조달시스템 견적 공고)
- 금액은 '추정가격' = 부가가치세 제외. 공고 예산이 VAT 포함이면 1.1로 나눠서 판단
기관별 내부 기준(동일 업체 연간 수의계약 횟수·금액 한도 등)이 따로 있을 수 있어 최종 확인은 발주 기관 계약 담당.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass

from .card import CapabilityCard, load_card

LIMIT_BASIC = 20_000_000
LIMIT_SOLE_QUOTE_PREF = 50_000_000
LIMIT_SMALL_FIRM = 100_000_000

# 2천~1억 구간 수의계약 자격 / 1인 견적 5천만원 자격
SMALL_FIRM_CERTS = ["중소기업확인서"]          # 소기업·소상공인 표시가 있어야 함
PREF_CERTS = ["여성기업확인서", "장애인기업확인서", "사회적기업 인증"]


@dataclass
class Route:
    ok: bool
    route: str
    basis: str
    unlock: str = ""      # 지금은 안 되지만 이 자격이 생기면 열리는 경로


def _status(card: CapabilityCard, name: str) -> str | None:
    for c in card.credentials():
        if c.name == name or name in c.aliases:
            return c.status
    return None


def _is_small(card: CapabilityCard) -> bool:
    return card.company.size in ("소기업", "소상공인") and _status(card, "중소기업확인서") == "보유"


def routes(amount_krw: int, card: CapabilityCard, vat_included: bool = True) -> tuple[int, list[Route]]:
    est = round(amount_krw / 1.1) if vat_included else amount_krw
    small = _is_small(card)
    pref_held = [n for n in PREF_CERTS if _status(card, n) == "보유"]
    pref_pending = [n for n in PREF_CERTS if _status(card, n) in ("신청중", "추진중")]
    out: list[Route] = []

    if est <= LIMIT_BASIC:
        out.append(Route(True, "수의계약 · 1인 견적(우리만 지정 가능)", "추정가격 2천만원 이하 — 자격 무관"))
    elif est <= LIMIT_SOLE_QUOTE_PREF:
        if pref_held:
            out.append(Route(True, "수의계약 · 1인 견적(우리만 지정 가능)", f"{', '.join(pref_held)} — 1인 견적 5천만원까지"))
        else:
            if small:
                out.append(Route(True, "수의계약 · 2인 이상 견적(견적 경쟁)", "소기업 — 2천만원 초과 1억원 이하 수의계약 대상"))
            else:
                out.append(Route(False, "경쟁입찰", "2천만원 초과 — 소기업·여성기업 등 자격 없음"))
            if pref_pending:
                out.append(Route(False, "수의계약 · 1인 견적(우리만 지정 가능)", "", f"{', '.join(pref_pending)} 발급 시 열림"))
    elif est <= LIMIT_SMALL_FIRM:
        if small or pref_held:
            basis = ", ".join((["소기업"] if small else []) + pref_held)
            out.append(Route(True, "수의계약 · 2인 이상 견적(견적 경쟁)", f"{basis} — 5천만원 초과라 1인 견적은 불가"))
        else:
            out.append(Route(False, "경쟁입찰", "2천만원 초과 — 소기업·여성기업 등 자격 없음",
                             f"{', '.join(pref_pending)} 발급 시 2인 견적 수의계약 가능" if pref_pending else ""))
    else:
        out.append(Route(False, "경쟁입찰", "추정가격 1억원 초과 — 금액 기준 수의계약 대상 아님"))

    # 1인 견적 한도 바로 위면 알려 줌: 금액을 나누는 것은 금지(분할 계약), 범위를 조정하는 것만 검토
    if LIMIT_SOLE_QUOTE_PREF < est <= LIMIT_SOLE_QUOTE_PREF * 1.15 and (pref_held or pref_pending):
        out.append(Route(False, "참고", f"추정가격이 1인 견적 상한(5천만원)을 {est - LIMIT_SOLE_QUOTE_PREF:,}원 넘음 — "
                                        "과업 범위를 줄이면 1인 견적 구간. 같은 사업을 나눠 계약하는 것은 분할계약 금지"))
    return est, out


def render(amount_krw: int, card: CapabilityCard, vat_included: bool = True) -> str:
    est, rs = routes(amount_krw, card, vat_included)
    L = [f"- 금액 {amount_krw:,}원 ({'VAT 포함' if vat_included else 'VAT 제외'}) → 추정가격 {est:,}원"]
    for r in rs:
        if r.route == "참고":
            L.append(f"  - ⚠️ {r.basis}")
        elif r.ok:
            L.append(f"  - ✅ {r.route} — {r.basis}")
        elif r.unlock:
            L.append(f"  - 🔓 {r.route} — {r.unlock}")
        else:
            L.append(f"  - ❌ {r.route} — {r.basis}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m capability.sole_source", description="금액별 수의계약 경로")
    ap.add_argument("--card", required=True)
    ap.add_argument("amounts", nargs="+", type=int, help="금액(원). 기본 VAT 포함으로 보고 1.1로 나눔")
    ap.add_argument("--vat-excluded", action="store_true", help="입력 금액이 이미 추정가격(VAT 제외)일 때")
    a = ap.parse_args(argv)
    card = load_card(a.card)
    print("\n".join(render(x, card, not a.vat_excluded) for x in a.amounts))


if __name__ == "__main__":
    main()
