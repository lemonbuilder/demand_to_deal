"""공고 요구사항 × 역량 카드 매칭 (규칙 단계).

입력: B2G Radar 공고의 facts(요소 추출 결과, /api/notice/{cid} 응답의 'facts')와 역량 카드.
출력: 요건별 판정(충족·부분·미충족·확인 필요), 분야 적합도, 참여 판단(Go/조건부/No-Go/검토 필요), 파트너 조건.

원칙
- 규칙으로 확실히 가를 수 있는 것(지역·중소기업·면허·인증·직접생산)만 판정한다.
- 문장형 자격요건·유사실적처럼 해석이 필요한 것은 '확인 필요'로 넘기고, 스킬(LLM) 단계에서 판단한다.
- 카드에 값이 없으면 추측하지 않고 '확인 필요'로 둔다.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from . import certs
from .card import CapabilityCard, Credential

MET, PARTIAL, UNMET, UNKNOWN = "충족", "부분", "미충족", "확인 필요"

REGIONS = {
    "서울특별시": ["서울"], "부산광역시": ["부산"], "대구광역시": ["대구"], "인천광역시": ["인천"],
    "광주광역시": ["광주"], "대전광역시": ["대전"], "울산광역시": ["울산"], "세종특별자치시": ["세종"],
    "경기도": ["경기"], "강원특별자치도": ["강원", "강원도"], "충청북도": ["충북"], "충청남도": ["충남"],
    "전북특별자치도": ["전북", "전라북도"], "전라남도": ["전남"], "경상북도": ["경북"], "경상남도": ["경남"],
    "제주특별자치도": ["제주"],
}
SME_SIZES = {"소상공인", "소기업", "중소기업"}
JOINT_OK = re.compile(r"허용|가능|공동수급|공동이행|분담이행|의무")
JOINT_NO = re.compile(r"불허|불가|허용하지|허용 안|단독")


@dataclass
class Check:
    item: str            # 요건(공고 원문 그대로)
    kind: str            # 지역·중소기업·직접생산·면허/인증·자격요건·인력
    result: str          # 충족·부분·미충족·확인 필요
    reason: str
    blocker: bool = False         # 미충족이면 참여 불가로 이어지는 요건
    partner_fixable: bool = False  # 공동수급 파트너로 채울 수 있는 요건


@dataclass
class MatchReport:
    cid: str
    title: str
    verdict: str                       # Go · 조건부 Go(컨소시엄) · No-Go · 검토 필요
    verdict_reason: str
    fit_score: float                   # 0~1, 공고 기술 키워드·분야 중 우리 역량과 겹치는 비율
    matched_keywords: list[str]
    missing_keywords: list[str]
    excluded_hits: list[str]
    checks: list[Check] = field(default_factory=list)
    partner_needs: list[str] = field(default_factory=list)
    joint_allowed: bool | None = None
    budget_note: str = ""
    to_review: list[str] = field(default_factory=list)   # 스킬(LLM) 단계에서 판단할 것
    summary: list[str] = field(default_factory=list)     # 화면 맨 위 세 줄: 결론 · 막힌 것 · 해결 방법
    notes: list[str] = field(default_factory=list)       # 요건이 아닌 참고 문구·절차 안내(판정에서 뺀 것)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------- 문자열 도우미 ----------------
def _n(s: str) -> str:
    return re.sub(r"[\s·ㆍ・\-_/()（）\[\]]", "", (s or "").lower())


def _hit(a: str, b: str) -> bool:
    """두 표현이 같은 것을 가리키는지(띄어쓰기·기호 무시, 한쪽이 다른 쪽을 포함)."""
    a, b = _n(a), _n(b)
    return bool(a and b) and (a in b or b in a)


def _cover_hit(cover: str, req: str) -> bool:
    """파트너가 맡을 수 있는 항목이 요건에 해당하는지. 두 글자짜리('연구')는 너무 넓어서 제외."""
    return len(_n(cover)) >= 3 and _hit(cover, req)


def _region_names(region: str) -> list[str]:
    for full, shorts in REGIONS.items():
        if _hit(region, full) or any(_n(region) == _n(s) for s in shorts):
            return [full, *shorts]
    return [region] if region else []


def _cred_match(req: str, creds: list[Credential], card: CapabilityCard | None = None) -> Credential | None:
    for c in creds:
        if any(_hit(req, name) for name in [c.name, *c.aliases]):
            return c
    if card is not None:   # 공고 표현이 카탈로그 별칭일 때(예: '환경마크' ↔ 카드의 '환경표지 인증')
        cert = certs.find(req)
        if cert:
            return certs.card_cert(card, cert)
    return None


def _in_text(name: str, text: str) -> bool:
    """인증 이름이 문장에 나오는지. 'GR'·'NEP' 같은 영문 약어는 다른 영문 단어 일부로 걸리지 않게 경계를 본다."""
    k, t = _n(name), _n(text)
    if len(k) < 2:
        return False
    if k.isascii():
        return re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", t) is not None
    return k in t


GROUP_COMPANY = {"혁신형 중소기업"}   # 회사 자체 자격 → 공동수급 파트너로 대신 못 함


def _check_group(item: str, group: str, card: CapabilityCard, kind: str) -> Check:
    st, held, pending = certs.group_status(card, group)
    fixable = group not in GROUP_COMPANY
    members = ", ".join(c.name for c in certs.catalog() if group in c.groups)
    if st == "보유":
        return Check(item, kind, MET, f"'{group}' 충족 — {', '.join(held)}")
    if st == "진행":
        return Check(item, kind, PARTIAL, f"'{group}' — {', '.join(pending)}, 마감 전 발급돼야 함",
                     blocker=True, partner_fixable=fixable)
    return Check(item, kind, UNMET, f"'{group}'({members}) 중 보유 없음", blocker=True, partner_fixable=fixable)


# ---------------- 요건별 판정 ----------------
def _check_region(limit: str | None, card: CapabilityCard) -> Check | None:
    if not limit:
        return None
    if not card.company.hq_region:
        return Check(limit, "지역", UNKNOWN, "카드에 본점 소재지가 없음", blocker=True)
    names = _region_names(card.company.hq_region)
    if any(_n(x) in _n(limit) for x in names):
        return Check(limit, "지역", MET, f"본점 소재지 {card.company.hq_region} 포함")
    return Check(limit, "지역", UNMET, f"본점 소재지 {card.company.hq_region}가 제한 지역에 없음",
                 blocker=True, partner_fixable=False)


# 기업 자격 확인서: 공고 표현 → 카드 인증 이름(핵심어). 회사 자체 자격이라 공동수급 파트너로 대신할 수 없다.
QUALS = [
    ("소상공인", re.compile(r"소상공인"), "소상공인확인서"),
    ("소기업", re.compile(r"(?<!중)소기업(?!\s*·?\s*소상공인만)"), "중소기업확인서"),
    ("중소기업", re.compile(r"중소기업(?!\s*창업\s*지원법)|중기업"), "중소기업확인서"),
    ("창업기업", re.compile(r"창업기업|창업\s*\d+\s*년\s*이내|업력\s*\d+\s*년\s*이내"), "창업기업확인서"),
    ("벤처기업", re.compile(r"벤처기업|벤처\s*확인"), "벤처기업확인서"),
    ("여성기업", re.compile(r"여성기업"), "여성기업확인서"),
    ("사회적기업", re.compile(r"사회적기업|사회적경제기업"), "사회적기업 인증"),
    ("장애인기업", re.compile(r"장애인기업"), "장애인기업확인서"),
]
STARTUP_YEARS = 7   # 중소기업창업 지원법상 창업기업: 업력 7년 이내 (신산업 창업분야는 10년)
NEW_FIRM_YEARS = 1.5  # 적격심사 신인도 '설립 1년 6개월 미만 신설기업' 구간


def business_age(founded: str, today: date) -> dict | None:
    """업력과 두 가지 구분.
    - 조달(공공구매) 기준: 창업기업 = 7년 이내 한 구간. 3·5년 구분은 조달 자격에 쓰이지 않음
    - K-Startup(창업지원사업) 기준: 예비 / 초기(3년 이내) / 도약(3년 초과 7년 이내) / 7년 초과
    """
    try:
        d = date.fromisoformat(founded)
    except (ValueError, TypeError):
        return None
    y = (today - d).days / 365.25
    until = d.replace(year=d.year + STARTUP_YEARS) - timedelta(days=1)   # '7년이 지나지 아니한' 마지막 날
    stage = "초기(3년 이내)" if y <= 3 else "도약(3년 초과 7년 이내)" if y <= 7 else "7년 초과"
    return {"years": round(y, 1), "startup_until": until.isoformat(), "is_startup": y <= STARTUP_YEARS,
            "new_firm": y < NEW_FIRM_YEARS, "kstartup_stage": stage}


AGE_RX = re.compile(r"(?:창업|업력|설립|사업\s*개시)[^\d]{0,12}?(?:(\d+)\s*년\s*초과\s*)?(\d+(?:\.\d+)?)\s*년\s*(이내|이하|미만|이상|초과)")


def _check_age(item: str, card: CapabilityCard, today: date) -> Check | None:
    """공고 문장에 숫자로 적힌 업력 조건(예: '창업 3년 이내', '업력 3년 초과 7년 이내')."""
    m = AGE_RX.search(item)
    if not m:
        return None
    age = business_age(card.company.founded, today)
    if not age:
        return Check(item, "업력", UNKNOWN, "카드에 설립일 없음", blocker=True)
    lo, n, op = m.group(1), float(m.group(2)), m.group(3)
    y = age["years"]
    ok = {"이내": y <= n, "이하": y <= n, "미만": y < n, "이상": y >= n, "초과": y > n}[op]
    if lo:
        ok = ok and y > float(lo)
    return Check(item, "업력", MET if ok else UNMET,
                 f"업력 {y}년 (설립 {card.company.founded})", blocker=True)


def _years_since(ymd: str, today: date) -> float | None:
    try:
        d = date.fromisoformat(ymd)
    except ValueError:
        return None
    return (today - d).days / 365.25


def find_quals(text: str) -> list[str]:
    """요건 문장에 나오는 기업 자격(중소기업·창업기업·벤처기업 …). 소기업·소상공인이 있으면 중소기업은 빼고 더 좁은 쪽만."""
    found = [k for k, rx, _ in QUALS if rx.search(text or "")]
    if "소기업" in found and "중소기업" in found and re.search(r"(?<!중)소기업", text):
        found.remove("중소기업")
    if "소상공인" in found and "소기업" in found:
        found.remove("소상공인")   # '소기업·소상공인' 제한은 소기업이면 충족(소상공인은 소기업에 포함)
    return found


def _check_qual(item: str, key: str, card: CapabilityCard, today: date) -> Check:
    cert_name = dict((k, c) for k, _, c in QUALS)[key]
    cred = next((c for c in card.credentials() if _hit(cert_name, c.name) or any(_hit(cert_name, a) for a in c.aliases)), None)
    kind = "기업 자격"

    def by_fact() -> str | None:
        """확인서가 없을 때 카드 사실로 해당 가능성만 짚는다(충족으로 치지 않음)."""
        if key == "창업기업" and card.company.founded:
            age = business_age(card.company.founded, today)
            if age:
                if age["is_startup"]:
                    return f"업력 {age['years']}년 — 창업기업 해당({age['startup_until']} 까지), 확인서 필요"
                return f"업력 {age['years']}년 — 창업기업({STARTUP_YEARS}년 이내) 기준 초과"
        if key in ("중소기업", "소기업", "소상공인") and card.company.size:
            ok = card.company.size in SME_SIZES and not (key == "소기업" and card.company.size == "중소기업") \
                and not (key == "소상공인" and card.company.size != "소상공인")
            return f"카드 기업 규모 '{card.company.size}'" + (" — 해당 가능, 확인서 보유 확인" if ok else " — 기준과 다를 수 있음")
        return None

    if cred and cred.status == "보유":
        if key == "소기업" and card.company.size == "중소기업":
            return Check(item, kind, UNKNOWN, "중소기업확인서 보유 — 소기업 구분인지 확인", blocker=True)
        return Check(item, kind, MET, f"{cred.name} 보유")
    if cred and cred.status in ("신청중", "추진중"):
        return Check(item, kind, PARTIAL, f"{cred.name} {cred.status} — 마감 전 발급돼야 참여 가능", blocker=True)
    if key == "창업기업":
        fact = by_fact()
        if fact and "초과" in fact:
            return Check(item, kind, UNMET, fact, blocker=True)
    fact = by_fact()
    if cred and cred.status == "확인필요":
        return Check(item, kind, UNKNOWN, f"{cred.name} 보유 여부 확인" + (f" ({fact})" if fact else ""), blocker=True)
    if cred and cred.status == "만료":
        return Check(item, kind, UNMET, f"{cred.name} 만료 — 재발급 필요", blocker=True)
    if fact:
        return Check(item, kind, UNKNOWN, fact, blocker=True)
    return Check(item, kind, UNKNOWN, f"카드에 {cert_name} 없음 — 보유 여부 확인", blocker=True)


def _check_direct(direct: bool | None, card: CapabilityCard) -> Check | None:
    if not direct:
        return None
    dp = card.production.direct_production
    if dp is True:
        return Check("직접생산확인", "직접생산", MET, "직접생산확인 보유")
    if dp is False:
        return Check("직접생산확인", "직접생산", UNMET, "직접생산확인 없음", blocker=True, partner_fixable=True)
    return Check("직접생산확인", "직접생산", UNKNOWN,
                 f"카드에 보유 여부 없음 ({card.production.mode or '생산 방식 미기재'})", blocker=True, partner_fixable=True)


def _check_credential(req: str, card: CapabilityCard, kind: str) -> Check:
    c = _cred_match(req, card.credentials(), card)
    if c is None:
        cert = certs.find(req)
        how = certs.gate_check(cert, card, date.today()) if cert else ""
        return Check(req, kind, UNMET, "카드에 해당 면허·인증 없음" + (f" ({cert.name}: {how})" if how else ""),
                     blocker=True, partner_fixable=True)
    if c.status == "보유":
        return Check(req, kind, MET, f"{c.name} 보유")
    if c.status in ("신청중", "추진중"):
        return Check(req, kind, PARTIAL, f"{c.name} {c.status} — 마감 전 발급 여부 확인",
                     blocker=True, partner_fixable=True)
    return Check(req, kind, UNMET, f"{c.name} {c.status}", blocker=True, partner_fixable=True)


_GENERIC_ELIG = re.compile(r"국가종합전자조달|나라장터|입찰참가자격\s*등록|부정당|국가계약법|시행령\s*제\s*1[23]조|청렴계약")


def _check_eligibility(item: str, card: CapabilityCard, today: date) -> Check:
    """문장형 자격요건. 지역·중소기업·직접생산처럼 규칙으로 가를 수 있는 것만 판정, 나머지는 '확인 필요'."""
    if _GENERIC_ELIG.search(item):
        if card.g2b_registered is False:
            return Check(item, "자격요건", PARTIAL, "나라장터 입찰참가자격 미등록 — 입찰 마감 전 등록하면 해결", blocker=True)
        if card.g2b_registered is None:
            return Check(item, "자격요건", MET, "일반 입찰참가 요건(나라장터 등록 기업이면 충족 — 카드에 등록 여부 기록 권장)")
        return Check(item, "자격요건", MET, "나라장터 입찰참가자격 등록")
    if re.search(r"직접생산", item):
        return _check_direct(True, card) or Check(item, "자격요건", UNKNOWN, "")
    if re.search(r"소재|주된 영업소|본점", item) and any(_n(x) in _n(item) for full, s in REGIONS.items() for x in [full, *s]):
        c = _check_region(item, card)
        c.kind = "자격요건"
        return c
    c = _cred_match(item, card.credentials(), card)
    if c:
        return _check_credential(item, card, "자격요건")
    return Check(item, "자격요건", UNKNOWN, "문장형 요건 — 해석 필요", blocker=True)


# 요건이 아니라 근거 규정 이름·제출 절차 안내인 문장 — 판정 줄에서 빼고 참고로만 둔다
_REF_ONLY = re.compile(
    r"^\s*[\d.)\s]*\(?(계약예규|기획재정부|조달청|행정안전부)[^)]*\)?\s*[^,.]{0,30}(요령|기준|규정|지침|고시|법률|시행령|시행규칙)\s*$"
    r"|(에 따름|에 따른다|을 따름|를 따름|준용|참조|참고)\s*\.?$")
_PROCEDURE = re.compile(r"사본|원본|제출 시|제출하여야|제출 가능|날인|서식|양식|교체하고자|승인을 받아|변경 시|별첨|첨부")


# 거의 모든 공고에 들어가는 상투 문구(부정당업자 아님, 계약법 요건, 나라장터 등록 규정 안내, 보증금 등)
_BOILER = re.compile(r"부도|파산|영업정지|결격|불이익|입찰\s*보증금|보증보험|이의가 없음|확약|무효입니다|무효로|등록취소|휴업|폐업|워크아웃|법정관리")


def is_boilerplate(item: str) -> bool:
    return bool(_GENERIC_ELIG.search(item) or _BOILER.search(item))


def is_reference(item: str) -> bool:
    return bool(_REF_ONLY.search(item))


def is_procedure(item: str) -> bool:
    return bool(_PROCEDURE.search(item))


def _check_person(req: str, card: CapabilityCard) -> Check:
    have = [(p.role, x) for p in card.people for x in p.credentials + p.expertise]
    for role, x in have:
        if _hit(x, req) or (len(_n(x)) >= 2 and _n(x) in _n(req)):
            return Check(req, "인력", PARTIAL, f"{role}({x}) 해당 가능 — 경력 연수·참여율 확인", partner_fixable=True)
    for p in card.partners:
        if any(_cover_hit(c, req) for c in p.covers):
            return Check(req, "인력", UNMET, f"내부 인력 없음, {p.name}에서 보완 가능", partner_fixable=True)
    return Check(req, "인력", UNKNOWN, "해당 인력 확인 필요", partner_fixable=True)


# ---------------- 분야 적합도 ----------------
def _fit(facts: dict, card: CapabilityCard) -> tuple[float, list[str], list[str], list[str]]:
    wanted = [k for k in (facts.get("tech_keywords") or []) + (facts.get("domains") or []) if k]
    ours = card.all_keywords()
    body = " ".join(filter(None, [facts.get("summary"), facts.get("task_scope"), " ".join(facts.get("deliverables") or [])]))
    matched = [w for w in wanted if any(_hit(w, o) for o in ours)]
    missing = [w for w in wanted if w not in matched]
    # 요약·과업에만 나오는 우리 키워드도 근거로 본다(키워드 목록이 짧은 공고 대비). 이미 겹친 것과 같은 말은 뺀다
    extra, seen = [], [_n(m) for m in matched]
    for o in sorted(ours, key=len, reverse=True):
        no = _n(o)
        if len(no) >= 2 and no in _n(body) and not any(no in x or x in no for x in seen):
            extra.append(o)
            seen.append(no)
    extra = extra[:5]
    score = len(matched) / len(wanted) if wanted else 0.0
    if extra:
        score = min(1.0, score + 0.1 * min(len(extra), 3))
    excluded = [x for x in card.preferences.exclude_keywords if _n(x) in _n(body + " ".join(wanted))]
    return round(score, 2), matched + extra, missing, excluded


def _joint(facts: dict) -> bool | None:
    j = facts.get("joint_contract")
    if not j:
        return None
    if JOINT_NO.search(j):
        return False
    return True if JOINT_OK.search(j) else None


# ---------------- 종합 ----------------
def unknown_block(checks: list[Check]) -> bool:
    return any(c.blocker and c.result == UNKNOWN for c in checks)


def match(facts: dict, card: CapabilityCard, cid: str = "", title: str = "", today: date | None = None) -> MatchReport:
    today = today or date.today()
    checks: list[Check] = []
    region_done = direct_done = False
    quals_done: set[str] = set()
    notes: list[str] = []

    def add_quals(text: str, label: str | None = None) -> bool:
        ks = [k for k in find_quals(text) if k not in quals_done]
        for k in ks:
            quals_done.add(k)
            checks.append(_check_qual(label or text, k, card, today))
        return bool(find_quals(text))

    c = _check_region(facts.get("region_limit"), card)
    if c:
        checks.append(c)
        region_done = True
    if facts.get("sme_only"):
        # 공고 원문에 소기업·소상공인이 있으면 더 좁은 쪽으로 판정
        txt = " ".join(facts.get("eligibility") or [])
        narrow = [k for k in find_quals(txt) if k in ("소기업", "소상공인")]
        add_quals(narrow[0] if narrow else "중소기업", f"{narrow[0] if narrow else '중소기업'} 제한")
    c = _check_direct(facts.get("direct_production"), card)
    if c:
        checks.append(c)
        direct_done = True
    for lic in facts.get("licenses") or []:
        gs = certs.groups_in(lic)
        if gs:
            checks.append(_check_group(lic, gs[0], card, "면허/인증"))
        elif not add_quals(lic):
            checks.append(_check_credential(lic, card, "면허/인증"))
    for e in facts.get("eligibility") or []:
        a = _check_age(e, card, today)
        if a:
            checks.append(a)
            quals_done.add("창업기업")   # 숫자로 준 업력 조건이 우선
            continue
        gs = certs.groups_in(e)
        if gs:
            checks.append(_check_group(e, gs[0], card, "자격요건"))
            continue
        if find_quals(e):
            add_quals(e)
            continue
        if region_done and re.search(r"소재|주된 영업소|본점", e):
            continue
        if direct_done and "직접생산" in e:
            continue
        if is_reference(e) or is_procedure(e) or is_boilerplate(e):
            notes.append(e)   # 나라장터 등록 여부는 아래에서 한 줄로 따로 판정
            continue
        c = _check_eligibility(e, card, today)
        if not any(_n(c.item) == _n(x.item) for x in checks):
            checks.append(c)
    unknown_people = []
    for p in facts.get("personnel") or []:
        if is_procedure(p) and not re.search(r"자격|경력\s*\d|년 이상|기술사|박사|석사|기사", p):
            notes.append(p)
            continue
        c = _check_person(p, card)
        if c.result == UNKNOWN:
            unknown_people.append(p)
        else:
            checks.append(c)
    if unknown_people:
        # 확인 안 되는 인력 조건은 한 줄로 묶는다(줄마다 물음표가 붙으면 핵심이 묻힘)
        checks.append(Check(f"투입 인력 조건 {len(unknown_people)}건", "인력", UNKNOWN,
                            "공고문에서 자격·경력 확인 필요 — " + " / ".join(x[:40] for x in unknown_people),
                            partner_fixable=True))
    if card.g2b_registered is True and any(_GENERIC_ELIG.search(x) for x in notes) and not any("나라장터" in c.reason for c in checks):
        checks.insert(0, Check("나라장터 입찰참가자격 등록", "자격요건", MET, "등록 기업"))
    if card.g2b_registered is False and not any("나라장터" in c.reason for c in checks):
        # 입찰뿐 아니라 전자견적·수의계약도 나라장터 등록 업체와 하는 것이 일반적
        checks.insert(0, Check("나라장터 입찰참가자격 등록", "자격요건", PARTIAL,
                               "미등록 — 나라장터 입찰·전자견적은 등록 업체만 참여, 마감 전 등록하면 해결", blocker=True))

    fit, matched, missing, excluded = _fit(facts, card)
    joint = _joint(facts)
    if re.search(r"수의", facts.get("contract_method") or ""):
        # 수의계약은 공동수급이 없다 → 부족 요건을 파트너로 채울 수 없음
        joint = False
        for c in checks:
            c.partner_fixable = False

    hard = [c for c in checks if c.blocker and c.result == UNMET and not c.partner_fixable]
    fixable = [c for c in checks if c.blocker and c.result in (UNMET, PARTIAL) and c.partner_fixable]
    unknown = [c for c in checks if c.result == UNKNOWN]
    pending_all = [c for c in checks if c.blocker and c.result == PARTIAL and not c.partner_fixable]
    reg = [c for c in pending_all if "나라장터" in c.reason]       # 나라장터 미등록: 우리가 바로 해결 가능
    pending = [c for c in pending_all if c not in reg]

    partner_needs = []
    for c in checks:
        if c.kind == "인력" and c.result == PARTIAL:
            continue  # 내부 인력으로 될 가능성이 있으면 파트너 조건에 넣지 않는다
        if c.partner_fixable and (c.result in (UNMET, PARTIAL) or (c.result == UNKNOWN and c.blocker)):
            src = [p.name for p in card.partners if any(_cover_hit(x, c.item) for x in p.covers)]
            partner_needs.append(f"{c.item} — " + (f"후보: {', '.join(src)}" if src else "보유 업체 탐색 필요"))

    budget = facts.get("budget_krw")
    pref = card.preferences
    budget_note = ""
    if budget:
        if pref.min_budget_krw and budget < pref.min_budget_krw:
            budget_note = f"예산 {budget:,}원 — 선호 하한 미만"
        elif pref.max_budget_krw and budget > pref.max_budget_krw:
            budget_note = f"예산 {budget:,}원 — 선호 상한 초과"
        else:
            budget_note = f"예산 {budget:,}원"

    if hard:
        verdict, why = "No-Go", "공동수급으로도 채울 수 없는 요건 미충족: " + ", ".join(short(c.item) for c in hard)
    elif excluded and fit < 0.3:
        verdict, why = "No-Go", "제외 분야(" + ", ".join(excluded) + ")이고 역량 겹침이 낮음"
    elif fit < 0.2 and not matched:
        verdict, why = "No-Go", "공고 분야와 우리 역량의 겹침이 거의 없음"
    elif pending:
        verdict, why = "검토 필요", "마감 전에 해결돼야 하는 것: " + ", ".join(c.reason.split(" —")[0] for c in pending)
    elif fixable:
        if joint is False:
            verdict, why = "No-Go", "부족 요건이 있는데 공동수급 불가: " + ", ".join(short(c.item) for c in fixable)
        elif joint is True:
            verdict, why = "조건부 Go(컨소시엄)", "부족 요건을 공동수급 파트너로 채우면 참여 가능"
        else:
            verdict, why = "검토 필요", "부족 요건 있음, 공동수급 허용 여부가 공고에 없음"
    elif any(c.blocker for c in unknown):
        verdict, why = "검토 필요", "참여 자격을 가르는 요건 중 확인 안 된 것: " + ", ".join(short(c.item) for c in unknown if c.blocker)
    elif fit < 0.3:
        verdict, why = "검토 필요", "자격은 되지만 분야 겹침이 낮음"
    else:
        verdict, why = "Go", "필수 요건 충족, 분야 겹침 높음" + (f" (확인할 것 {len(unknown)}개)" if unknown else "")

    if reg and verdict != "No-Go":
        if verdict == "Go":
            verdict, why = "Go(등록 후)", "다른 요건은 충족 — 나라장터 입찰참가자격 등록만 하면 참여 가능"
        elif verdict.startswith("조건부"):
            verdict, why = "조건부 Go(등록 후·컨소시엄)", "나라장터 등록 + 부족 요건을 공동수급 파트너로 채우면 참여 가능"
        else:
            why += " / 나라장터 입찰참가자격 등록도 필요"
    to_review = [f"{c.kind}: {c.item}" for c in unknown]
    ev = facts.get("evaluation") or ""
    for k in find_quals(ev):
        if k not in quals_done:
            to_review.append(f"평가 가점: {k} — " + _check_qual(k, k, card, today).reason)
    seen_ev = set()
    for c in certs.catalog():
        if c.category == "기업 자격" or c.id in seen_ev:
            continue
        if any(_in_text(nm, ev) for nm in c.names()):
            seen_ev.add(c.id)
            cr = certs.card_cert(card, c)
            to_review.append(f"평가 가점: {c.name} — " + (f"{cr.name} {cr.status}" if cr else "보유 없음"))
    for g in certs.groups_in(ev):
        st, held, pending = certs.group_status(card, g)
        to_review.append(f"평가 가점: {g} — " + (", ".join(held) + " 보유" if held else ", ".join(pending) or "보유 없음"))
    if facts.get("evaluation"):
        to_review.append(f"평가 방식: {facts['evaluation']} — 유사실적·정성평가 근거 매핑")
    r = MatchReport(cid=cid, title=title, verdict=verdict, verdict_reason=why, fit_score=fit,
                    matched_keywords=matched, missing_keywords=missing, excluded_hits=excluded,
                    checks=checks, partner_needs=partner_needs, joint_allowed=joint,
                    budget_note=budget_note, to_review=to_review, notes=notes)
    r.summary = summarize(r)
    return r


def short(item: str, n: int = 30) -> str:
    t = re.sub(r"^\s*[\d가-힣]{0,2}[.)]\s*|^[○❍ㅇ①-⑩\-·\s]+", "", item).strip()
    return t if len(t) <= n else t[:n] + "…"


def summarize(r: MatchReport) -> list[str]:
    """화면 맨 위에 둘 세 줄. 결론 / 막힌 것 / 해결 방법."""
    blocked = [c for c in r.checks if c.blocker and c.result in (UNMET, PARTIAL)]
    lines = [f"결론: {r.verdict} — {r.verdict_reason}"]
    if blocked:
        lines.append("막힌 것: " + ", ".join(dict.fromkeys(short(c.item) for c in blocked)))
    else:
        lines.append("막힌 것: 없음" + (f" (확인할 것 {sum(c.result == UNKNOWN for c in r.checks)}개)"
                                        if any(c.result == UNKNOWN for c in r.checks) else ""))
    fixes = []
    if any("나라장터" in c.reason for c in blocked):
        fixes.append("마감 전 나라장터 입찰참가자격 등록")
    fixes += [x.split(" — ")[1].replace("후보: ", "") + "와 공동수급(" + x.split(" — ")[0] + ")"
              for x in r.partner_needs if " — 후보: " in x]
    fixes += [f"{x.split(' — ')[0]} 보유 업체 찾기" for x in r.partner_needs if "탐색 필요" in x]
    if r.verdict == "No-Go" and not fixes:
        fixes.append("이 공고는 건너뛰기")
    lines.append("해결: " + (" · ".join(fixes) if fixes else "바로 준비 가능"))
    return lines


# ---------------- 제목만으로 1차 판정 ----------------
_SERVICE_NOISE = re.compile(r"수집\s*[·ㆍ,및]?\s*운반|운송|위탁\s*처리|처리\s*용역|폐기물\s*처리|음식물|생활폐기물|청소|경비|단가계약"
                            r"|선별|대행|유지\s*보수|소각|감량기|랜더링|하수|감독권한|건설사업관리")


def quick_screen(title: str, card: CapabilityCard, agency: str = "", budget: int | None = None) -> dict:
    """요소 추출 전에도 목록의 '판정' 칸을 채우기 위한 1차 분류(제목·기관·예산만 사용, AI 호출 없음).
    관심 / 제외 / 보류 중 하나와 이유를 돌려준다."""
    t = _n(title)
    ex = [x for x in card.preferences.exclude_keywords if _n(x) in t]
    noise = _SERVICE_NOISE.search(title)
    hits = [k for k in card.all_keywords() if len(_n(k)) >= 2 and _n(k) in t]
    if ex or (noise and len(hits) <= 1):
        why = ", ".join(ex) if ex else noise.group(0)
        return {"label": "제외", "reason": f"제외 분야 표현({why})", "keywords": hits}
    pref = card.preferences
    if budget and pref.max_budget_krw and budget > pref.max_budget_krw:
        return {"label": "보류", "reason": f"예산 {budget:,}원 — 선호 상한 초과", "keywords": hits}
    if hits:
        return {"label": "관심", "reason": "제목에 우리 키워드: " + ", ".join(hits[:4]), "keywords": hits}
    return {"label": "보류", "reason": "제목만으로는 판단 어려움 — 요소 추출 후 다시 판정", "keywords": []}


# ---------------- 보고서 ----------------
ICON = {MET: "✅", PARTIAL: "🟡", UNMET: "❌", UNKNOWN: "❔"}


def render_markdown(r: MatchReport, facts: dict, card: CapabilityCard, today: date | None = None) -> str:
    L = [f"# 참여 판단: {r.title or r.cid}", ""]
    if r.summary:
        L += [f"> {x}  " for x in r.summary] + [""]
    if r.cid:
        L.append(f"- 공고: `{r.cid}`")
    age = business_age(card.company.founded, today or date.today())
    L += [f"- 기업: {card.company.name}" + (f" (업력 {age['years']}년 · 조달 창업기업 {'해당, ' + age['startup_until'] + ' 까지' if age['is_startup'] else '아님'} · K-Startup {age['kstartup_stage']})" if age else ""),
          f"- **판단: {r.verdict}** — {r.verdict_reason}",
          f"- 분야 적합도: {int(r.fit_score * 100)}%"]
    if r.budget_note:
        L.append(f"- {r.budget_note}")
    if facts.get("proposal_deadline"):
        L.append(f"- 마감: {facts['proposal_deadline']}")
    if r.joint_allowed is not None:
        L.append(f"- 공동수급: {'허용' if r.joint_allowed else '불가'} ({facts.get('joint_contract')})")
    b = facts.get("budget_krw")
    if b and (b <= 110_000_000 or "수의" in (facts.get("contract_method") or "")):
        from .sole_source import render as _ss
        L += ["", "## 수의계약 경로 (기관에 직접 제안할 때)", _ss(b, card)]
    L += ["", "## 과업 요약", facts.get("summary") or "-", ""]
    L += ["## 요건별 판정", "", "| 결과 | 구분 | 요건 | 근거 |", "|---|---|---|---|"]
    for c in r.checks:
        L.append(f"| {ICON[c.result]} {c.result} | {c.kind} | {c.item} | {c.reason} |")
    if not r.checks:
        L.append("| - | - | 공고에서 추출된 자격 요건 없음 | - |")
    L += ["", "## 역량 겹침",
          f"- 겹치는 키워드: {', '.join(r.matched_keywords) or '-'}",
          f"- 우리에게 없는 키워드: {', '.join(r.missing_keywords) or '-'}"]
    if r.excluded_hits:
        L.append(f"- 제외 분야 표현: {', '.join(r.excluded_hits)}")
    if r.partner_needs:
        L += ["", "## 컨소시엄 파트너 조건"] + [f"- {x}" for x in r.partner_needs]
    if r.to_review:
        L += ["", "## 사람·AI가 추가로 판단할 것"] + [f"- {x}" for x in r.to_review]
    if r.notes:
        L += ["", "## 참고 (요건 아님: 근거 규정·제출 절차)"] + [f"- {x}" for x in r.notes]
    return "\n".join(L) + "\n"
