"""백그라운드 작업: 검색 요청 시 그 기간만 수집 → 문서 처리 → (정해진 시각) 알림 → (하루 1회) 원본 정리."""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from datetime import datetime, timedelta

from . import alerts, llm, process
from .config import settings
from .db import conn, log_run, tx
from .fetch import notice_dir
from .sources import registry

log = logging.getLogger("radar.scheduler")
_collect_lock = threading.Lock()
_process_lock = threading.Lock()
STATE = {"collect": None, "process": None, "alerts": None, "reconcile": None, "busy": set()}


def _last(kind: str) -> str | None:
    r = conn().execute("SELECT max(started) FROM runs WHERE kind=? AND ok=1", (kind,)).fetchone()
    return r[0]


_F = "%Y-%m-%d %H:%M:%S"


# ---------------- 검색 요청에 맞춘 수집(받아 둔 구간 기록) ----------------
def _cov_table():
    with tx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS coverage (start TEXT NOT NULL, end TEXT NOT NULL)")


def _coverage() -> list[tuple[datetime, datetime]]:
    _cov_table()
    return [(datetime.strptime(r["start"], _F), datetime.strptime(r["end"], _F))
            for r in conn().execute("SELECT start, end FROM coverage ORDER BY start")]


def _add_coverage(start: datetime, end: datetime):
    """수집을 마친 게시일시 구간을 더하고 겹치거나 맞닿은 구간은 합친다."""
    iv = sorted(_coverage() + [(start, end)])
    merged: list[list[datetime]] = []
    for a, b in iv:
        if merged and a <= merged[-1][1] + timedelta(minutes=1):
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    with tx() as c:
        c.execute("DELETE FROM coverage")
        c.executemany("INSERT INTO coverage(start, end) VALUES (?,?)", [(a.strftime(_F), b.strftime(_F)) for a, b in merged])


def _all_ok(rep: dict) -> bool:
    ops = (rep.get("g2b_api") or {}).get("ops", {})
    return bool(ops) and all(v.get("ok") for v in ops.values())


