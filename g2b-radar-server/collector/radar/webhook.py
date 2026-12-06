"""Webhook 수신: 팀원 크롬 익스텐션(제공자)이 나라장터 화면에서 본 공고번호를 '공고 발견' 이벤트로 보낸다.

강의자료(UML Use Case·Activity Diagram과 Webhook) 15·18쪽 절차를 따른다.
  요청 수신 → ① 서명 확인(틀리면 401) → ② 이벤트 ID 확인(이미 받았으면 처리 없이 200)
  → ③ 수신함 표에 기록 → ④ 바로 200 응답 → 작업자가 수신함을 꺼내 비동기 처리.

- 사전 등록: 팀원별 토큰과 서명 시크릿(`python -m radar adduser 이름` 또는 `secret 이름`).
- 서명: HMAC-SHA256(시크릿, "<보낸 시각(유닉스 초)>.<요청 본문 원문>") → 헤더 X-Radar-Signature: sha256=<hex>.
  보낸 시각(X-Radar-Timestamp)이 5분 넘게 차이 나면 거부(재사용 방지).
- 멱등성: (팀원, event_id) 를 수신함 표의 고유 키로 둔다.
- 유실 방지: 수신함에 기록(커밋)이 끝난 뒤에만 200 을 보낸다.
- 열람 기록 최소화: 공고번호와 시각만 받고, 처리 끝난 이벤트는 24시간 뒤 지운다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta

from .db import conn, tx

log = logging.getLogger("radar.webhook")

MAX_SKEW = 300          # 보낸 시각 허용 차이(초)
MAX_NOTICES = 50        # 이벤트 하나에 담을 수 있는 공고번호 수(기존 observe 와 같은 상한)
MAX_ATTEMPTS = 3        # 작업자 처리 재시도
KEEP_HOURS = 24         # 처리 끝난 이벤트 보관 시간
NOTICE_RE = re.compile(r"^R\d{2}[A-Z]{2}\d{8}$")
EVENT_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")

STATS = {"accepted": 0, "duplicate": 0, "rejected_signature": 0, "rejected_payload": 0}
_stats_lock = threading.Lock()

DDL = """
CREATE TABLE IF NOT EXISTS webhook_inbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL, event_id TEXT NOT NULL, type TEXT NOT NULL,
  payload TEXT NOT NULL, received TEXT DEFAULT (datetime('now','localtime')),
  status TEXT NOT NULL DEFAULT 'queued',      -- queued | done | failed
  attempts INTEGER NOT NULL DEFAULT 0, processed TEXT, result TEXT,
  UNIQUE (user_id, event_id)
);
CREATE INDEX IF NOT EXISTS ix_webhook_inbox_status ON webhook_inbox(status, id);
"""


class Reject(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _count(key: str):
    with _stats_lock:
        STATS[key] += 1


def ensure_schema():
    c = conn()
    c.executescript(DDL)
    try:
        c.execute("ALTER TABLE users ADD COLUMN secret TEXT")
        c.commit()
    except Exception:
        pass


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return "sha256=" + mac


def receive(token: str | None, timestamp: str | None, signature: str | None, body: bytes) -> dict:
    """①~④. 성공이면 {'status': 'queued'|'duplicate', 'event_id': …}, 실패면 Reject(401/400)."""
    ensure_schema()
    # ① 서명 확인
    u = conn().execute("SELECT id, secret FROM users WHERE token=?", (token or "",)).fetchone()
    if not u or not u["secret"]:
        _count("rejected_signature")
        raise Reject(401, "토큰이 올바르지 않거나 서명 시크릿이 발급되지 않았습니다")
    try:
        skew = abs(time.time() - int(timestamp or ""))
    except ValueError:
        skew = None
    if skew is None or skew > MAX_SKEW:
        _count("rejected_signature")
        raise Reject(401, "보낸 시각이 없거나 5분 넘게 차이 납니다(PC 시계 확인)")
    if not signature or not hmac.compare_digest(sign(u["secret"], timestamp, body), signature):
        _count("rejected_signature")
        raise Reject(401, "서명이 맞지 않습니다")
    # 본문 형식
    try:
        p = json.loads(body)
        eid, typ, nos = p["event_id"], p.get("type", "notice.observed"), p["notices"]
        assert isinstance(eid, str) and EVENT_RE.match(eid)
        assert typ == "notice.observed"
        assert isinstance(nos, list) and 0 < len(nos) <= MAX_NOTICES and all(isinstance(n, str) and NOTICE_RE.match(n) for n in nos)
    except Exception:
        _count("rejected_payload")
        raise Reject(400, f"본문 형식이 맞지 않습니다(event_id, type=notice.observed, notices 1~{MAX_NOTICES}개)")
    # ② 이벤트 ID 확인 ③ 수신함 기록 — 고유 키로 한 번에(동시에 같은 이벤트가 와도 하나만 들어감)
    stored = {"notices": sorted(set(nos)), "sent_at": p.get("sent_at"), "ext_version": p.get("ext_version")}
    with tx() as c:
        cur = c.execute("INSERT OR IGNORE INTO webhook_inbox(user_id, event_id, type, payload) VALUES (?,?,?,?)",
                        (u["id"], eid, typ, json.dumps(stored, ensure_ascii=False)))
    # ④ 기록(커밋)이 끝난 뒤 응답
    if cur.rowcount == 0:
        _count("duplicate")
        return {"status": "duplicate", "event_id": eid}
    _count("accepted")
    return {"status": "queued", "event_id": eid}


def process_next() -> bool:
    """수신함에서 가장 오래된 대기 이벤트 하나를 처리. 처리할 게 없으면 False."""
    from .sources import registry
    ensure_schema()
    r = conn().execute("SELECT * FROM webhook_inbox WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
    if not r:
        return False
    p = json.loads(r["payload"])
    try:
        res = registry.observe(f"webhook:user{r['user_id']}", "\n".join(p["notices"]))
        with tx() as c:
            c.execute("UPDATE webhook_inbox SET status='done', attempts=attempts+1, processed=datetime('now','localtime'), "
                      "result=? WHERE id=?", (json.dumps(res, ensure_ascii=False), r["id"]))
    except Exception as e:
        log.warning("웹훅 이벤트 처리 실패 %s: %s", r["event_id"], e)
        with tx() as c:
            c.execute("UPDATE webhook_inbox SET attempts=attempts+1, result=?, "
                      "status=CASE WHEN attempts+1 >= ? THEN 'failed' ELSE 'queued' END WHERE id=?",
                      (repr(e)[:500], MAX_ATTEMPTS, r["id"]))
    return True


def purge_old():
    cut = (datetime.now() - timedelta(hours=KEEP_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    with tx() as c:
        c.execute("DELETE FROM webhook_inbox WHERE status IN ('done','failed') AND received < ?", (cut,))


def worker(stop: threading.Event):
    """수신함 작업자: 대기 이벤트를 차례로 처리하고, 없으면 2초 쉰다. 1시간마다 오래된 기록 정리."""
    last_purge = 0.0
    while not stop.is_set():
        try:
            busy = process_next()
            if time.time() - last_purge > 3600:
                purge_old()
                last_purge = time.time()
        except Exception as e:
            log.exception("웹훅 작업자 오류: %s", e)
            busy = False
        if not busy:
            stop.wait(2)


def status() -> dict:
    ensure_schema()
    q = {r["status"]: r["n"] for r in conn().execute("SELECT status, count(*) n FROM webhook_inbox GROUP BY 1")}
    with _stats_lock:
        since_start = dict(STATS)
    return {"inbox": q, "since_start": since_start}
