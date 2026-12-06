"""검색 정확도 보강: 질의 해석(동의어·오인 단어·가상 공고 요약) + 후보 재순위(LLM).

- understand(): 키워드·설명을 한 번 해석해 캐시. 검색 1회당 최대 1회 호출.
  · expansions: 키워드의 동의어·하위 표현(AI → 인공지능, AX, 머신러닝 …) — 그 키워드를 찾은 것으로 친다.
  · false_friends: 키워드를 글자로 포함하지만 뜻이 다른 단어(청소 → 청소년) — 세지 않는다.
  · key_terms: 설명 문장에서 뽑은 핵심 검색어 — 설명만 준 검색에서도 제목·과업 내용 일치를 후보로 더한다.
  · hypothetical: 찾는 공고의 가상 과업 요약 — 설명 임베딩에 더해 의미 검색을 안정시킨다.
- rerank(): 1차 점수 상위 후보를 요약 카드(제목·요약·과업범위·키워드 발췌)로 묶어 0~100 점수를 매긴다.
  행정 문구·기관명·동음이의어로만 겹친 공고를 낮춘다. 결과는 캐시.
"""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from . import llm
from .config import settings
from .db import conn, tx

log = logging.getLogger("radar.rerank")

_DDL = """
CREATE TABLE IF NOT EXISTS qcache (key TEXT PRIMARY KEY, model TEXT, json TEXT,
  created TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS reranks (spec_hash TEXT, cid TEXT, model TEXT, score REAL, why TEXT,
  created TEXT DEFAULT (datetime('now','localtime')), PRIMARY KEY (spec_hash, cid));
"""
_ready = False


def _init():
    global _ready
    if not _ready:
        conn().executescript(_DDL)
        _ready = True


# ---------------- 질의 해석 ----------------
QU_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "description": "사용자가 찾는 공고를 한 문장으로"},
        "hypothetical": {"type": "string", "description": "찾는 공고에 딱 맞는 가상의 과업 요약 2~3문장(공고 문서 문체)"},
        "expansions": {"type": "array", "items": {
            "type": "object", "properties": {"term": {"type": "string"}, "for": {"type": "string"}},
            "required": ["term", "for"], "additionalProperties": False},
            "description": "각 키워드의 동의어·약어·한영 표기·하위 표현. for 는 원래 키워드 그대로"},
        "false_friends": {"type": "array", "items": {
            "type": "object", "properties": {"term": {"type": "string"}, "for": {"type": "string"}},
            "required": ["term", "for"], "additionalProperties": False},
            "description": "키워드를 글자로 포함하지만 뜻이 다른 단어(예: 청소 → 청소년). for 는 원래 키워드"},
        "key_terms": {"type": "array", "items": {"type": "string"},
                      "description": "설명 문장의 핵심 개념을 공고 문서에 실제로 쓰일 검색어로(동의어 포함, 최대 12)"},
    },
    "required": ["intent", "hypothetical", "expansions", "false_friends", "key_terms"],
    "additionalProperties": False,
}
QU_SYSTEM = (
    "너는 한국 공공조달(나라장터) 입찰공고 검색 질의를 해석하는 전문가다. 사용자의 키워드와 설명을 보고 "
    "공고 문서(제안요청서·과업지시서)에서 같은 뜻으로 쓰이는 표현을 넓히고, 글자는 같지만 뜻이 다른 단어를 가려낸다. "
    "동의어는 실제 공고 문서에 쓰이는 표현만, 너무 넓은 상위어(예: '기술', '시스템', '데이터')는 넣지 않는다. "
    "2글자 이하 영문 약어는 오인이 잦으니 꼭 필요한 것만 넣는다. 한국어로 답한다."
)


def _qkey(s: dict) -> str:
    k = {"keywords": s.get("keywords") or [], "description": (s.get("description") or "").strip()}
    return hashlib.sha1(json.dumps(k, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def understand(s: dict) -> dict | None:
    kws, desc = s.get("keywords") or [], (s.get("description") or "").strip()
    if not kws and not desc:
        return None
    _init()
    key = _qkey(s)
    r = conn().execute("SELECT json FROM qcache WHERE key=?", (key,)).fetchone()
    if r:
        return json.loads(r["json"])
    cfg = settings()["llm"]
    model = cfg.get("understand_model", "claude-sonnet-5-5")
    prompt = (f"[키워드] {', '.join(kws) if kws else '(없음)'}\n[설명] {desc or '(없음)'}\n\n"
              "위 검색 질의를 해석하라. 키워드가 없으면 expansions·false_friends 는 빈 배열, "
              "설명이 없으면 key_terms 는 키워드와 그 동의어 중 핵심만.")
    try:
        out = llm.call(model, QU_SYSTEM, prompt, QU_SCHEMA, effort=cfg.get("understand_effort", "low"), timeout=180)
    except Exception as e:
        log.warning("질의 해석 실패: %s", e)
        return None
    # 정리: 원래 키워드와 같은 확장 제거, 오인 단어는 키워드를 실제로 포함하는 것만
    low = {k.lower() for k in kws}
    out["expansions"] = [e for e in out.get("expansions", []) if e["for"] in kws and e["term"].strip()
                         and e["term"].lower() not in low][:20]
    out["false_friends"] = [f for f in out.get("false_friends", []) if f["for"] in kws and f["for"] in f["term"]][:20]
    out["key_terms"] = [t.strip() for t in out.get("key_terms", []) if t.strip()][:12]
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO qcache(key, model, json) VALUES (?,?,?)",
                  (key, model, json.dumps(out, ensure_ascii=False)))
    return out


# ---------------- 후보 재순위 ----------------
RR_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"cid": {"type": "string"}, "score": {"type": "integer"},
                       "why": {"type": "string", "description": "20자 안팎 이유"}},
        "required": ["cid", "score", "why"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}
