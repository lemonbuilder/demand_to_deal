"""알림: 저장한 검색 조건에 맞는 '새 공고'를 하루 1~2회 정해진 시각에 모아 알림.

크롬 알림은 익스텐션이 서버의 /api/alerts 를 주기적으로 확인해 띄운다(기본).
이메일은 선택(설정 [alerts].email=true, 검색 조건별 email=1).
"""
from __future__ import annotations

import json
import logging
import smtplib
from datetime import datetime
from email.mime.text import MIMEText

from . import search as S
from .config import secret, settings
from .db import conn, tx

log = logging.getLogger("radar.alerts")


def run_alerts(search_ids: list[int] | None = None) -> dict:
    out = {}
    q = "SELECT * FROM searches WHERE alert=1"
    rows = conn().execute(q).fetchall()
    for srow in rows:
        if search_ids and srow["id"] not in search_ids:
            continue
        spec = json.loads(srow["spec"])
        # 조건 저장 이후 처음 보인 공고 중 아직 알리지 않은 것(문서 처리가 늦게 끝난 공고도 포함)
        since = srow["created"]
        done = {r["cid"] for r in conn().execute("SELECT cid FROM alerts WHERE search_id=?", (srow["id"],))}
        spec = dict(spec)
        spec["status"] = [x for x in spec.get("status", ["imminent", "open"]) if x != "closed"] or ["imminent", "open"]
        res = S.search(spec, run_judge=False)
        new = [r for r in res["results"] if (r["first_seen"] or "") > since and r["cid"] not in done
               and r["doc_status"] in ("done", "skipped")]
        # 새 공고만 Opus 판정
        S.judge(new, S.norm_spec(spec), res["spec_hash"], top_k=len(new))
        S._attach_judgments(new, res["spec_hash"])
        picked = [r for r in new if r.get("verdict") in ("적합", "부분적합")]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with tx() as c:
            for r in picked:
                c.execute("INSERT OR IGNORE INTO alerts(user_id, search_id, cid, verdict, reason) VALUES (?,?,?,?,?)",
                          (srow["user_id"], srow["id"], r["cid"], r.get("verdict") or "판정대기", r.get("reason") or ""))
            c.execute("UPDATE searches SET last_alert_at=? WHERE id=?", (now, srow["id"]))
        out[srow["id"]] = {"new": len(new), "alerted": len(picked)}
        if picked and srow["email"] and settings()["alerts"].get("email"):
            try:
                send_email(srow["name"], picked)
                with tx() as c:
                    c.executemany("UPDATE alerts SET emailed=1 WHERE search_id=? AND cid=?",
                                  [(srow["id"], r["cid"]) for r in picked])
            except Exception as e:
                log.warning("이메일 실패: %s", e)
                out[srow["id"]]["email_error"] = str(e)
    return out


def send_email(search_name: str, items: list[dict]):
    cfg = settings()["email"]
    pw = secret("g2b-radar-smtp", "SMTP_PASSWORD")
    if not (cfg.get("user") and cfg.get("to") and pw):
        raise RuntimeError("이메일 설정(user/to/키체인 g2b-radar-smtp) 없음")
    lines = [f"[g2b-radar] '{search_name}' 조건에 맞는 새 공고 {len(items)}건", ""]
    for r in items:
        dl = f"마감 {r['deadline_at'][:16]}" if r.get("deadline_at") else "마감 미상"
        budget = f"{r['budget']:,}원" if r.get("budget") else "예산 미상"
        lines += [f"■ {r['title']}", f"  {r['org']} · {budget} · {dl} · {r.get('verdict') or '판정대기'}",
                  f"  {r.get('reason') or ''}", f"  {r.get('url') or ''}", ""]
    msg = MIMEText("\n".join(lines), "plain", "utf-8")
    msg["Subject"] = f"[g2b-radar] {search_name}: 새 공고 {len(items)}건"
    msg["From"], msg["To"] = cfg["user"], cfg["to"]
    with smtplib.SMTP(cfg["smtp_host"], int(cfg["smtp_port"]), timeout=30) as s:
        s.starttls()
        s.login(cfg["user"], pw)
        s.send_message(msg)
