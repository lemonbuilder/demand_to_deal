"""2차: 나라장터에 올라오지 않는 기관 자체 입찰 공고 수집.

연결 방식(사이트별 sites.toml 에서 켜고 끔)
- datagokr_xml : 기관이 공공데이터포털에 낸 공식 API (예: 방위사업청 국방전자조달 D2B). 활용신청 후 자동 활성.
- html_board   : 서버에서 바로 그려지는 공개 입찰 게시판(robots.txt 허용 시). 목록 정규식 + 상세 첨부 링크.
WebSquare 같은 화면 전용 내부 요청을 흉내 내는 수집은 하지 않는다(사이트 보호 장치 우회 금지).
"""
from __future__ import annotations

import json
import re
import tomllib
import urllib.error
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from html import unescape
from urllib.parse import urlencode, urljoin, urlparse

from ..config import ROOT, datagokr_key
from ..db import tx
from . import g2b_api

UA = "Mozilla/5.0 (Macintosh) g2b-radar/0.1 (+personal research)"


def load_sites() -> list[dict]:
    p = ROOT / "sites.toml"
    if not p.exists():
        return []
    return tomllib.loads(p.read_text()).get("site", [])


def _get(url: str, timeout: int = 60) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ct = r.headers.get_content_charset() or ""
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        if "NOT_REGISTERED" in body:
            raise RuntimeError("SERVICE_KEY_IS_NOT_REGISTERED")
        raise
    for enc in filter(None, [ct, "utf-8", "euc-kr", "cp949"]):
        try:
            return raw.decode(enc), r.geturl()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace"), url


def _robots_ok(url: str) -> bool:
    u = urlparse(url)
    rp = urllib.robotparser.RobotFileParser(f"{u.scheme}://{u.netloc}/robots.txt")
    try:
        rp.read()
    except Exception:
        return True  # robots.txt 없음
    return rp.can_fetch(UA, url)


def _upsert(site: dict, rec: dict, files: list[dict]) -> bool:
    n = {
        "cid": f"{site['code']}:{rec['notice_no']}-{rec.get('notice_ord') or '000'}",
        "source": site["code"], "notice_no": rec["notice_no"], "notice_ord": rec.get("notice_ord") or "000",
        "category": rec.get("category") or site.get("category", ""), "title": rec.get("title"),
        "org": rec.get("org") or site["name"], "demand_org": rec.get("demand_org"),
        "posted_at": g2b_api._dt(rec.get("posted_at")), "deadline_at": g2b_api._dt(rec.get("deadline_at")),
        "open_at": g2b_api._dt(rec.get("open_at")), "budget": g2b_api._int(rec.get("budget")),
        "contract_method": rec.get("contract_method"), "kind": rec.get("kind"), "url": rec.get("url"),
        "raw": json.dumps(rec, ensure_ascii=False), "files": files,
    }
    return g2b_api.upsert(n, "site")


# ---------------- datagokr_xml ----------------
def _xml_items(text: str) -> tuple[list[dict], int, str | None]:
    root = ET.fromstring(text)
    err = root.findtext(".//errMsg") or root.findtext(".//returnAuthMsg")
    code = root.findtext(".//resultCode")
    if err or (code and code not in ("00", "0", "000")):
        return [], 0, err or root.findtext(".//resultMsg")
    items = [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("item")]
    total = int(root.findtext(".//totalCount") or len(items))
    return items, total, None


def _pick(d: dict, keys: list[str]):
    for k in keys:
        if d.get(k):
            return d[k]
    return None


def collect_datagokr(site: dict, days: int = 3) -> dict:
    end = datetime.now()
    start = end - timedelta(days=days)
    m = site.get("map", {})
    out = {"items": 0, "new": 0}
    for op in site["operations"]:
        page = 1
        while True:
            params = {"numOfRows": "100", "pageNo": str(page)}
            for k, fmt in site.get("date_params", {}).items():  # 예: {"bgnDt"="start:%Y%m%d"}
                which, f = fmt.split(":", 1)
                params[k] = (start if which == "start" else end).strftime(f)
            url = f"{site['base']}/{op}?serviceKey={datagokr_key()}&" + urlencode(params)
            text, _ = _get(url)
            items, total, err = _xml_items(text)
            if err:
                raise RuntimeError(f"{op}: {err}")
            for it in items:
                rec = {k: _pick(it, v if isinstance(v, list) else [v]) for k, v in m.items()}
                if not rec.get("notice_no"):
                    continue
                only = site.get("only", {})  # 예: only = { category = ["용역"] }
                if any(rec.get(k) not in v for k, v in only.items()):
                    continue
                rec["_raw"] = it
                out["items"] += 1
                out["new"] += _upsert(site, rec, [])
            if page * 100 >= total or not items:
                break
            page += 1
    return out


# ---------------- html_board ----------------
def collect_html_board(site: dict) -> dict:
    out = {"items": 0, "new": 0, "skipped_robots": 0}
    for list_url in site["list_urls"]:
        if not _robots_ok(list_url):
            out["skipped_robots"] += 1
            continue
        html, base = _get(list_url)
        row_re = re.compile(site["row_regex"], re.S)
        for m in row_re.finditer(html):
            g = {k: unescape(re.sub(r"<[^>]+>", " ", v or "")).strip() for k, v in m.groupdict().items()}
            href = urljoin(base, unescape(m.groupdict().get("href") or ""))
            no = g.get("notice_no") or re.sub(r"\W", "", href)[-20:]
            rec = {"notice_no": no, "title": g.get("title"), "posted_at": g.get("posted_at"),
                   "deadline_at": g.get("deadline_at"), "url": href}
            files = []
            if href and site.get("file_regex") and _robots_ok(href):
                try:
                    detail, dbase = _get(href)
                    for i, fm in enumerate(re.finditer(site["file_regex"], detail, re.S), start=1):
                        files.append({"seq": i, "name": unescape(re.sub(r"<[^>]+>", "", fm.group("name"))).strip(),
                                      "url": urljoin(dbase, unescape(fm.group("furl")))})
                except Exception:
                    pass
            out["items"] += 1
            out["new"] += _upsert(site, rec, files)
    return out


def collect_all() -> dict:
    rep = {}
    for site in load_sites():
        if not site.get("enabled", True):
            continue
        try:
            if site["type"] == "datagokr_xml":
                rep[site["code"]] = {"ok": True, **collect_datagokr(site)}
            elif site["type"] == "html_board":
                rep[site["code"]] = {"ok": True, **collect_html_board(site)}
        except Exception as e:
            msg = str(e)
            if "NOT_REGISTERED" in msg or "등록되지 않은" in msg:
                msg = "인증키 미등록(공공데이터포털 활용신청 필요)"
            rep[site["code"]] = {"ok": False, "error": msg[:300]}
    return rep
