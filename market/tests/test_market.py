from datetime import date, datetime, timedelta

import market.collect as C
from market.report import analyze, band, headline, render
from market.sample import build


def test_one_year_splits_into_7_day_windows():
    w = list(C.windows(datetime(2025, 12, 1), datetime(2026, 12, 1), 7))
    assert len(w) == 53 and all((e - s).days <= 7 for s, e in w)
    assert w[0][0] == datetime(2025, 12, 1) and w[-1][1] == datetime(2026, 12, 1)


def test_collect_resumes_after_interruption(tmp_path, monkeypatch):
    calls, broke = [], []

    def fake_fetch(dataset, kind, s, e, cfg):
        calls.append(s)
        if len(calls) == 5 and not broke:        # 첫 실행의 5번째 칸에서 한 번 끊김
            broke.append(1)
            raise RuntimeError("네트워크 끊김")
        return [{"untyCntrctNo": f"{kind}{s:%Y%m%d}", "cntrctNm": "다이어리 제작", "cntrctCnclsDate": f"{s:%Y-%m-%d}",
                 "cntrctCnclsMthdNm": "수의계약", "totCntrctAmt": "33000000",
                 "dminsttList": "[1^B552^가상해양청^…]", "corpList": "[1^123^가상기획^대표]"}]

    monkeypatch.setattr(C, "fetch_window", fake_fetch)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    c = C.db(tmp_path / "m.db")
    s, e = datetime(2026, 1, 1), datetime(2026, 3, 1)        # 2개월 = 9칸
    try:
        C.collect("contracts", ["물품"], s, e, conn=c, log=lambda *_: None)
    except RuntimeError:
        pass
    assert c.execute("select count(*) from windows").fetchone()[0] == 4
    calls.clear()
    stat = C.collect("contracts", ["물품"], s, e, conn=c, log=lambda *_: None)   # 다시 실행 → 이어 받기
    assert stat["skipped"] == 4 and stat["windows"] == 5 and len(calls) == 5
    row = c.execute("select demand, vendor, method_group, amount from contracts limit 1").fetchone()
    assert row == ("가상해양청", "가상기획", "수의계약", 33000000)


def test_unpack_and_method_group():
    assert C.unpack_names("[1^B552^가상해양청^x][2^B553^가상시청^y]") == ["가상해양청", "가상시청"]
    assert C.method_group("수의계약(소액)") == "수의계약"
    assert C.method_group("제한경쟁") == "제한경쟁"


def test_bands_use_estimated_price():
    assert band(22_000_000) == "2천만 원 이하"      # VAT 포함 2,200만 → 추정가격 2,000만
    assert band(55_000_000) == "2천만~5천만 원"
    assert band(110_000_001) == "1억 원 초과"


def test_sample_report(tmp_path):
    p = tmp_path / "s.db"
    build(p, date(2025, 12, 1))
    a = analyze(C.db(p), "다이어리·기념품", "2025-12-01", "2026-12-01")
    assert a["contracts"] > 0 and a["sole"]["count"] > 0 and a["awards"]["count"] > 0
    assert a["coverage"]["contracts"] == (53, 53)
    text = render(a, sample=True)
    assert "가상 샘플" in text and "수의계약 금액 분포" in text
    assert any("수의계약" in s for s in headline(a))


def test_partial_coverage_is_flagged(tmp_path):
    p = tmp_path / "s.db"
    build(p, date(2025, 12, 1), days=28)
    a = analyze(C.db(p), "다이어리·기념품", "2025-12-01", "2026-12-01")
    assert "덜 모였음" in render(a)
