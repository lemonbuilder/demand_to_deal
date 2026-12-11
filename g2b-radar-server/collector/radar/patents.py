"""공고 관련 특허정보 검색(사용자가 요청할 때만 KIPRIS 를 좁게 1~2회 조회)

흐름: 핵심어 추출(공고 문서 TF-IDF, 서버 계산) → 분야(IPC) 추정(기존 보유 특허 색인) → KIPRIS 검색 1회(결과 부족 시 1회 더)
     → bge-m3 로 공고와 비교해 유사도 순 정렬(기준 통과분 전부, 최소 10·최대 50건) → 출원인을 출원인 법인 자료와 연결 → 공고별 저장
설계: docs/patent_lookup_design.md
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from .config import DATA, secret, settings
from .db import conn, tx
from .ipc_names import label as ipc_label
from .patent_aux import kind, match_expr, norm, words

KIPRIS_URL = "http://plus.kipris.or.kr/kipo-api/kipi/patUtiModInfoSearchSevice/getAdvancedSearch"
AUX_PATH = DATA / "patent_aux.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS patent_lookup (      -- 공고별 결과(다시 누르면 즉시 표시)
  cid TEXT PRIMARY KEY, query TEXT, items TEXT, calls INTEGER, created TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS patent_query (       -- 같은 질의는 KIPRIS 를 다시 부르지 않음(공고 간 공유)
  qkey TEXT PRIMARY KEY, items TEXT, created TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS kipris_usage (       -- 호출 수 기록(월 한도·사용자별 일 검색 수)
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, cid TEXT, calls INTEGER, at TEXT DEFAULT (datetime('now','localtime')));
"""
# 팀원은 팀 토큰 하나(같은 uid)를 함께 쓰므로, 일 검색 수는 '토큰 + 접속 주소' 단위로 센다

# 공고 문서에 흔한 행정·일반 용어(핵심어에서 제외)
STOP = set("""
용역 사업 구축 운영 관리 지원 제안 수행 위탁 과업 계약 입찰 공고 기관 발주 수요 추진 개발 시스템 서비스 업무 기술 방안
연구 조사 분석 계획 수립 실시 관련 대상 내용 범위 목적 기간 예산 금액 비용 일반 기타 경우 해당 이상 이하 이내 포함
제출 평가 협상 기준 자격 요건 사항 조건 방법 절차 결과 보고 보고서 산출물 인력 투입 참여 업체 사업자 담당 책임 확인
제공 활용 기반 고도화 정비 개선 강화 확대 마련 도입 적용 설계 유지 보수 유지보수 점검 검토 작성 납품 검수 착수
중간 최종 단계 차년도 연차 년도 전년도 금년 올해 국가 정부 공공 지자체 지방 중앙 부처 시청 도청 군청 구청 센터
본부 사무 문서 자료 정보 데이터 파일 양식 서식 별지 붙임 첨부 목록 현황 개요 배경 필요성 기대 효과 주요 세부 항목
추가 변경 신규 기존 전체 일부 각종 다양 우수 효율 효과적 원활 안정 체계 체계적 종합 통합 전문 전문가 교육 홍보
시스 스템 서비 TON SET EA 단가 차분 대행 공구 고유번호 라이선스 중소기업 조견표
""".split())
TASK_DOC = re.compile(r"제안요청|과업|과업지시|과업내용|공고서|규격")

_lock = threading.Lock()
_df: tuple[int, Counter] | None = None
_schema_done = False


def _cfg() -> dict:
    d = {"monthly_limit": 1000, "stop_ratio": 0.9, "daily_per_user": 20, "years": 3, "rows": 50, "show_min": 10, "show_max": 50,
         "min_sim": 0.50, "key_expires": "2026-12-31"}
    d.update(settings().get("patents", {}))
    return d


def _one(sql: str, args: tuple = ()):
    """한 행 조회. 커서를 끝까지 소비해 읽기 구문을 닫는다(열린 채로 두면 뒤의 쓰기가 'database is locked')"""
    rows = conn().execute(sql, args).fetchall()
    return rows[0] if rows else None


