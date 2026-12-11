"""모아 둔 계약·낙찰 데이터로 품목별 공공시장 리포트를 만든다.

- 시장 크기: 건수, 총액, 월별 흐름
- 큰 손님: 많이 사는 기관
- 사는 방식: 계약방법별 비중, 수의계약 금액 분포(제안 금액 근거)
- 경쟁 강도: 참가업체 수, 낙찰률, 자주 따는 업체
"""
from __future__ import annotations

import sqlite3
import statistics as st
from collections import Counter, defaultdict

from .collect import config

BANDS = [(20_000_000, "2천만 원 이하"), (50_000_000, "2천만~5천만 원"),
         (100_000_000, "5천만~1억 원"), (None, "1억 원 초과")]


def won(n: float | int | None) -> str:
    if n is None:
        return "-"
    n = float(n)
    if n >= 1e8:
        return f"{n / 1e8:,.1f}억 원"
    if n >= 1e4:
        return f"{n / 1e4:,.0f}만 원"
    return f"{n:,.0f}원"


def q(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    v = sorted(vals)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def band(amount: int) -> str:
    est = amount / 1.1   # 계약금액(부가세 포함 가정) → 추정가격 근사
    for limit, label in BANDS:
        if limit is None or est <= limit:
            return label
    return BANDS[-1][1]


def match(name: str, seg: dict) -> bool:
    return any(k in name for k in seg["include"]) and not any(k in name for k in seg.get("exclude", []))


def load(c: sqlite3.Connection, table: str, start: str, end: str, seg: dict, kind: str | None) -> list[dict]:
    c.row_factory = sqlite3.Row
    sql = f"select * from {table} where date >= ? and date < ?" + (" and kind = ?" if kind else "")
    rows = [dict(r) for r in c.execute(sql, (start, end, kind) if kind else (start, end))]
    return [r for r in rows if match(r["name"], seg)]


def coverage(c: sqlite3.Connection, dataset: str, start: str, end: str) -> tuple[int, int]:
    got = c.execute("select count(*) from windows where dataset=? and start>=? and start<?",
                    (dataset, start, end)).fetchone()[0]
    from datetime import date
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    need = -(-days // config()["api"]["window_days"])
    kinds = len({k for (k,) in c.execute("select distinct kind from windows where dataset=?", (dataset,))}) or 1
    return got, need * kinds


def analyze(c: sqlite3.Connection, segment: str, start: str, end: str, kind: str | None = None) -> dict:
    seg = config()["segments"][segment]
    con = load(c, "contracts", start, end, seg, kind)
    aw = load(c, "awards", start, end, seg, kind)
    amounts = [r["amount"] for r in con if r["amount"]]
    by_method = defaultdict(lambda: [0, 0])
    for r in con:
        by_method[r["method_group"]][0] += 1
        by_method[r["method_group"]][1] += r["amount"] or 0
    sole = [r["amount"] for r in con if r["method_group"] == "수의계약" and r["amount"]]
    sole_bands = Counter(band(a) for a in sole)
    buyers = defaultdict(lambda: [0, 0])
    for r in con:
        b = (r["demand"] or r["agency"] or "미상").split(", ")[0]
        buyers[b][0] += 1
        buyers[b][1] += r["amount"] or 0
    vendors = Counter(v for r in con for v in (r["vendor"] or "").split(", ") if v)
    monthly = defaultdict(lambda: [0, 0])
    for r in con:
        monthly[r["date"][:7]][0] += 1
        monthly[r["date"][:7]][1] += r["amount"] or 0
    bidders = [r["bidders"] for r in aw if r["bidders"]]
    rates = [r["rate"] for r in aw if r["rate"]]
    winners = Counter(r["winner"] for r in aw if r["winner"])
    return {
        "segment": segment, "start": start, "end": end, "kind": kind,
        "coverage": {"contracts": coverage(c, "contracts", start, end), "awards": coverage(c, "awards", start, end)},
        "contracts": len(con), "total": sum(amounts), "median": st.median(amounts) if amounts else None,
        "by_method": dict(sorted(by_method.items(), key=lambda kv: -kv[1][1])),
        "sole": {"count": len(sole), "median": st.median(sole) if sole else None,
                 "p25": q(sole, .25), "p75": q(sole, .75),
                 "bands": [(lbl, sole_bands.get(lbl, 0)) for _, lbl in BANDS]},
        "buyers": sorted(buyers.items(), key=lambda kv: -kv[1][1])[:10],
        "vendors": vendors.most_common(10),
        "monthly": sorted(monthly.items()),
        "awards": {"count": len(aw), "bidders_avg": st.mean(bidders) if bidders else None,
                   "bidders_median": st.median(bidders) if bidders else None,
                   "rate_median": st.median(rates) if rates else None,
                   "rate_p25": q(rates, .25), "rate_p75": q(rates, .75),
                   "winners": winners.most_common(10)},
    }


def headline(a: dict) -> list[str]:
    """제안서·페이퍼에 그대로 옮겨 쓸 수 있는 문장."""
    L = []
    if a["contracts"]:
        L.append(f"{a['start']}~{a['end']} 공공기관의 '{a['segment']}' 계약은 {a['contracts']:,}건, 총 {won(a['total'])}입니다.")
        sm = a["by_method"].get("수의계약")
        if sm:
            share = sm[0] / a["contracts"] * 100
            L.append(f"이 중 수의계약이 {sm[0]:,}건({share:.0f}%)이며, 수의계약 1건의 가운데 값은 {won(a['sole']['median'])}"
                     f"(중간 50%는 {won(a['sole']['p25'])}~{won(a['sole']['p75'])})입니다.")
        if a["buyers"]:
            b, (n, s) = a["buyers"][0]
            L.append(f"가장 많이 산 기관은 {b}({n}건, {won(s)})입니다.")
    ad = a["awards"]
    if ad["count"]:
        L.append(f"같은 기간 입찰 {ad['count']:,}건에는 평균 {ad['bidders_avg']:.1f}곳이 참가했고, "
                 f"낙찰률 가운데 값은 {ad['rate_median']:.1f}%(중간 50%는 {ad['rate_p25']:.1f}~{ad['rate_p75']:.1f}%)입니다.")
    return L


def render(a: dict, sample: bool = False) -> str:
    L = [f"# 공공시장 리포트: {a['segment']}", ""]
    if sample:
        L += ["> **가상 샘플 데이터로 만든 예시입니다.** 숫자는 실제 시장이 아닙니다. 인증키로 실제 데이터를 받은 뒤 다시 만드세요.", ""]
    (cg, cn), (ag, an) = a["coverage"]["contracts"], a["coverage"]["awards"]
    L += [f"- 기간: {a['start']} ~ {a['end']}" + (f" · {a['kind']}" if a["kind"] else " · 물품+용역"),
          f"- 수집된 범위: 계약 {cg}/{cn}칸, 낙찰 {ag}/{an}칸 (7일 단위)" + ("" if cg >= cn else " — **덜 모였음, 숫자가 실제보다 작을 수 있음**"),
          "- 품목은 계약명에 들어간 말로 가렸습니다: " + ", ".join(config()["segments"][a["segment"]]["include"]), ""]
    L += ["## 한눈에", ""] + [f"- {s}" for s in headline(a)] + [""]
    L += ["## 시장 크기", "", f"- 계약 {a['contracts']:,}건 · 총 {won(a['total'])} · 1건 가운데 값 {won(a['median'])}", "",
          "| 월 | 건수 | 금액 |", "|---|---|---|"]
    L += [f"| {m} | {n:,} | {won(s)} |" for m, (n, s) in a["monthly"]]
    L += ["", "## 사는 방식", "", "| 계약방법 | 건수 | 비중 | 금액 |", "|---|---|---|---|"]
    for m, (n, s) in a["by_method"].items():
        L.append(f"| {m} | {n:,} | {n / max(a['contracts'], 1) * 100:.0f}% | {won(s)} |")
    so = a["sole"]
    L += ["", f"**수의계약 금액 분포** ({so['count']:,}건, 가운데 값 {won(so['median'])})", "",
          "| 금액대(추정가격 기준) | 건수 |", "|---|---|"]
    L += [f"| {lbl} | {n:,} |" for lbl, n in so["bands"]]
    L += ["", "- 2천만 원 이하는 누구나, 2천만~5천만 원은 여성기업 등이면 단독 견적, 5천만~1억 원은 소기업·여성기업 등이 견적 경쟁으로 수의계약할 수 있는 구간입니다.",
          "- 금액대는 계약금액을 부가세 포함으로 보고 1.1로 나눈 근사값입니다.", ""]
    L += ["## 큰 손님 (많이 산 기관)", "", "| 기관 | 건수 | 금액 |", "|---|---|---|"]
    L += [f"| {b} | {n:,} | {won(s)} |" for b, (n, s) in a["buyers"]]
    if a["vendors"]:
        L += ["", "**자주 계약한 업체**: " + ", ".join(f"{v}({n})" for v, n in a["vendors"])]
    ad = a["awards"]
    L += ["", "## 경쟁 강도 (입찰)", ""]
    if ad["count"]:
        L += [f"- 입찰 {ad['count']:,}건 · 참가업체 평균 {ad['bidders_avg']:.1f}곳(가운데 값 {ad['bidders_median']:.0f}곳)",
              f"- 낙찰률 가운데 값 {ad['rate_median']:.1f}% · 중간 50% {ad['rate_p25']:.1f}~{ad['rate_p75']:.1f}% — 입찰가를 정할 때 기준",
              "- 자주 낙찰받은 업체: " + ", ".join(f"{w}({n})" for w, n in ad["winners"])]
    else:
        L.append("- 이 기간에 해당 품목 낙찰 기록이 없습니다.")
    return "\n".join(L) + "\n"
