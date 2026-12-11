"""규칙 기반 공고 요소 추출(LLM 미사용).

- 나라장터 API 원본 항목(예산·계약방법·공동수급·평가 비율·분류)과 첨부 본문 문장에서 규칙으로 요소를 찾는다.
- 출력 형식은 process.FACT_SCHEMA 와 같아 검색 요소 조건과 참여 판단(capability)에 그대로 쓰인다.
- 찾지 못한 값은 추측하지 않고 None 또는 빈 목록(판단 단계에서 '확인 필요'로 처리).
"""
from __future__ import annotations

import json
import re

from .db import conn

DOC_ORDER = {"공고문": 0, "제안요청서": 1, "과업지시서": 2}

# 참가자격 구간 머리말
_ELIG_HEAD = re.compile(r"(입찰\s*참가\s*자격|참가\s*자격|입찰참가자격|참가자격\s*요건|자격\s*요건)")
_NEXT_HEAD = re.compile(r"^\s*(?:\d+\.|[가-하]\.|[Ⅰ-Ⅹ]\.|[IVX]+\.|□|■)\s*[가-힣]")
_REGION = re.compile(r"(?:본점|주된\s*영업소|본사|주사무소)[^\n。.]{0,40}?소재지?[^\n。.]{0,15}?"
                     r"(서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|세종특별자치시|"
                     r"경기도|강원특별자치도|강원도|충청북도|충청남도|전북특별자치도|전라북도|전라남도|경상북도|경상남도|제주특별자치도|"
                     r"서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)")
_SME = re.compile(r"(중소기업자\s*간\s*경쟁|중소기업(?:자)?(?:만|으로)\s*제한|소기업\s*[·ㆍ및]?\s*소상공인|"
                  r"중소기업기본법[^\n]{0,30}중소기업|중소기업\s*제한)")
_DIRECT = re.compile(r"직접\s*생산\s*확인\s*(?:증명서?|대상|을\s*받은|받은|기준)")
_LICENSE = re.compile(r"([가-힣A-Za-z·()]{2,25}?(?:사업자|업자|업))\s*(?:\(|\[)?\s*(?:업종\s*코드|업종코드)\s*[:：]?\s*(\d{4})?")
_LICENSE2 = re.compile(r"(소프트웨어사업자|엔지니어링사업자|정보통신공사업|전기공사업|학술연구용역|기술사사무소|측량업|"
                       r"건설업|전문건설업|폐기물\s*수집[·ㆍ]?\s*운반업|디자인업|인쇄업|광고대행업|여행업|경비업|"
                       r"정보보호전문서비스기업)(?![가-힣]*법)")   # 법령 이름(정보통신공사업법 등)은 제외
_PERSON = re.compile(r"(책임\s*연구원|사업\s*책임자|PM\b|기술자|전문인력|연구원|투입\s*인력|사업관리자)[^\n]{0,80}"
                     r"(경력|자격|이상|학위|박사|석사|기사|기술사)")
_PERIOD = re.compile(r"(?:용역|사업|계약|과업)\s*기간\s*[:：]?\s*([^\n]{4,50})")
_DELIV = re.compile(r"(?:납품|제출)\s*(?:물|산출물|성과품)\s*[:：]?\s*([^\n]{4,80})")


_SCOPE = re.compile(r"(과업\s*(?:의)?\s*(?:내용|범위)|사업\s*(?:내용|범위)|용역\s*(?:내용|범위)|주요\s*과업)")


def _keywords(cid: str, k: int = 12) -> list[str]:
    """공고명 단어 우선 + 본문에 자주 나오되 공고 전체에서 흔하지 않은 단어(TF-IDF), 행정·계약 용어 제외."""
    import math
    from collections import Counter
    try:
        from . import patents as P
        title, body = P._notice_text(cid)
        n, df = P._notice_df()
    except Exception:
        return []
    tail = re.compile(r"(용역|사업|공사|계약|임차|구축|운영|관리|유지관리|위탁)$")
    ok = lambda t: len(t) >= 2 and t not in P.STOP and not P.VERBISH.search(t) and df.get(t, 0) / max(n, 1) <= 0.25
    out = []
    for t in P._tokens(title):
        t = tail.sub("", t)
        if ok(t) and t not in out:
            out.append(t)
    tf = Counter(t for t in P._tokens(body) if ok(t))
    scored = sorted(((math.log(1 + f) * (math.log((n + 1) / (df.get(t, 0) + 1)) + 1), t) for t, f in tf.items()), reverse=True)
    for _, t in scored:
        if len(out) >= k:
            break
        if not any(t in o or o in t for o in out):
            out.append(t)
    return out[:k]


