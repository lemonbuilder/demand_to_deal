"""첨부파일 다운로드. 모든 첨부를 받되(누락 방지), 표준 서식류는 판독 단계에서 라벨만 다르게 둔다."""
from __future__ import annotations

import hashlib
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import unquote

from .config import DOCS, settings
from .db import conn, tx

UA = {"User-Agent": "Mozilla/5.0 (Macintosh) g2b-radar/0.1"}


def _cd_name(h: str | None) -> str | None:
    if not h:
        return None
    m = re.search(r"filename\*=(?:UTF-8|utf-8)''([^;]+)", h) or re.search(r'filename="?([^";]+)"?', h)
    if not m:
        return None
    raw = m.group(1)
    name = unquote(raw)
    if name == raw:  # 일부 서버는 latin-1 로 보낸 utf-8/euc-kr 바이트
        for enc in ("utf-8", "euc-kr"):
            try:
                name = raw.encode("latin-1").decode(enc)
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    return name


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\n\r\t]', "_", name).strip() or "file"
    return name[:150]


def notice_dir(cid: str) -> Path:
    source, rest = cid.split(":", 1)
    return DOCS / source / rest


def download_one(cid: str, seq: int, url: str, name: str) -> tuple[str, str | None]:
    max_bytes = int(settings()["collect"]["max_file_mb"]) * 1024 * 1024
    d = notice_dir(cid)
    d.mkdir(parents=True, exist_ok=True)
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                real = _cd_name(r.headers.get("Content-Disposition")) or name or f"file{seq}"
                cl = int(r.headers.get("Content-Length") or 0)
                if cl > max_bytes:
                    return "too_large", f"{cl} bytes"
                data = r.read(max_bytes + 1)
            if len(data) > max_bytes:
                return "too_large", f">{max_bytes} bytes"
            if not data:
                last = "빈 파일"
                time.sleep(2)
                continue
            path = d / f"{seq:03d}_{_safe(real)}"
            path.write_bytes(data)
            with tx() as c:
                c.execute("""UPDATE attachments SET path=?, name=CASE WHEN name='' THEN ? ELSE name END,
                             size=?, sha1=?, status='ok', error=NULL WHERE cid=? AND seq=?""",
                          (str(path), real, len(data), hashlib.sha1(data).hexdigest(), cid, seq))
            return "ok", None
        except Exception as e:
            last = repr(e)[:300]
            time.sleep(2 * (attempt + 1))
    return "error", last


# 2차로 미루는 표준 서식류(내용 판단에 거의 쓰이지 않음). 이름이 비어 있으면(누리장터) 핵심으로 보고 바로 받는다.
DEFER_RE = re.compile(r"(계약\s*(일반|특수)?\s*조건|공통\s*첨부|청렴|서약|각서|위임장|확약|인감|참가\s*신청서|입찰\s*참가|"
                      r"하도급|산출\s*내역|견적|별지|서식|양식|동의서|보안\s*(각서|확약)|사업자등록|안전\s*보건)")
CORE_RE = re.compile(r"(제안\s*요청|과업|공고|RFP|규격|요구\s*사항|사업\s*계획|명세|설명서|안내서|지침)", re.I)


def is_core(name: str, seq: int) -> bool:
    if seq >= 100:          # e발주(제안요청서 등)·첨부 전체 API 로 받은 문서는 핵심
        return not DEFER_RE.search(name or "") or bool(CORE_RE.search(name or ""))
    if not name:
        return True
    return bool(CORE_RE.search(name)) or not DEFER_RE.search(name)


def download_notice(cid: str, core_only: bool = False) -> dict:
    rows = conn().execute("SELECT seq, url, name FROM attachments WHERE cid=? AND status IN ('pending','error')",
                          (cid,)).fetchall()
    out = {"ok": 0, "error": 0, "too_large": 0, "deferred": 0}
    for r in rows:
        if core_only and not is_core(r["name"] or "", r["seq"]):
            out["deferred"] += 1
            continue
        st, err = download_one(cid, r["seq"], r["url"], r["name"] or "")
        out[st] = out.get(st, 0) + 1
        if st != "ok":
            with tx() as c:
                c.execute("UPDATE attachments SET status=?, error=? WHERE cid=? AND seq=?", (st, err, cid, r["seq"]))
        time.sleep(0.1)
    return out
