"""공고 1건 처리: 첨부 다운로드 → RFPLens 판독 → 전문 색인(FTS) → 의미 검색용 임베딩 → Haiku 요소 추출."""
from __future__ import annotations

import json
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from . import embed as E
from . import fetch, llm
from .config import settings
from .db import conn, fts_put, tx

log = logging.getLogger("radar.process")

DOC_PRIORITY = {"제안요청서": 0, "과업지시서": 1, "공고문": 2}
SKIP_EMBED_SECTIONS = {"행정", "서식·붙임"}
SECTION_PRIORITY = {"과업": 0, "개요": 1, "서두": 2, "일반": 3}

FACT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "사업 내용 3문장 이내 요약"},
        "task_scope": {"type": "string", "description": "과업 범위 핵심(무엇을 만들거나 수행하는지)"},
        "budget_krw": {"type": ["integer", "null"], "description": "사업 예산(원, VAT 포함 기준이 명시되면 그대로)"},
        "period": {"type": "string", "description": "사업(계약) 기간"},
        "proposal_deadline": {"type": ["string", "null"], "description": "문서에 적힌 제안서·입찰 마감 일시(YYYY-MM-DD HH:MM)"},
        "contract_method": {"type": "string", "description": "계약 방식(협상에 의한 계약, 적격심사 등)"},
        "evaluation": {"type": "string", "description": "평가 방식(기술:가격 비율 등)"},
        "eligibility": {"type": "array", "items": {"type": "string"}, "description": "참가 자격 요건 각각"},
        "sme_only": {"type": ["boolean", "null"], "description": "중소기업(소기업·소상공인) 제한 여부"},
        "direct_production": {"type": ["boolean", "null"], "description": "직접생산확인 요구 여부"},
        "licenses": {"type": "array", "items": {"type": "string"}, "description": "요구 면허·업종·인증"},
        "region_limit": {"type": ["string", "null"], "description": "지역 제한"},
        "joint_contract": {"type": ["string", "null"], "description": "공동수급 허용·의무"},
        "tech_keywords": {"type": "array", "items": {"type": "string"}, "description": "핵심 기술 키워드(최대 15)"},
        "domains": {"type": "array", "items": {"type": "string"}, "description": "적용 분야(최대 5)"},
        "deliverables": {"type": "array", "items": {"type": "string"}, "description": "주요 산출물"},
        "personnel": {"type": "array", "items": {"type": "string"}, "description": "요구 인력·자격"},
    },
    "required": ["summary", "task_scope", "budget_krw", "period", "proposal_deadline", "contract_method",
                 "evaluation", "eligibility", "sme_only", "direct_production", "licenses", "region_limit",
                 "joint_contract", "tech_keywords", "domains", "deliverables", "personnel"],
    "additionalProperties": False,
}

FACT_SYSTEM = ("너는 한국 공공조달 입찰 문서(공고문·제안요청서·과업지시서) 분석가다. "
               "주어진 문서에서만 사실을 뽑고, 문서에 없으면 null 또는 빈 값으로 둔다. 추측하지 않는다. 한국어로 답한다.")


