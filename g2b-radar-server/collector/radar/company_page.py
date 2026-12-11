"""기업 연결(새 익스텐션): 웹 페이지를 자료 유형으로 나누고, 유형에 맞게 주제·역량을 뽑아 Radar에 잇는다.

- 유형 판단은 규칙 점수(주소·구조 데이터·문장 표현). 사용자가 익스텐션에서 바꿀 수 있음
  A 기업 소개·역량 / B 보도자료 / C 홍보·마케팅 / D 관심 주제 / E 다른 회사 자료
- 주제(키워드·기술 문장)는 모든 유형에서 뽑고, 역량 제안은 '우리 회사' 자료(A·B·C)에서만 만든다
- 개인 Claude 키가 있으면 추출 항목을 Claude(Haiku)로 보강, 없거나 실패하면 규칙만
- 카드 반영은 사용자가 승인한 항목만, 원래 카드 문장·주석을 지우지 않고 덧붙이는 방식
- 페이지 본문·카드는 서버에 저장하지 않는다
"""
from __future__ import annotations

import json
import logging
import math
import re
import tomllib
from collections import Counter
from datetime import date, datetime
from urllib.parse import urlparse

from . import facts_rule as FR
from . import llm
from .config import settings

log = logging.getLogger("radar.company_page")

TYPES = {"A": "기업 소개·역량", "B": "보도자료", "C": "홍보·마케팅", "D": "관심 주제", "E": "다른 회사 자료"}
STALE_YEARS = 3          # 보도자료 유효 기간(넘으면 비중 낮춤)
MAX_CHARS = 30000

NEWS_DOMAINS = ("news", "press", "yna.co.kr", "newsis", "chosun", "joongang", "donga", "hani", "khan", "mk.co.kr",
                "hankyung", "etnews", "zdnet", "edaily", "fnnews", "mt.co.kr", "sedaily", "asiae", "heraldcorp",
                "kbs.co.kr", "mbc.co.kr", "sbs.co.kr", "ytn", "newspim", "dt.co.kr", "inews24", "aitimes")
GOV_DOMAINS = (".go.kr", ".re.kr", ".or.kr", "korea.kr", ".ac.kr")
SIG = {
    "A": [r"/(about|company|intro|ceo|history|vision|business|product|solution|tech|rnd|certif)",
          r"(당사|저희|회사\s*소개|기업\s*소개|연혁|인증\s*현황|보유\s*기술|사업\s*분야|주요\s*실적|납품\s*실적|특허\s*현황|대표\s*이사)"],
    "B": [r"/(news|press|media|board|notice|article|pr/)",
          r"(밝혔다|체결했다|선정됐다|선정되었다|수주했다|협약을|기자\b|보도자료|\d{4}\.\s?\d{1,2}\.\s?\d{1,2}\.?\s*\d{1,2}:\d{2})"],
    "C": [r"/(promo|event|campaign|brochure|catalog|landing)",
          r"(출시|만나보세요|지금\s*바로|문의\s*하기|상담\s*신청|할인|이벤트|구매\s*하기|카탈로그|브로슈어)"],
    "D": [r"/(policy|report|trend|research|column|issue)",
          r"(정책|추진\s*계획|기본\s*계획|로드맵|전략|동향|시장\s*규모|정부는|부처|지자체는|예산\s*\d)"],
}
EVENTS = [("수주·계약", r"(수주|계약\s*체결|공급\s*계약|납품\s*계약|사업자로\s*선정|낙찰)"),
          ("협약·제휴", r"(업무\s*협약|MOU|협약을\s*체결|전략적\s*제휴|파트너십)"),
          ("인증·선정", r"(인증을?\s*획득|인증을?\s*취득|지정\s*받|선정\s*되|선정됐|수상)"),
          ("출시·개발", r"(출시|개발\s*완료|선보|공개했)"),
          ("투자·성장", r"(투자\s*유치|시리즈\s*[A-C]|상장|매출\s*\d)")]
_DATE = re.compile(r"(20\d{2})[.\-/년]\s?(\d{1,2})[.\-/월]\s?(\d{1,2})")
_ORG = re.compile(r"([가-힣A-Za-z0-9·]{2,20}(?:부|청|처|원|공단|공사|재단|진흥원|연구원|시청|군청|구청|도청|시|군|구|대학교|센터))"
                  r"(?:와|과|에|으로부터|로부터|의|이|가)?\s*(?:[가-힣\s]{0,15})?(?:발주|협약|계약|납품|공급|선정|구축|수행)")
