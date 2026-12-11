"""명령줄 사용.

  # 저장해 둔 공고 JSON(facts 또는 /api/notice 응답 전체)으로
  python -m capability --card capability/cards/greenoceans.toml --notice capability/examples/notices/a.json

  # 팀 서버의 공고를 바로 불러와서 (교내망 또는 VPN 필요)
  RADAR_SERVER=http://<서버주소>:8765 RADAR_TOKEN=<개인 토큰> \
  python -m capability --card capability/cards/greenoceans.toml --cid R26BK01234567-000

  --json 을 붙이면 보고서 대신 판정 결과 JSON 출력(스킬·다른 프로그램 연결용)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

from .card import load_card
from .match import match, render_markdown


def fetch_notice(cid: str, server: str, token: str) -> dict:
    req = urllib.request.Request(f"{server.rstrip('/')}/api/notice/{cid}",
                                 headers={"X-Radar-Token": token} if token else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def split_notice(d: dict) -> tuple[dict, str, str]:
    """/api/notice 응답 전체든 facts만 저장한 파일이든 받는다."""
    if "facts" in d:
        if not d["facts"]:
            sys.exit("이 공고는 아직 요소 추출(facts)이 안 됐습니다. Radar에서 검색에 걸리게 하거나 정밀 검색을 먼저 실행하세요.")
        return d["facts"], d.get("cid", ""), d.get("title", "")
    return d, d.get("cid", ""), d.get("title", "")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="capability", description="공고 × 역량 카드 참여 판단")
    ap.add_argument("--card", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--notice", help="공고 JSON 파일")
    g.add_argument("--cid", help="팀 서버 공고 ID(공고번호-차수)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    card = load_card(a.card)
    if a.notice:
        with open(a.notice, encoding="utf-8") as f:
            raw = json.load(f)
    else:
        raw = fetch_notice(a.cid, os.environ.get("RADAR_SERVER", "http://127.0.0.1:8765"), os.environ.get("RADAR_TOKEN", ""))
    facts, cid, title = split_notice(raw)
    rep = match(facts, card, cid=cid or (a.cid or ""), title=title)
    text = json.dumps(rep.to_dict(), ensure_ascii=False, indent=2) if a.json else render_markdown(rep, facts, card)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
