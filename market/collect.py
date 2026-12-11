"""조달청 계약·낙찰 정보 수집 → SQLite 저장.

한 번 호출에 7일까지만 조회되므로, 원하는 기간(1개월~1년)을 7일 칸으로 나눠 차례로 받는다.
- 받은 칸은 windows 표에 기록 → 중간에 끊겨도 같은 명령을 다시 실행하면 이어서 받음
- 같은 계약이 두 번 와도 id 기준으로 덮어써서 중복 없음
- 매일 실행하면(daily) 최근 며칠만 추가로 받아 계속 쌓임

인증키: 환경변수 DATA_GO_KR_KEY, 없으면 B2G Radar 설정의 키(datagokr_key)를 씀.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 이하: pip install tomli
    import tomli as tomllib
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
DB = Path(os.environ.get("MARKET_DB", HERE / "data" / "market.db"))


def config() -> dict:
    with open(HERE / "sources.toml", "rb") as f:
        return tomllib.load(f)


def api_key() -> str:
    k = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if k:
        return k
    try:  # B2G Radar 서버와 같은 PC라면 Radar 설정의 키를 그대로 씀
        import sys
        sys.path.insert(0, str(HERE.parent / "g2b-radar-server" / "collector"))
        from radar.config import datagokr_key  # type: ignore
        return datagokr_key()
    except Exception:
        raise SystemExit("인증키가 없습니다. DATA_GO_KR_KEY 환경변수에 공공데이터포털 인증키(Decoding)를 넣어 주세요.")


# ---------------- 저장 ----------------
SCHEMA = """
create table if not exists contracts(
  id text primary key, kind text, name text, date text, method text, method_group text,
  amount integer, agency text, demand text, vendor text, raw text);
create table if not exists awards(
  id text primary key, kind text, name text, date text, bidders integer, winner text,
  amount integer, rate real, demand text, raw text);
create table if not exists windows(
  dataset text, kind text, start text, end text, rows integer, done_at text,
  primary key(dataset, kind, start));
