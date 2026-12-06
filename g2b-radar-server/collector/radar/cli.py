"""명령어: python -m radar <collect|process|search|alerts|reconcile|serve|status|adduser>"""
from __future__ import annotations

import argparse
import json
import secrets
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="radar")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("collect"); p.add_argument("--days", type=float)
    p = sub.add_parser("process"); p.add_argument("--limit", type=int); p.add_argument("--workers", type=int)
    p = sub.add_parser("search"); p.add_argument("spec", help="JSON 검색 조건"); p.add_argument("--no-judge", action="store_true")
    sub.add_parser("alerts")
    sub.add_parser("reconcile")
    sub.add_parser("status")
    p = sub.add_parser("serve"); p.add_argument("--host"); p.add_argument("--port", type=int)
    p = sub.add_parser("adduser", help="팀원 토큰·웹훅 서명 시크릿 발급"); p.add_argument("name"); p.add_argument("--email", default="")
    p = sub.add_parser("secret", help="기존 사용자의 웹훅 서명 시크릿 (재)발급(이전 시크릿은 무효)"); p.add_argument("name")
    a = ap.parse_args(argv)

    if a.cmd == "collect":
        from datetime import datetime, timedelta
        from . import scheduler
        if a.days:
            from .db import log_run
            from .sources import registry
            now = datetime.now()
            rep = registry.collect_all(now - timedelta(days=a.days), now)
            log_run("collect", now.strftime("%Y-%m-%d %H:%M:%S"), True, json.dumps(rep, ensure_ascii=False))
        else:
            rep = scheduler.do_collect()
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    elif a.cmd == "process":
        from . import process
        print(process.run_pending(limit=a.limit, workers=a.workers))
    elif a.cmd == "search":
        from . import search
        res = search.search(json.loads(a.spec), run_judge=not a.no_judge)
        for r in res["results"][:50]:
            print(f"{r.get('verdict') or '-':5} {r['rank_score']:.3f} {r['deadline_status']:8} {r['cid']:28} {r['title'][:60]}")
            if r.get("reason"):
                print("      ", r["reason"])
        print(f"총 {res['count']}건 (조건 통과 기본 후보 {res['base_count']}건)")
    elif a.cmd == "alerts":
        from . import scheduler
        print(scheduler.do_alerts())
    elif a.cmd == "reconcile":
        from . import scheduler
        print(json.dumps(scheduler.do_reconcile(), ensure_ascii=False, indent=1))
    elif a.cmd == "status":
        from .db import conn
        for r in conn().execute("SELECT doc_status, count(*) n FROM notices GROUP BY 1"):
            print(r["doc_status"], r["n"])
    elif a.cmd == "serve":
        import uvicorn
        from .config import settings
        cfg = settings()["server"]
        uvicorn.run("radar.server:app", host=a.host or cfg["host"], port=a.port or int(cfg["port"]), log_level="warning")
    elif a.cmd == "adduser":
        from .db import tx
        from .webhook import ensure_schema
        ensure_schema()
        tok, sec = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
        with tx() as c:
            c.execute("INSERT INTO users(name, email, token, secret) VALUES (?,?,?,?)", (a.name, a.email, tok, sec))
        print(f"사용자 {a.name}\n  토큰: {tok}\n  서명 시크릿: {sec}\n  (둘 다 익스텐션 설정 화면에 입력)")
    elif a.cmd == "secret":
        from .db import tx
        from .webhook import ensure_schema
        ensure_schema()
        sec = secrets.token_urlsafe(32)
        with tx() as c:
            n = c.execute("UPDATE users SET secret=? WHERE name=?", (sec, a.name)).rowcount
        print(f"사용자 {a.name} 서명 시크릿: {sec}" if n else f"사용자 {a.name} 없음")


if __name__ == "__main__":
    sys.exit(main())
