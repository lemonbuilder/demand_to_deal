"""로컬 서버(FastAPI): 익스텐션(사이드 패널·대시보드)이 호출. 백그라운드 스케줄러도 함께 실행.

인증: 헤더 X-Radar-Token. 로컬 1인 사용은 기본 토큰 'local'(owner). 공유(4차)는 users 테이블 토큰.
"""
from __future__ import annotations

import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import scheduler, search as S
from .config import LOG_DIR, settings
from .db import conn, tx
from .sources import registry

logging.basicConfig(filename=LOG_DIR / "server.log", level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
_stop = threading.Event()


@asynccontextmanager
async def lifespan(app):
    conn()
    if settings().get("server", {}).get("scheduler", True):
        threading.Thread(target=scheduler.loop, args=(_stop,), daemon=True).start()
    threading.Thread(target=S.EMB.refresh, daemon=True).start()
    from . import webhook
    webhook.ensure_schema()
    threading.Thread(target=webhook.worker, args=(_stop,), daemon=True).start()  # 웹훅 수신함 작업자
    yield
    _stop.set()


app = FastAPI(title="g2b-radar", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origin_regex=r"^(chrome-extension://.*|http://(127\.0\.0\.1|localhost)(:\d+)?)$",
                   allow_methods=["*"], allow_headers=["*"])


def user(request: Request, x_radar_token: str | None = Header(default=None)) -> int:
    tok = x_radar_token or "local"
    if tok == "local" and request.client and request.client.host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(401, "원격 접속은 개인 토큰이 필요합니다")
    r = conn().execute("SELECT id FROM users WHERE token=?", (tok,)).fetchone()
    if not r:
        raise HTTPException(401, "토큰이 올바르지 않습니다")
    return r["id"]


def is_admin(request: Request, x_radar_token: str | None) -> bool:
    """서버 관리자: 서버 PC 안에서(127.0.0.1) 토큰 없이 접속한 경우만. 팀 토큰 사용자는 검색 서비스만 쓴다."""
    return (x_radar_token or "local") == "local" and bool(request.client) and request.client.host in ("127.0.0.1", "::1", "localhost")


def admin(request: Request, x_radar_token: str | None = Header(default=None)) -> int:
    uid = user(request, x_radar_token)
    if not is_admin(request, x_radar_token):
        raise HTTPException(403, "서버 관리 기능(수동 수집·대조 점검·서버 설정)은 서버 PC에서만 쓸 수 있습니다")
    return uid


# ---------------- 첫 화면 ----------------
@app.get("/", include_in_schema=False)
def root():
    """서버 주소만 입력해 들어오면 대시보드로 이동(데이터는 대시보드에서 토큰 확인 후 조회)"""
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/app/dashboard.html")


# ---------------- 상태 ----------------
@app.get("/api/ping")
def ping(uid: int = Depends(user)):
    """익스텐션 설정 화면의 연결 확인: 서버 주소·토큰이 맞는지, 키 없이 요약 가능한 서버인지"""
    from . import page_brief as PB
    return {"ok": True, "server_llm": PB.server_llm_allowed()}


@app.get("/api/status")
def status(request: Request, uid: int = Depends(user), x_radar_token: str | None = Header(default=None)):
    from . import webhook
    c = conn()
    counts = {r["doc_status"]: r["n"] for r in c.execute("SELECT doc_status, count(*) n FROM notices GROUP BY doc_status")}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    queue = {r["doc_status"]: r["n"] for r in c.execute(
        """SELECT doc_status, count(*) n FROM notices WHERE superseded_by IS NULL
           AND (deadline_at >= ? OR (deadline_at IS NULL AND posted_at >= date('now','-30 day'))) GROUP BY 1""",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),))}
    open_n = c.execute("SELECT count(*) FROM notices WHERE superseded_by IS NULL AND deadline_at >= ?", (now,)).fetchone()[0]
    runs = [dict(r) for r in c.execute("SELECT kind, started, finished, ok, detail FROM runs ORDER BY id DESC LIMIT 12")]
    last_collect = next((r for r in runs if r["kind"] == "collect" and r["ok"]), None)
    ops = json.loads(last_collect["detail"]).get("g2b_api", {}).get("ops", {}) if last_collect else {}
    sites = json.loads(last_collect["detail"]).get("sites", {}) if last_collect else {}
    rec = [dict(r) for r in c.execute("SELECT * FROM reconcile ORDER BY created DESC LIMIT 10")]
    return {"now": now, "admin": is_admin(request, x_radar_token), "total": sum(counts.values()), "open": open_n, "doc_status": counts, "queue": queue,
            "busy": sorted(scheduler.STATE["busy"]), "runs": runs, "ops": ops, "sites": sites, "reconcile": rec,
            "llm_backend": settings()["llm"]["backend"], "llm_enabled": _llm_on(), "search_ai": _search_ai(), "alert_times": settings()["alerts"]["times"],
            "imminent_days": settings()["deadline"]["imminent_days"],
            "unseen_alerts": c.execute("SELECT count(*) FROM alerts WHERE user_id=? AND seen=0", (uid,)).fetchone()[0],
            "webhook": webhook.status(), "patents": _patent_usage()}


