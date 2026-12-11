"""공공시장 리포트 요약본(--brief): A4 3쪽 이내 HTML, 체계적·간결한 개조식.

쪽 구성
  1쪽 한눈에: 핵심 지표 4개, 시사점, 월별 추이
  2쪽 구매 구조: 계약방법 비중, 수의계약 금액대, 많이 산 기관
  3쪽 경쟁과 전략 근거: 입찰 경쟁 강도, 자주 낙찰·계약한 업체, 제안 금액·입찰가 근거, 데이터 유의점
색상은 report_style.toml 의 무채색 + 녹색 3색만 쓴다. 인쇄(브라우저 PDF 저장) 기준 A4.
"""
from __future__ import annotations

import html
import tomllib
from pathlib import Path

from .collect import config
from .report import BANDS, won

HERE = Path(__file__).parent


def style() -> dict:
    with open(HERE / "report_style.toml", "rb") as f:
        return tomllib.load(f)["brief"]


e = lambda s: html.escape(str(s))


def _bars(items: list[tuple[str, float]], C: dict, w: int = 640, h: int = 150, fmt=won) -> str:
    """세로 막대(월별 추이). 최댓값만 녹색01, 나머지 녹색02."""
    if not items:
        return ""
    mx = max(v for _, v in items) or 1
    n = len(items)
    bw = w / n
    out = [f'<svg viewBox="0 0 {w} {h + 34}" width="100%" role="img">']
    for i, (lbl, v) in enumerate(items):
        bh = v / mx * h
        x = i * bw + bw * 0.18
        col = C["green1"] if v == mx else C["green2"]
        out.append(f'<rect x="{x:.1f}" y="{h - bh:.1f}" width="{bw * 0.64:.1f}" height="{bh:.1f}" fill="{col}"/>')
        out.append(f'<text x="{x + bw * 0.32:.1f}" y="{h + 14}" font-size="10" text-anchor="middle" fill="{C["gray"]}">{e(lbl[2:] if len(lbl) == 7 else lbl)}</text>')
        if v == mx:
            out.append(f'<text x="{x + bw * 0.32:.1f}" y="{max(h - bh - 4, 10):.1f}" font-size="10" text-anchor="middle" fill="{C["green3"]}" font-weight="700">{e(fmt(v))}</text>')
    out.append(f'<line x1="0" y1="{h}" x2="{w}" y2="{h}" stroke="{C["line"]}"/></svg>')
    return "".join(out)


def _hbars(items: list[tuple[str, float, str]], C: dict) -> str:
    """가로 막대 + 값(비중·건수). items: (이름, 비율 0~1, 표시값)"""
    rows = []
    for i, (lbl, r, txt) in enumerate(items):
        col = C["green1"] if i == 0 else C["green2"]
        rows.append(f'<div class="hb"><span class="hl">{e(lbl)}</span><span class="ht"><i style="width:{max(r, 0.01) * 100:.1f}%;background:{col}"></i></span><span class="hv">{e(txt)}</span></div>')
    return "".join(rows)