_TECH = re.compile(r"(기술|개발|특허|솔루션|플랫폼|시스템|알고리즘|공정|소재|장비|센서|분석|모델|제조|AI|인공지능|데이터)")
_REGION_ADDR = re.compile(r"(서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)"
                          r"(?:특별시|광역시|특별자치시|특별자치도|도)?\s+[가-힣]{1,6}(?:시|군|구)\s")
_FOUNDED = re.compile(r"(?:설립|창립|창업)\s*(?:일|연도)?\s*[:：]?\s*(19|20)(\d{2})")
_CERT_EXTRA = re.compile(r"(ISO\s?\d{4,5}|이노비즈|메인비즈|기업부설연구소|연구개발전담부서|GS\s?인증|녹색인증|NEP\s?인증|NET\s?인증|"
                         r"우수제품\s?지정|혁신제품\s?지정|직접생산확인증명서?|소프트웨어사업자|사회적기업|예비사회적기업)")
_PRODUCT = re.compile(r"(?:제품|상품|솔루션|서비스)\s*(?:명|라인업)?\s*[:：]\s*([^\n]{2,40})")


# ---------------- 유형 판단 ----------------
def _host(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def _same_company(my: dict, host: str, text: str) -> bool | None:
    """페이지가 설정한 우리 회사 자료인가. 모르면 None."""
    name = (my or {}).get("name", "").strip()
    dom = (my or {}).get("domain", "").strip().lower().removeprefix("www.")
    if dom and host.endswith(dom):
        return True
    if not name:
        return None
    core = re.sub(r"(주식회사|\(주\)|㈜|\s)", "", name)
    return core in re.sub(r"\s", "", text[:20000])


def _company_name(title: str, meta: dict, text: str) -> str:
    for k in ("og_site_name", "org_name", "author"):
        v = (meta or {}).get(k) or ""
        if 2 <= len(v) <= 40:
            return v.strip()
    m = re.search(r"(?:주식회사|\(주\)|㈜)[ \t]?([가-힣A-Za-z0-9]{2,20})|([가-힣A-Za-z0-9]{2,20})[ \t]?(?:주식회사|\(주\)|㈜)", text[:8000])
    if not m:
        return ""
    return re.sub(r"(은|는|이|가|와|과|의|를|을)$", "", m.group(1) or m.group(2))


def classify(url: str, title: str, text: str, meta: dict, my: dict) -> dict:
    host, path = _host(url), (urlparse(url).path.lower() if url else "")
    head = (title or "") + "\n" + text[:15000]
    score = Counter()
    sigs: list[str] = []
    for t, (pp, tp) in SIG.items():
        if re.search(pp, path):
            score[t] += 2
            sigs.append(f"{t}:주소")
        n = len(re.findall(tp, head))
        if n:
            score[t] += min(n, 6) * 0.6
            sigs.append(f"{t}:표현{n}")
    ld = " ".join((meta or {}).get("ld_types", []) + [(meta or {}).get("og_type", "")]).lower()
    if re.search(r"newsarticle|article", ld):
        score["B" if "news" in ld else "D"] += 2
        sigs.append("구조:Article")
    if re.search(r"organization|corporation|aboutpage", ld):
        score["A"] += 2
        sigs.append("구조:Organization")
    if re.search(r"product", ld):
        score["C"] += 1.5
        sigs.append("구조:Product")
    if any(d in host for d in NEWS_DOMAINS):
        score["B"] += 1.5
        sigs.append("언론 도메인")
    if host.endswith(GOV_DOMAINS):
        score["D"] += 2
        sigs.append("공공·연구 도메인")
    mine = _same_company(my, host, head)
    best = max(score, key=score.get) if score else "D"
    total = sum(score.values()) or 1.0
    conf = round(score.get(best, 0) / total, 2) if score else 0.0
    # 기업 자료(A·B·C)인데 설정한 우리 회사가 아니면 '다른 회사 자료'
    if best in ("A", "C") and mine is False:
        best = "E"
    if best == "B" and mine is False and _company_name(title, meta, head):
        # 보도자료지만 우리 회사 이야기가 아니면, 회사 기사면 E·정책 기사면 D
        best = "E" if score.get("A", 0) + score.get("C", 0) > score.get("D", 0) else "D"
    return {"type": best, "label": TYPES[best], "confidence": conf, "mine": mine,
            "scores": {k: round(v, 1) for k, v in score.items()}, "signals": sigs[:10],
            "uncertain": conf < 0.45}


# ---------------- 주제 ----------------
_VERBY = re.compile(r"(했다|됐다|한다|된다|이다|였다|있다|없다|입니다|합니다|습니다|다고|했고|하는|되는|하여|밝혔다|전했다|말했다|"
                    r"까지|부터|이기|하기|되기|으로|에서|으며|하며|하고|해서|했으며|았으며|었으며)$|^년")
_PLACE = re.compile(r"[가-힣]{1,4}(리|동|읍|면|로|길)$")
_PROV = re.compile(r"^(경상|전라|충청)(남|북)$")
_QUAL = re.compile(r"(확인서|인증서|증명서|인증)$")     # 자격·인증 이름은 주제가 아니라 카드 제안으로만
_GENERIC = {"만드", "만들", "기본계획", "추진계획", "세부계획", "계획", "정책", "발표", "추진", "방안", "회사소개", "기업소개", "회사", "기업", "소개", "주식회사", "보도자료", "기자", "홈페이지", "문의", "바로가기", "더보기"}


def _keywords(title: str, body: str, k: int = 12, drop: tuple = ()) -> list[str]:
    from . import patents as P
    try:
        n, df = P._notice_df()
    except Exception:
        n, df = 1, Counter()
    dropn = [d.replace(" ", "") for d in drop if d]
    # 주소 속 시·군·구 이름(예: 경상남도 통영시)은 주제가 아니므로 뺌
    places = set(re.findall(r"(?:도|특별시|광역시|자치시|자치도)\s+([가-힣]{1,4}(?:시|군|구))", (title or "") + "\n" + (body or "")))
    norm = lambda t: t[:-1] if len(t) >= 4 and t.endswith("해") else t   # '업사이클링해' → '업사이클링'
    toks = lambda x: [norm(t) for t in P._tokens(x)]
    ok = lambda t: (len(t) >= 2 and t not in P.STOP and t not in _GENERIC and not P.VERBISH.search(t) and not _VERBY.search(t)
                    and not _PLACE.fullmatch(t) and not _QUAL.search(t) and not _PROV.match(t) and not any(d and (d in t or t in d) for d in dropn)
                    and t not in places and df.get(t, 0) / max(n, 1) <= 0.2)
    out = [t for t in toks(title) if ok(t)][:4]
    tf = Counter(t for t in toks(body) if ok(t))
    scored = sorted(((math.log(1 + f) * (math.log((n + 1) / (df.get(t, 0) + 1)) + 1), t) for t, f in tf.items()), reverse=True)
    for _, t in scored:
        if len(out) >= k:
            break
        if not any(t in o or o in t for o in out):
            out.append(t)
    return out[:k]


def _sentences(body: str, kws: list[str], k: int = 5) -> list[str]:
    sents = [s.strip() for s in re.split(r"(?<=[.!?다])\s+|\n", body) if 25 <= len(s.strip()) <= 220]
    scored = []
    for s in sents:
        sc = len(_TECH.findall(s)) + 2 * sum(1 for w in kws[:6] if w in s)
        if sc >= 2:
            scored.append((sc, s))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, s in scored:
        if s not in out:
            out.append(s)
        if len(out) >= k:
            break
    return out


# ---------------- 역량·사건 (규칙) ----------------
def _catalog() -> list[dict]:
    from . import fit
    eng = fit._cfg()
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    p = (root / eng["capability_path"] / "certs_catalog.toml").resolve()
    try:
        return tomllib.loads(p.read_text(encoding="utf-8")).get("cert", [])
    except Exception:
        return []


def _pub_date(meta: dict, text: str) -> str:
    v = (meta or {}).get("published", "")
    m = _DATE.search(v or "") or _DATE.search(text[:3000])
    if not m:
        return ""
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def _rule_extract(ptype: str, url: str, title: str, body: str, meta: dict) -> dict:
    lines = body.splitlines()
    certs = []
    for c in _catalog():
        for nm in [c.get("name", "")] + list(c.get("aliases", [])):
            if len(nm) >= 3 and nm in body and nm not in ("중소기업",):
                certs.append(c.get("name"))
                break
    for m in _CERT_EXTRA.finditer(body):
        nm = re.sub(r"\s+", " ", m.group(1)).strip()
        if nm not in certs:
            certs.append(nm)
    lic = list(dict.fromkeys(FR._clean(m.group(1)) for m in FR._LICENSE2.finditer(body)))
    records = []
    for ln in lines:
        if not re.search(r"(실적|수행|납품|구축|공급)", ln):
            continue
        for part in re.split(r"[,，;/]|\s·\s", ln.split(":", 1)[-1]):
            mm = re.search(r"([가-힣]{2,15}(?:부|청|처|원|공단|공사|재단|시|군|구|도|대학교|센터))\s*(.{2,60}?)(?:\((20\d{2})\))", part)
            if mm:
                records.append({"client": mm.group(1), "title": FR._clean(mm.group(2)), "year": mm.group(3)})
    records = records[:5]
    region = ""
    m = _REGION_ADDR.search(body)
    if m:
        region = m.group(1)
    founded = ""
    m = _FOUNDED.search(body)
    if m:
        founded = m.group(1) + m.group(2)
    products = list(dict.fromkeys(FR._clean(m.group(1)) for m in _PRODUCT.finditer(body)))[:6]
    event, orgs = "", []
    if ptype == "B" or re.search(r"(밝혔다|체결|수주)", body[:4000]):
        for name, pat in EVENTS:
            if re.search(pat, title + " " + body[:3000]):
                event = name
                break
        orgs = list(dict.fromkeys(m.group(1) for m in _ORG.finditer(body[:6000])))[:4]
    return {"certifications": certs, "licenses": lic, "hq_region": region, "founded": founded,
            "products": products, "event": event, "orgs": orgs, "summary": "", "public_records": records}


# ---------------- 역량·사건 (Claude, 개인 키가 있을 때) ----------------
AI_SCHEMA = {
    "type": "object",
    "properties": {
        "company_name": {"type": "string"},
        "summary": {"type": "string"},
        "technologies": {"type": "array", "items": {"type": "string"}},
        "products": {"type": "array", "items": {"type": "string"}},
        "certifications": {"type": "array", "items": {"type": "string"}},
        "licenses": {"type": "array", "items": {"type": "string"}},
        "public_records": {"type": "array", "items": {"type": "object", "properties": {
            "client": {"type": "string"}, "title": {"type": "string"}, "year": {"type": "string"}},
            "required": ["client", "title", "year"], "additionalProperties": False}},
        "event": {"type": "string"},
        "search_terms": {"type": "array", "items": {"type": "string"}},
        "phrases": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["company_name", "summary", "technologies", "products", "certifications", "licenses",
                 "public_records", "event", "search_terms", "phrases"],
    "additionalProperties": False,
}
AI_SYSTEM = """너는 공공 입찰(나라장터 용역) 탐색을 돕는 분석가다. 웹 페이지 본문에서 아래 항목을 한국어로 뽑는다.
페이지에 실제로 적힌 것만 쓰고 추측하지 않는다(없으면 빈 값).
- company_name: 페이지의 주체 기업명(정책 기사 등 기업이 없으면 빈 문자열)
- summary: 페이지가 말하는 핵심 1~2문장
- technologies: 기술·방법(구체 명사구, 최대 8개)
- products: 제품·서비스 이름(최대 6개)
- certifications / licenses: 보유·획득했다고 적힌 인증·면허·등록 이름 그대로
- public_records: 공공기관과의 계약·납품·수행 실적(발주처, 사업명, 연도)
- event: 보도자료라면 사건 한 줄(수주·협약·인증·출시·투자 등), 아니면 빈 문자열
- search_terms: 공고 검색용 키워드 8~14개. 나라장터 공고 제목·과업지시서에 실제로 쓰일 명사·명사구만
  (예: '굴패각 재활용', '홍보물품 제작', '해양환경 교육'). 동사·어미·조사, 지명·주소, 회사명, 메뉴·버튼 글자,
  '기술'·'사업'·'서비스' 같은 너무 일반적인 말 단독은 금지. 중요한 것부터
- phrases: 이 페이지 내용과 맞는 공공사업을 찾기 위한 짧은 설명 구문 3~5개(각 15~40자, 명사형으로 끝맺음,
  예: '굴패각 기반 친환경 소재 제품 제작·납품'). 페이지 문장을 그대로 베끼지 말고 공고에서 쓸 법한 말로
본문에는 메뉴·푸터·저작권 문구 같은 잡음이 섞여 있을 수 있으니 무시한다."""


def _ai_extract(url: str, title: str, body: str) -> dict | None:
    if not llm.has_key():
        return None
    model = settings()["llm"].get("page_model", "claude-haiku-5-5")
    try:
        return llm.call(model, AI_SYSTEM, f"[제목] {title}\n[주소] {url}\n[본문]\n{body[:MAX_CHARS]}", AI_SCHEMA,
                        effort="low", timeout=180, retries=0)
    except Exception as e:
        log.warning("기업 자료 Claude 추출 실패, 규칙만 사용: %s", e)
        return {"_error": str(e)[:80]}


# ---------------- 카드 제안 ----------------
_ORGLIKE = re.compile(r"^[가-힣]{1,6}(도|시|군|구|부|청|처|공단|공사|재단|진흥원|연구원)$")


def _proposals(ptype: str, mine: bool | None, url: str, pub: str, stale: bool, ex: dict, kws: list[str],
               card: dict | None) -> list[dict]:
    """승인하면 카드에 덧붙일 항목. 우리 회사 자료(A·B·C)만 역량, 관심 주제(D)는 관심 분야만."""
    have = json.dumps(card or {}, ensure_ascii=False)
    fits = lambda x: x not in have and not _ORGLIKE.match(x)     # 역량·관심 분야 후보: 카드에 없고 기관·지명이 아닌 말
    kwc = [x for x in kws if not _ORGLIKE.match(x)]              # 카드 키워드에는 기관·지명 제외
    out = []
    src = url + (f" ({pub})" if pub else "")

    def add(kind, value, block, why):
        if value and value not in have:
            out.append({"id": f"p{len(out)}", "kind": kind, "value": value, "block": block, "why": why,
                        "stale": stale})

    if ptype == "D":
        for k in [x for x in kws if fits(x)][:6]:
            add("관심 분야", k, {"focus_domain": k}, "관심 주제 자료의 핵심 키워드")
        return out
    if ptype == "E" or mine is False:
        return out
    status = "보유" if ptype in ("A", "B") else "확인필요"
    for c in ex.get("certifications", []):
        add("인증", c, {"certifications": {"name": c, "status": status, "note": "페이지 근거: " + src}},
            "페이지에 보유·획득으로 적힘" if status == "보유" else "홍보 자료라 보유 여부 확인 필요")
    for l in ex.get("licenses", []):
        add("면허·등록", l, {"licenses": {"name": l, "status": status, "note": "페이지 근거: " + src}}, "면허·업종 표현")
    for r in ex.get("public_records", []) or []:
        add("공공 실적", f"{r['client']} · {r['title']}", {"track_records": {"client": r["client"], "title": r["title"],
            "year": r.get("year", ""), "keywords": kwc[:4]}}, "공공기관 계약·수행 기록")
    area = next((x for x in (ex.get("technologies") or []) + kws if fits(x)), "")
    if ptype in ("A", "B") and area:
        add("역량 분야", area, {"capabilities": {"area": area, "keywords": list(dict.fromkeys((ex.get("technologies") or [])[:4] + kwc[:4])),
            "level": "직접수행", "evidence": src}}, "페이지의 핵심 기술·키워드")
    if ex.get("hq_region") and not (card or {}).get("company", {}).get("hq_region"):
        add("본점 소재지", ex["hq_region"], {"hq_region": ex["hq_region"]}, "주소 표기(법인등기 기준인지 확인 필요)")
    return out


# ---------------- 분석 진입점 ----------------
def analyze(url: str, title: str, text: str, meta: dict, my: dict, type_override: str = "",
            card_text: str = "") -> dict:
    body = "\n".join(l.strip() for l in (text or "").splitlines() if l.strip())[:MAX_CHARS * 2]
    if len(body) < 80:
        raise ValueError("페이지에서 읽을 수 있는 본문이 거의 없습니다")
    cls = classify(url, title, body, meta, my)
    if type_override in TYPES:
        cls.update({"type": type_override, "label": TYPES[type_override], "overridden": True})
    ptype = cls["type"]
    cname0 = _company_name(title, meta, body)
    kws = _keywords(title, body, drop=((my or {}).get("name", ""), cname0))
    ex = _rule_extract(ptype, url, title, body, meta)
    ai = _ai_extract(url, title, body)
    ai_used = bool(ai) and "_error" not in ai
    if ai_used:
        ex["summary"] = ai["summary"]
        ex["technologies"] = ai["technologies"][:8]
        ex["products"] = list(dict.fromkeys(ai["products"] + ex["products"]))[:6]
        ex["certifications"] = list(dict.fromkeys(ex["certifications"] + ai["certifications"]))
        ex["licenses"] = list(dict.fromkeys(ex["licenses"] + ai["licenses"]))
        ex["public_records"] = ai["public_records"][:5]
        ex["event"] = ai["event"] or ex["event"]
        # Claude 결과만 키워드·구문으로 사용(규칙 추출은 Claude가 없거나 실패할 때만)
        kws = list(dict.fromkeys(t.strip() for t in ai["search_terms"] if t and t.strip()))[:14] or kws
    pub = _pub_date(meta, body)
    stale = False
    if pub and ptype == "B":
        stale = (date.today() - date.fromisoformat(pub)).days > STALE_YEARS * 365
    card = None
    if card_text:
        try:
            card = tomllib.loads(card_text)
        except Exception:
            card = None
    cname = (ai or {}).get("company_name") if ai_used else ""
    cname = cname or cname0
    return {
        "classification": cls, "types": TYPES, "company_name": cname, "published": pub, "stale": stale,
        "summary": ex.get("summary", ""), "event": ex.get("event", ""), "orgs": ex.get("orgs", []),
        "products": ex.get("products", []), "technologies": ex.get("technologies", []),
        "keywords": kws,
        "sentences": ([x.strip() for x in ai.get("phrases", []) if x.strip()][:6] if ai_used else []) or _sentences(body, kws),
        "proposals": _proposals(ptype, cls.get("mine"), url, pub, stale, ex, kws, card),
        "partner": ({"name": cname, "covers": (ex.get("technologies") or kws)[:5], "source": url}
                    if ptype == "E" and cname else None),
        "ai": "used" if ai_used else ("failed: " + ai["_error"] if ai else "off"),
    }


# ---------------- 카드에 덧붙이기 ----------------
def _tv(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_tv(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def apply_to_card(card_text: str, blocks: list[dict]) -> str:
    """승인 항목을 카드 TOML 끝에 덧붙인다(원래 문장·주석 유지). 결과는 카드 형식 검증을 통과해야 반환."""
    from . import fit
    s = card_text.rstrip() + "\n"
    stamp = datetime.now().strftime("%Y-%m-%d")
    added = []
    for b in blocks:
        if "focus_domain" in b:
            fd = b["focus_domain"]
            m = re.search(r"^(focus_domains\s*=\s*\[)(.*?)(\])", s, re.M | re.S)
            if m:
                inner = m.group(2).strip().rstrip(",")
                s = s[:m.start()] + m.group(1) + (inner + ", " if inner else "") + _tv(fd) + m.group(3) + s[m.end():]
            elif re.search(r"^\[preferences\]\s*$", s, re.M):
                s = re.sub(r"^(\[preferences\]\s*)$", lambda x: x.group(1) + "\nfocus_domains = [" + _tv(fd) + "]", s, 1, re.M)
            else:
                added.append("[preferences]\nfocus_domains = [" + _tv(fd) + "]")
            continue
        if "hq_region" in b:
            if re.search(r'^hq_region\s*=\s*""', s, re.M):
                s = re.sub(r'^hq_region\s*=\s*""', "hq_region = " + _tv(b["hq_region"]), s, 1, re.M)
            elif not re.search(r"^hq_region\s*=", s, re.M):
                s = re.sub(r"^(\[company\]\s*)$", lambda x: x.group(1) + "\nhq_region = " + _tv(b["hq_region"]), s, 1, re.M)
            continue
        for sec, row in b.items():
            lines = [f"[[{sec}]]"] + [f"{k} = {_tv(v)}" for k, v in row.items() if v not in ("", None, [])]
            added.append("\n".join(lines))
    if added:
        s += f"\n# ---- 기업 연결 익스텐션에서 승인해 추가 ({stamp}) ----\n" + "\n\n".join(added) + "\n"
    fit._card(s)          # 형식 오류면 FitError
    return s