def _llm_on() -> bool:
    from . import llm
    return llm.enabled()


def _search_ai() -> bool:
    from . import llm
    return llm.search_ai()


def _patent_usage() -> dict:
    try:
        from . import patents
        return patents.usage()
    except Exception as e:
        return {"error": str(e)[:80]}


# ---------------- 검색 ----------------
class SearchReq(BaseModel):
    spec: dict
    judge: bool | None = None


class RefreshReq(BaseModel):
    spec: dict | None = None


@app.post("/api/refresh")
def refresh(req: RefreshReq | None = None, uid: int = Depends(user)):
    """검색 직전 호출: 검색 조건의 기간(없으면 최근 default_days) 중 아직 받지 않은 구간만 조회·첨부 읽기"""
    return scheduler.do_refresh(req.spec if req else None)


def _llm_note() -> str:
    from . import llm
    return "" if llm.has_key() else "Claude API 키가 없어 AI 단계(질의 해석·재순위·정밀 판정·요소 추출)를 건너뛰었습니다. 설정에서 개인 키를 넣으세요."


@app.post("/api/search")
def do_search(req: SearchReq, uid: int = Depends(user), x_anthropic_key: str | None = Header(default=None)):
    """X-Anthropic-Key: 사용자 개인 Claude API 키(이 요청의 AI 단계에만 쓰고 저장·기록하지 않음)"""
    from . import llm
    llm.use_key(x_anthropic_key if llm.search_ai() else None)   # 검색 AI가 꺼져 있으면 키를 받아도 검색에 쓰지 않음
    scheduler.ensure_window(req.spec)  # refresh 를 거치지 않은 요청도 그 기간은 받아 둔 뒤 검색(이미 받았으면 바로 통과)
    if S.mark_wanted(req.spec):  # 이 조건에 맞는 공고의 첨부를 뒤에서 받기 시작
        threading.Thread(target=lambda: scheduler._safe(scheduler.do_process), daemon=True).start()
    res = S.search(req.spec, run_judge=req.judge)
    res["llm_note"] = _llm_note()
    return res


@app.get("/api/notice/{cid:path}")
def notice(cid: str, uid: int = Depends(user)):
    c = conn()
    n = c.execute("SELECT * FROM notices WHERE cid=?", (cid,)).fetchone()
    if not n:
        raise HTTPException(404)
    d = dict(n)
    d.pop("raw", None)
    d["deadline_status"], d["days_left"] = S.deadline_status(d["deadline_at"])
    f = c.execute("SELECT json FROM facts WHERE cid=?", (cid,)).fetchone()
    d["facts"] = json.loads(f["json"]) if f else None
    d["attachments"] = [dict(r) for r in c.execute("SELECT seq, name, url, size, status, error FROM attachments WHERE cid=? ORDER BY seq", (cid,))]
    d["docs"] = [dict(r) for r in c.execute("SELECT seq, name, doctype, kind, method, status, chars FROM docs WHERE cid=? ORDER BY seq", (cid,))]
    d["history"] = [dict(r) for r in c.execute("SELECT cid, notice_ord, kind, posted_at FROM notices WHERE source=? AND notice_no=? ORDER BY notice_ord",
                                                 (n["source"], n["notice_no"]))]
    return d