def _clean(s: str) -> str:
    s = re.sub(r"[│┃|┆┊]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -·•*▪◦○●◐◑□■※:：")


def _texts(cid: str) -> list[str]:
    rows = conn().execute("SELECT doctype, text FROM docs WHERE cid=? AND chars>0", (cid,)).fetchall()
    rows = sorted(rows, key=lambda d: DOC_ORDER.get(d["doctype"], 9))
    return [r["text"] or "" for r in rows]


def _eligibility(lines: list[str]) -> list[str]:
    """참가자격 머리말 뒤 몇 줄(다음 머리말 전까지)."""
    out = []
    for i, ln in enumerate(lines):
        if not _ELIG_HEAD.search(ln) or len(ln) > 80:
            continue
        for nx in lines[i + 1:i + 25]:
            t = _clean(nx)
            if not t:
                continue
            if _NEXT_HEAD.match(nx) and not re.search(r"(등록|업체|자격|소재|기업|제한|허가|면허)", nx):
                break
            if 6 <= len(t) <= 200 and re.search(r"(등록|업체|자격|소재|기업|제한|허가|면허|확인서|공동)", t):
                out.append(t)
            if len(out) >= 12:
                break
        if out:
            break
    seen, uniq = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def _raw(cid: str) -> tuple[dict, dict]:
    n = conn().execute("SELECT * FROM notices WHERE cid=?", (cid,)).fetchone()
    n = dict(n) if n else {}
    try:
        raw = json.loads(n.get("raw") or "{}")
    except Exception:
        raw = {}
    return n, raw


def _num(v) -> int | None:
    try:
        x = int(float(str(v).replace(",", "")))
        return x if x > 0 else None
    except Exception:
        return None


def extract(cid: str) -> dict:
    n, raw = _raw(cid)
    texts = _texts(cid)
    full = "\n".join(texts)[:400000]
    lines = full.splitlines()

    elig = _eligibility(lines)
    region = None
    for src in elig + [full]:
        m = _REGION.search(src)
        if m:
            region = m.group(1)
            break
    sme = True if _SME.search(full) else None
    direct = True if any(_DIRECT.search(x) for x in elig) or _DIRECT.search(full[:60000]) else None

    lic = []
    for m in _LICENSE.finditer(full):
        name = _clean(m.group(1))
        lic.append(f"{name}({m.group(2)})" if m.group(2) else name)
    lic_src = "\n".join(elig + [ln for ln in lines if re.search(r"(등록|면허|허가|업종|자격)", ln) and not re.search(r"「[^」]*법」|｢[^｣]*법｣", ln)])
    for m in _LICENSE2.finditer(lic_src):
        lic.append(_clean(m.group(1)))
    licenses = list(dict.fromkeys(x for x in lic if 2 <= len(x) <= 40))[:10]

    people = []
    for ln in lines:
        if _PERSON.search(ln):
            t = _clean(ln)
            if 8 <= len(t) <= 160 and t not in people:
                people.append(t)
        if len(people) >= 6:
            break

    period = None
    m = _PERIOD.search(full)
    if m:
        period = _clean(m.group(1))[:50]
    deliv = [_clean(m.group(1))[:80] for m in _DELIV.finditer(full)][:5]

    budget = _num(raw.get("asignBdgtAmt")) or _num(n.get("budget"))
    tech, ev = raw.get("techAbltEvlRt"), raw.get("bidPrceEvlRt")
    evaluation = f"기술 {tech} : 가격 {ev}" if tech and ev else ""
    joint = raw.get("cmmnSpldmdMethdNm") or None
    if joint and "불허" in joint:
        joint = "공동수급 불허"

    kws = _keywords(cid)
    scope = ""
    m = _SCOPE.search(full)
    if m:
        scope = _clean(full[m.end():m.end() + 700])[:600]
    domains = [x for x in (raw.get("pubPrcrmntClsfcNm"), raw.get("pubPrcrmntMidClsfcNm"), n.get("category")) if x]

    return {
        "summary": n.get("title", ""),
        "task_scope": scope,
        "budget_krw": budget,
        "period": period or "",
        "proposal_deadline": (n.get("deadline_at") or "")[:16] or None,
        "contract_method": raw.get("sucsfbidMthdNm") or n.get("contract_method") or "",
        "evaluation": evaluation,
        "eligibility": elig,
        "sme_only": sme,
        "direct_production": direct,
        "licenses": licenses,
        "region_limit": region,
        "joint_contract": joint,
        "tech_keywords": [k for k in kws][:15],
        "domains": list(dict.fromkeys(d.strip() for d in domains))[:5],
        "deliverables": deliv,
        "personnel": people,
    }