def _gaps(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    out, cur = [], start
    for a, b in _coverage():
        if b <= cur or a >= end:
            continue
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if cur < end:
        out.append((cur, end))
    return out


def spec_window(spec: dict | None) -> tuple[datetime, datetime]:
    """검색 조건의 기간을 '게시일시' 조회 구간으로 바꾼다. 기간을 안 주면 최근 default_days(기본 30일).
    - 게시일 기준: date_from~date_to (한쪽만 주면 다른 쪽은 지금 / date_to 에서 default_days 앞)
    - 마감일 기준: 마감이 date_from~date_to 인 공고는 그 전에 게시되므로 (date_from 또는 오늘) - default_days ~ date_to"""
    spec = spec or {}
    days = int(settings()["collect"].get("default_days", 30))
    now = datetime.now()
    d = lambda v: datetime.strptime(str(v)[:10], "%Y-%m-%d")
    dfrom, dto = spec.get("date_from"), spec.get("date_to")
    end = min(now, d(dto) + timedelta(days=1)) if dto else now
    if spec.get("date_field") == "deadline":
        start = (d(dfrom) if dfrom else now) - timedelta(days=days)
    else:
        start = d(dfrom) if dfrom else end - timedelta(days=days)
    return start, end


def ensure_window(spec: dict | None, min_gap_minutes: int = 1) -> dict:
    """검색 조건의 기간 중 아직 받지 않은 구간만 받는다. 지금에 닿는 구간은 API 반영 지연 대비로 2시간 겹쳐 받고,
    하루 첫 요청 때 최근 overlap_days 를 한 번 다시 훑는다(늦게 올라온 공고 보완)."""
    start, end = spec_window(spec)
    rep = {"window": [start.strftime(_F), end.strftime(_F)], "gaps": [], "new": 0, "ok": True}
    if start >= end:
        return rep
    cfg = settings()["collect"]
    now = datetime.now()
    cov = _coverage()
    latest = max((b for _, b in cov), default=None)
    segs = []
    for a, b in _gaps(start, end):
        if (b - a).total_seconds() < min_gap_minutes * 60:  # 방금 받은 구간 바로 뒤 몇 초는 건너뜀
            continue
        if latest and abs((a - latest).total_seconds()) < 60:  # 가장 최근 수집에 이어지는 구간은 API 반영 지연 대비 2시간 겹쳐
            a = max(start, a - timedelta(hours=2))
        segs.append((a, b))
    today = now.strftime("%Y-%m-%d")
    if end >= now - timedelta(minutes=1) and not _done_since("rescan", today + " 00:00"):
        if cov:  # 하루 첫 요청: 최근 overlap_days 를 한 번 다시 훑어 늦게 올라온 공고 보완
            segs.append((max(start, now - timedelta(days=int(cfg["overlap_days"]))), now))
        log_run("rescan", now.strftime(_F), True, "{}")
    merged: list[list[datetime]] = []
    for a, b in sorted(segs):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        c = do_collect(a, b)
        rep["gaps"].append([a.strftime(_F), b.strftime(_F)])
        rep["new"] += ((c or {}).get("g2b_api") or {}).get("new", 0) if isinstance(c, dict) else 0
        rep["ok"] = rep["ok"] and isinstance(c, dict) and "skipped" not in c and _all_ok(c)
    return rep


def do_collect(since: datetime | None = None, until: datetime | None = None) -> dict:
    """since~until(기본 지금) 구간을 조회해 받아 둔 자료에 더한다(검색 요청 시 ensure_window 가 빈 구간만 넘김).
    since 가 없으면(수동 '지금 수집') 마지막 수집 시점부터 이어 받되 최소 overlap_days 겹쳐 조회.
    모든 오퍼레이션이 정상이면 그 구간을 coverage 에 기록(오류가 난 구간은 다음 검색 때 다시 받음)."""
    if not _collect_lock.acquire(blocking=(since is not None), timeout=120 if since is not None else -1):
        return {"skipped": "수집 진행 중"}
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    STATE["busy"].add("collect")
    try:
        cfg = settings()["collect"]
        now = datetime.now()
        last = _last("collect")
        end = min(until or now, now)
        if since:
            start = since
        elif last is None:  # 받아 둔 자료가 없으면 기본 기간(default_days)
            start = now - timedelta(days=int(cfg["default_days"]))
        else:  # 기존 자료는 두고, 마지막 수집 시점부터 이어 받기. 늦은 반영 대비로 overlap_days 는 항상 겹쳐 조회
            start = min(datetime.strptime(last, "%Y-%m-%d %H:%M:%S") - timedelta(hours=2),
                        now - timedelta(days=int(cfg["overlap_days"])))
        rep = registry.collect_all(start, end)
        rep["window"] = [start.strftime(_F), end.strftime(_F)]
        if _all_ok(rep):
            _add_coverage(start, end)
        log_run("collect", started, True, json.dumps(rep, ensure_ascii=False))
        STATE["collect"] = rep
        return rep
    except Exception as e:
        log_run("collect", started, False, repr(e))
        raise
    finally:
        STATE["busy"].discard("collect")
        _collect_lock.release()


def do_process(limit: int | None = None) -> dict:
    if not _process_lock.acquire(blocking=False):
        return {"skipped": "처리 진행 중"}
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    STATE["busy"].add("process")
    try:
        rep = process.run_pending(limit=limit)
        log_run("process", started, True, json.dumps(rep, ensure_ascii=False))
        STATE["process"] = rep
        return rep
    except Exception as e:
        log_run("process", started, False, repr(e))
        raise
    finally:
        STATE["busy"].discard("process")
        _process_lock.release()


def do_alerts() -> dict:
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        rep = alerts.run_alerts()
        log_run("alerts", started, True, json.dumps(rep, ensure_ascii=False))
        STATE["alerts"] = rep
        return rep
    except Exception as e:
        log_run("alerts", started, False, repr(e))
        raise


def do_reconcile() -> dict:
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        rep = registry.reconcile_all()
        log_run("reconcile", started, True, json.dumps(rep, ensure_ascii=False))
        STATE["reconcile"] = rep
        return rep
    except Exception as e:
        log_run("reconcile", started, False, repr(e))
        raise


def cleanup_originals():
    """마감 후 keep_original_days 지난 공고의 원본 첨부 삭제(판독 텍스트·색인은 유지)"""
    days = int(settings()["collect"]["keep_original_days"])
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rows = conn().execute("SELECT cid FROM notices WHERE deadline_at < ? AND doc_status IN ('done','indexed','extracted')",
                          (cut,)).fetchall()
    n = 0
    for r in rows:
        d = notice_dir(r["cid"])
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    with tx() as c:
        c.execute("UPDATE attachments SET path=NULL WHERE cid IN (SELECT cid FROM notices WHERE deadline_at < ?)", (cut,))
    return n


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        log.exception("작업 실패 %s: %s", fn.__name__, e)


def has_alerts() -> bool:
    return conn().execute("SELECT 1 FROM searches WHERE alert=1 LIMIT 1").fetchone() is not None


def do_refresh(spec: dict | None = None, min_gap_minutes: int = 1, max_new: int = 150) -> dict:
    """검색 요청 시: 검색 조건의 기간(없으면 최근 default_days) 중 아직 받지 않은 구간만 조회하고,
    새로 나온 마감 전 공고의 첨부를 시간 제한 안에서 바로 읽어 전문 색인(나머지·임베딩은 뒤에서 이어서 처리)."""
    rep = {"collected": False, "new": 0, "read": 0, "queued": 0, "last_update": _last("collect")}
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not settings()["collect"].get("refresh_on_search", True):
        return rep
    w = ensure_window(spec, min_gap_minutes)
    from . import search as SR
    rep["wanted"] = SR.mark_wanted(spec)  # 이 검색 조건에 맞는 공고만 첨부를 받음
    rep["collected"] = bool(w["gaps"])
    rep["new"] = w["new"]
    rep["window"] = w["window"]
    rep["collect_ok"] = w["ok"]
    rep["last_update"] = _last("collect")
    rows = conn().execute("""SELECT cid, deadline_at, posted_at FROM notices WHERE doc_status='pending'
                             AND doc_wanted=1 AND superseded_by IS NULL AND first_seen >= ?""",
                          ((datetime.now() - timedelta(minutes=max(min_gap_minutes, 1) + 60)).strftime("%Y-%m-%d %H:%M:%S"),)).fetchall()
    todo = [r["cid"] for r in rows if process.is_open(r)]
    todo.sort()
    from concurrent.futures import ThreadPoolExecutor
    # 검색 응답을 오래 붙잡지 않도록 시간 제한 안에서만 읽고(나머지는 뒤에서 이어서), 마감 임박 순으로
    budget = float(settings()["collect"].get("refresh_read_seconds", 40))
    t_end = time.time() + budget
    dl = {r["cid"]: r["deadline_at"] or "9999" for r in rows}
    todo.sort(key=lambda c: dl.get(c, "9999"))
    from concurrent.futures import wait
    ex = ThreadPoolExecutor(10)
    futs = [ex.submit(lambda c=c: process.process_one(c, "extracted") if time.time() < t_end else "later")
            for c in todo[:max_new]]
    wait(futs, timeout=budget)  # 시간이 되면 응답부터 하고, 읽던 문서는 뒤에서 마저 끝낸다
    ex.shutdown(wait=False)
    res = [f.result() if f.done() else "later" for f in futs]
    rep["read"] = sum(r == "done" for r in res)
    rep["queued"] = max(0, len(todo) - max_new) + sum(r == "later" for r in res)
    if todo:  # 남은 단계(임베딩·요소 추출)는 뒤에서
        threading.Thread(target=lambda: _safe(do_process), daemon=True).start()
    log_run("refresh", started, True, json.dumps(rep, ensure_ascii=False))
    return rep


def embed_worker(stop: threading.Event):
    """임베딩 전용 작업자: 대기분이 있으면 쉬지 않고 처리(로컬 GPU), 없으면 1분 대기.
    요소 추출·2차 보완과 병렬로 돌아 GPU 가 놀지 않게 한다."""
    while not stop.is_set():
        try:
            n = process.embed_next(20)
        except Exception as e:
            log.exception("임베딩 작업 실패: %s", e)
            n = 0
        if n == 0:
            stop.wait(60)


def _periodic_prepare():
    """주기 수집(검색 즉시 응답용): 검색 요청과 같은 방식으로 지난 수집 이후 빈 구간만 받고(겹침 2시간, 하루 첫 회만 overlap_days 재조회),
    기본 필터를 통과한 새 공고를 '첨부 받을 공고'로 표시해 뒤에서 첨부 판독·색인까지 미리 해 둔다."""
    w = ensure_window(None)
    from . import search as SR
    SR.mark_wanted(None)
    do_process()
    return w


def loop(stop: threading.Event):
    """1분마다 확인.
    - periodic = true 면 interval_minutes 마다 빈 구간만 수집하고 새 공고 첨부를 미리 읽어 둔다(_periodic_prepare).
      false 면 요청 없는 선제 수집은 하지 않는다.
    - 검색 요청이 들어오면 그 조건의 기간(없으면 최근 default_days) 중 아직 받지 않은 구간만 수집·첨부 판독 후 응답.
    - 알림을 켠 조건이 있으면 알림 시각에 그 조건의 기간을 받은 뒤 판정·알림.
    - 받아 둔 공고의 처리(임베딩은 전용 작업자, 요소 추출·2차 보완은 15분마다)는 계속 이어서 한다."""
    fired: set[str] = set()
    threading.Thread(target=lambda: _safe(do_process), daemon=True).start()
    threading.Thread(target=embed_worker, args=(stop,), daemon=True).start()
    while not stop.is_set():
        cfg = settings()
        now = datetime.now()
        alerts_on = has_alerts()
        if cfg["collect"].get("periodic", False):  # 상시 준비(검색 즉시 응답용)
            last = _last("collect")
            due = last is None or (now - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() >= \
                int(cfg["collect"]["interval_minutes"]) * 60
            if due and "collect" not in STATE["busy"]:
                threading.Thread(target=lambda: _safe(_periodic_prepare), daemon=True).start()
        hm = now.strftime("%H:%M")
        day = now.strftime("%Y-%m-%d")
        # 원본 첨부 정리는 하루 1회
        key = f"cleanup {day}"
        if key not in fired and not _done_since("cleanup", day + " 00:00"):
            fired.add(key)
            threading.Thread(target=lambda: _safe(_cleanup_logged), daemon=True).start()
        if alerts_on:  # 알림 시각: 알림을 켠 저장 조건을 검색 요청으로 보고 그 기간을 받은 뒤 판정
            for t in cfg["alerts"]["times"][:2]:
                key = f"alert {day} {t}"
                if hm >= t and key not in fired and _alert_not_done_since(f"{day} {t}"):
                    fired.add(key)
                    threading.Thread(target=lambda: (_safe(_collect_for_alerts), _safe(do_process), _safe(do_alerts)),
                                     daemon=True).start()
        # 이미 받아 둔 공고의 남은 처리(요소 추출·2차 보완)는 15분마다 이어서 — 수집은 하지 않음
        # 직전 묶음이 요소 추출을 꽉 채워 했으면(남은 대기분 있음, 한도 멈춤 아님) 15분을 기다리지 않고 바로 다음 묶음
        prev = STATE.get("process") or {}
        more = prev.get("facts", 0) > 0 and not prev.get("paused") and not llm.paused()
        if (now.minute % 15 == 0 or more) and "process" not in STATE["busy"]:
            threading.Thread(target=lambda: _safe(do_process), daemon=True).start()
        stop.wait(60)


def _cleanup_logged():
    started = datetime.now().strftime(_F)
    n = cleanup_originals()
    log_run("cleanup", started, True, json.dumps({"removed_dirs": n}))


def _collect_for_alerts():
    from . import search as SR
    for r in conn().execute("SELECT spec FROM searches WHERE alert=1").fetchall():
        ensure_window(json.loads(r["spec"]))
        SR.mark_wanted(json.loads(r["spec"]))


def _done_since(kind: str, ts: str) -> bool:
    return conn().execute("SELECT 1 FROM runs WHERE kind=? AND started >= ?", (kind, ts + ":00")).fetchone() is not None


def _alert_not_done_since(ts: str) -> bool:
    r = conn().execute("SELECT 1 FROM runs WHERE kind='alerts' AND started >= ?", (ts + ":00",)).fetchone()
    return r is None
