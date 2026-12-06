"""나라장터·누리장터 공공데이터포털 API 수집.

누락 방지 원칙
- 매 수집마다 최근 overlap_days 구간을 다시 조회(늦게 반영된 공고 대비), 공고번호+차수로 중복 제거.
- 업무구분(용역·물품·공사·기타) 전부 시도. 인증키가 등록되지 않은 오퍼레이션은 건너뛰고 기록(상태 화면 표시).
- 공고 목록의 첨부(ntceSpecDocUrl1~10, 표준공고서) + e발주 첨부(제안요청서 등, 별도 오퍼레이션)까지 수집.
- 한 번 조회 창은 5일(2026-11 실측: 7일 이상은 '입력범위값 초과'; 초과 시 자동으로 창 축소), 페이지는 999건(1000은 10건으로 잘림, 과거 실측).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from ..config import datagokr_key, settings
from ..db import tx

PUBLIC = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"  # 2026-11 신버전(오퍼레이션명 끝 02)
PRIVATE = "https://apis.data.go.kr/1230000/ao/PrvtBidNtceService"

OPS = [  # (source, base, operation, 업무구분) — 사용자 지정(2026-11-14): 일반용역·기술용역만. 물품·공사·외자 제외
    ("g2b", PUBLIC, "getBidPblancListInfoServcPPSSrch02", "용역"),
    ("nuri", PRIVATE, "getPrvtBidPblancListInfoServcPPSSrch", "민간용역"),
]
EORDER_OP = (PUBLIC, "getBidPblancListInfoEorderAtchFileInfo02")
ATCH_OP = (PUBLIC, "getBidPblancListInfoAtchFileInfo02")  # 공고 첨부 전체(현장설명서 포함)
ROWS = 999


class NotRegistered(Exception):
    pass


class RangeExceeded(Exception):
    """조회 기간 상한 초과(2026-11 실측: 7일 이상 거부, 과거엔 1개월)"""


def _call(base: str, op: str, bgn: str, end: str, page: int) -> dict:
    return _call_params(base, op, {"inqryDiv": "1", "inqryBgnDt": bgn, "inqryEndDt": end,
                                   "numOfRows": str(ROWS), "pageNo": str(page)})


def _call_params(base: str, op: str, params: dict) -> dict:
    from urllib.parse import urlencode
    params = {"numOfRows": "100", "pageNo": "1", **params}
    url = f"{base}/{op}?ServiceKey={datagokr_key()}&type=json&" + urlencode(params)
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "g2b-radar/0.1"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if "NOT_REGISTERED" in body:
                raise NotRegistered(op)
            last = f"HTTP {e.code}"
            time.sleep(2 * (attempt + 1))
            continue
        except Exception as e:  # 네트워크 오류 재시도
            last = repr(e)
            time.sleep(2 * (attempt + 1))
            continue
        if "NOT_REGISTERED" in body:
            raise NotRegistered(op)
        try:
            d = json.loads(body)
        except json.JSONDecodeError:
            last = body[:200]
            time.sleep(2 * (attempt + 1))
            continue
        if "response" not in d:  # 오류 응답 형식(nkoneps...ResponseError)
            eh = next(iter(d.values()), {}).get("header", {}) if d else {}
            if eh.get("resultCode") == "07":
                raise RangeExceeded(eh.get("resultMsg"))
            last = f"{eh.get('resultCode')} {eh.get('resultMsg')}"
            time.sleep(2 * (attempt + 1))
            continue
        hdr = d.get("response", {}).get("header", {})
        if hdr.get("resultCode") not in ("00", None):
            last = f"{hdr.get('resultCode')} {hdr.get('resultMsg')}"
            time.sleep(2 * (attempt + 1))
            continue
        return d["response"]["body"]
    raise RuntimeError(f"{op} 호출 실패: {last}")


def _windows(start: datetime, end: datetime, days: float = 5):
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=days), end)
        yield cur.strftime("%Y%m%d%H%M"), nxt.strftime("%Y%m%d%H%M")
        cur = nxt


def fetch_items(base: str, op: str, start: datetime, end: datetime, window_days: float = 5):
    """기간을 window_days 단위로 나눠 조회. 상한 초과 응답이면 창을 반으로 줄여 다시 조회."""
    try:
        yield from _fetch_windows(base, op, start, end, window_days)
    except RangeExceeded:
        if window_days <= 0.5:
            raise
        yield from fetch_items(base, op, start, end, window_days / 2)


def _fetch_windows(base: str, op: str, start: datetime, end: datetime, window_days: float):
    for bgn, en in _windows(start, end, window_days):
        page = 1
        while True:
            body = _call(base, op, bgn, en, page)
            items = body.get("items") or []
            if isinstance(items, dict):  # 1건일 때 dict 로 오는 경우
                items = [items.get("item", items)]
            yield from items
            total = int(body.get("totalCount") or 0)
            if page * ROWS >= total or not items:
                break
            page += 1
            time.sleep(0.25)
        time.sleep(0.25)


def _int(v):
    try:
        return int(float(str(v).replace(",", ""))) if v not in (None, "") else None
    except ValueError:
        return None


def _dt(v):
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return v


def normalize(source: str, cat: str, it: dict) -> dict:
    no, ord_ = it.get("bidNtceNo"), it.get("bidNtceOrd") or "000"
    budget = _int(it.get("asignBdgtAmt")) or _int(it.get("presmptPrce"))
    files = []
    for i in range(1, 11):
        u = it.get(f"ntceSpecDocUrl{i}")
        if u:
            files.append({"seq": i, "name": it.get(f"ntceSpecFileNm{i}") or "", "url": u})
    if it.get("stdNtceDocUrl"):
        files.append({"seq": 0, "name": "표준공고서", "url": it["stdNtceDocUrl"]})
    return {
        "cid": f"{source}:{no}-{ord_}", "source": source, "notice_no": no, "notice_ord": ord_,
        "category": it.get("bidNtceClsfc") or (f"{cat}/{it['srvceDivNm']}" if it.get("srvceDivNm") else cat),
        "title": it.get("bidNtceNm") or it.get("ntceNm"),
        "org": it.get("ntceInsttNm"), "demand_org": it.get("dminsttNm"),
        "posted_at": _dt(it.get("bidNtceDt") or it.get("nticeDt")),
        "deadline_at": _dt(it.get("bidClseDt")), "open_at": _dt(it.get("opengDt")),
        "budget": budget,
        "contract_method": it.get("cntrctCnclsMthdNm") or it.get("cntrctMthdNm"),
        "kind": it.get("ntceKindNm"),
        "url": it.get("bidNtceDtlUrl") or it.get("bidNtceUrl") or it.get("ntceUrl"),
        "raw": json.dumps(it, ensure_ascii=False),
        "files": files,
    }


def upsert(n: dict, via: str) -> bool:
    """신규면 True. 기존이면 마지막 확인시각·원본 갱신."""
    with tx() as c:
        row = c.execute("SELECT cid, seen_via, raw FROM notices WHERE cid=?", (n["cid"],)).fetchone()
        if row:
            vias = set(filter(None, (row["seen_via"] or "").split(",")))
            vias.add(via)
            changed = row["raw"] != n["raw"]
            c.execute("""UPDATE notices SET last_seen=datetime('now','localtime'), seen_via=?,
                         title=?, org=?, demand_org=?, deadline_at=?, open_at=?, budget=?, contract_method=?,
                         kind=?, url=?, raw=? WHERE cid=?""",
                      (",".join(sorted(vias)), n["title"], n["org"], n["demand_org"], n["deadline_at"],
                       n["open_at"], n["budget"], n["contract_method"], n["kind"], n["url"], n["raw"], n["cid"]))
            if changed:  # 같은 차수 안에서 첨부가 바뀐 경우 대비: 새 첨부 URL 추가
                _add_files(c, n)
            return False
        c.execute("""INSERT INTO notices(cid, source, notice_no, notice_ord, category, title, org, demand_org,
                     posted_at, deadline_at, open_at, budget, contract_method, kind, url, raw, seen_via)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (n["cid"], n["source"], n["notice_no"], n["notice_ord"], n["category"], n["title"], n["org"],
                   n["demand_org"], n["posted_at"], n["deadline_at"], n["open_at"], n["budget"],
                   n["contract_method"], n["kind"], n["url"], n["raw"], via))
        _add_files(c, n)
        # 이전 차수 표시(정정·재공고 추적)
        c.execute("""UPDATE notices SET superseded_by=? WHERE source=? AND notice_no=? AND notice_ord < ?""",
                  (n["cid"], n["source"], n["notice_no"], n["notice_ord"]))
        return True


