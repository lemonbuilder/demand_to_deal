"""핵심 규칙 시험(네트워크·LLM 없이). 실행: cd collector && RADAR_DATA=$(mktemp -d) ../.venv/bin/python -m unittest discover -s tests"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

os.environ.setdefault("RADAR_DATA", tempfile.mkdtemp())

from radar import search as S  # noqa: E402
from radar.db import fts_put, tx  # noqa: E402
from radar.sources import g2b_api, registry  # noqa: E402


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class DeadlineTest(unittest.TestCase):
    def test_categories(self):
        now = datetime.now()
        self.assertEqual(S.deadline_status(fmt(now - timedelta(hours=1)))[0], "closed")
        self.assertEqual(S.deadline_status(fmt(now + timedelta(days=2)), 7)[0], "imminent")
        self.assertEqual(S.deadline_status(fmt(now + timedelta(days=20)), 7)[0], "open")
        self.assertEqual(S.deadline_status(None)[0], "unknown")


class WindowTest(unittest.TestCase):
    def test_windows_cover_range_without_gap(self):
        a, b = datetime(2026, 1, 1), datetime(2026, 2, 13, 12, 0)
        ws = list(g2b_api._windows(a, b, 5))
        self.assertEqual(ws[0][0], "202601010000")
        self.assertEqual(ws[-1][1], "202602131200")
        for (s1, e1), (s2, e2) in zip(ws, ws[1:]):
            self.assertEqual(e1, s2)  # 이어지는 창 사이 빈틈 없음


class UpsertTest(unittest.TestCase):
    def item(self, no, ord_, title="시험 공고", clse="2099-01-01 10:00:00"):
        return {"bidNtceNo": no, "bidNtceOrd": ord_, "bidNtceNm": title, "ntceInsttNm": "기관", "dminsttNm": "수요",
                "bidNtceDt": "2026-11-01 10:00:00", "bidClseDt": clse, "asignBdgtAmt": "300000000",
                "ntceSpecDocUrl1": f"https://x/{no}/{ord_}/1", "ntceSpecFileNm1": "제안요청서.hwp"}

    def test_dedupe_and_supersede(self):
        n0 = g2b_api.normalize("g2b", "용역", self.item("R99BK00000001", "000"))
        self.assertTrue(g2b_api.upsert(n0, "api"))
        self.assertFalse(g2b_api.upsert(n0, "api2"))  # 같은 공고 재조회는 신규 아님
        n1 = g2b_api.normalize("g2b", "용역", self.item("R99BK00000001", "001", "시험 공고(정정)"))
        self.assertTrue(g2b_api.upsert(n1, "api"))
        with tx() as c:
            r = c.execute("SELECT superseded_by, seen_via, budget FROM notices WHERE cid='g2b:R99BK00000001-000'").fetchone()
        self.assertEqual(r["superseded_by"], "g2b:R99BK00000001-001")
        self.assertIn("api2", r["seen_via"])
        self.assertEqual(r["budget"], 300000000)

    def test_keyword_search_full_text_and_short_keyword(self):
        n = g2b_api.normalize("g2b", "용역", self.item("R99BK00000002", "000", "시설 유지관리 용역"))
        g2b_api.upsert(n, "api")
        with tx() as c:
            c.execute("UPDATE notices SET doc_status='extracted' WHERE cid=?", (n["cid"],))
            fts_put(c, n["cid"], n["title"], "과업 내용: 위성영상 기반 변화탐지 및 GIS DB 구축")
        res = S.search({"keywords": ["위성영상"], "judge": False, "understand": False})
        self.assertIn(n["cid"], [r["cid"] for r in res["results"]])   # 제목에 없어도 첨부 본문으로 찾음
        res2 = S.search({"keywords": ["GIS"], "judge": False, "understand": False})        # 3자 미만도 찾음
        self.assertIn(n["cid"], [r["cid"] for r in res2["results"]])
        res3 = S.search({"keywords": ["위성영상"], "exclude_keywords": ["유지관리"], "judge": False, "understand": False})
        self.assertNotIn(n["cid"], [r["cid"] for r in res3["results"]])


class FactFilterTest(unittest.TestCase):
    def test_unknown_facts_are_kept(self):
        s = S.norm_spec({"sme_only": True})
        self.assertTrue(S._fact_pass(None, s))                       # 요소 미확인은 남김(누락 방지)
        self.assertFalse(S._fact_pass({"sme_only": False}, s))
        self.assertTrue(S._fact_pass({"sme_only": None}, s))


class ObserveRegexTest(unittest.TestCase):
    def test_notice_number_pattern(self):
        nos = {m.group(1) for m in registry.NOTICE_NO_RE.finditer("공고번호 R26BK01829982-000 / R26BD00012345 기타 R2BK1")}
        self.assertEqual(nos, {"R26BK01829982", "R26BD00012345"})


if __name__ == "__main__":
    unittest.main()
