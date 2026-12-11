"""특허정보 검색 보조 DB(patent_aux.db) 만들기 — 이미 받아 둔 자료만 사용, API 호출 없음

- lpat: 기존 KIPRIS 수집 특허(XML)의 명칭·요약·IPC → 공고의 분야(IPC) 추정과 핵심어 확인에만 사용(결과 목록에는 쓰지 않음)
- corp: KIPRIS 출원인 법인 자료(공개, 무료) → 출원인명으로 사업자번호·법인번호 연결

사용: python -m radar.patent_aux --xml <폴더> [--xml <폴더> ...] --corp CORP_APPLICANT.txt --out data/patent_aux.db
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3

_CORP_WORDS = re.compile(r"\(주\)|㈜|\(유\)|\(사\)|\(재\)|주식회사|유한회사|유한책임회사|합자회사|합명회사|재단법인|사단법인|\s+|[·.,\-]")


def norm(name: str) -> str:
    """출원인명 정규화(법인 형태 표기·공백 제거, 영문 약칭 통일)"""
    a = _CORP_WORDS.sub("", str(name or ""))
    a = re.sub(r"산학협력단|산학협력재단", "", a)
    return a.replace("엘지", "LG").replace("에스케이", "SK").upper()


def kind(name: str) -> str:
    """출원인 유형(이름 규칙 기반 근사치)"""
    n = name or ""
    if re.search(r"대학교|대학|산학협력", n):
        return "대학"
    if re.search(r"연구원|연구소|공사|공단|진흥원|재단|센터|국립|한국.*원$", n):
        return "공공·연구기관"
    if re.search(r"\(주\)|㈜|주식회사|유한회사|회사|코퍼레이션|컴퍼니", n):
        return "기업"
    if re.fullmatch(r"[A-Za-z0-9 ,.&()\-]+", n.strip()):
        return "외국"
    if re.fullmatch(r"[가-힣]{2,4}", n.strip()):
        return "개인"
    return "기타"


def bigrams(text: str) -> str:
    """한글은 두 글자씩 겹쳐 자른 토큰, 영문·숫자는 단어 그대로(2글자 한글 용어도 전문 검색되게)"""
    out = []
    for w in re.findall(r"[가-힣]+|[A-Za-z0-9]+", text or ""):
        if re.match(r"[가-힣]", w):
            out.extend(w[i:i + 2] for i in range(max(1, len(w) - 1)))
        else:
            out.append(w.lower())
    return " ".join(out)


def match_expr(term: str) -> str:
    """용어 → FTS 구문(두 글자 토큰들의 연속 구문)"""
    b = bigrams(term)
    return f'"{b}"' if b else ""


JOSA = ("에서는", "으로는", "에서의", "으로의", "에게서", "이라는", "이며", "에서", "으로", "에게", "부터", "까지", "이나",
        "하는", "하여", "되는", "된다", "한다", "에는", "와의", "과의", "들을", "들의", "들이", "을", "를", "이", "가", "은",
        "는", "의", "에", "로", "와", "과", "도", "만", "및", "등", "한", "된", "들")


def words(text: str) -> list[str]:
    """한글 단어(조사 떼고 2~10자)·영문 단어(3자 이상, 대문자)"""
    out = []
    for w in re.findall(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9\-]{2,}", text or ""):
        if re.match(r"[가-힣]", w):
            for j in JOSA:
                if w.endswith(j) and len(w) - len(j) >= 2:
                    w = w[: -len(j)]
                    break
            if len(w) > 10:
                continue
        else:
            w = w.upper()
        out.append(w)
    return out


def _tag(it: str, t: str) -> str:
    m = re.search(rf"<{t}>(.*?)</{t}>", it, re.S)
    return m.group(1).strip() if m else ""


def build(xml_dirs: list[str], corp_path: str, out: str) -> dict:
    if os.path.exists(out):
        os.remove(out)
    c = sqlite3.connect(out)
    c.executescript("""
    CREATE VIRTUAL TABLE lpat USING fts5(appno UNINDEXED, ipc UNINDEXED, title UNINDEXED, bg, tokenize='unicode61');
    CREATE TABLE corp (norm TEXT, name TEXT, corpno TEXT, biz TEXT);
    CREATE TABLE pvocab (term TEXT PRIMARY KEY, df INTEGER);
    """)
    from collections import Counter
    vocab = Counter()
    seen = set()
    for d in xml_dirs:
        for f in sorted(os.listdir(d)):
            if not f.endswith(".xml"):
                continue
            s = open(os.path.join(d, f), encoding="utf-8", errors="ignore").read()
            for it in re.findall(r"<item>(.*?)</item>", s, re.S):
                no = _tag(it, "applicationNumber")
                if not no or no in seen:
                    continue
                seen.add(no)
                title = _tag(it, "inventionTitle")
                vocab.update(set(words(title + " " + _tag(it, "astrtCont"))))
                c.execute("INSERT INTO lpat VALUES (?,?,?,?)",
                          (no, _tag(it, "ipcNumber"), title, bigrams(title + " " + _tag(it, "astrtCont")[:500])))
    c.executemany("INSERT INTO pvocab VALUES (?,?)", [(t, n) for t, n in vocab.items() if n >= 3])
    n_corp = 0
    with open(corp_path, encoding="utf-8", errors="ignore") as fh:
        next(fh)
        for line in fh:
            p = line.rstrip("\n").split("¶")
            if len(p) < 5 or not p[1].strip():
                continue
            c.execute("INSERT INTO corp VALUES (?,?,?,?)", (norm(p[1]), p[1].strip(), p[3].strip(), p[4].strip()))
            n_corp += 1
    c.execute("CREATE INDEX ix_corp_norm ON corp(norm)")
    c.commit()
    c.execute("VACUUM")
    c.close()
    return {"patents": len(seen), "corps": n_corp, "mb": round(os.path.getsize(out) / 2**20, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", action="append", required=True)
    ap.add_argument("--corp", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print(build(a.xml, a.corp, a.out))