def is_open(row) -> bool:
    dl = row["deadline_at"]
    if not dl:
        posted = row["posted_at"] or ""
        return posted >= (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    return dl >= datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_QUICK = None


def _read(cid: str, full: bool = True) -> list[dict]:
    """RFPLens 로 공고 폴더 판독 → 파일별 결과와 요구사항 단위. full=False 면 OCR 없이(빠른 처리)"""
    import rfplens
    from rfplens.config import Settings
    global _QUICK
    if _QUICK is None:
        _QUICK = Settings(ocr_backend="none")
    d = fetch.notice_dir(cid)
    if not d.exists() or not any(d.iterdir()):
        return []
    st = None if full else _QUICK
    nr = rfplens.read_notice(str(d), cid.split(":", 1)[1], cid, settings=st)
    try:
        _, _, units = rfplens.structure_notice(nr, st)
    except Exception:
        units = []
    files = []
    for f in nr.files:
        files.append({"seq": f.seq, "name": f.name + (f"/{f.inner}" if f.inner else ""), "doctype": f.doctype or "기타",
                      "kind": f.kind, "method": f.method, "status": f.status, "chars": f.chars, "text": f.text or ""})
    return files, units


def stage_read(cid: str, full: bool = False):
    """full=False: 1차 빠른 처리(핵심 문서·OCR 없음). full=True: 2차 보완(모든 첨부·OCR).
    2차에서 글자가 크게 늘지 않으면 임베딩·요소 추출은 다시 하지 않고 전문 색인만 갱신."""
    prev_chars = conn().execute("SELECT coalesce(sum(chars),0) FROM docs WHERE cid=?", (cid,)).fetchone()[0]
    res = _read(cid, full)
    row = conn().execute("SELECT title, org, demand_org, category, contract_method FROM notices WHERE cid=?",
                         (cid,)).fetchone()
    files, units = res if res else ([], [])
    meta = " ".join(filter(None, [row["title"], row["org"], row["demand_org"], row["category"], row["contract_method"]]))
    body = "\n".join(f["text"] for f in files)
    # 의미 검색 조각: 과업·개요 등 본문 구간 중심(행정·서식 제외) — 전문은 FTS 로 빠짐없이 검색
    # 임베딩 비용(조각당 약 0.2초) 때문에 공고당 max_chunks 개까지: 제안요청서·과업지시서의 과업 구간 우선
    cand = []  # (문서 우선순위, 구간 우선순위, 순서, 문서유형, 조각)
    if units:
        groups: dict[tuple, list[str]] = {}
        for u in units:
            if u.section_label in SKIP_EMBED_SECTIONS:
                continue
            groups.setdefault((u.doc_seq, u.doctype, u.section_label), []).append(u.text)
        for (seq, doctype, sec), texts in groups.items():
            for i, p in enumerate(E.chunk(" ".join(texts))):
                cand.append((DOC_PRIORITY.get(doctype, 5), SECTION_PRIORITY.get(sec, 5), seq * 10000 + i, doctype, p))
    else:
        for f in files:
            for i, p in enumerate(E.chunk(f["text"])):
                cand.append((DOC_PRIORITY.get(f["doctype"], 5), 5, f["seq"] * 10000 + i, f["doctype"], p))
    cand.sort(key=lambda x: x[:3])
    cap = int(settings()["embed"].get("max_chunks", 30))
    pieces = [("제목", meta)] + [(c[3], c[4]) for c in cand[:cap]]
    with tx() as c:
        c.execute("DELETE FROM docs WHERE cid=?", (cid,))
        for f in files:
            c.execute("INSERT OR REPLACE INTO docs(cid, seq, name, doctype, kind, method, status, chars, text) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (cid, f["seq"], f["name"], f["doctype"], f["kind"], f["method"], f["status"], f["chars"], f["text"]))
        fts_put(c, cid, meta, body)
        new_chars = sum(f["chars"] for f in files)
        rebuild = not full or prev_chars < 1000 or new_chars > prev_chars * 1.3
        if rebuild:
            c.execute("DELETE FROM chunks WHERE cid=?", (cid,))
            for doc, p in pieces:
                c.execute("INSERT INTO chunks(cid, doc, section, text) VALUES (?,?,?,?)", (cid, doc, "", p))
            c.execute("UPDATE notices SET doc_status='extracted', doc_error=NULL WHERE cid=?", (cid,))
        c.execute("UPDATE notices SET doc_pass=? WHERE cid=?", (2 if full else 1, cid))


def stage_embed(cid: str):
    rows = conn().execute("SELECT id, text FROM chunks WHERE cid=? AND emb IS NULL", (cid,)).fetchall()
    if rows:
        vecs = E.embed([r["text"] for r in rows])
        with tx() as c:
            for r, v in zip(rows, vecs):
                c.execute("UPDATE chunks SET emb=? WHERE id=?", (v.tobytes(), r["id"]))
    with tx() as c:
        c.execute("UPDATE notices SET doc_status='indexed' WHERE cid=?", (cid,))


def fact_text(cid: str, limit: int) -> str:
    n = conn().execute("SELECT * FROM notices WHERE cid=?", (cid,)).fetchone()
    head = (f"[공고] {n['title']}\n공고기관: {n['org']} / 수요기관: {n['demand_org']}\n업무구분: {n['category']}\n"
            f"게시: {n['posted_at']} / 마감: {n['deadline_at']}\n예산(API): {n['budget']}\n계약방법(API): {n['contract_method']}\n")
    docs = conn().execute("SELECT name, doctype, text FROM docs WHERE cid=? AND chars>0", (cid,)).fetchall()
    docs = sorted(docs, key=lambda d: DOC_PRIORITY.get(d["doctype"], 9))
    body, used = [], len(head)
    for d in docs:
        if used >= limit:
            body.append(f"\n[문서 생략: {d['name']} — 길이 제한]")
            continue
        t = d["text"][: max(0, limit - used)]
        body.append(f"\n===== {d['doctype']} | {d['name']} =====\n{t}")
        used += len(t)
    return head + "".join(body)


def stage_facts(cid: str):
    cfg = settings()["llm"]
    if llm.has_key():   # 이 요청에 Claude 키가 있으면 Claude 추출, 없으면 규칙 기반 추출
        text = fact_text(cid, int(cfg["extract_max_chars"]))
        out = llm.call(cfg["extract_model"], FACT_SYSTEM,
                       "아래 공고 자료에서 요소를 추출하라.\n\n" + text, FACT_SCHEMA, effort="low", timeout=600)
        model = cfg["extract_model"]
    else:  # 키 없음·Claude 미사용: 규칙 기반 추출(API 원본 항목 + 첨부 본문 문장)
        from . import facts_rule
        out, model = facts_rule.extract(cid), "rule"
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO facts(cid, model, json) VALUES (?,?,?)",
                  (cid, model, json.dumps(out, ensure_ascii=False)))
    # 요약 조각: 과업 요약·기술 키워드를 의미 검색에 추가(문서 전체를 대표하는 조각)
    if model == "rule":   # 규칙 추출: 요약 조각은 만들지 않고(제목 반복이라 의미 검색 이득 없음), 처리 상태만 갱신
        with tx() as c:
            c.execute("UPDATE notices SET doc_status='done' WHERE cid=? AND doc_status='indexed'", (cid,))
        return
    summ = " ".join(filter(None, [out.get("summary"), out.get("task_scope"),
                                  ", ".join(out.get("tech_keywords") or []), ", ".join(out.get("domains") or [])]))
    if summ.strip():
        vec = E.embed([summ[:2000]])[0]
        with tx() as c:
            c.execute("DELETE FROM chunks WHERE cid=? AND doc='요약'", (cid,))
            c.execute("INSERT INTO chunks(cid, doc, section, text, emb) VALUES (?,?,?,?,?)",
                      (cid, "요약", "", summ[:2000], vec.tobytes()))
    with tx() as c:
        c.execute("UPDATE notices SET doc_status='done' WHERE cid=?", (cid,))


def index_metadata_only(cid: str):
    """마감된 공고: 문서는 받지 않고 제목·기관만 색인(검색 '마감됨' 범주에서 보이도록)"""
    row = conn().execute("SELECT title, org, demand_org, category FROM notices WHERE cid=?", (cid,)).fetchone()
    meta = " ".join(filter(None, [row["title"], row["org"], row["demand_org"], row["category"]]))
    with tx() as c:
        fts_put(c, cid, meta, "")
        c.execute("UPDATE notices SET doc_status='skipped' WHERE cid=?", (cid,))


def process_one(cid: str, upto: str = "done") -> str:
    """이전에 끝난 단계는 건너뛰고 upto 단계까지 처리(1차 빠른 처리 기준).
    upto: extracted(핵심 첨부 다운로드·OCR 없는 판독·전문 색인) → indexed(+임베딩) → done(+Haiku 요소 추출)"""
    st = conn().execute("SELECT doc_status FROM notices WHERE cid=?", (cid,)).fetchone()["doc_status"]
    try:
        if st in ("pending", "error", "fetched"):
            fetch.download_notice(cid, core_only=True)
            stage_read(cid, full=False)
            st = "extracted"
        if st == "extracted" and upto in ("indexed", "done"):
            stage_embed(cid)
            st = "indexed"
        if st == "indexed" and upto == "done":
            try:
                stage_facts(cid)
            except llm.UsageLimit:
                return "paused"     # 한도: 상태를 그대로 두고 나중에 다시
            except Exception as e:  # 요소 추출 실패는 판독·색인 결과를 버리지 않고 횟수만 올린다
                with tx() as c:
                    c.execute("UPDATE notices SET doc_attempts=doc_attempts+1, doc_error=? WHERE cid=?",
                              (f"요소 추출 실패: {e!r}"[:1500], cid))
                return "error"
        return "done"
    except Exception as e:
        _fail(cid, e)
        return "error"


def complete_one(cid: str) -> str:
    """2차 보완: 미뤄 둔 첨부(표준 서식 등) 다운로드 + OCR 포함 전체 판독 → 전문 색인 갱신.
    미룬 첨부가 없고 OCR 이 필요해 보이는 문서(글자 거의 없음·판독 실패)도 없으면 다시 읽지 않는다."""
    c0 = conn()
    pending = c0.execute("SELECT count(*) FROM attachments WHERE cid=? AND status IN ('pending','error')", (cid,)).fetchone()[0]
    weak = c0.execute("""SELECT count(*) FROM docs WHERE cid=? AND (chars < 300 OR status NOT LIKE '성공%')
                         AND kind IN ('pdf','image','png','jpg','jpeg','tif','tiff','')""", (cid,)).fetchone()[0]
    if not pending and not weak:
        with tx() as c:
            c.execute("UPDATE notices SET doc_pass=2 WHERE cid=?", (cid,))
        return "done"
    try:
        fetch.download_notice(cid, core_only=False)
        stage_read(cid, full=True)
        return "done"
    except Exception as e:
        with tx() as c:  # 2차 실패는 1차 결과를 그대로 두고 표시만
            c.execute("UPDATE notices SET doc_pass=2, doc_error=? WHERE cid=?", (f"2차 보완 실패: {e!r}"[:1500], cid))
        return "error"


def _fail(cid, e):
    with tx() as c:
        c.execute("UPDATE notices SET doc_status='error', doc_attempts=doc_attempts+1, doc_error=? WHERE cid=?",
                  (f"{e!r}\n{traceback.format_exc()[-1500:]}", cid))


def _src() -> list[str]:
    return settings()["collect"].get("sources") or ["g2b"]


def _open_rows(statuses: tuple[str, ...], extra: str = ""):
    q = ",".join("?" * len(statuses))
    return conn().execute(f"""SELECT cid, deadline_at, posted_at, doc_status FROM notices
                              WHERE doc_status IN ({q}) AND doc_attempts < 3 AND superseded_by IS NULL
                              AND source IN ({",".join("?" * len(_src()))}) {extra}""",
                          (*statuses, *_src())).fetchall()


def embed_next(n: int = 20) -> int:
    """임베딩 대기 공고를 마감 임박 순으로 n건 처리. 처리한 건수 반환"""
    rows = [r for r in _open_rows(("extracted",)) if is_open(r)]
    rows.sort(key=lambda r: r["deadline_at"] or "9999")
    done = 0
    from . import busy
    for r in rows[:n]:
        busy.wait_idle()
        if process_one(r["cid"], "indexed") == "done":
            done += 1
    return done


def run_pending(limit: int | None = None, workers: int | None = None, batch: int | None = None) -> dict:
    """처리 순서(한 번 실행에 batch 건씩 끊어서, 새 공고가 오래 기다리지 않게):
    1) 1차 빠른 처리: 핵심 첨부만·OCR 없이 → 키워드 검색 가능 (전부, 병렬 10)
    2) 임베딩 → 문장 설명 검색 가능
    3) Haiku 요소 추출
    4) 2차 보완: 미뤄 둔 첨부·스캔본 OCR → 전문 색인 갱신
    마감된 공고는 메타데이터만 색인. 첨부는 검색 조건이 표시한 공고(doc_wanted=1)만 받는다."""
    batch = batch or int(settings()["collect"].get("batch", 300))
    stats = {"quick": 0, "embedded": 0, "facts": 0, "completed": 0, "error": 0, "closed_meta": 0}
    for r in _open_rows(("pending",)):
        if not is_open(r):
            index_metadata_only(r["cid"])
            stats["closed_meta"] += 1
    w = workers or int(settings()["llm"]["workers"])

    def order(rows, n=None):
        rows = [r for r in rows if is_open(r)]
        rows.sort(key=lambda r: r["deadline_at"] or "9999")
        return [r["cid"] for r in rows][: limit or n or None]

    with ThreadPoolExecutor(max_workers=10) as ex:
        from . import busy
        for res in ex.map(lambda c: (busy.wait_idle(), process_one(c, "extracted"))[1],
                          order(_open_rows(("pending", "error", "fetched"), "AND doc_wanted=1"))):
            stats["quick" if res == "done" else "error"] += 1
    # 임베딩은 GPU 전용 작업자(embed_worker)가 따로 계속 처리하므로 여기서는 하지 않는다
    with ThreadPoolExecutor(max_workers=w) as ex:
        # 한도에 걸리면 llm.paused() 로 남은 건은 바로 'paused' 를 돌려받아 빨리 끝난다
        for res in ex.map(lambda c: "paused" if llm.paused() else process_one(c, "done"),
                          order(_open_rows(("indexed",)), batch) if settings()["llm"].get("facts_auto", True) else []):
            stats["facts" if res == "done" else ("paused" if res == "paused" else "error")] = \
                stats.get("facts" if res == "done" else ("paused" if res == "paused" else "error"), 0) + 1
    late = order(_open_rows(("extracted", "indexed", "done"), "AND doc_pass=1"), batch)
    with ThreadPoolExecutor(max_workers=4) as ex:
        for res in ex.map(lambda c: (busy.wait_idle(), complete_one(c))[1], late):
            stats["completed" if res == "done" else "error"] += 1
    return stats