def _table(head: list[str], rows: list[list[str]], num_cols: tuple = ()) -> str:
    th = "".join(f"<th{' class=n' if i in num_cols else ''}>{e(h)}</th>" for i, h in enumerate(head))
    tr = "".join("<tr>" + "".join(f"<td{' class=n' if i in num_cols else ''}>{e(c)}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>"


def insights(a: dict) -> list[str]:
    """시사점 3줄(개조식, 어미·마침표 없음)."""
    L = []
    n = max(a["contracts"], 1)
    sm = a["by_method"].get("수의계약")
    if sm:
        L.append(f"수의계약 비중 {sm[0] / n * 100:.0f}%, 1건 가운데 값 {won(a['sole']['median'])} → 제안 금액은 "
                 f"{won(a['sole']['p25'])}~{won(a['sole']['p75'])} 구간이 일반적")
    if a["buyers"]:
        top = a["buyers"][:3]
        share = sum(s for _, (_, s) in top) / max(a["total"], 1) * 100
        L.append(f"상위 3개 기관이 금액의 {share:.0f}% 차지({', '.join(b for b, _ in top)}) → 우선 공략 대상")
    ad = a["awards"]
    if ad["count"]:
        L.append(f"입찰 평균 {ad['bidders_avg']:.1f}곳 참가, 낙찰률 가운데 값 {ad['rate_median']:.1f}% → 입찰가는 "
                 f"예정가격의 {ad['rate_p25']:.1f}~{ad['rate_p75']:.1f}% 범위 검토")
    elif a["contracts"]:
        L.append("이 기간 해당 품목 입찰 기록 없음 → 수의계약 중심 시장")
    return L[:3]


CSS = """
@page { size: A4; margin: 14mm 14mm 14mm 14mm; }
* { box-sizing: border-box; }
body { font-family: "Pretendard", "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; color: {ink};
  font-size: 10.5pt; line-height: 1.5; margin: 0; }
.page { page-break-after: always; break-after: page; }
.page:last-child { page-break-after: auto; break-after: auto; }
.band { background: {green3}; color: #fff; padding: 10px 14px; border-radius: 4px; }
.band h1 { margin: 0; font-size: 17pt; letter-spacing: -.01em; } .band .m { font-size: 9pt; opacity: .85; margin-top: 2px; }
h2 { font-size: 12.5pt; color: {green3}; margin: 16px 0 8px; padding-bottom: 4px; border-bottom: 2px solid {green2}; }
h2 small { font-size: 9pt; color: {gray}; font-weight: 400; margin-left: 6px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 12px; }
.kpi { border: 1px solid {line}; border-top: 3px solid {green2}; border-radius: 4px; padding: 8px 10px; }
.kpi b { display: block; font-size: 15pt; color: {green3}; } .kpi span { font-size: 8.5pt; color: {gray}; }
.kpi.hi { border-top-color: {green1}; }
ul.ins { margin: 6px 0 0; padding-left: 16px; } ul.ins li { margin: 3px 0; }
table { width: 100%; border-collapse: collapse; font-size: 9.5pt; margin-top: 4px; }
th { background: {fill}; color: {green3}; text-align: left; font-weight: 700; padding: 5px 7px; border-bottom: 1px solid {green2}; }
td { padding: 4px 7px; border-bottom: 1px solid {line}; } .n { text-align: right; white-space: nowrap; }
.hb { display: grid; grid-template-columns: 120px 1fr 110px; align-items: center; gap: 8px; margin: 4px 0; font-size: 9.5pt; }
.ht { background: {fill}; height: 12px; border-radius: 2px; overflow: hidden; } .ht i { display: block; height: 100%; }
.hv { text-align: right; color: {gray}; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.note { font-size: 8.5pt; color: {gray}; margin-top: 6px; }
.box { background: {fill}; border-left: 3px solid {green2}; padding: 8px 12px; border-radius: 2px; margin-top: 6px; }
.box dt { font-weight: 700; color: {green3}; margin-top: 4px; } .box dd { margin: 0 0 2px; }
.warn { color: {green3}; font-weight: 700; }
"""


def render_brief(a: dict, sample: bool = False) -> str:
    S = style()
    C = S["colors"]
    top = int(S.get("top_n", 5))
    css = CSS
    for k, v in C.items():
        css = css.replace("{" + k + "}", v)
    seg = config()["segments"][a["segment"]]
    (cg, cn), (ag, an) = a["coverage"]["contracts"], a["coverage"]["awards"]
    n = max(a["contracts"], 1)
    sm = a["by_method"].get("수의계약", [0, 0])
    ad = a["awards"]
    meta = (f"{a['start']} ~ {a['end']} · {a['kind'] or '물품+용역'} · 수집 계약 {cg}/{cn}칸, 낙찰 {ag}/{an}칸(7일 단위)"
            + (" · 가상 샘플 데이터(실제 아님)" if sample else ""))
    kpis = [("계약 건수", f"{a['contracts']:,}건", False), ("계약 총액", won(a["total"]), True),
            ("수의계약 비중", f"{sm[0] / n * 100:.0f}%", False),
            ("낙찰률 가운데 값", f"{ad['rate_median']:.1f}%" if ad["count"] else "-", False)]
    months = a["monthly"][-int(S.get("months_max", 12)):]

    p1 = [f'<section class="page"><div class="band"><h1>공공시장 리포트 · {e(a["segment"])}</h1><div class="m">{e(meta)}</div></div>',
          '<div class="kpis">' + "".join(f'<div class="kpi{" hi" if hi else ""}"><b>{e(v)}</b><span>{e(k)}</span></div>' for k, v, hi in kpis) + "</div>",
          "<h2>핵심 시사점</h2><ul class=ins>" + "".join(f"<li>{e(s)}</li>" for s in insights(a)) + "</ul>",
          f"<h2>월별 계약 금액<small>최근 {len(months)}개월 · 녹색01은 최댓값</small></h2>",
          _bars([(m, s) for m, (_, s) in months], C),
          "<div class=note>품목 기준: 계약명에 " + e(", ".join(seg["include"])) + " 포함"
          + (" · <span class=warn>수집이 덜 되어 실제보다 작을 수 있음</span>" if cg < cn else "") + "</div></section>"]

    methods = list(a["by_method"].items())[:5]
    so = a["sole"]
    band_tot = max(sum(c for _, c in so["bands"]), 1)
    p2 = ['<section class="page"><h2>사는 방식<small>계약방법별 건수 비중</small></h2>',
          _hbars([(m, c / n, f"{c:,}건 · {won(s)}") for m, (c, s) in methods], C),
          f"<h2>수의계약 금액대<small>{so['count']:,}건 · 가운데 값 {e(won(so['median']))}</small></h2>",
          _hbars([(lbl, c / band_tot, f"{c:,}건") for lbl, c in so["bands"]], C),
          "<div class=note>2천만 원 이하 누구나 · 2천만~5천만 원 여성기업 등 단독 견적 · 5천만~1억 원 소기업·여성기업 등 견적 경쟁(추정가격 = 계약금액 ÷ 1.1 근사)</div>",
          f"<h2>많이 산 기관<small>금액 상위 {top}</small></h2>",
          _table(["기관", "건수", "금액", "비중"], [[b, f"{c:,}", won(s), f"{s / max(a['total'], 1) * 100:.0f}%"] for b, (c, s) in a["buyers"][:top]], (1, 2, 3)),
          "</section>"]

    p3 = ['<section class="page"><h2>입찰 경쟁 강도</h2>']
    if ad["count"]:
        p3.append('<div class="kpis">' + "".join(f'<div class="kpi"><b>{e(v)}</b><span>{e(k)}</span></div>' for k, v in [
            ("입찰 건수", f"{ad['count']:,}건"), ("평균 참가업체", f"{ad['bidders_avg']:.1f}곳"),
            ("낙찰률 가운데 값", f"{ad['rate_median']:.1f}%"), ("낙찰률 중간 50%", f"{ad['rate_p25']:.1f}~{ad['rate_p75']:.1f}%")]) + "</div>")
    else:
        p3.append("<div class=note>이 기간 해당 품목 입찰 기록 없음</div>")
    p3.append('<div class="two"><div>' + f"<h2>자주 낙찰받은 업체<small>상위 {top}</small></h2>"
              + _table(["업체", "낙찰"], [[w, f"{c:,}"] for w, c in ad["winners"][:top]], (1,))
              + "</div><div>" + f"<h2>자주 계약한 업체<small>상위 {top}</small></h2>"
              + _table(["업체", "계약"], [[v, f"{c:,}"] for v, c in a["vendors"][:top]], (1,)) + "</div></div>")
    p3.append("<h2>제안·입찰 근거</h2><dl class=box>"
              + f"<dt>제안 금액</dt><dd>수의계약 1건 가운데 값 {e(won(so['median']))}, 중간 50% {e(won(so['p25']))}~{e(won(so['p75']))}</dd>"
              + (f"<dt>입찰가</dt><dd>낙찰률 가운데 값 {ad['rate_median']:.1f}%, 중간 50% {ad['rate_p25']:.1f}~{ad['rate_p75']:.1f}%</dd>" if ad["count"] else "")
              + (f"<dt>공략 기관</dt><dd>{e(', '.join(b for b, _ in a['buyers'][:3]))}</dd>" if a["buyers"] else "")
              + "</dl>")
    p3.append("<h2>데이터 유의점</h2><ul class=ins>"
              "<li>품목은 계약명 키워드로 선별, 일부 누락·혼입 가능</li>"
              "<li>금액대는 부가세 포함 계약금액 ÷ 1.1 근사값</li>"
              "<li>출처: 조달청 나라장터 계약정보·낙찰정보(공공데이터포털)</li></ul></section>")

    return ("<!doctype html><html lang=ko><head><meta charset=utf-8><title>공공시장 리포트 · " + e(a["segment"]) + "</title><style>"
            + css + "</style></head><body>" + "".join(p1) + "".join(p2) + "".join(p3) + "</body></html>")
