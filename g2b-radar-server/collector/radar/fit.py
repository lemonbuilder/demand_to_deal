"""참여 판단(Fit Check): 기업 역량 카드 × 공고 요소(facts) → capability 규칙 판정.

- 판정 엔진은 저장소의 capability 모듈(팀원 작성)을 그대로 불러 쓴다(이쪽에서 고치지 않음).
- 역량 카드는 요청마다 받아 판정에만 쓰고 서버에 저장·기록하지 않는다(기업 PC 브라우저에만 보관).
- 공고 요소가 없으면 개인 Claude 키가 있을 때만 그 공고 1건을 추출한다(기존 추출 단계 재사용, 결과는 서버에 저장).
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from .config import ROOT, settings
from .db import conn

import logging
log = logging.getLogger("radar.fit")
from contextvars import ContextVar
NOTE: ContextVar = ContextVar("fit_note", default="")

MAX_CARD = 100_000  # 카드 크기 상한(바이트)


class FitError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _cfg() -> dict:
    return {"enabled": True, "capability_path": "../capability", **settings().get("fit", {})}


def _engine():
    """capability 패키지를 찾아 불러온다(없으면 None → 기능 꺼짐)."""
    p = Path(_cfg()["capability_path"])
    p = (ROOT / p).resolve() if not p.is_absolute() else p
    if not (p / "match.py").exists():
        return None
    parent = str(p.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    try:
        from capability.card import CapabilityCard
        from capability.match import match
    except Exception:
        return None
    return CapabilityCard, match


def available() -> bool:
    return bool(_cfg()["enabled"]) and _engine() is not None


def _card(text: str):
    CapabilityCard, _ = _engine()
    if not text or not text.strip():
        raise FitError(400, "역량 카드가 비어 있습니다")
    if len(text.encode("utf-8")) > MAX_CARD:
        raise FitError(413, "역량 카드가 너무 큽니다(100KB 이하)")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise FitError(422, f"카드 형식 오류: {str(e)[:120]}") from None
    try:
        return CapabilityCard.model_validate(data)
    except Exception as e:  # pydantic 검증 오류: 위치만 알려 준다(값은 되돌려 보내지 않음)
        locs = []
        for err in getattr(e, "errors", lambda: [])()[:5]:
            locs.append(".".join(str(x) for x in err.get("loc", ())))
        raise FitError(422, "카드 항목 오류: " + (", ".join(locs) or "형식 확인 필요")) from None


def _facts(cid: str, extract: bool) -> tuple[dict | None, str]:
    """공고 요소와 상태. 상태: ok · extracted(이번에 추출) · no_facts. Claude 미사용 시 규칙 기반 추출."""
    import json
    from . import llm, process
    c = conn()
    r = c.execute("SELECT json, model FROM facts WHERE cid=?", (cid,)).fetchall()
    if r and not (r[0]["model"] == "rule" and extract and llm.has_key()):   # 규칙 추출본은 키가 있으면 Claude로 다시 추출
        return json.loads(r[0]["json"]), "ok"
    if not extract:
        return None, "no_facts"
    st = c.execute("SELECT doc_status FROM notices WHERE cid=?", (cid,)).fetchall()
    if not st:
        raise FitError(404, "공고를 찾을 수 없습니다")
    status = st[0]["doc_status"]
    if status not in ("skipped", "indexed", "extracted", "done"):
        process.process_one(cid, "indexed")       # 첨부를 아직 안 받았으면 받아서 판독(추출의 근거)
    use_ai = llm.has_key() and status != "skipped"   # 첨부 없는 공고는 API 원본 항목뿐이라 규칙으로 충분
    try:
        if use_ai:
            process.stage_facts(cid)              # 개인 Claude 키로 추출(Haiku)
        else:
            from . import facts_rule
            import json as _j
            from .db import tx
            with tx() as w:
                w.execute("INSERT OR REPLACE INTO facts(cid, model, json) VALUES (?,?,?)",
                          (cid, "rule", _j.dumps(facts_rule.extract(cid), ensure_ascii=False)))
    except Exception as e:
        if not use_ai:
            raise FitError(500, f"공고 요소 추출 실패: {str(e)[:120]}") from None
        log.warning("Claude 추출 실패, 규칙 추출로 대체: %s", e)   # 키 오류(크레딧 부족 등)도 판단은 계속
        NOTE.set("Claude 추출 실패(" + str(e)[:60] + "), 규칙 기반 추출로 판단")
        from . import facts_rule
        import json as _j
        from .db import tx
        with tx() as w:
            w.execute("INSERT OR REPLACE INTO facts(cid, model, json) VALUES (?,?,?)",
                      (cid, "rule", _j.dumps(facts_rule.extract(cid), ensure_ascii=False)))
    r = c.execute("SELECT json FROM facts WHERE cid=?", (cid,)).fetchall()
    if not r:
        return None, "no_facts"
    return json.loads(r[0]["json"]), "extracted"


def check(cid: str, card_text: str, extract: bool = True) -> dict:
    if not available():
        raise FitError(404, "참여 판단 기능이 꺼져 있습니다")
    card = _card(card_text)
    n = conn().execute("SELECT title FROM notices WHERE cid=?", (cid,)).fetchall()
    if not n:
        raise FitError(404, "공고를 찾을 수 없습니다")
    NOTE.set("")
    facts, state = _facts(cid, extract)
    out = {"cid": cid, "title": n[0]["title"], "company": card.company.name, "state": state, "note": NOTE.get()}
    if facts is None:
        out["report"] = None
        return out
    _, match = _engine()
    out["report"] = match(facts, card, cid=cid, title=n[0]["title"]).to_dict()
    return out
