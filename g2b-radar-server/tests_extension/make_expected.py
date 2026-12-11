"""fit.js 시험의 정답(expected.json)을 파이썬 판정으로 만든다. capability/match.py 를 고친 뒤 저장소 최상위에서 실행:
  python g2b-radar-server/tests_extension/make_expected.py
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from capability import load_card  # noqa: E402
M = sys.modules["capability.match"]   # capability.match 로 부르면 같은 이름의 함수가 나오므로 모듈을 직접 꺼냄


class FixedDate(date):
    """업력 계산이 실행한 날에 따라 달라지지 않게 오늘을 고정한다."""
    @classmethod
    def today(cls):
        return cls(2026, 12, 9)


M.date = FixedDate
EX = ROOT / "capability" / "examples"
TITLES = [
    "2027년 재활용사업소 설.추석 등 차량지원을 위한 재활용품 및 잔재물 운송 용역 단가계약",
    "화성직업훈련교도소 음식물류폐기물 처리 용역", "생활폐기물 수집·운반 대행 용역", "제2차 수산부산물 재활용 기본계획",
    "2027 해양환경 교육 체험 프로그램 운영", "청사 전기설비 정기점검", "2027년 재활용품 선별·처리 대행 용역",
    "(긴급)2027년 RFID기반 생물학적 재활용시설(감량기) 유지보수 용역", "하수관로 정비", "",
]
EXTRA = {
    "상투 문구": {"budget_krw": 50000000, "tech_keywords": ["기념품"], "domains": ["홍보"], "eligibility": [
        "나. 「국가를 당사자로 하는 계약에 관한 법률」 제27조 및 동법 시행령 제76조에 의한 부정당업자로 입찰참가자격을 제한 받은 자는 제외",
        "❍ 공고일 기준으로 등록취소, 휴업, 폐업 등 행정처분을 받은 업체는 응모할 수 없으며",
        "입찰금액의 5/100에 해당하는 입찰 보증금을 납부하여야 함",
        "국가종합전자조달시스템 입찰참가자격등록규정에 따라 마감일 전일까지 나라장터에 등록한 자"]},
    "긴 요건·인력·참고": {"tech_keywords": ["굴패각", "해양"], "joint_contract": "단독", "evaluation": "신인도 가점: GR·환경표지 인증, 여성기업",
        "licenses": ["가. 폐기물관리법에 따른 폐기물중간재활용업 또는 폐기물종합재활용업 허가를 받은 업체", "환경마크", "녹색제품"],
        "eligibility": ["① 최근 3년 이내 공공기관을 대상으로 단일 건 5천만원 이상 유사 용역을 수행한 실적이 있는 업체",
                        "(계약예규) 공동계약운용요령", "서류는 사본으로 제출 가능", "업력 3년 초과 7년 이내 기업", "혁신형 중소기업"],
        "personnel": ["책임자: 박사학위 소지자", "디자이너 2인", "투입 인력 교체하고자 할 때는 승인을 받아야 함", "연구원 경력 5년 이상, 증빙 사본", "안전관리자 1인"]},
    "수의계약": {"contract_method": "수의계약(소액)", "licenses": ["벤처기업확인서", "산업디자인전문회사"], "tech_keywords": ["홍보물"], "direct_production": True},
    "빈 공고": {},
}


def main():
    notices = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in [*sorted((EX / "notices").glob("*.json")), *sorted(EX.glob("*.json"))]}
    facts = {**{k: d["facts"] for k, d in notices.items()}, **EXTRA}
    card = load_card(ROOT / "capability" / "cards" / "greenoceans.toml")
    out = {"cases": [], "titles": []}
    for registered in (False, True, None):
        card.g2b_registered = registered
        for name, f in facts.items():
            r = M.match(f, card)
            out["cases"].append({
                "name": name, "registered": registered, "facts": f,
                "verdict": r.verdict, "why": r.verdict_reason, "fit": r.fit_score, "joint": r.joint_allowed,
                # 길이가 같은 키워드의 순서는 set 이라 실행마다 달라질 수 있어 정렬해 둔다
                "matched": sorted(r.matched_keywords), "missing": sorted(r.missing_keywords), "excluded": r.excluded_hits,
                "checks": [[c.item, c.kind, c.result, c.reason, c.blocker, c.partner_fixable] for c in r.checks],
                "partner_needs": r.partner_needs, "to_review": r.to_review, "notes": r.notes, "summary": r.summary})
    for limit in (None, 100_000_000):
        card.preferences.max_budget_krw = limit
        for t in [*TITLES, *(d.get("title", "") for d in notices.values())]:
            q = M.quick_screen(t, card, budget=200_000_000)
            out["titles"].append({"title": t, "limit": limit, "label": q["label"], "keywords": sorted(q["keywords"]),
                                  "reason": None if q["label"] == "관심" else q["reason"]})
    path = Path(__file__).with_name("expected.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out['cases'])}건 판정, {len(out['titles'])}건 1차 판정 저장")


if __name__ == "__main__":
    main()