RR_SYSTEM = (
    "너는 공공조달 사업기회 검토자다. 사용자가 찾는 조건과 각 공고 카드를 비교해 0~100 점수를 매긴다.\n"
    "90~100: 과업의 핵심 내용이 찾는 조건과 정확히 일치\n"
    "60~89: 과업의 주요 일부(세부 과업·주요 산출물)가 조건에 해당\n"
    "30~59: 같은 분야지만 과업 핵심은 다름, 또는 자료가 부족해 판단 보류\n"
    "0~29: 무관 — 단어가 행정·서식 문구, 기관명·협회명, 참가자격 설명에만 나오거나 다른 뜻(동음이의)으로 쓰임\n"
    "카드에 적힌 내용만 근거로 하고, 모든 공고에 점수를 매긴다. 한국어로 답한다."
)


def _cond_text(s: dict, qi: dict | None) -> str:
    cond = []
    if s.get("keywords"):
        cond.append(f"키워드({'모두' if s.get('keyword_mode') == 'all' else '하나 이상'}): {', '.join(s['keywords'])}")
    if (s.get("description") or "").strip():
        cond.append(f"찾는 내용 설명: {s['description'].strip()}")
    if qi and qi.get("intent"):
        cond.append(f"해석한 의도: {qi['intent']}")
    if qi and qi.get("false_friends"):
        cond.append("다른 뜻이라 해당 없음: " + ", ".join(f["term"] for f in qi["false_friends"]))
    return "\n".join(cond)


def card(r: dict) -> str:
    lines = [f"[{r['cid']}] {r['title']}", f"기관: {r.get('org') or ''} / {r.get('demand_org') or ''} · {r.get('category') or ''}"]
    f = r.get("facts")
    if f:
        lines.append(f"요약: {(f.get('summary') or '')[:200]}")
        lines.append(f"과업범위: {(f.get('task_scope') or '')[:200]}")
        if f.get("tech_keywords"):
            lines.append("기술키워드: " + ", ".join(f["tech_keywords"][:8]))
    else:
        txt = conn().execute("SELECT text FROM chunks WHERE cid=? AND doc NOT IN ('제목','요약') ORDER BY id LIMIT 1",
                             (r["cid"],)).fetchone()
        if txt:
            lines.append(f"본문 앞부분: {txt['text'][:300]}")
    for kw, sn in list((r.get("keyword_hits") or {}).items())[:3]:
        lv = (r.get("keyword_levels") or {}).get(kw, "")
        lines.append(f"'{kw}' 발췌({lv}): {(sn or '')[:150]}")
    if r.get("semantic_chunk"):
        t = conn().execute("SELECT text FROM chunks WHERE id=?", (r["semantic_chunk"],)).fetchone()
        if t:
            lines.append(f"관련 본문: {t['text'][:200]}")
    return "\n".join(lines)


def attach(results: list[dict], sh: str):
    if not results:
        return
    _init()
    cids = [r["cid"] for r in results]
    got = {}
    for i in range(0, len(cids), 500):
        part = cids[i:i + 500]
        for row in conn().execute(f"SELECT cid, score, why FROM reranks WHERE spec_hash=? AND cid IN "
                                  f"({','.join('?' * len(part))})", [sh, *part]):
            got[row["cid"]] = row
    for r in results:
        g = got.get(r["cid"])
        if g:
            r["rerank"], r["rerank_why"] = g["score"], g["why"]


def rerank(results: list[dict], s: dict, sh: str, qi: dict | None, top_k: int | None = None, batch: int = 20):
    cfg = settings()["llm"]
    model = cfg.get("rerank_model", "claude-haiku-5-5")
    k = top_k or int(cfg.get("rerank_top_k", 120))
    _init()
    todo = [r for r in results[:k] if r.get("rerank") is None]
    if not todo:
        return
    cond = _cond_text(s, qi)
    batches = [todo[i:i + batch] for i in range(0, len(todo), batch)]

    def run(b):
        prompt = f"[찾는 조건]\n{cond}\n\n[공고 카드]\n" + "\n\n".join(card(r) for r in b) + \
                 f"\n\n위 {len(b)}건 모두에 점수를 매겨라."
        try:
            out = llm.call(model, RR_SYSTEM, prompt, RR_SCHEMA, effort=cfg.get("rerank_effort"), timeout=300)
        except Exception as e:
            log.warning("재순위 실패: %s", e)
            return
        valid = {r["cid"] for r in b}
        with tx() as c:
            for it in out.get("items", []):
                if it["cid"] in valid:
                    c.execute("INSERT OR REPLACE INTO reranks(spec_hash, cid, model, score, why) VALUES (?,?,?,?,?)",
                              (sh, it["cid"], model, max(0, min(100, it["score"])), it["why"][:200]))

    with ThreadPoolExecutor(max_workers=int(cfg.get("rerank_workers", 6))) as ex:
        list(llm.ctx_map(ex, run, batches))
    attach(results, sh)