def _add_files(c, n: dict):
    for f in n["files"]:
        exists = c.execute("SELECT 1 FROM attachments WHERE cid=? AND url=?", (n["cid"], f["url"])).fetchone()
        if exists:
            continue
        seq = f["seq"]
        if c.execute("SELECT 1 FROM attachments WHERE cid=? AND seq=?", (n["cid"], seq)).fetchone():
            seq = (c.execute("SELECT max(seq) FROM attachments WHERE cid=?", (n["cid"],)).fetchone()[0] or 0) + 1
        c.execute("INSERT INTO attachments(cid, seq, name, url, status) VALUES (?,?,?,?, 'pending')",
                  (n["cid"], seq, f["name"], f["url"]))
        c.execute("UPDATE notices SET doc_status='pending' WHERE cid=? AND doc_status!='pending'", (n["cid"],))


def collect_eorder(start: datetime, end: datetime, which=None) -> int:
    """별도 첨부 오퍼레이션 수집. e발주 첨부(제안요청서 등)·공고 첨부 전체(현장설명서 등)는
    공고 목록 API 의 첨부 칸(1~10)에 없는 경우가 있어 따로 받는다."""
    base, op = which or EORDER_OP
    is_e = "Eorder" in op
    added = 0
    for it in fetch_items(base, op, start, end):
        cid = f"g2b:{it.get('bidNtceNo')}-{it.get('bidNtceOrd') or '000'}"
        url = it.get("eorderAtchFileUrl") if is_e else it.get("atchFileUrl")
        if not url:
            continue
        with tx() as c:
            if not c.execute("SELECT 1 FROM notices WHERE cid=?", (cid,)).fetchone():
                continue  # 수집 대상(용역)이 아닌 공고의 첨부
            if c.execute("SELECT 1 FROM attachments WHERE cid=? AND url=?", (cid, url)).fetchone():
                continue
            seq = (100 if is_e else 200) + int(it.get("atchSno") or 0)
            while c.execute("SELECT 1 FROM attachments WHERE cid=? AND seq=?", (cid, seq)).fetchone():
                seq += 1
            name = (it.get("eorderAtchFileNm") if is_e else it.get("atchFileNm")) or ""
            div = it.get("eorderDocDivNm") if is_e else it.get("atchDocDivNm")
            if div and div not in name:
                name = f"[{div}] {name}"
            c.execute("INSERT INTO attachments(cid, seq, name, url, status) VALUES (?,?,?,?, 'pending')",
                      (cid, seq, name, url))
            c.execute("UPDATE notices SET doc_status='pending' WHERE cid=?", (cid,))
            added += 1
    return added


