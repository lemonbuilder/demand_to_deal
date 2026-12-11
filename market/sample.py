"""가상 샘플 데이터 — 인증키 없이 리포트 모양과 계산을 시험하기 위한 것. 실제 시장 숫자가 아님."""
from __future__ import annotations

import random
from datetime import date, timedelta

from .collect import db, method_group, save

AGENCIES = ["가상해양청", "가상수산공단", "가상시청", "가상교육청", "가상환경공단", "가상공원관리소"]
VENDORS = ["가상기획", "가상디자인", "가상산업", "가상조경", "가상교구", "가상인쇄"]
ITEMS = ["2027년 다이어리 제작", "기관 홍보물품(수첩) 구매", "기념품 제작", "공원 벤치 구매", "플랜터 설치",
         "로비 타일 교체", "해양환경 교육 체험키트 구매", "교보재 제작", "사무용품 구매", "청사 청소용역"]
METHODS = ["수의계약(소액)", "수의계약", "제한경쟁", "일반경쟁", "협상에 의한 계약"]


def build(path, start: date, days: int = 365, seed: int = 7) -> None:
    rnd = random.Random(seed)
    c = db(path)
    con, aw = [], []
    for i in range(days * 3):
        d = start + timedelta(days=rnd.randrange(days))
        item = rnd.choice(ITEMS)
        m = rnd.choices(METHODS, weights=[4, 2, 2, 1, 1])[0]
        amt = int(rnd.lognormvariate(17.2, 0.8)) // 10000 * 10000
        con.append({"id": f"S-C{i}", "kind": "물품", "name": item, "date": d.isoformat(), "method": m,
                    "method_group": method_group(m), "amount": amt, "agency": rnd.choice(AGENCIES),
                    "demand": rnd.choice(AGENCIES), "vendor": rnd.choice(VENDORS), "raw": "{}"})
        if "경쟁" in m:
            aw.append({"id": f"S-A{i}", "kind": "물품", "name": item, "date": d.isoformat(),
                       "bidders": rnd.randint(2, 30), "winner": rnd.choice(VENDORS), "amount": amt,
                       "rate": round(rnd.uniform(84, 99), 2), "demand": rnd.choice(AGENCIES), "raw": "{}"})
    save(c, "contracts", con)
    save(c, "awards", aw)
    s = start
    while s < start + timedelta(days=days):
        for ds in ("contracts", "awards"):
            c.execute("insert or replace into windows values(?,?,?,?,?,?)",
                      (ds, "물품", s.isoformat(), (s + timedelta(days=7)).isoformat(), 0, "sample"))
        s += timedelta(days=7)
    c.commit()