# ---------------- 공고 관련 특허정보 ----------------
@app.get("/api/patents/{cid:path}")
def patents_get(cid: str, uid: int = Depends(user)):
    """저장된 결과만(KIPRIS 호출 없음)"""
    from . import patents
    return patents.public(patents.get(cid))


@app.post("/api/patents/{cid:path}")
def patents_search(cid: str, request: Request, force: bool = False, uid: int = Depends(user),
                   x_radar_token: str | None = Header(default=None)):
    """사용자가 '관련 특허정보 검색'을 누를 때만 KIPRIS 조회(1~2회)"""
    from . import patents
    try:
        return patents.public(patents.lookup(cid, uid, force=force, admin=is_admin(request, x_radar_token),
                                             who=request.client.host if request.client else ""))
    except Exception as e:  # KIPRIS 연결 실패 등
        return {"state": "error", "message": f"특허 검색 실패: {str(e)[:120]}"}


# ---------------- 저장 검색·알림 ----------------
class SavedSearch(BaseModel):
    name: str
    spec: dict
    alert: bool = True
    email: bool = False


# ---------------- 참여 판단(Fit Check, capability 연동) ----------------
class FitReq(BaseModel):
    card: str = ""          # 기업 역량 카드(TOML). 판정에만 쓰고 저장·기록하지 않음
    extract: bool = True    # 공고 요소가 없으면 개인 키로 1건 추출


@app.get("/api/fit")
def fit_status(uid: int = Depends(user)):
    from . import fit
    return {"available": fit.available()}


@app.post("/api/fit/{cid:path}")
def fit_check(cid: str, req: FitReq, uid: int = Depends(user), x_anthropic_key: str | None = Header(default=None)):
    """X-Anthropic-Key: 공고 요소가 없을 때 그 공고 1건 추출에만 쓰고 저장·기록하지 않음"""
    from . import fit, llm
    llm.use_key(x_anthropic_key)
    try:
        return fit.check(cid, req.card, req.extract)
    except fit.FitError as e:
        raise HTTPException(e.status, str(e))
    except llm.BadKey as e:
        raise HTTPException(401, str(e))


@app.get("/api/searches")
def list_searches(uid: int = Depends(user)):
    return [{**dict(r), "spec": json.loads(r["spec"])} for r in
            conn().execute("SELECT * FROM searches WHERE user_id=? ORDER BY id", (uid,))]


@app.post("/api/searches")
def create_search(s: SavedSearch, uid: int = Depends(user)):
    with tx() as c:
        cur = c.execute("INSERT INTO searches(user_id, name, spec, alert, email) VALUES (?,?,?,?,?)",
                        (uid, s.name, json.dumps(s.spec, ensure_ascii=False), int(s.alert), int(s.email)))
    return {"id": cur.lastrowid}


@app.put("/api/searches/{sid}")
def update_search(sid: int, s: SavedSearch, uid: int = Depends(user)):
    with tx() as c:
        c.execute("UPDATE searches SET name=?, spec=?, alert=?, email=?, updated=datetime('now','localtime') "
                  "WHERE id=? AND user_id=?", (s.name, json.dumps(s.spec, ensure_ascii=False), int(s.alert), int(s.email), sid, uid))
    return {"ok": True}


@app.delete("/api/searches/{sid}")
def delete_search(sid: int, uid: int = Depends(user)):
    with tx() as c:
        c.execute("DELETE FROM searches WHERE id=? AND user_id=?", (sid, uid))
    return {"ok": True}


@app.get("/api/alerts")
def list_alerts(unseen: bool = False, limit: int = 200, uid: int = Depends(user)):
    q = """SELECT a.*, s.name AS search_name, n.title, n.org, n.deadline_at, n.budget, n.url
           FROM alerts a JOIN searches s ON s.id=a.search_id LEFT JOIN notices n ON n.cid=a.cid
           WHERE a.user_id=?""" + (" AND a.seen=0" if unseen else "") + " ORDER BY a.id DESC LIMIT ?"
    return [dict(r) for r in conn().execute(q, (uid, limit))]


