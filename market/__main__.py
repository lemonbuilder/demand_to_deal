"""공공시장 리포트 명령.

  # 1) 실제 키로 응답 필드 확인 (처음 한 번)
  python -m market probe --dataset contracts --kind 물품

  # 2) 기간 모으기 — 7일씩 나눠 받고, 끊겨도 다시 실행하면 이어 받음
  python -m market collect --start 2025-12-01 --end 2026-12-01 --kinds 물품 용역

  # 3) 매일 최근분만 추가 (서버에서 하루 한 번)
  python -m market daily --days 3

  # 4) 리포트
  python -m market report --segment "다이어리·기념품" --start 2025-12-01 --end 2026-12-01 --out report.md

  # 키 없이 모양만 보기 (가상 샘플)
  python -m market sample --out sample_report.md

  # 요약본(A4 3쪽 이내, 녹색 계열 HTML) — 브라우저에서 열어 PDF로 저장
  python -m market report --segment "다이어리·기념품" --start 2025-12-01 --end 2026-12-01 --brief --out brief.html
"""
from __future__ import annotations

import argparse
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import collect as C
from .report import analyze, render


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m market")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("--dataset", default="contracts", choices=["contracts", "awards"]); p.add_argument("--kind", default="물품")
    p = sub.add_parser("collect"); p.add_argument("--start", required=True); p.add_argument("--end", required=True)
    p.add_argument("--kinds", nargs="+", default=["물품", "용역"]); p.add_argument("--datasets", nargs="+", default=["contracts", "awards"])
    p = sub.add_parser("daily"); p.add_argument("--days", type=int, default=3); p.add_argument("--kinds", nargs="+", default=["물품", "용역"])
    p = sub.add_parser("report"); p.add_argument("--segment", required=True); p.add_argument("--start", required=True)
    p.add_argument("--end", required=True); p.add_argument("--kind"); p.add_argument("--out")
    p.add_argument("--brief", action="store_true", help="A4 3쪽 이내 요약본(HTML, 녹색 계열). 브라우저에서 PDF로 저장")
    p = sub.add_parser("status")
    p = sub.add_parser("sample"); p.add_argument("--segment", default="다이어리·기념품"); p.add_argument("--out")
    p.add_argument("--brief", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "probe":
        C.probe(a.dataset, a.kind)
    elif a.cmd == "collect":
        s, e = datetime.fromisoformat(a.start), datetime.fromisoformat(a.end)
        for ds in a.datasets:
            print(ds, C.collect(ds, a.kinds, s, e))
    elif a.cmd == "daily":
        # 최근 며칠은 계약 등록이 늦게 들어오기도 해서, 이미 받은 칸도 다시 받음
        e = datetime.combine(date.today(), datetime.min.time())
        s = e - timedelta(days=a.days)
        c = C.db()
        c.execute("delete from windows where start >= ?", (s.strftime("%Y-%m-%d"),))
        c.commit()
        for ds in ("contracts", "awards"):
            print(ds, C.collect(ds, a.kinds, s, e, conn=c))
    elif a.cmd == "status":
        c = C.db()
        for ds, kind, n, lo, hi, rows in c.execute(
                "select dataset, kind, count(*), min(start), max(end), sum(rows) from windows group by dataset, kind"):
            print(f"{ds} {kind}: {n}칸 {lo}~{hi}, {rows or 0}건")
    elif a.cmd == "report":
        an = analyze(C.db(), a.segment, a.start, a.end, a.kind)
        if a.brief:
            from .brief import render_brief
            text = render_brief(an)
        else:
            text = render(an)
        Path(a.out).write_text(text, encoding="utf-8") if a.out else print(text)
    elif a.cmd == "sample":
        from .sample import build
        path = Path(tempfile.mkdtemp()) / "sample.db"
        start = date(2025, 12, 1)
        build(path, start)
        an = analyze(C.db(path), a.segment, start.isoformat(), (start + timedelta(days=365)).isoformat())
        if a.brief:
            from .brief import render_brief
            text = render_brief(an, sample=True)
        else:
            text = render(an, sample=True)
        Path(a.out).write_text(text, encoding="utf-8") if a.out else print(text)


if __name__ == "__main__":
    main()
