"""수집 출처 등록부: 나라장터·누리장터(API) + 기관 자체 입찰 사이트(2차) + 대조 점검."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from ..db import conn, tx
from . import g2b_api, sites

NOTICE_NO_RE = re.compile(r"\b(R\d{2}[A-Z]{2}\d{8})(?:[-\s]?(\d{3}))?\b")


def collect_all(start: datetime, end: datetime) -> dict:
    rep = {"g2b_api": g2b_api.collect(start, end)}
    rep["sites"] = sites.collect_all()
    return rep


# ---------------- 대조 점검 ----------------
CROSS_OPS = [  # (검색형, 일반형) 같은 대상을 다른 오퍼레이션으로 다시 조회해 비교 — 용역만
    ("getBidPblancListInfoServcPPSSrch02", "getBidPblancListInfoServc02", "용역"),
]


def reconcile_all(days: int = 3) -> dict:
    """최근 days 일을 두 번째 경로(일반형 오퍼레이션)로 다시 조회해 저장소에 없는 공고를 보완.
    나라장터 웹 내부 요청은 사이트가 직접 호출을 거부하므로 사용하지 않는다(보호 장치 우회 안 함).
    웹 화면 대조는 익스텐션이 사용자가 연 나라장터 화면의 공고번호를 보내 주는 방식(observe)으로 한다."""
    end = datetime.now()
    start = end - timedelta(days=days)
    out = {}
    for _, op, cat in CROSS_OPS:
        try:
            seen, added = 0, []
            for it in g2b_api.fetch_items(g2b_api.PUBLIC, op, start, end):
                n = g2b_api.normalize("g2b", cat, it)
                if not n["notice_no"]:
                    continue
                seen += 1
                if g2b_api.upsert(n, "api2"):
                    added.append(n["cid"])
            out[op] = {"ok": True, "seen": seen, "added": added}
            with tx() as c:
                c.execute("INSERT OR REPLACE INTO reconcile(day, source, api_count, web_count, missing_in_api, note) "
                          "VALUES (?,?,?,?,?,?)",
                          (end.strftime("%Y-%m-%d"), f"g2b:{cat}", seen, None, json.dumps(added), "일반형 오퍼레이션 교차 조회"))
        except g2b_api.NotRegistered:
            out[op] = {"ok": False, "error": "인증키 미등록"}
        except Exception as e:
            out[op] = {"ok": False, "error": str(e)[:300]}
    return out


def lookup_notice_no(no: str) -> list[str]:
    """공고번호로 API 조회(inqryDiv=2). 찾은 cid 목록."""
    found = []
    for _, op, cat in CROSS_OPS:
        try:
            body = g2b_api._call_params(g2b_api.PUBLIC, op, {"inqryDiv": "2", "bidNtceNo": no})
        except g2b_api.NotRegistered:
            continue
        except Exception:
            continue
        items = body.get("items") or []
        for it in items:
            n = g2b_api.normalize("g2b", cat, it)
            g2b_api.upsert(n, "web")
            found.append(n["cid"])
        if found:
            break
    return found


def observe(page_url: str, text: str) -> dict:
    """익스텐션이 보낸 나라장터 화면 텍스트에서 공고번호를 찾아, 저장소에 없는 것은 API 로 보완."""
    nos = {m.group(1) for m in NOTICE_NO_RE.finditer(text or "")}
    known = set()
    if nos:
        q = ",".join("?" * len(nos))
        known = {r["notice_no"] for r in conn().execute(
            f"SELECT DISTINCT notice_no FROM notices WHERE notice_no IN ({q})", list(nos))}
    missing = sorted(nos - known)
    recovered, unresolved = [], []
    for no in missing[:50]:
        got = lookup_notice_no(no)
        (recovered if got else unresolved).append(no)
    with tx() as c:
        for no in missing:
            c.execute("UPDATE notices SET seen_via = seen_via || ',web' WHERE notice_no=? AND seen_via NOT LIKE '%web%'", (no,))
        c.execute("INSERT OR REPLACE INTO reconcile(day, source, api_count, web_count, missing_in_api, missing_in_web, note) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (datetime.now().strftime("%Y-%m-%d %H:%M"), "web-observe", len(known), len(nos),
                   json.dumps(unresolved), json.dumps(recovered), page_url[:300]))
    return {"seen": len(nos), "known": len(known), "recovered": recovered, "unresolved": unresolved}
