import json
from datetime import date
from pathlib import Path

from capability.card import CapabilityCard, load_card
from capability.match import MET, UNMET, UNKNOWN, match

ROOT = Path(__file__).resolve().parents[1]
CARD_FILE = load_card(ROOT / "cards" / "greenoceans.toml")   # 실제 카드(나라장터 미등록)
CARD = CARD_FILE.model_copy(deep=True)
CARD.g2b_registered = True     # 대부분의 판정 시험은 등록 상태 기준
TODAY = date(2026, 12, 9)


def with_cert(*names, status="보유"):
    c = CARD.model_copy(deep=True)
    for x in c.certifications:
        if x.name in names:
            x.status = status
    return c


def facts(name):
    return json.loads((ROOT / "examples" / "notices" / f"{name}.json").read_text(encoding="utf-8"))["facts"]


def test_card_loads():
    assert CARD.company.name == "그린오션스"
    assert "굴패각" in CARD.all_keywords()
    assert "굴 껍데기" in CARD.all_keywords()      # 동의어 포함


def test_fit_notice_waits_when_certificate_unconfirmed():
    r = match(facts("a"), with_cert("중소기업확인서", status="확인필요"), today=TODAY)
    assert r.verdict == "검토 필요" and "중소기업" in r.verdict_reason


def test_fit_notice_is_go_with_certificate():
    r = match(facts("a"), CARD, today=TODAY)
    assert r.verdict == "Go" and r.fit_score >= 0.8


def test_small_firm_meets_small_business_restriction():
    f = {"eligibility": ["소기업·소상공인"], "sme_only": True, "tech_keywords": ["홍보물"]}
    r = match(f, CARD, today=TODAY)
    assert len(r.checks) == 1 and r.checks[0].result == MET


def test_research_notice_needs_consortium():
    r = match(facts("b"), CARD, today=TODAY)
    assert r.verdict == "조건부 Go(컨소시엄)"
    assert any("학술연구용역" in x for x in r.partner_needs)


def test_region_mismatch_is_no_go():
    r = match(facts("c"), CARD, today=TODAY)
    assert r.verdict == "No-Go"
    assert any(c.kind == "지역" and c.result == UNMET for c in r.checks)


def test_pending_certification_is_not_met():
    f = {"licenses": ["여성기업확인서"], "tech_keywords": ["굴패각"], "joint_contract": None}
    r = match(f, CARD, today=TODAY)
    c = r.checks[0]
    assert c.result == "부분" and "신청중" in c.reason
    assert r.verdict == "검토 필요"      # 공동수급 허용 여부를 모르면 단정하지 않음


def test_unknown_values_are_not_guessed():
    card = CapabilityCard.model_validate({"company": {"name": "빈 카드"}})
    r = match({"region_limit": "경상남도", "sme_only": True, "tech_keywords": ["굴패각"]}, card)
    assert all(c.result == UNKNOWN for c in r.checks)
    assert r.verdict != "Go"


def test_region_short_names():
    r = match({"region_limit": "부산·울산·경남", "tech_keywords": ["굴패각"]}, CARD)
    assert r.checks[0].result == MET


def test_business_age_two_standards():
    from capability.match import business_age
    a = business_age("2021-11-02", TODAY)
    assert a["is_startup"] and a["startup_until"] == "2028-11-01"
    assert a["kstartup_stage"].startswith("도약")


def test_numeric_age_condition():
    f = {"eligibility": ["공고일 기준 창업 3년 이내 기업"], "tech_keywords": ["굴패각"]}
    r = match(f, CARD, today=TODAY)
    assert r.checks[0].kind == "업력" and r.checks[0].result == UNMET
    f = {"eligibility": ["업력 3년 초과 7년 이내 기업"], "tech_keywords": ["굴패각"]}
    assert match(f, CARD, today=TODAY).checks[0].result == MET


def test_startup_certificate_separate_from_sme():
    f = {"eligibility": ["중소기업창업 지원법에 따른 창업기업(창업기업확인서 제출)"], "tech_keywords": ["굴패각"]}
    r = match(f, CARD, today=TODAY)
    assert r.checks[0].result == MET
    r = match(f, with_cert("창업기업확인서", status="확인필요"), today=TODAY)
    assert r.checks[0].result == UNKNOWN and "2028-11-01" in r.checks[0].reason