@app.post("/api/alerts/seen")
def alerts_seen(ids: list[int] | None = None, uid: int = Depends(user)):
    with tx() as c:
        if ids:
            c.executemany("UPDATE alerts SET seen=1 WHERE id=? AND user_id=?", [(i, uid) for i in ids])
        else:
            c.execute("UPDATE alerts SET seen=1 WHERE user_id=?", (uid,))
    return {"ok": True}


# ---------------- 수동 실행·웹 대조 ----------------
@app.post("/api/run/{what}")
def run_now(what: str, uid: int = Depends(admin)):
    fn = {"collect": lambda: (scheduler.do_collect(), scheduler.do_process()),
          "process": scheduler.do_process, "alerts": scheduler.do_alerts,
          "reconcile": scheduler.do_reconcile}.get(what)
    if not fn:
        raise HTTPException(404)
    threading.Thread(target=lambda: scheduler._safe(fn), daemon=True).start()
    return {"started": what}


class Observe(BaseModel):
    url: str
    text: str


@app.post("/api/observe")
def observe(o: Observe, uid: int = Depends(user)):
    return registry.observe(o.url, o.text[:500000])


# ---------------- Webhook 수신(제공자: 팀원 크롬 익스텐션) ----------------
@app.post("/webhooks/observed")
async def webhook_observed(request: Request):
    """'공고 발견' 이벤트 수신. 서명 확인 → 이벤트 ID 중복 확인 → 수신함 기록 → 바로 200. 처리는 작업자가 한다.
    헤더: X-Radar-Token, X-Radar-Timestamp(유닉스 초), X-Radar-Signature(sha256=HMAC(시크릿, "시각.본문"))"""
    from starlette.concurrency import run_in_threadpool
    from . import webhook
    body = await request.body()
    h = request.headers
    try:
        return await run_in_threadpool(webhook.receive, h.get("x-radar-token"), h.get("x-radar-timestamp"),
                                       h.get("x-radar-signature"), body)
    except webhook.Reject as e:
        raise HTTPException(e.status, str(e))


# ---------------- 기업 연결(새 익스텐션) ----------------
class CompanyReq(BaseModel):
    url: str = ""
    title: str = ""
    text: str = ""
    meta: dict = {}
    my: dict = {}                 # 우리 회사 {name, domain} — 카드에서 익스텐션이 채움
    type_override: str = ""
    card: str = ""                # 역량 카드(TOML) — 판단·중복 확인에만 쓰고 저장하지 않음


class CompanyMatchReq(BaseModel):
    keywords: list[str] = []
    description: str = ""
    card: str = ""
    fit_top: int = 5


class CardApplyReq(BaseModel):
    card: str
    blocks: list[dict]


@app.post("/api/company/analyze")
def company_analyze(p: CompanyReq, uid: int = Depends(user), x_anthropic_key: str | None = Header(default=None)):
    """X-Anthropic-Key: 있으면 페이지 항목 추출을 Claude로 보강(저장·기록 안 함). 페이지 본문·카드도 저장하지 않음."""
    from . import company_page as CP, llm
    llm.use_key(x_anthropic_key)
    try:
        return CP.analyze(p.url, p.title, p.text[:200000], p.meta, p.my, p.type_override, p.card[:100000])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/company/match")
def company_match(p: CompanyMatchReq, uid: int = Depends(user)):
    """주제로 공고 검색(검색 AI 미사용) + 카드가 있으면 상위 공고를 Fit Check(규칙 추출, 빠른 판단)."""
    from . import busy, fit, llm
    llm.use_key(None)
    spec = {"keywords": [k for k in p.keywords if k][:8], "description": p.description[:400], "combine": "or",
            "keyword_mode": "any", "status": ["imminent", "open"]}
    with busy.searching():
        res = S.search({**spec, "understand": False, "judge": False, "max_results": 100}, run_judge=False)
    fields = ("cid", "title", "org", "demand_org", "deadline_at", "deadline_status", "days_left", "budget", "url")
    rows = [{k: r.get(k) for k in fields} for r in res["results"][:20]]
    if p.card and fit.available():
        done = 0
        st = {r["cid"]: r["doc_status"] for r in conn().execute(
            "SELECT cid, doc_status FROM notices WHERE cid IN (%s)" % ",".join("?" * len(rows)), [r["cid"] for r in rows])} if rows else {}
        for r in rows:
            if done >= max(0, min(p.fit_top, 10)):
                break
            if st.get(r["cid"]) not in ("indexed", "extracted", "done", "skipped"):
                continue
            try:
                rep = fit.check(r["cid"], p.card, True).get("report") or {}
                r["fit"] = {"verdict": rep.get("verdict"), "fit_score": rep.get("fit_score"),
                            "reason": (rep.get("verdict_reason") or "")[:160]}
                done += 1
            except fit.FitError as e:
                if e.status in (413, 422):
                    raise HTTPException(e.status, str(e))
    return {"spec": spec, "count": res["count"], "results": rows}