"""


def db(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or DB)
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    c.executescript(SCHEMA)
    return c


# ---------------- 값 꺼내기 ----------------
def pick(item: dict, keys: list[str]):
    for k in keys:
        v = item.get(k)
        if v not in (None, ""):
            return v
    return None


def to_int(v) -> int | None:
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return None


def to_float(v) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def unpack_names(packed: str | None) -> list[str]:
    """'[1^코드^○○기관^…][2^…]' 묶음에서 이름만. 한글이 들어 있고 숫자·코드가 아닌 첫 칸을 이름으로 봄."""
    if not packed:
        return []
    out = []
    for chunk in re.findall(r"\[([^\]]*)\]", str(packed)) or [str(packed)]:
        for f in chunk.split("^"):
            f = f.strip()
            if re.search(r"[가-힣]", f) and not re.fullmatch(r"[\d\-]+", f):
                out.append(f)
                break
    return out


def method_group(m: str | None) -> str:
    m = m or ""
    if "수의" in m:
        return "수의계약"
    if "협상" in m:
        return "협상에 의한 계약"
    if "제한" in m:
        return "제한경쟁"
    if "지명" in m:
        return "지명경쟁"
    if "일반" in m or "경쟁" in m:
        return "일반경쟁"
    return m or "기타"


def norm_contract(it: dict, kind: str, F: dict) -> dict:
    method = pick(it, F["method"])
    return {
        "id": str(pick(it, F["id"]) or ""), "kind": kind, "name": pick(it, F["name"]) or "",
        "date": str(pick(it, F["date"]) or "")[:10], "method": method or "",
        "method_group": method_group(method), "amount": to_int(pick(it, F["amount"])),
        "agency": pick(it, F["agency"]) or "",
        "demand": ", ".join(unpack_names(pick(it, F["demand_list"]))),
        "vendor": ", ".join(unpack_names(pick(it, F["vendor_list"]))),
        "raw": json.dumps(it, ensure_ascii=False),
    }


def norm_award(it: dict, kind: str, F: dict) -> dict:
    return {
        "id": str(pick(it, F["id"]) or ""), "kind": kind, "name": pick(it, F["name"]) or "",
        "date": str(pick(it, F["date"]) or "")[:10], "bidders": to_int(pick(it, F["bidders"])),
        "winner": pick(it, F["winner"]) or "", "amount": to_int(pick(it, F["amount"])),
        "rate": to_float(pick(it, F["rate"])), "demand": pick(it, F["demand"]) or "",
        "raw": json.dumps(it, ensure_ascii=False),
    }


def save(c: sqlite3.Connection, table: str, rows: list[dict]) -> int:
    rows = [r for r in rows if r["id"]]
    if not rows:
        return 0
    cols = list(rows[0])
    c.executemany(f"insert or replace into {table}({','.join(cols)}) values({','.join('?' * len(cols))})",
                  [tuple(r[k] for k in cols) for r in rows])
    c.commit()
    return len(rows)


# ---------------- 호출 ----------------
def call(base: str, op: str, params: dict, cfg: dict) -> dict:
    q = {"serviceKey": api_key(), "type": "json", **params}
    url = f"{base}/{op}?" + urllib.parse.urlencode(q, safe="")
    last = None
    for i in range(cfg["api"]["retries"]):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                text = r.read().decode("utf-8", "replace")
            if text.lstrip().startswith("<"):   # 오류는 XML로 오는 경우가 많음
                raise RuntimeError(re.sub(r"\s+", " ", text)[:300])
            return json.loads(text)
        except Exception as e:  # 일시 오류는 쉬었다가 다시
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{op} 호출 실패: {last}")


def items_of(resp: dict) -> tuple[list[dict], int]:
    body = resp.get("response", {}).get("body", resp.get("body", {}))
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or []
    if isinstance(items, dict):
        items = [items]
    return items, to_int(body.get("totalCount")) or 0


def windows(start: datetime, end: datetime, days: int):
    """[start, end)를 days일 칸으로 자름. 마지막 칸은 짧을 수 있음."""
    s = start
    while s < end:
        e = min(s + timedelta(days=days), end)
        yield s, e
        s = e


def fetch_window(dataset: str, kind: str, s: datetime, e: datetime, cfg: dict) -> list[dict]:
    D = cfg[dataset]
    p0, p1 = D["date_params"]
    out, page = [], 1
    while True:
        params = {"inqryDiv": D["inqry_div"], p0: s.strftime("%Y%m%d%H%M"),
                  p1: (e - timedelta(minutes=1)).strftime("%Y%m%d%H%M"),
                  "pageNo": page, "numOfRows": cfg["api"]["rows_per_page"]}
        items, total = items_of(call(D["base"], D["ops"][kind], params, cfg))
        out += items
        if not items or len(out) >= total:
            return out
        page += 1
        time.sleep(cfg["api"]["pause_sec"])


def collect(dataset: str, kinds: list[str], start: datetime, end: datetime,
            conn: sqlite3.Connection | None = None, log=print) -> dict:
    """기간 전체를 7일 칸으로 나눠 받음. 이미 받은 칸은 건너뜀(이어받기)."""
    cfg = config()
    c = conn or db()
    norm, table = (norm_contract, "contracts") if dataset == "contracts" else (norm_award, "awards")
    F = cfg[dataset]["fields"]
    stat = {"windows": 0, "skipped": 0, "rows": 0}
    for kind in kinds:
        for s, e in windows(start, end, cfg["api"]["window_days"]):
            key = (dataset, kind, s.strftime("%Y-%m-%d"))
            if c.execute("select 1 from windows where dataset=? and kind=? and start=?", key).fetchone():
                stat["skipped"] += 1
                continue
            items = fetch_window(dataset, kind, s, e, cfg)
            n = save(c, table, [norm(it, kind, F) for it in items])
            c.execute("insert or replace into windows values(?,?,?,?,?,?)",
                      (*key, e.strftime("%Y-%m-%d"), n, datetime.now().isoformat(timespec="seconds")))
            c.commit()
            stat["windows"] += 1
            stat["rows"] += n
            log(f"{dataset} {kind} {s:%Y-%m-%d}~{e:%Y-%m-%d}: {n}건")
            time.sleep(cfg["api"]["pause_sec"])
    return stat


def probe(dataset: str, kind: str) -> None:
    """실제 키로 최근 1일만 받아 응답 필드 이름을 보여 줌 — sources.toml의 '확인 필요' 값을 고칠 때."""
    cfg = config()
    e = datetime.now().replace(minute=0, second=0, microsecond=0)
    items = fetch_window(dataset, kind, e - timedelta(days=1), e, cfg)
    print(f"{len(items)}건 받음")
    if items:
        print("필드:", ", ".join(sorted(items[0])))
        print(json.dumps(items[0], ensure_ascii=False, indent=2)[:2000])