def test_pending_venture_blocks_until_issued():
    f = {"eligibility": ["벤처기업확인서 보유 기업"], "tech_keywords": ["굴패각"], "joint_contract": "공동수급 허용"}
    r = match(f, CARD, today=TODAY)
    assert r.verdict == "검토 필요" and "벤처기업확인서" in r.verdict_reason


def test_sole_source_routes_women_cert():
    from capability.sole_source import routes
    est, rs = routes(33_000_000, CARD)                      # 추정가격 3천만원
    assert est == 30_000_000
    assert rs[0].ok and "2인 이상" in rs[0].route           # 소기업: 견적 경쟁 수의
    assert any("여성기업확인서 발급 시" in r.unlock for r in rs)
    est, rs = routes(33_000_000, with_cert("여성기업확인서"))
    assert rs[0].ok and "1인 견적" in rs[0].route            # 여성기업: 우리만 지정 가능
    est, rs = routes(66_000_000, with_cert("여성기업확인서"))
    assert "2인 이상" in rs[0].route                         # 5천만원 초과는 여성기업도 2인 견적
    est, rs = routes(121_000_000, with_cert("여성기업확인서"))
    assert not rs[0].ok and rs[0].route == "경쟁입찰"


def test_catalog_alias_matches_card_cert():
    from capability import certs
    assert certs.find("환경마크").id == "eco_label"
    assert certs.find("중소기업").id == "sme"            # '중소기업 기술개발제품 성능인증'에 걸리지 않음
    assert certs.card_cert(CARD, certs.find("GR")).status == "추진중"


def test_green_product_group_any_member():
    f = {"licenses": ["녹색제품(환경표지·GR·저탄소) 인증 제품"], "tech_keywords": ["재활용"], "joint_contract": "공동수급 허용"}
    assert match(f, CARD, today=TODAY).checks[0].result == "부분"          # GR 추진중
    c = with_cert("GR 우수재활용제품 인증")
    assert match(f, c, today=TODAY).checks[0].result == MET               # 묶음 중 하나 보유로 충족


def test_innovative_sme_group_not_partner_fixable():
    f = {"eligibility": ["혁신형 중소기업(벤처·이노비즈·메인비즈)"], "tech_keywords": ["굴패각"], "joint_contract": "공동수급 허용"}
    r = match(f, CARD, today=TODAY)
    assert r.checks[0].partner_fixable is False and r.verdict == "검토 필요"


def test_evaluation_bonus_certs_flagged():
    f = {"evaluation": "신인도 가점: GR·환경표지 인증", "tech_keywords": ["굴패각"]}
    rv = match(f, CARD, today=TODAY).to_review
    assert any("환경표지" in x for x in rv) and any("GR" in x for x in rv)


def test_roadmap_gates():
    from capability.certs import roadmap
    text = roadmap(CARD, TODAY)
    assert "업력 3년 이상 — 충족" in text and "선행 인증 없음" in text


def test_gap_analysis_company_and_products():
    from capability.gap import analyze, OK, NO, WAIT
    gaps = analyze(CARD, TODAY)
    by = {(g.target_id, g.subject): g for g in gaps}
    inno = by[("innobiz", "그린오션스")]
    assert [l.result for l in inno.lines[:2]] == [OK, OK]            # 중소기업·업력 3년
    rd = by[("innovation_rd", "그린오션스")]
    assert rd.status == "미보유" and rd.lines[0].result == NO          # 완료 R&D 없음
    gr_products = [g for g in gaps if g.target_id == "gr"]
    assert len(gr_products) == 3 and all(g.status == "진행 중" for g in gr_products)
    ep = by[("excellent_procurement", "그린오션스")]
    assert ep.lines[1].result == WAIT                                  # 품질요건: GR 추진중(제품)


def test_gap_updates_when_card_changes():
    from capability.gap import analyze, OK
    c = CARD.model_copy(deep=True)
    c.products[0].test_report = True
    g = next(x for x in analyze(c, TODAY) if x.target_id == "innovation_prototype")
    assert any(l.text.startswith("성능 근거") and l.result == OK for l in g.lines)


def test_gap_eco_label_candidates():
    from capability.gap import analyze
    g = next(x for x in analyze(CARD, TODAY) if x.target_id == "eco_label" and "타일" in x.subject)
    assert any("EL745" in e for e in g.extra)