def _write(fn):
    """쓰기: 백그라운드 처리와 겹쳐 잠기면 잠시 뒤 다시 시도"""
    for i in range(5):
        try:
            with tx() as c:
                return fn(c)
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or i == 4:
                raise
            time.sleep(0.5 * (i + 1))


def ensure_schema():
    global _schema_done
    if not _schema_done:
        with tx() as c:
            c.executescript(SCHEMA)
            try:
                c.execute("ALTER TABLE kipris_usage ADD COLUMN who TEXT")
            except sqlite3.OperationalError:
                pass
        _schema_done = True


def kipris_key() -> str | None:
    k = secret("g2b-radar-kipris", "KIPRIS_KEY")
    if k:
        return k
    p = Path.home() / ".radar" / "kipris_key"
    return p.read_text().strip() if p.exists() else None


def _aux() -> sqlite3.Connection | None:
    if not AUX_PATH.exists():
        return None
    c = sqlite3.connect(f"file:{AUX_PATH}?mode=ro", uri=True, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


# ---------------- 핵심어 ----------------
def _tokens(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOP and not w.isdigit()]


DF_PATH = DATA / "patent_df.json"
VERBISH = re.compile(r"(합니다|습니다|있음|없음|한다|된다|하며|하고|따른다|따라|위한|위하여|대한|대하여|통한|통하여|에게|조의|같은|모든|필요|경우)$")


def _notice_df() -> tuple[int, Counter]:
    """공고 본문(제안요청서·과업지시서 앞부분) 표본 3,000건의 단어별 문서 수 — 계약·행정 상투어가 낮은 점수를 받게.
    처음 한 번 계산해 data/patent_df.json 에 저장"""
    global _df
    with _lock:
        if _df is None and DF_PATH.exists():
            d = json.loads(DF_PATH.read_text())
            _df = (d["n"], Counter(d["df"]))
        if _df is None:
            df, n = Counter(), 0
            cids = [r[0] for r in conn().execute(
                "SELECT DISTINCT cid FROM docs WHERE text IS NOT NULL AND text != '' ORDER BY random() LIMIT 3000")]
            for cid in cids:
                t, b = _notice_text(cid)
                df.update(set(_tokens(t + " " + b)))
                n += 1
            df = Counter({k: v for k, v in df.items() if v >= 2})
            DF_PATH.write_text(json.dumps({"n": n, "df": df}, ensure_ascii=False))
            _df = (n, df)
        return _df


_vocab: dict | None = None


def _pdf(aux, term: str) -> int:
    """특허 문서(기존 보유분)에서 그 단어가 나온 문서 수"""
    global _vocab
    if aux is None:
        return 0
    with _lock:
        if _vocab is None:
            _vocab = {r[0]: r[1] for r in aux.execute("SELECT term, df FROM pvocab")}
    return _vocab.get(term, 0)


def _split(aux, w: str) -> list[str]:
    """특허 단어장에 없는 긴 복합어(해양로봇센터)를 단어장에 있는 단어(해양·로봇·센터)로 나눔(앞에서부터 가장 긴 단어)"""
    if aux is None or not re.match(r"[가-힣]", w) or _pdf(aux, w) >= 2:
        return [w]
    out, i = [], 0
    while i < len(w) - 1:
        for L in range(min(6, len(w) - i), 1, -1):
            seg = w[i:i + L]
            if seg not in STOP and _pdf(aux, seg) >= 20:
                out.append(seg)
                i += L
                break
        else:
            i += 1
    return out


def _notice_text(cid: str) -> tuple[str, str]:
    c = conn()
    n = _one("SELECT title FROM notices WHERE cid=?", (cid,))
    title = n["title"] if n else ""
    docs = c.execute("SELECT name, doctype, text FROM docs WHERE cid=? AND text IS NOT NULL AND text != ''", (cid,)).fetchall()
    main = [d["text"] for d in docs if TASK_DOC.search(f"{d['name']} {d['doctype'] or ''}")] or [d["text"] for d in docs]
    return title, " ".join(main)[:12000]


def keywords(cid: str, aux: sqlite3.Connection | None) -> tuple[list[str], str, str]:
    """공고에서 특히 많이 나오면서 특허 문서에도 쓰이는 말 최대 4개. 공고명에 나온 말 우선.
    기술성 = log(특허 문서 비율 / 공고 본문 비율): 본문 단어는 -3 이상만(근로자·발주자·인감 같은 행정 용어 제외)"""
    title, body = _notice_text(cid)
    n, df = _notice_df()
    P = max(_pdf(aux, "발명"), 1) if aux is not None else 1     # 특허 문서 수 근사(거의 모든 요약에 '발명')
    tail = re.compile(r"(용역|사업|공사|계약|임차|구축|운영|관리|유지관리|위탁)$")
    title_t = [tail.sub("", t) for t in _tokens(title) if not VERBISH.search(t)]
    title_t = [t for t in title_t if len(t) >= 2 and t not in STOP]
    tf = Counter(t for t in _tokens(body) if not VERBISH.search(t))
    cand = Counter()
    title_set = set()
    for t in title_t:
        for seg in _split(aux, t):
            cand[seg] += 8 + tf.get(seg, 0)   # 공고명에 나온 말에 큰 가중치
            title_set.add(seg)
    for t, f in tf.most_common(80):
        cand[t] += f                          # 본문 단어는 나누지 않음(조각 잡음 방지)

    def tech(t):
        if aux is None:
            return 1.0
        pd_, nd = _pdf(aux, t), df.get(t, 0)
        return math.log(((pd_ + 1) / P) / ((nd + 1) / max(n, 1)))

    scored = []
    for t, f in cand.items():
        if t in STOP or VERBISH.search(t) or df.get(t, 0) / max(n, 1) > 0.25:
            continue
        if aux is not None and not (3 <= _pdf(aux, t) <= 8000):
            continue
        tc = tech(t)
        if tc < (-6.0 if t in title_set else -3.0):   # 공고명 단어는 너그럽게, 본문 단어는 기술 용어 위주로
            continue
        idf = math.log((n + 1) / (df.get(t, 0) + 1)) + 1
        scored.append((math.log(1 + f) * idf * max(0.2, (min(tc, 2) + 7) / 9), t))
    scored.sort(reverse=True)
    out = []
    for _, t in scored:
        if any(t in o or o in t for o in out):
            continue
        out.append(t)
        if len(out) == 4:
            break
    return out, title, body


def guess_ipc(kws: list[str], aux: sqlite3.Connection | None) -> list[str]:
    """기존 보유 특허 중 핵심어가 많이 겹치는 50건의 IPC 서브클래스 집계 → 한쪽으로 모이면 상위 1~2개"""
    if aux is None or not kws:
        return []
    expr = " OR ".join(match_expr(k) for k in kws[:3] if match_expr(k))
    try:
        rows = aux.execute("SELECT ipc FROM lpat WHERE bg MATCH ? ORDER BY bm25(lpat) LIMIT 50", (expr,)).fetchall()
    except sqlite3.OperationalError:
        return []
    cnt = Counter()
    for r in rows:
        for code in {x.strip().replace(" ", "")[:4] for x in (r["ipc"] or "").split("|") if x.strip()}:
            cnt[code] += 1
    if len(rows) < 20 or not cnt:
        return []
    top = cnt.most_common(2)
    if top[0][1] / len(rows) < 0.4:
        return []
    return [c for c, k in top if k / len(rows) >= 0.4]


# ---------------- KIPRIS ----------------
def _month_calls() -> int:
    m = datetime.now().strftime("%Y-%m")
    return _one("SELECT coalesce(sum(calls),0) FROM kipris_usage WHERE substr(at,1,7)=?", (m,))[0]


def usage() -> dict:
    ensure_schema()
    cfg = _cfg()
    return {"month_calls": _month_calls(), "monthly_limit": cfg["monthly_limit"],
            "stop_at": int(cfg["monthly_limit"] * cfg["stop_ratio"]), "key_expires": cfg["key_expires"],
            "key": bool(kipris_key())}


def _kipris(params: dict) -> list[dict]:
    key = kipris_key()
    q = {"patent": "true", "utility": "false", "pageNo": "1", "ServiceKey": key, **params}
    try:
        with urllib.request.urlopen(KIPRIS_URL + "?" + urllib.parse.urlencode(q), timeout=20) as r:
            s = r.read().decode("utf-8", "ignore")
    except Exception as e:   # 오류 문구에 키가 섞여 화면으로 나가지 않게
        raise RuntimeError(f"KIPRIS 연결 실패: {str(e).replace(key or '', '***')[:100]}") from None
    if "<successYN>Y" not in s:
        msg = re.search(r"<resultMsg>(.*?)</resultMsg>", s)
        raise RuntimeError(f"KIPRIS 응답 오류: {msg.group(1) if msg else s[:120]}")
    items = []
    for it in re.findall(r"<item>(.*?)</item>", s, re.S):
        g = lambda t: (re.search(rf"<{t}>(.*?)</{t}>", it, re.S) or [None, ""])[1].strip()
        items.append({"appno": g("applicationNumber"), "appdate": g("applicationDate"), "title": g("inventionTitle"),
                      "abstract": g("astrtCont"), "ipc": g("ipcNumber"), "applicant": g("applicantName"),
                      "status": g("registerStatus"), "regno": g("registerNumber"), "regdate": g("registerDate"),
                      "openno": g("openNumber"), "opendate": g("openDate")})
    return items


def _search_cached(params: dict, counter: list) -> list[dict]:
    qkey = json.dumps(params, ensure_ascii=False, sort_keys=True)
    r = _one("SELECT items FROM patent_query WHERE qkey=?", (qkey,))
    if r:
        return json.loads(r["items"])
    items = _kipris(params)
    counter[0] += 1
    _write(lambda c: c.execute("INSERT OR REPLACE INTO patent_query(qkey, items) VALUES (?,?)",
                               (qkey, json.dumps(items, ensure_ascii=False))))
    return items


# ---------------- 기업 ----------------
def _company(name: str, aux: sqlite3.Connection | None) -> dict:
    d = {"name": name, "type": kind(name), "biz": "", "corpno": "", "same_name": 0}
    if aux is None or d["type"] in ("개인", "외국"):
        return d
    rows = aux.execute("SELECT name, corpno, biz FROM corp WHERE norm=?", (norm(name),)).fetchall()
    ids = {(r["corpno"], r["biz"]) for r in rows if r["corpno"] or r["biz"]}
    if len(ids) == 1:
        d["corpno"], d["biz"] = next(iter(ids))
    elif len(ids) > 1:
        d["same_name"] = len(ids)       # 같은 이름의 법인이 여럿이면 번호를 붙이지 않음
    return d


# ---------------- 공개 함수 ----------------
def get(cid: str) -> dict:
    ensure_schema()
    r = _one("SELECT * FROM patent_lookup WHERE cid=?", (cid,))
    if not r or json.loads(r["query"] or "{}").get("v") != 2:   # 이전 방식(최대 5건) 결과는 다시 검색
        return {"state": "none"}
    return {"state": "done", "items": json.loads(r["items"]), "searched_at": r["created"]}


def lookup(cid: str, uid: int, force: bool = False, admin: bool = False, who: str = "") -> dict:
    ensure_schema()
    cfg = _cfg()
    if not force:
        cur = get(cid)
        if cur["state"] == "done":
            return cur
    if not _one("SELECT 1 FROM notices WHERE cid=?", (cid,)):
        return {"state": "error", "message": "공고를 찾을 수 없습니다"}
    if datetime.now().strftime("%Y-%m-%d") > cfg["key_expires"] or not kipris_key():
        return {"state": "error", "message": "특허 검색 키가 없거나 사용 기간이 지났습니다"}
    if _month_calls() >= int(cfg["monthly_limit"] * cfg["stop_ratio"]):
        return {"state": "error", "message": "이번 달 특허 검색 한도에 도달했습니다"}
    today = datetime.now().strftime("%Y-%m-%d")
    who = f"{uid}:{who}"
    n_today = _one("SELECT count(*) FROM kipris_usage WHERE coalesce(who, uid)=? AND substr(at,1,10)=?", (who, today))[0]
    if n_today >= cfg["daily_per_user"] and not admin:   # 서버 관리자(서버 PC 안 접속)는 일 상한 제외, 월 한도는 동일
        return {"state": "error", "message": f"오늘 특허 검색 횟수({cfg['daily_per_user']}번)를 모두 사용했습니다"}

    t0 = time.time()
    aux = _aux()
    try:
        return _lookup(cid, uid, who, cfg, t0, aux)
    finally:
        if aux is not None:
            aux.close()


def _lookup(cid: str, uid: int, who: str, cfg: dict, t0: float, aux) -> dict:
    kws, title, body = keywords(cid, aux)
    if not kws:
        return _save(cid, uid, who, {"v": 2, "keywords": [], "ipc": []}, [], 0)
    ipcs = guess_ipc(kws, aux)
    end = datetime.now()
    date = f"{(end - timedelta(days=365 * cfg['years'])):%Y%m%d}~{end:%Y%m%d}"
    base = {"applicationDate": date, "numOfRows": str(cfg["rows"])}
    calls = [0]
    from .embed import embed
    qvec = embed([f"{title} {' '.join(kws)} {body[:600]}"]).astype(np.float32)[0]
    found, sims = [], np.zeros(0, dtype=np.float32)

    def add(params):
        nonlocal found, sims
        seen = {p["appno"] for p in found}
        new = [p for p in _search_cached(params, calls) if p["appno"] not in seen]
        if new:
            v = embed([f"{p['title']} {p['abstract'][:400]}" for p in new]).astype(np.float32)
            found += new
            sims = np.concatenate([sims, v @ qvec])

    # 1회차: 핵심어 2개 모두 포함(요약). 기존 보유 특허가 위성 분야에 치우쳐 있어 IPC 는 2회차에만 사용
    q1 = {**base, "astrtCont": " ".join(kws[:2])}
    add(q1)
    queries = [q1]
    # 기준을 넘는 특허가 최소 표시 수보다 적을 때만 한 번 더: 핵심어 중 하나라도(OR), 분야가 뚜렷하면 IPC 로 좁힘
    if int((sims >= cfg["min_sim"]).sum()) < cfg["show_min"] and len(kws) >= 2:
        q2 = {**base, "astrtCont": "+".join(kws[:3])}
        if ipcs:
            q2["ipcNumber"] = ipcs[0]
        add(q2)
        queries.append(q2)

    items, top = [], []
    if found:
        order = np.argsort(-sims)
        top = [[round(float(sims[i]), 3), found[int(i)]["title"][:40]] for i in order[:6]]   # 점검용(서버에만 저장)
        n_pass = int((sims >= cfg["min_sim"]).sum())
        # 기준을 넘는 특허는 모두(최대 show_max), 그보다 적으면 다음 순위로 최소 show_min 건까지 채움
        n_show = min(max(n_pass, cfg["show_min"]), cfg["show_max"], len(found))
        for i in order[:n_show]:
            p = found[int(i)]
            names = [a.strip() for a in p["applicant"].split("|") if a.strip()]
            items.append({**p, "ipc_label": ipc_label(p["ipc"]), "companies": [_company(a, aux) for a in names],
                          "_score": round(float(sims[i]), 4)})   # _score 는 저장만, 응답에서 제거
    q = {"v": 2, "keywords": kws, "ipc": ipcs, "queries": [{k: v for k, v in x.items()} for x in queries],
         "fetched": len(found), "top": top, "sec": round(time.time() - t0, 2)}
    return _save(cid, uid, who, q, items, calls[0])


def _save(cid: str, uid: int, who: str, q: dict, items: list, calls: int) -> dict:
    def w(c):
        c.execute("INSERT OR REPLACE INTO patent_lookup(cid, query, items, calls, created) VALUES (?,?,?,?,datetime('now','localtime'))",
                  (cid, json.dumps(q, ensure_ascii=False), json.dumps(items, ensure_ascii=False), calls))
        c.execute("INSERT INTO kipris_usage(uid, cid, calls, who) VALUES (?,?,?,?)", (uid, cid, calls, who))
    _write(w)
    return get(cid)


def public(d: dict) -> dict:
    """화면·응답용: 유사도 등 수치 제거"""
    if d.get("items"):
        d = {**d, "items": [{k: v for k, v in it.items() if not k.startswith("_")} for it in d["items"]]}
    return d
