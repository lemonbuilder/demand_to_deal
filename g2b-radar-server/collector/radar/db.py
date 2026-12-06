"""SQLite 저장소. 4차(공유)를 위해 검색·알림은 user_id 로 구분."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS notices (
  cid TEXT PRIMARY KEY,              -- 출처:공고번호-차수
  source TEXT NOT NULL,              -- g2b | nuri | <기관 사이트 코드>
  notice_no TEXT NOT NULL,
  notice_ord TEXT NOT NULL DEFAULT '',
  category TEXT,                     -- 용역/물품/공사/기타/민간…
  title TEXT,
  org TEXT,                          -- 공고기관
  demand_org TEXT,                   -- 수요기관
  posted_at TEXT,                    -- 'YYYY-MM-DD HH:MM:SS'
  deadline_at TEXT,                  -- 입찰(제안서) 마감
  open_at TEXT,
  budget INTEGER,                    -- 배정예산(없으면 추정가격)
  contract_method TEXT,
  kind TEXT,                         -- 등록공고/변경공고/취소공고…
  url TEXT,
  raw TEXT,                          -- 원본 JSON
  first_seen TEXT DEFAULT (datetime('now','localtime')),
  last_seen TEXT DEFAULT (datetime('now','localtime')),
  seen_via TEXT DEFAULT '',          -- api,web 등 발견 경로
  doc_status TEXT DEFAULT 'pending', -- pending|fetched|extracted|indexed|done|error|skipped
  doc_error TEXT,
  doc_attempts INTEGER DEFAULT 0,
  doc_pass INTEGER DEFAULT 0,       -- 0 미처리, 1 빠른 처리(핵심·OCR 없음), 2 보완 완료
  superseded_by TEXT                 -- 이후 차수 cid
);
CREATE INDEX IF NOT EXISTS ix_notices_deadline ON notices(deadline_at);
CREATE INDEX IF NOT EXISTS ix_notices_status ON notices(doc_status);
CREATE INDEX IF NOT EXISTS ix_notices_no ON notices(source, notice_no);

CREATE TABLE IF NOT EXISTS attachments (
  cid TEXT, seq INTEGER, name TEXT, url TEXT, path TEXT,
  size INTEGER, status TEXT, error TEXT, sha1 TEXT,
  PRIMARY KEY (cid, seq)
);

CREATE TABLE IF NOT EXISTS docs (           -- 판독 결과(파일별)
  cid TEXT, seq INTEGER, name TEXT, doctype TEXT, kind TEXT, method TEXT,
  status TEXT, chars INTEGER, text TEXT,
  PRIMARY KEY (cid, seq, name)
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(cid UNINDEXED, title, body, tokenize='trigram');
-- fts 의 cid 는 색인되지 않아 cid 로 찾으면 전체를 훑는다(건당 0.5초) → rowid 대응표
CREATE TABLE IF NOT EXISTS fts_map (cid TEXT PRIMARY KEY, rid INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cid TEXT, doc TEXT, section TEXT, text TEXT, emb BLOB
);
CREATE INDEX IF NOT EXISTS ix_chunks_cid ON chunks(cid);

CREATE TABLE IF NOT EXISTS facts (           -- Haiku 요소 추출
  cid TEXT PRIMARY KEY, model TEXT, json TEXT, created TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, email TEXT, token TEXT UNIQUE,
  created TEXT DEFAULT (datetime('now','localtime'))
);
INSERT OR IGNORE INTO users(id, name, token) VALUES (1, 'owner', 'local');

CREATE TABLE IF NOT EXISTS searches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER DEFAULT 1,
  name TEXT, spec TEXT,                -- 검색 조건 JSON
  alert INTEGER DEFAULT 0,             -- 알림 대상 여부
  email INTEGER DEFAULT 0,
  last_alert_at TEXT,
  created TEXT DEFAULT (datetime('now','localtime')),
  updated TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS judgments (       -- Opus 정밀 판정 캐시
  spec_hash TEXT, cid TEXT, model TEXT,
  verdict TEXT, score REAL, reason TEXT, evidence TEXT,
  created TEXT DEFAULT (datetime('now','localtime')),
  PRIMARY KEY (spec_hash, cid)
);

CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER DEFAULT 1, search_id INTEGER, cid TEXT,
  verdict TEXT, reason TEXT,
  created TEXT DEFAULT (datetime('now','localtime')),
  seen INTEGER DEFAULT 0, emailed INTEGER DEFAULT 0,
  UNIQUE(search_id, cid)
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, started TEXT, finished TEXT,
  ok INTEGER, detail TEXT
);

CREATE TABLE IF NOT EXISTS reconcile (
  day TEXT, source TEXT, api_count INTEGER, web_count INTEGER,
  missing_in_api TEXT, missing_in_web TEXT, note TEXT,
  created TEXT DEFAULT (datetime('now','localtime')),
  PRIMARY KEY (day, source)
);
"""

_local = threading.local()
_init_lock = threading.Lock()
_inited = False


def conn() -> sqlite3.Connection:
    global _inited
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=60, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=60000")
        with _init_lock:
            if not _inited:
                c.executescript(SCHEMA)
                for ddl in ("ALTER TABLE notices ADD COLUMN doc_pass INTEGER DEFAULT 0",):
                    try:
                        c.execute(ddl)
                        # 이전 버전에서 OCR 포함 전체 판독을 마친 공고는 보완 완료로 표시
                        c.execute("UPDATE notices SET doc_pass=2 WHERE doc_status IN ('extracted','indexed','done')")
                        c.commit()
                    except sqlite3.OperationalError:
                        pass
                try:  # 첨부를 받을 공고 표시(검색 조건의 기본 필터를 통과한 공고만 1, 2026-12-07 사용자 결정)
                    c.execute("ALTER TABLE notices ADD COLUMN doc_wanted INTEGER DEFAULT 0")
                    c.commit()
                except sqlite3.OperationalError:
                    pass
                if c.execute("SELECT 1 FROM fts_map LIMIT 1").fetchone() is None:
                    c.execute("INSERT OR REPLACE INTO fts_map(cid, rid) SELECT cid, max(rowid) FROM fts GROUP BY cid")
                    c.commit()
                _inited = True
        _local.c = c
    return c


@contextmanager
def tx():
    c = conn()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise


def log_run(kind: str, started: str, ok: bool, detail: str):
    with tx() as c:
        c.execute("INSERT INTO runs(kind, started, finished, ok, detail) VALUES (?,?,datetime('now','localtime'),?,?)",
                  (kind, started, int(ok), detail[:4000]))


def fts_put(c: sqlite3.Connection, cid: str, title: str, body: str):
    """전문 색인 교체(공고당 1행). cid 대응표로 rowid 삭제·삽입."""
    r = c.execute("SELECT rid FROM fts_map WHERE cid=?", (cid,)).fetchone()
    if r:
        c.execute("DELETE FROM fts WHERE rowid=?", (r[0],))
    cur = c.execute("INSERT INTO fts(cid, title, body) VALUES (?,?,?)", (cid, title, body))
    c.execute("INSERT OR REPLACE INTO fts_map(cid, rid) VALUES (?,?)", (cid, cur.lastrowid))


def fts_get(cid: str, expr: str = "body"):
    r = conn().execute(f"SELECT {expr} AS v FROM fts WHERE rowid=(SELECT rid FROM fts_map WHERE cid=?)", (cid,)).fetchone()
    return r["v"] if r else None