def test_unregistered_g2b_blocks_bids_until_registered():
    r = match(facts("a"), CARD_FILE, today=TODAY)
    assert r.verdict == "Go(등록 후)" and "나라장터" in r.verdict_reason
    r = match(facts("n"), CARD_FILE, today=TODAY)           # 소액 견적도 나라장터 등록 필요
    assert r.verdict == "Go(등록 후)"
    r = match(facts("c"), CARD_FILE, today=TODAY)           # 지역 제한은 등록과 무관하게 No-Go
    assert r.verdict == "No-Go"


def test_tile_recycled_content_recorded():
    from capability.gap import analyze, OK, NO
    g = next(x for x in analyze(CARD_FILE, TODAY) if x.target_id == "gr" and "타일" in x.subject)
    res = {l.text[:6]: l.result for l in g.lines}
    assert res["재활용 원료"] == OK and res["품질기준 시"] == NO


# ---- 데모 영상에서 나온 문제 재현 (2026-12-11) ----
def test_video_notice_hides_reference_and_procedure_lines():
    import json
    from capability.match import UNKNOWN
    d = json.load(open(Path(__file__).parent.parent / "examples" / "notice_v_video.json"))
    card = CARD_FILE
    r = match(d["facts"], card, d["cid"], d["title"])
    items = [c.item for c in r.checks]
    assert not any("공동계약운용요령" in x for x in items)          # 근거 규정 이름은 요건이 아님
    assert not any("사본으로 제출" in x for x in items)              # 제출 절차 안내도 요건이 아님
    assert sum(c.result == UNKNOWN for c in r.checks) <= 1           # 물음표 줄줄이 → 한 줄
    assert any("공동계약운용요령" in x for x in r.notes)
    assert len(r.summary) == 3 and r.summary[0].startswith("결론:")
    assert "경상국립대" in r.summary[2] and "나라장터" in r.summary[2]


def test_quick_screen_titles_from_demo():
    from capability import quick_screen
    card = CARD_FILE
    out = {t: quick_screen(t, card)["label"] for t in [
        "2027년 재활용사업소 설.추석 등 차량지원을 위한 재활용품 및 잔재물 운송 용역 단가계약",
        "화성직업훈련교도소 음식물류폐기물 처리 용역",
        "생활폐기물 수집·운반 대행 용역",
        "제2차 수산부산물 재활용 기본계획",
        "2027 해양환경 교육 체험 프로그램 운영",
        "청사 전기설비 정기점검",
        "2027년 재활용품 선별·처리 대행 용역",
        "(긴급)2027년 RFID기반 생물학적 재활용시설(감량기) 유지보수 용역"]}
    assert out["2027년 재활용품 선별·처리 대행 용역"] == "제외"
    assert out["(긴급)2027년 RFID기반 생물학적 재활용시설(감량기) 유지보수 용역"] == "제외"
    assert out["2027년 재활용사업소 설.추석 등 차량지원을 위한 재활용품 및 잔재물 운송 용역 단가계약"] == "제외"
    assert out["화성직업훈련교도소 음식물류폐기물 처리 용역"] == "제외"
    assert out["생활폐기물 수집·운반 대행 용역"] == "제외"
    assert out["제2차 수산부산물 재활용 기본계획"] == "관심"
    assert out["2027 해양환경 교육 체험 프로그램 운영"] == "관심"
    assert out["청사 전기설비 정기점검"] == "보류"


def test_boilerplate_clauses_are_not_blockers():
    facts = {"budget_krw": 50000000, "eligibility": [
        "나. 「국가를 당사자로 하는 계약에 관한 법률」 제27조 및 동법 시행령 제76조에 의한 부정당업자로 입찰참가자격을 제한 받은 자는 제외",
        "❍ 공고일 기준으로 등록취소, 휴업, 폐업 등 행정처분을 받은 업체는 응모할 수 없으며",
        "입찰금액의 5/100에 해당하는 입찰 보증금을 납부하여야 함",
        "국가종합전자조달시스템 입찰참가자격등록규정에 따라 마감일 전일까지 나라장터에 등록한 자"],
        "tech_keywords": ["기념품"], "domains": ["홍보"]}
    r = match(facts, CARD_FILE, "t", "판촉물 제작")
    assert [c.item for c in r.checks if c.blocker and c.result != MET] == ["나라장터 입찰참가자격 등록"]
    assert len(r.notes) == 4
