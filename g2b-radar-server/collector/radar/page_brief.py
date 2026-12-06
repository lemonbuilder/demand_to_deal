"""페이지 연결(추가 익스텐션): 지금 보고 있는 웹 페이지를 3가지 측면으로 요약하고, 측면별로 레이더 공고를 찾는다.

LLM 호출은 페이지당 1회(Sonnet, 결과 캐시). 공고 검색은 질의 해석·재순위·판정 없이 1차 검색만(토큰 0).
더 정밀한 검색은 대시보드(#q=...)로 넘겨서 한다.
"""
from __future__ import annotations

import hashlib
import json
import logging

from . import llm, search as S
from .config import settings
from .db import conn, tx

log = logging.getLogger("radar.page_brief")

ASPECTS = ["핵심 주제", "기술·방법", "공공 수요·정책"]

SYSTEM = """너는 공공 입찰(나라장터 용역) 탐색을 돕는 분석가다.
사용자가 보고 있는 웹 페이지 본문을 읽고, 아래 3가지 측면으로 나눠 한국어로 요약한다.
1) 핵심 주제: 이 페이지가 무엇을 다루는가
2) 기술·방법: 어떤 기술·방법론·수단이 쓰이는가
3) 공공 수요·정책: 어떤 공공기관·정책·사회 문제가 이것을 필요로 하는가(정부가 발주할 만한 지점)
각 측면마다:
- summary: 2~3문장, 페이지에 근거한 내용만(추측 금지, 페이지에 없으면 '페이지에 언급 없음'이라 쓰고 일반적 연결만 간단히)
- keywords: 나라장터 용역 공고 제목·과업지시서에 실제로 쓰일 법한 한국어 검색어 3~6개(너무 일반적인 말 '시스템','사업','연구' 단독 금지)
- query: 이 측면과 관련된 용역 공고를 찾기 위한 한 문장 설명(예: '위성영상을 활용해 산림 변화를 분석하는 연구용역')
page_summary 는 페이지 전체를 1문장으로."""

SCHEMA = {
    "type": "object",
    "properties": {
        "page_summary": {"type": "string"},
        "aspects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "summary": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string"},
                },
                "required": ["name", "summary", "keywords", "query"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["page_summary", "aspects"],
    "additionalProperties": False,
}

MAX_CHARS = 15000
TOP_N = 8


def _init():
    with tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS page_brief(key TEXT PRIMARY KEY, url TEXT, title TEXT, json TEXT,
                     created TEXT DEFAULT (datetime('now','localtime')))""")


def _text(title: str, text: str, selection: str) -> tuple[str, bool]:
    sel = (selection or "").strip()
    if len(sel) >= 100:          # 사용자가 긁어 둔 부분이 있으면 그 부분만 요약
        return sel[:MAX_CHARS], True
    body = " ".join((text or "").split())
    return body[:MAX_CHARS], False


class NeedKey(Exception):
    """개인 API 키 없이 요청했는데 이 서버는 자체 요약을 허용하지 않음(클라우드 기본)."""


def server_llm_allowed() -> bool:
    """키 없는 요청을 서버 자신의 Claude(내 Mac 은 구독, 클라우드는 운영자 키)로 요약할지. 기본: 로컬 허용, 클라우드 금지."""
    return bool(settings().get("page", {}).get("server_llm", True))


def summarize(url: str, title: str, text: str, selection: str = "", force: bool = False,
              api_key: str | None = None) -> dict:
    _init()
    body, used_sel = _text(title, text, selection)
    if len(body) < 50:
        raise ValueError("페이지에서 읽을 수 있는 본문이 거의 없습니다")
    key = hashlib.sha1(json.dumps([url, body], ensure_ascii=False).encode()).hexdigest()[:20]
    if not force:
        r = conn().execute("SELECT json FROM page_brief WHERE key=?", (key,)).fetchone()
        if r:
            out = json.loads(r["json"])
            out["cached"] = True
            return out
    cfg = settings()["llm"]
    model = cfg.get("understand_model", "claude-sonnet-5-5")
    prompt = f"[페이지 제목] {title}\n[주소] {url}\n[{'사용자가 선택한 부분' if used_sel else '본문'}]\n{body}"
    if api_key:
        out = llm.call_with_key(api_key, model, SYSTEM, prompt, SCHEMA, effort="low", timeout=240)
    elif server_llm_allowed():
        out = llm.call(model, SYSTEM, prompt, SCHEMA, effort="low", timeout=240, retries=1)
    else:
        raise NeedKey("이 서버는 개인 Claude API 키가 있어야 페이지를 요약합니다. 익스텐션 설정에 키를 넣어 주세요")
    asp = (out.get("aspects") or [])[:3]
    for i, a in enumerate(asp):
        a["name"] = ASPECTS[i] if i < len(ASPECTS) else a.get("name", "")
        a["keywords"] = [k.strip() for k in a.get("keywords", []) if k and k.strip()][:6]
    out["aspects"] = asp
    out["used_selection"] = used_sel
    out["key"] = key
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO page_brief(key,url,title,json) VALUES (?,?,?,?)",
                  (key, url, title, json.dumps(out, ensure_ascii=False)))
    out["cached"] = False
    return out


def aspect_spec(a: dict) -> dict:
    """대시보드에서도 같은 조건으로 다시 검색할 수 있게, 화면 입력칸으로 표현 가능한 값만 담는다."""
    return {"keywords": a.get("keywords", []), "description": a.get("query", ""), "combine": "or",
            "keyword_mode": "any", "status": ["imminent", "open"]}


_FIELDS = ("cid", "title", "org", "demand_org", "posted_at", "deadline_at", "deadline_status", "days_left",
           "budget", "url", "rank_score")


def brief(url: str, title: str, text: str, selection: str = "", force: bool = False,
          api_key: str | None = None) -> dict:
    """요약부터 측면별 검색까지 '사용자 요청'으로 표시 — 그동안 뒤에서 하는 첨부 판독·임베딩은 멈춘다(경합 제거)."""
    from . import busy
    with busy.searching():
        return _brief(url, title, text, selection, force, api_key)


def _brief(url, title, text, selection, force, api_key):
    out = summarize(url, title, text, selection, force, api_key)
    for a in out["aspects"]:
        spec = aspect_spec(a)
        try:
            res = S.search({**spec, "understand": False, "judge": False, "max_results": 100}, run_judge=False)
            a["count"] = res["count"]
            a["results"] = [{**{k: r.get(k) for k in _FIELDS}, "hits": list((r.get("keyword_hits") or {}).keys())[:4]}
                            for r in res["results"][:TOP_N]]
        except Exception as e:
            log.exception("측면 검색 실패")
            a["count"], a["results"], a["error"] = 0, [], str(e)[:200]
        a["spec"] = spec
    return out