def collect(start: datetime, end: datetime) -> dict:
    report = {"new": 0, "seen": 0, "ops": {}, "eorder_files": 0}
    allow = settings()["collect"].get("sources") or ["g2b"]
    for source, base, op, cat in OPS:
        if source not in allow:
            continue
        try:
            n_new = n_all = 0
            for it in fetch_items(base, op, start, end):
                n = normalize(source, cat, it)
                if not n["notice_no"]:
                    continue
                n_all += 1
                n_new += upsert(n, "api")
            report["ops"][op] = {"ok": True, "items": n_all, "new": n_new}
            report["new"] += n_new
            report["seen"] += n_all
        except NotRegistered:
            report["ops"][op] = {"ok": False, "error": "인증키 미등록(공공데이터포털 활용신청 필요)"}
        except Exception as e:
            report["ops"][op] = {"ok": False, "error": str(e)[:300]}
    try:
        report["atch_files"] = collect_eorder(start, end, ATCH_OP)
        report["ops"][ATCH_OP[1]] = {"ok": True, "items": report["atch_files"]}
    except NotRegistered:
        report["ops"][ATCH_OP[1]] = {"ok": False, "error": "인증키 미등록"}
    except Exception as e:
        report["ops"][ATCH_OP[1]] = {"ok": False, "error": str(e)[:300]}
    try:
        report["eorder_files"] = collect_eorder(start, end)
        report["ops"][EORDER_OP[1]] = {"ok": True, "items": report["eorder_files"]}
    except NotRegistered:
        report["ops"][EORDER_OP[1]] = {"ok": False, "error": "인증키 미등록"}
    except Exception as e:
        report["ops"][EORDER_OP[1]] = {"ok": False, "error": str(e)[:300]}
    return report