@app.post("/api/company/card")
def company_card(p: CardApplyReq, uid: int = Depends(user)):
    """승인한 제안을 카드 끝에 덧붙인 새 카드(TOML)를 돌려준다. 서버에 저장하지 않음."""
    from . import company_page as CP, fit
    try:
        return {"card": CP.apply_to_card(p.card[:100000], p.blocks[:50])}
    except fit.FitError as e:
        raise HTTPException(e.status, str(e))


# ---------------- 페이지 연결(추가 익스텐션) ----------------
class PageReq(BaseModel):
    url: str = ""
    title: str = ""
    text: str = ""
    selection: str = ""
    force: bool = False


@app.post("/api/page_brief")
def page_brief(p: PageReq, uid: int = Depends(user),
               x_anthropic_key: str | None = Header(default=None)):
    """X-Anthropic-Key: 사용자 개인 Claude API 키(있으면 그 키로 요약, 서버에 저장·기록하지 않음)"""
    from . import llm, page_brief as PB
    try:
        return PB.brief(p.url, p.title, p.text[:200000], p.selection[:50000], p.force,
                        (x_anthropic_key or "").strip() or None)
    except PB.NeedKey as e:
        raise HTTPException(402, str(e))
    except llm.BadKey as e:
        raise HTTPException(401, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except llm.UsageLimit as e:
        raise HTTPException(429, f"Claude 사용 한도로 요약을 잠시 못 합니다: {e}")
    except llm.LLMError as e:
        raise HTTPException(502, f"요약 실패: {e}")


# ---------------- 설정 ----------------
class Prefs(BaseModel):
    alert_times: list[str] | None = None
    imminent_days: int | None = None
    email: bool | None = None
    email_to: str | None = None


@app.put("/api/prefs")
def prefs(p: Prefs, uid: int = Depends(admin)):
    from .config import ROOT
    import tomllib
    path = ROOT / "config.local.toml"
    cur = tomllib.loads(path.read_text()) if path.exists() else {}
    if p.alert_times is not None:
        times = sorted({t for t in p.alert_times if len(t) == 5 and t[2] == ":"})[:2]
        cur.setdefault("alerts", {})["times"] = times
    if p.imminent_days is not None:
        cur.setdefault("deadline", {})["imminent_days"] = max(1, min(60, p.imminent_days))
    if p.email is not None:
        cur.setdefault("alerts", {})["email"] = p.email
    if p.email_to is not None:
        cur.setdefault("email", {})["to"] = p.email_to
    path.write_text(_dump_toml(cur))
    settings.cache_clear()
    return {"ok": True}


# 익스텐션 화면을 웹으로도 제공(익스텐션 없이 브라우저에서 사용·클라우드 공유 단계 대비)
try:  # GT 태깅 화면(내부 작업 도구, 공개 저장소에는 없음)
    from . import gt as GT  # noqa: E402
    app.include_router(GT.router)
except ImportError:
    pass
from fastapi.staticfiles import StaticFiles  # noqa: E402
from .config import ROOT  # noqa: E402
app.mount("/app", StaticFiles(directory=ROOT / "extension", html=True), name="app")


def _dump_toml(d: dict) -> str:
    lines = []
    for sec, vals in d.items():
        lines.append(f"[{sec}]")
        for k, v in vals.items():
            lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
        lines.append("")
    return "\n".join(lines)
