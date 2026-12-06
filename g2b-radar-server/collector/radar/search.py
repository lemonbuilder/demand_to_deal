"""검색: 조건 필터 → 키워드(전문) + 문장 설명(의미) 후보 → 요소 필터 → Opus 정밀 판정.

빠짐없이 찾기 위해 키워드와 설명은 기본 '합집합'(OR)으로 후보를 넓히고, 정밀 판정으로 순서를 정한다.
요소 추출이 아직 안 된 공고는 요소 필터에서 떨어뜨리지 않고 '미확인'으로 남긴다.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np

from . import embed as E
from . import llm
from .config import settings
from .db import conn, fts_get, tx

DEFAULT_SPEC = {
    "keywords": [], "keyword_mode": "any", "exclude_keywords": [],
    "description": "", "combine": "or",
    "status": ["imminent", "open"],          # closed | imminent | open
    "imminent_days": None,
    "date_field": "posted", "date_from": None, "date_to": None,
    "budget_min": None, "budget_max": None, "org": "", "category": [], "contract_method": "",
    "sources": [],
    "sme_only": None, "direct_production": None, "license": "", "region": "",
    "work_type": "",                         # "" 전체 | "research" 일반용역은 연구·계획·ICT 개발형만(공공조달분류)
    "semantic_min": 0.45, "semantic_z": 2.0, "max_results": 200,
    "judge": True, "judge_top_k": None, "understand": True, "rerank": True, "opus": True,
}


def norm_spec(spec: dict) -> dict:
    s = dict(DEFAULT_SPEC)
    s.update({k: v for k, v in (spec or {}).items() if v is not None or k in ("sme_only", "direct_production")})
    s["keywords"] = [k.strip() for k in s["keywords"] if k and k.strip()]
    s["exclude_keywords"] = [k.strip() for k in s["exclude_keywords"] if k and k.strip()]
    return s


def spec_hash(s: dict) -> str:
    key = {k: s.get(k) for k in ("keywords", "keyword_mode", "exclude_keywords", "description",
                                 "sme_only", "direct_production", "license", "region")}
    return hashlib.sha1(json.dumps(key, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def deadline_status(deadline_at: str | None, imminent_days: int | None = None) -> tuple[str, float | None]:
    if not deadline_at:
        return "unknown", None
    days = imminent_days if imminent_days is not None else int(settings()["deadline"]["imminent_days"])
    try:
        dl = datetime.strptime(deadline_at[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return "unknown", None
    left = (dl - datetime.now()).total_seconds() / 86400
    if left < 0:
        return "closed", left
    return ("imminent" if left <= days else "open"), left


# ---------- 임베딩 메모리 색인(서버 프로세스 안에서 증분 갱신) ----------
# '아 래 1. 사업계획의 개요' 같은 짧은 조각은 어떤 질의와도 유사도가 높게 나와 잡음이 되므로 제외(제목·요약 조각은 유지)
_CHUNK_OK = "(length(text) >= 150 OR doc IN ('제목','요약'))"
class EmbIndex:
    def __init__(self):
        self.lock = threading.Lock()
        self.max_id = 0
        self.ids = np.zeros(0, dtype=np.int64)
        self.cids: list[str] = []
        self.mat = np.zeros((0, 1024), dtype=np.float16)
        self._codes = None
        self._names: list[str] = []

    def refresh(self):
        with self.lock:
            # 재처리로 지워진 조각 반영: 전체 개수가 줄었으면 다시 적재
            n = conn().execute(f"SELECT count(*) FROM chunks WHERE emb IS NOT NULL AND id<=? AND {_CHUNK_OK}", (self.max_id,)).fetchone()[0]
            if n != len(self.ids):
                # 재처리로 지워진 조각만 빼낸다(전체 다시 적재하면 수십 초 걸림) — id 만 읽어 대조
                keep_ids = np.array([r[0] for r in conn().execute(
                    f"SELECT id FROM chunks WHERE emb IS NOT NULL AND id<=? AND {_CHUNK_OK}", (self.max_id,))], dtype=np.int64)
                mask = np.isin(self.ids, keep_ids)
                self.mat, self.ids = self.mat[mask], self.ids[mask]
                self.cids = [c for c, k in zip(self.cids, mask) if k]
                self._codes = None
            rows = conn().execute(f"SELECT id, cid, emb FROM chunks WHERE emb IS NOT NULL AND id>? AND {_CHUNK_OK} ORDER BY id",
                                  (self.max_id,)).fetchall()
            if not rows:
                return
            new = np.frombuffer(b"".join(r["emb"] for r in rows), dtype=np.float16).reshape(len(rows), -1)
            self.mat = np.vstack([self.mat, new]) if len(self.mat) else new
            self.ids = np.concatenate([self.ids, np.array([r["id"] for r in rows], dtype=np.int64)])
            self.cids.extend(r["cid"] for r in rows)
            self.max_id = int(self.ids[-1])

    def notice_scores(self, vec: np.ndarray, allowed: set[str]) -> dict[str, tuple[float, int]]:
        """허용된 공고별 최고 유사도와 그 조각 id(넘파이로 공고별 최댓값)"""
        self.refresh()
        with self.lock:
            if not len(self.mat):
                return {}
            scores = (self.mat.astype(np.float32) @ vec.astype(np.float32))
            if self._codes is None or len(self._codes) != len(self.cids):
                uniq = {c: i for i, c in enumerate(dict.fromkeys(self.cids))}
                self._names = list(uniq)
                self._codes = np.fromiter((uniq[c] for c in self.cids), dtype=np.int64, count=len(self.cids))
            order = np.argsort(-scores)
            codes = self._codes[order]
            _, first = np.unique(codes, return_index=True)
            out = {}
            for j in first:
                i = order[j]
                cid = self._names[self._codes[i]]
                if cid in allowed:
                    out[cid] = (float(scores[i]), int(self.ids[i]))
            return out

    def query(self, vec: np.ndarray, allowed: set[str], min_score: float, limit: int):
        best = self.notice_scores(vec, allowed)
        return dict(sorted(((c, v) for c, v in best.items() if v[0] >= min_score), key=lambda x: -x[1][0])[:limit])


def semantic_select(best: dict[str, tuple[float, int]], abs_min: float, z: float) -> tuple[dict, dict]:
    """공고별 유사도 분포에서 '눈에 띄게 높은' 공고만 고른다.
    bge-m3 는 무관한 한국어 문서끼리도 0.4~0.5 가 나와 고정 기준(0.45)으로는 대부분이 걸린다.
    → 기준 = max(abs_min, 중앙값 + z × 표준편차). 반환: (선택된 공고 점수, 정규화 점수 0~1)"""
    if not best:
        return {}, {}
    arr = np.array([v[0] for v in best.values()], dtype=np.float32)
    med, sd = float(np.median(arr)), float(arr.std() or 1e-6)
    top = float(arr.max())
    cut = max(abs_min, med + z * sd)
    sel = {c: v for c, v in best.items() if v[0] >= cut}
    norm = {c: max(0.0, min(1.0, (v[0] - med) / max(top - med, 1e-6))) for c, v in best.items()}
    return sel, norm


EMB = EmbIndex()

# 2026-11-19 사용자 결정: 일반용역 중 계획수립·연구·과제형만 보기. 공공조달분류(API 칸) 기준.
# 포함: 연구조사서비스 전체, ICT 서비스 중 개발·구축·컨설팅. 제외: 행사·시설·폐기물·임대위탁·여행운송·매체홍보·통신·교육 및 전문직종 등.
# ICT '운영 및 유지관리'는 개발·구축이 아니라 제외. 기술용역(설계·감리 등)은 이 필터의 대상이 아님(그대로 둠).
RESEARCH_LRG = {"연구조사서비스"}
RESEARCH_ICT = {"ICT사업 컨설팅", "SW 및 시스템 개발", "DB구축 및 자료입력", "디지털콘텐츠 개발", "시스템 운영환경 구축"}
EVENTISH = re.compile(r"행사|축제|대행|위탁\s*운영|급식|공연|박람회|캠프|체험|투어|경진대회|유지\s*보수|유지\s*관리|구매|임차|렌탈|이설|홍보|SNS")
_ACAD = {"t": 0.0, "cids": set()}


def _acad_cids() -> set[str]:
    """첨부 본문에 학술연구용역 업종(1169)이 적힌 공고(10분 캐시). 분류 밖이라도 '확인 필요'로 남긴다."""
    import time as _t
    if _t.time() - _ACAD["t"] > 600:
        rows = conn().execute("SELECT m.cid FROM fts JOIN fts_map m ON m.rid=fts.rowid "
                              "WHERE fts MATCH '\"1169\" AND \"학술연구\"'").fetchall()
        _ACAD.update(t=_t.time(), cids={r[0] for r in rows})
    return _ACAD["cids"]


def work_type_note(r, raw: dict, acad: set[str]) -> tuple[bool, str]:
    """(남길지, 표시할 메모). 일반용역만 거른다."""
    if (raw.get("srvceDivNm") or "") != "일반용역":
        return True, ""
    lrg = (raw.get("pubPrcrmntLrgClsfcNm") or "").strip()
    mid = (raw.get("pubPrcrmntMidClsfcNm") or "").strip()
    if lrg in RESEARCH_LRG or (lrg == "ICT 서비스" and mid in RESEARCH_ICT):
        if EVENTISH.search(r["title"] or ""):
            return True, "확인 필요: 제목에 행사·운영·유지보수·구매성 낱말"
        if "홍보" in (raw.get("pubPrcrmntClsfcNm") or ""):
            return True, "확인 필요: 세부분류가 온라인홍보·방송콘텐츠"
        return True, ""
    if r["cid"] in acad:
        return True, f"확인 필요: 분류는 {lrg or '없음'}›{mid or '없음'}이나 학술연구용역(1169) 업종 요구"
    return False, ""


def mark_wanted(spec: dict | None) -> int:
    """검색 조건의 기본 필터(기간·마감 상태·기관·예산·계약방법·업무 유형 등)를 통과한 공고를 '첨부 받을 공고'로 표시.
    키워드·설명은 기준에 넣지 않는다(첨부 내용으로 찾는 검색이므로, 키워드로 미리 거르면 첨부에만 나오는 공고를 놓침).
    표시된 공고 중 마감 전인 것만 첨부를 내려받아 읽는다(process.run_pending, scheduler.do_refresh)."""
    cids = list(_base_candidates(norm_spec(spec or {})))
    n = 0
    with tx() as c:
        for i in range(0, len(cids), 500):
            part = cids[i:i + 500]
            n += c.execute(f"UPDATE notices SET doc_wanted=1 WHERE doc_wanted=0 AND cid IN ({','.join('?' * len(part))})",
                           part).rowcount
    return n


def _base_candidates(s: dict) -> dict[str, dict]:
    q = "SELECT * FROM notices WHERE superseded_by IS NULL"
    args: list = []
    if s["date_from"] or s["date_to"]:
        col = "deadline_at" if s["date_field"] == "deadline" else "posted_at"
        if s["date_from"]:
            q += f" AND {col} >= ?"; args.append(s["date_from"])
        if s["date_to"]:
            q += f" AND {col} <= ?"; args.append(s["date_to"] + " 23:59:59")
    if s["budget_min"] is not None:
        q += " AND budget >= ?"; args.append(int(s["budget_min"]))
    if s["budget_max"] is not None:
        q += " AND budget <= ?"; args.append(int(s["budget_max"]))
    if s["org"]:
        q += " AND (org LIKE ? OR demand_org LIKE ?)"; args += [f"%{s['org']}%"] * 2
    if s["contract_method"]:
        q += " AND contract_method LIKE ?"; args.append(f"%{s['contract_method']}%")
    if s["category"]:
        q += " AND (" + " OR ".join("category LIKE ?" for _ in s["category"]) + ")"
        args += [f"%{c}%" for c in s["category"]]
    src = [x for x in (s["sources"] or settings()["collect"].get("sources") or ["g2b"])
           if x in (settings()["collect"].get("sources") or ["g2b"])] or ["-"]  # 설정 범위 밖 출처는 검색하지 않음
    q += " AND source IN (" + ",".join("?" * len(src)) + ")"; args += src
    if "closed" not in s["status"]:
        q += " AND (deadline_at IS NULL OR deadline_at >= ?)"
        args.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    out = {}
    acad = _acad_cids() if s.get("work_type") == "research" else set()
    for r in conn().execute(q, args).fetchall():
        st, left = deadline_status(r["deadline_at"], s["imminent_days"])
        if st != "unknown" and st not in s["status"]:
            continue
        note = ""
        if s.get("work_type") == "research":
            try:
                raw = json.loads(r["raw"] or "{}")
            except ValueError:
                raw = {}
            keep, note = work_type_note(r, raw, acad)
            if not keep:
                continue
        d = dict(r)
        d["work_note"] = note
        d.pop("raw", None)
        d["deadline_status"], d["days_left"] = st, left
        out[r["cid"]] = d
    return out


def _fts_phrase(kw: str) -> str:
    return '"' + kw.replace('"', '""') + '"'


# 키워드가 나온 위치별 무게: 제목 > 요약·과업범위·기술키워드·과업 본문 조각 > 본문 여러 번 > 본문 한두 번(행정 문구 등)
LEVEL_W = {"title": 1.0, "core": 0.8, "body": 0.45, "mention": 0.2}
EXPANSION_W = 0.9   # 질의 해석으로 늘린 동의어로 찾은 경우의 무게 배수
_ASCII_KW = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .+\-]*")
_SEP = "\x1f"


def _core_texts(cids: list[str]) -> dict[str, str]:
    """공고별 핵심 텍스트: 요소 추출 결과(요약·과업범위·기술키워드·분야·산출물) + 과업 구간 조각(제목 조각 제외)"""
    out: dict[str, list[str]] = {}
    for i in range(0, len(cids), 500):
        part = cids[i:i + 500]
        q = ",".join("?" * len(part))
        for r in conn().execute(f"SELECT cid, text FROM chunks WHERE cid IN ({q}) AND doc NOT IN ('제목','요약')", part):
            out.setdefault(r["cid"], []).append(r["text"])
        for r in conn().execute(f"SELECT cid, json FROM facts WHERE cid IN ({q})", part):
            f = json.loads(r["json"])
            out.setdefault(r["cid"], []).append(" ".join(
                [f.get("summary") or "", f.get("task_scope") or ""] +
                [" ".join(f.get(k) or []) for k in ("tech_keywords", "domains", "deliverables")]))
    return {c: "\n".join(v) for c, v in out.items()}


class CoreIndex:
    """공고별 (제목, 핵심 텍스트)를 메모리에 둔다. 동의어·핵심어 확인을 본문 대신 여기서 빠르게.
    청크·요소 추출이 늘면(개수 변화) 다시 적재."""
    def __init__(self):
        self.lock = threading.Lock()
        self.sig = None
        self.data: dict[str, tuple[str, str]] = {}

    def get(self, cids: set[str]) -> dict[str, tuple[str, str]]:
        c = conn()
        sig = (c.execute("SELECT max(id), count(*) FROM chunks").fetchone()[:],
               c.execute("SELECT count(*), max(created) FROM facts").fetchone()[:])
        with self.lock:
            if sig != self.sig:
                self.data.clear()
                self.sig = sig
            need = [x for x in cids if x not in self.data]
            if need:
                core = _core_texts(need)
                titles = {}
                for i in range(0, len(need), 500):
                    part = need[i:i + 500]
                    titles.update({r["cid"]: r["title"] or "" for r in c.execute(
                        f"SELECT cid, title FROM notices WHERE cid IN ({','.join('?' * len(part))})", part)})
                for x in need:
                    self.data[x] = (titles.get(x, ""), core.get(x, ""))
            return {x: self.data[x] for x in cids if x in self.data}


CORE = CoreIndex()


def _bounded_positions(text: str, kw: str, limit: int = 3, ff: list[str] | tuple = ()) -> list[int]:
    """키워드 위치(최대 limit 개).
    - 영문 키워드는 앞뒤가 영문자가 아닌 곳만(E-MAIL·AIR 의 AI 제외), 대소문자 무시.
    - ff(뜻이 다른 단어, 예: '청소' → '청소년')의 일부로 나온 곳은 제외.
    정규식은 큰 본문에서 느려서 str.find 로 찾고 경계만 확인한다."""
    if not text or not kw:
        return []
    out: list[int] = []
    ffo = [(f, f.find(kw)) for f in ff if kw in f]

    def false_friend(i):
        return any(text.startswith(f, i - off) for f, off in ffo if i - off >= 0)

    variants = {kw, kw.upper(), kw.lower()} if _ASCII_KW.fullmatch(kw) else {kw}
    for v in variants:
        i = text.find(v)
        while i >= 0 and len(out) < limit:
            ok = True
            if _ASCII_KW.fullmatch(kw):
                a = text[i - 1] if i > 0 else " "
                z = text[i + len(v)] if i + len(v) < len(text) else " "
                ok = not (a.isascii() and a.isalpha()) and not (z.isascii() and z.isalpha())
            if ok and not false_friend(i):
                out.append(i)
            i = text.find(v, i + 1)
    return sorted(out)[:limit]


def _snip_at(text: str, i: int, n: int, w: int = 60) -> str:
    return text[max(0, i - w):i] + "«" + text[i:i + n] + "»" + text[i + n:i + n + w]


def _rxcount(text, kw, ff):
    return len(_bounded_positions(text, kw, 3, ff.split(_SEP) if ff else ()))


def _rxsnip(text, kw, ff):
    p = _bounded_positions(text, kw, 1, ff.split(_SEP) if ff else ())
    return _snip_at(text, p[0], len(kw)) if p else None


def _with_allowed(allowed: set[str]):
    """현재 연결의 임시 표에 허용 공고를 채움(전문 색인을 허용분만 rowid 로 조회하기 위함)"""
    c = conn()
    c.create_function("rxcount", 3, _rxcount, deterministic=True)
    c.create_function("rxsnip", 3, _rxsnip, deterministic=True)
    c.execute("CREATE TEMP TABLE IF NOT EXISTS _allow(cid TEXT PRIMARY KEY)")
    c.execute("DELETE FROM _allow")
    c.executemany("INSERT OR IGNORE INTO _allow VALUES (?)", [(x,) for x in allowed])
    return c


def _keyword_hits(kws: list[str], allowed: set[str], with_levels: bool = False,
                  alias: dict[str, str] | None = None, ff: dict[str, list[str]] | None = None, body: bool = True):
    """키워드별 일치 공고와 발췌(+ 위치 등급, 무게).
    alias: 질의 해석으로 늘린 동의어 → 원래 키워드(그 키워드를 찾은 것으로 친다, 무게 0.9배)
    ff: 키워드별 '뜻이 다른 단어'(청소 → 청소년) — 그 일부로 나온 곳은 세지 않음.
    본문 후보는 FTS(3자 이상)·부분문자열(2자 이하, 한 번에 훑기)로 넓게 찾고, 등급은 제목/핵심/본문 횟수로 매긴다."""
    alias = {t: o for t, o in (alias or {}).items() if t and o}
    ff = ff or {}
    hits: dict[str, dict[str, str]] = {}
    levels: dict[str, dict[str, str]] = {}
    weights: dict[str, dict[str, float]] = {}
    ret = (hits, levels, weights) if with_levels else hits
    terms = list(dict.fromkeys([*kws, *alias]))
    if not terms or not allowed:
        return ret
    cores = CORE.get(set(allowed))

    def put(cid, key, lv, snip, w):
        if w > weights.get(cid, {}).get(key, -1):
            hits.setdefault(cid, {})[key] = snip
            levels.setdefault(cid, {})[key] = lv
            weights.setdefault(cid, {})[key] = w

    # 1) 제목·핵심 텍스트(메모리) — 모든 검색어(원 키워드+동의어)
    for t in terms:
        key = t if t in kws else alias.get(t, t)
        mult = 1.0 if t in kws else EXPANSION_W
        fft = tuple(ff.get(key, ())) + tuple(ff.get(t, ()))
        for cid, (ti, ct) in cores.items():
            if t in ti or (t.lower() in ti.lower() if _ASCII_KW.fullmatch(t) else False):
                if _bounded_positions(ti, t, 1, fft):
                    put(cid, key, "title", ti, LEVEL_W["title"] * mult)
                    continue
            if (p := _bounded_positions(ct, t, 1, fft)):
                put(cid, key, "core", _snip_at(ct, p[0], len(t)), LEVEL_W["core"] * mult)
    if not body:
        return ret
    # 2) 본문 — 원 키워드만(동의어까지 본문을 훑으면 느리고 잡음이 많음), 제목·핵심에 없던 공고만
    c = _with_allowed(allowed)
    rid_in = "f.rowid IN (SELECT m.rid FROM fts_map m JOIN _allow a ON a.cid=m.cid)"
    for t in kws:
        fft = tuple(ff.get(t, ()))
        if len(t) >= 3:
            rows = c.execute(f"SELECT f.rowid rid, f.cid FROM fts f WHERE fts MATCH ? AND {rid_in}",
                             (_fts_phrase(t),)).fetchall()
        else:  # 2자 이하는 색인을 못 써서 본문을 훑는다
            rows = c.execute(f"SELECT f.rowid rid, f.cid FROM fts f WHERE {rid_in} AND "
                             f"(instr(f.title, ?) > 0 OR instr(f.body, ?) > 0)", (t, t)).fetchall()
        rest = [r["rid"] for r in rows if t not in weights.get(r["cid"], {})]
        ffs = _SEP.join(fft)
        for i in range(0, len(rest), 400):
            part = rest[i:i + 400]
            for r in c.execute(f"SELECT cid, rxcount(body, ?, ?) n, rxsnip(body, ?, ?) sn FROM fts WHERE rowid IN "
                               f"({','.join('?' * len(part))})", [t, ffs, t, ffs, *part]):
                if r["n"]:
                    lv = "body" if r["n"] >= 3 else "mention"
                    put(r["cid"], t, lv, r["sn"], LEVEL_W[lv])
    return ret


def _fuse(k: float, sem: float, has_kw: bool, has_desc: bool) -> float:
    """키워드·설명을 둘 다 준 경우: 설명이 의도를 더 구체적으로 담으므로 평균(둘 다 맞으면 최상위).
    하나만 준 경우: 그 점수(키워드만이면 같은 등급끼리 의미 점수로 순서)."""
    if has_kw and has_desc:
        return 0.5 * k + 0.5 * sem
    return 0.85 * k + 0.15 * sem if has_kw else sem


def keyword_score(w: dict[str, float], kws: list[str], mode: str) -> float:
    if not w:
        return 0.0
    ws = sorted(w.values(), reverse=True)
    if mode == "all":
        return sum(ws) / max(1, len(kws))
    return min(1.0, ws[0] + 0.05 * (len(ws) - 1))


def _facts(cids) -> dict[str, dict]:
    out = {}
    cids = list(cids)
    for i in range(0, len(cids), 500):
        part = cids[i:i + 500]
        for r in conn().execute(f"SELECT cid, json FROM facts WHERE cid IN ({','.join('?' * len(part))})", part):
            out[r["cid"]] = json.loads(r["json"])
    return out


def ensure_facts(rows: list[dict]):
    """요소가 없는 공고만 Haiku 로 추출해 rows 에 채운다(판독·색인까지 끝난 공고만, 한도 멈춤이면 건너뜀)."""
    from . import process
    todo = [r["cid"] for r in rows if not r.get("facts")]
    if not todo or llm.paused():
        return
    st = {x["cid"]: x["doc_status"] for x in conn().execute(
        f"SELECT cid, doc_status FROM notices WHERE cid IN ({','.join('?' * len(todo))})", todo)}
    todo = [c for c in todo if st.get(c) in ("indexed", "extracted")]
    if not todo:
        return
    w = int(settings()["llm"].get("facts_search_workers", 6))
    with ThreadPoolExecutor(max_workers=w) as ex:
        list(llm.ctx_map(ex, lambda c: process.process_one(c, "done"), todo))
    got = _facts(todo)
    for r in rows:
        if r["cid"] in got:
            r["facts"] = got[r["cid"]]


def _fact_pass(f: dict | None, s: dict) -> bool:
    if f is None:
        return True  # 미확인은 남김(누락 방지)
    for key in ("sme_only", "direct_production"):
        want = s.get(key)
        if want is not None and f.get(key) is not None and bool(f[key]) != bool(want):
            return False
    if s["license"]:
        if not any(s["license"] in x for x in (f.get("licenses") or []) + (f.get("eligibility") or [])):
            return False
    if s["region"]:
        rl = f.get("region_limit")
        if rl and s["region"] not in rl:
            return False
    return True


def search(spec: dict, run_judge: bool | None = None) -> dict:
    from . import busy
    with busy.searching():
        return _search(spec, run_judge)


def _search(spec: dict, run_judge: bool | None = None) -> dict:
    """1) 조건 필터 → 2) 질의 해석(동의어·오인 단어·가상 요약, 캐시) → 3) 키워드(위치 등급)·의미(분포 기준) 후보
    → 4) 요소 필터 → 5) 1차 점수 → (판정 요청 시) 6) LLM 재순위 → 7) Opus 정밀 판정"""
    import time as _t
    t0 = _t.time()
    timing = {}
    s = norm_spec(spec)
    base = _base_candidates(s)
    allowed = set(base)
    kws, desc = s["keywords"], s["description"].strip()
    qi = None
    if s.get("understand", True) and (kws or desc):
        from . import rerank as RR
        qi = RR.understand(s)
    alias = {e["term"]: e["for"] for e in (qi or {}).get("expansions", [])}
    ff: dict[str, list[str]] = {}
    for f in (qi or {}).get("false_friends", []):
        ff.setdefault(f["for"], []).append(f["term"])

    kw_hits, kw_lv, kw_w = _keyword_hits(kws, allowed, True, alias, ff) if kws else ({}, {}, {})
    if kws and s["keyword_mode"] == "all":
        kw_hits = {c: h for c, h in kw_hits.items() if len(h) == len(kws)}

    sem: dict[str, tuple[float, int]] = {}
    sem_norm: dict[str, float] = {}
    best: dict[str, tuple[float, int]] = {}
    derived: dict[str, float] = {}   # 설명에서 뽑은 핵심 검색어가 제목·과업 내용에 나온 공고
    derived_snip: dict[str, dict[str, str]] = {}
    if desc:
        texts = [desc] + ([qi["hypothetical"]] if qi and qi.get("hypothetical") else [])
        vs = E.embed(texts)
        qv = vs.astype(np.float32).sum(axis=0)
        qv = qv / (np.linalg.norm(qv) or 1.0)
        best = EMB.notice_scores(qv, allowed)
        sem, sem_norm = semantic_select(best, float(s["semantic_min"]), float(s["semantic_z"]))
        terms = [t for t in (qi or {}).get("key_terms", []) if t not in kws]
        if terms:
            h2, lv2, w2 = _keyword_hits(terms, allowed, True, body=False)
            for c, lv in lv2.items():
                strong = {t: w2[c][t] for t, v in lv.items() if v in ("title", "core")}
                if strong:
                    derived[c] = keyword_score(strong, terms, "any")
                    derived_snip[c] = {t: h2[c][t] for t in strong}
    elif kws:
        # 키워드만 준 경우에도 같은 등급끼리의 순서를 정하도록 의미 점수를 보조로 쓴다(포함 여부엔 영향 없음)
        try:
            vs = E.embed([" ".join(kws)] + ([qi["hypothetical"]] if qi and qi.get("hypothetical") else []))
            qv = vs.astype(np.float32).sum(axis=0)
            best = EMB.notice_scores(qv / (np.linalg.norm(qv) or 1.0), set(kw_hits))
            _, sem_norm = semantic_select(best, 1.0, 99)
        except Exception:
            pass

    if kws and desc:
        desc_set = set(sem) | set(derived)
        cids = (set(kw_hits) & desc_set) if s["combine"] == "and" else (set(kw_hits) | desc_set)
    elif kws:
        cids = set(kw_hits)
    elif desc:
        cids = set(sem) | set(derived)
    else:
        cids = set(base)

    if s["exclude_keywords"]:
        _, ex_lv, _ = _keyword_hits(s["exclude_keywords"], cids, True)
        # 제외 키워드는 제목·핵심 내용에 나올 때만 제외(행정 문구의 우연한 언급으로 빠지지 않게)
        cids -= {c for c, lv in ex_lv.items() if any(v in ("title", "core") for v in lv.values())}

    facts = _facts(cids)
    cids = {c for c in cids if _fact_pass(facts.get(c), s)}

    # 1차 점수: 키워드(위치 등급)와 의미(분포 기준 정규화 + 설명 핵심어 일치)를 결합(_fuse)
    results = []
    for c in cids:
        b = base[c]
        kscore = keyword_score(kw_w.get(c, {}), kws, s["keyword_mode"]) if (kws and c in kw_hits) else 0.0
        sscore = sem_norm.get(c, 0.0)
        if desc:
            sscore = max(sscore, 0.5 * sscore + 0.5 * derived.get(c, 0.0))
        f = facts.get(c)
        results.append({
            **{k: b[k] for k in ("cid", "source", "notice_no", "notice_ord", "title", "org", "demand_org", "category",
                                 "posted_at", "deadline_at", "budget", "contract_method", "kind", "url", "doc_status",
                                 "first_seen")},
            "deadline_status": b["deadline_status"], "days_left": b["days_left"], "work_note": b.get("work_note", ""),
            "keyword_hits": {**derived_snip.get(c, {}), **kw_hits.get(c, {})},
            "keyword_levels": kw_lv.get(c, {}) if c in kw_hits else {},
            "semantic": round(best[c][0], 3) if c in best else 0,
            "semantic_chunk": (best.get(c) or (0, None))[1] if desc else None,
            "rank_score": round(_fuse(kscore, sscore, bool(kws), bool(desc)), 4),
            "facts": f, "facts_status": "ok" if f else "미확인",
        })
    results.sort(key=lambda r: (-r["rank_score"], -r["semantic"]))
    results = results[: int(s["max_results"])]

    sh = spec_hash(s)
    from . import rerank as RR
    RR.attach(results, sh)
    _attach_judgments(results, sh)
    do_judge = s["judge"] if run_judge is None else run_judge
    if do_judge and (kws or desc):
        timing["1차"] = round(_t.time() - t0, 1)
        if s.get("rerank", True):
            RR.rerank(results, s, sh, qi)
            timing["재순위"] = round(_t.time() - t0, 1)
            # 재순위 점수가 있는 후보를 그 점수로 앞세운 뒤 상위만 Opus 판정
            results.sort(key=lambda r: (-(r["rerank"] if r.get("rerank") is not None else -1), -r["rank_score"]))
        # 요소 추출은 평소 자동으로 하지 않고(구독 한도 절약, 2026-11-18 사용자 결정), 검색 상위에 오른 공고만 이때 추출
        # 판정은 본문 발췌로 하므로, 요소 추출은 요소 조건(면허·지역 등)을 줬을 때만(토큰 절약)
        if any(s.get(k) not in (None, "") for k in ("license", "region", "sme_only", "direct_production")):
            ensure_facts(results[: int(settings()["llm"].get("facts_search_top", 15))])
            results = [r for r in results if _fact_pass(r.get("facts"), s)]
            timing["요소추출"] = round(_t.time() - t0, 1)
        if s.get("opus", True):
            judge(results, s, sh)
            _attach_judgments(results, sh)
            timing["판정"] = round(_t.time() - t0, 1)
    vrank = {"적합": 0, "부분적합": 1, None: 2, "부적합": 3}
    results.sort(key=lambda r: (vrank.get(r.get("verdict"), 2) if r.get("verdict") else
                                (2 if (r.get("rerank") is None or r["rerank"] >= 30) else 3),
                                -(r.get("judge_score") or 0),
                                -(r["rerank"] if r.get("rerank") is not None else -1), -r["rank_score"]))
    timing["전체"] = round(_t.time() - t0, 1)
    import logging as _lg
    _lg.getLogger("radar.search").info("검색 시간 %s", timing)
    return {"spec": s, "spec_hash": sh, "count": len(results), "results": results, "query": qi, "timing": timing,
            "base_count": len(base), "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def _attach_judgments(results, sh):
    if not results:
        return
    cids = [r["cid"] for r in results]
    js = {}
    for i in range(0, len(cids), 500):
        part = cids[i:i + 500]
        for row in conn().execute(f"SELECT * FROM judgments WHERE spec_hash=? AND cid IN ({','.join('?' * len(part))})",
                                  [sh, *part]):
            js[row["cid"]] = row
    for r in results:
        j = js.get(r["cid"])
        if j:
            r.update(verdict=j["verdict"], judge_score=j["score"], reason=j["reason"],
                     evidence=json.loads(j["evidence"] or "[]"))


# ---------- Opus 정밀 판정 ----------
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "cid": {"type": "string"},
            "verdict": {"type": "string", "enum": ["적합", "부분적합", "부적합"]},
            "score": {"type": "integer", "description": "0~100 부합 정도"},
            "reason": {"type": "string", "description": "판단 이유 한 문장"},
            "evidence": {"type": "array", "items": {"type": "string"},
                         "description": "제공된 자료에서 그대로 옮긴 근거 문장(최대 3개)"},
        },
        "required": ["cid", "verdict", "score", "reason", "evidence"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}
JUDGE_SYSTEM = ("너는 공공조달 사업기회 검토 전문가다. 사용자의 찾는 조건과 각 공고 자료를 비교해 부합 여부를 판정한다. "
                "자료에 근거해서만 판단하고, 근거 문장은 제공된 자료에서 글자 그대로 옮긴다. "
                "키워드가 행정·서식 문구에만 우연히 나오는 경우는 부적합으로 본다. 한국어로 답한다.")


def _evidence_pack(r: dict, s: dict) -> str:
    c = conn()
    parts = [f"### 공고 {r['cid']}\n제목: {r['title']}\n기관: {r['org']} / 수요: {r['demand_org']}\n"
             f"업무구분: {r['category']} / 예산: {r['budget']} / 계약: {r['contract_method']} / 마감: {r['deadline_at']}"]
    f = r.get("facts")
    if f:
        parts.append(f"요약: {f.get('summary')}\n과업범위: {f.get('task_scope')}\n참가자격: {'; '.join(f.get('eligibility') or [])}\n"
                     f"기술키워드: {', '.join(f.get('tech_keywords') or [])}")
    for kw, snip in (r.get("keyword_hits") or {}).items():
        parts.append(f"[키워드 '{kw}' 발췌] {(snip or '')[:300]}")
    if s["description"].strip():
        qv = E.embed([s["description"]])[0].astype(np.float32)
        rows = c.execute("SELECT text, emb FROM chunks WHERE cid=? AND emb IS NOT NULL", (r["cid"],)).fetchall()
        if rows:
            m = np.frombuffer(b"".join(x["emb"] for x in rows), dtype=np.float16).reshape(len(rows), -1).astype(np.float32)
            top = np.argsort(-(m @ qv))[:2]
            for i in top:
                parts.append(f"[관련 본문] {rows[int(i)]['text'][:700]}")
    if not f and not r.get("keyword_hits"):
        body = fts_get(r["cid"], "substr(body,1,1500)")
        if body:
            parts.append(f"[본문 앞부분] {body}")
    return "\n".join(parts)


def judge(results: list[dict], s: dict, sh: str, top_k: int | None = None):
    cfg = settings()["llm"]
    k = top_k or s.get("judge_top_k") or int(cfg["judge_top_k"])
    todo = [r for r in results if r.get("verdict") is None and r.get("doc_status") in ("done", "indexed", "extracted", "skipped")][:k]
    if not todo:
        return
    cond = []
    if s["keywords"]:
        cond.append(f"키워드({'모두' if s['keyword_mode']=='all' else '하나 이상'}): {', '.join(s['keywords'])}")
    if s["description"].strip():
        cond.append(f"찾는 내용 설명: {s['description'].strip()}")
    for key, label in (("sme_only", "중소기업 제한"), ("direct_production", "직접생산확인"), ("license", "요구 면허/자격"),
                       ("region", "지역")):
        if s.get(key) not in (None, ""):
            cond.append(f"{label}: {s[key]}")
    cond_text = "\n".join(cond)
    batches = [todo[i:i + 6] for i in range(0, len(todo), 6)]

    def run(batch):
        packs = "\n\n".join(_evidence_pack(r, s) for r in batch)
        prompt = (f"[찾는 조건]\n{cond_text}\n\n[공고 자료]\n{packs}\n\n"
                  f"각 공고({', '.join(r['cid'] for r in batch)})에 대해 판정하라.")
        out = llm.call(cfg["judge_model"], JUDGE_SYSTEM, prompt, JUDGE_SCHEMA, effort=cfg.get("judge_effort"), timeout=900)
        valid = {r["cid"] for r in batch}
        with tx() as c:
            for it in out.get("items", []):
                if it["cid"] not in valid:
                    continue
                c.execute("INSERT OR REPLACE INTO judgments(spec_hash, cid, model, verdict, score, reason, evidence) "
                          "VALUES (?,?,?,?,?,?,?)",
                          (sh, it["cid"], cfg["judge_model"], it["verdict"], it["score"], it["reason"],
                           json.dumps(it["evidence"][:3], ensure_ascii=False)))

    with ThreadPoolExecutor(max_workers=int(cfg["workers"])) as ex:
        list(llm.ctx_map(ex, lambda b: _safe(run, b), batches))


def _safe(fn, arg):
    try:
        fn(arg)
    except Exception as e:  # 판정 실패는 결과에 '판정 대기'로 남김
        import logging
        logging.getLogger("radar.search").warning("판정 실패: %s", e)
