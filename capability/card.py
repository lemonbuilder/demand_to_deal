"""역량 카드(공급 기업 역량) 형식과 불러오기.

카드는 TOML 파일 하나 = 기업 하나. 사람이 직접 고치기 쉽게 단순한 구조로 둔다.
- 상태값(status)으로 '보유'와 '신청중·추진중'을 구분한다. 매칭에서 보유만 충족으로 본다.
- 모르는 값은 비워 둔다. 매칭은 빈 값을 '확인 필요'로 표시하고 추측하지 않는다.
"""
from __future__ import annotations

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 이하: pip install tomli
    import tomli as tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["보유", "신청중", "추진중", "만료", "확인필요"]
Size = Literal["소상공인", "소기업", "중소기업", "중견기업", "대기업", ""]


class Company(BaseModel):
    name: str
    name_en: str = ""
    founded: str = ""                       # YYYY-MM-DD
    hq_region: str = ""                     # 본점 소재지 시·도 (법인등기 기준) — 지역제한 판정에 사용
    hq_city: str = ""                       # 시·군·구
    size: Size = ""                         # 중소기업확인서 기준
    summary: str = ""


class Credential(BaseModel):
    """면허·업종 등록·인증·확인서 공통 형식."""
    name: str
    status: Status = "보유"
    issued: str = ""
    expires: str = ""
    aliases: list[str] = Field(default_factory=list)   # 공고에 다르게 적히는 이름(예: 'GR' ↔ '우수재활용제품')
    note: str = ""


class Patent(BaseModel):
    title: str
    number: str = ""
    status: str = "등록"                    # 등록·출원·회복신청중 등
    registered: str = ""                   # 등록일 YYYY-MM-DD (우수조달물품: 등록 7년 이내 특허)
    keywords: list[str] = Field(default_factory=list)


class TrackRecord(BaseModel):
    client: str
    client_type: str = ""                   # 중앙부처·공공기관·지자체·민간
    title: str
    year: str = ""
    category: Literal["물품", "용역", "공사", "연구", "기타", ""] = ""
    amount_krw: int | None = None
    keywords: list[str] = Field(default_factory=list)


class Capability(BaseModel):
    area: str
    keywords: list[str]
    level: Literal["직접수행", "협력수행", "R&D단계"] = "직접수행"
    evidence: str = ""


class Person(BaseModel):
    role: str
    expertise: list[str] = Field(default_factory=list)
    credentials: list[str] = Field(default_factory=list)   # 학위·자격증 — 요구 인력 판정에 사용


class Partner(BaseModel):
    name: str
    type: str = ""                          # 대학·연구기관·제조·디자인 등
    covers: list[str] = Field(default_factory=list)        # 이 파트너가 채워 줄 수 있는 요건·역량


class Production(BaseModel):
    direct_production: bool | None = None   # 직접생산확인 보유 여부, 모르면 비움
    mode: str = ""                          # 자체 생산·협력 공장(외주)·혼합
    note: str = ""


class Product(BaseModel):
    """제품 단위 정보 — 친환경 인증·혁신제품은 제품마다 따로 받는다."""
    name: str
    stage: Literal["양산", "시제품", "샘플", "개발중", ""] = ""
    material: str = ""
    recycled_content: str = ""             # 재활용 원료 함량(예: '굴패각 50%') — 모르면 비움
    certs: dict[str, str] = Field(default_factory=dict)   # 카탈로그 id → 상태 (예: gr = "추진중")
    targets: list[str] = Field(default_factory=list)      # 갭 분석 목표 (requirements.toml의 id)
    test_report: bool | None = None        # 공인 시험성적서 보유
    g2b_item_id: str = ""                  # 나라장터 물품식별번호
    note: str = ""


class RDProject(BaseModel):
    title: str
    agency: str = ""                       # 주관 부처·전담기관
    status: Literal["완료", "진행중", "계획", ""] = ""
    ended: str = ""                        # YYYY-MM-DD (완료 시)
    result: str = ""                       # 최종평가 결과(성공·보통 등)


class Preferences(BaseModel):
    focus_domains: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    min_budget_krw: int | None = None
    max_budget_krw: int | None = None


class CapabilityCard(BaseModel):
    company: Company
    licenses: list[Credential] = Field(default_factory=list)
    certifications: list[Credential] = Field(default_factory=list)
    patents: list[Patent] = Field(default_factory=list)
    track_records: list[TrackRecord] = Field(default_factory=list)
    capabilities: list[Capability] = Field(default_factory=list)
    recognitions: list[str] = Field(default_factory=list)
    people: list[Person] = Field(default_factory=list)
    partners: list[Partner] = Field(default_factory=list)
    production: Production = Field(default_factory=Production)
    preferences: Preferences = Field(default_factory=Preferences)
    products: list[Product] = Field(default_factory=list)
    rd_projects: list[RDProject] = Field(default_factory=list)
    g2b_registered: bool | None = None     # 나라장터 입찰참가자격 등록
    targets: list[str] = Field(default_factory=list)   # 회사 단위 갭 분석 목표
    synonyms: dict[str, list[str]] = Field(default_factory=dict)   # 키워드 동의어(공고 표현 ↔ 우리 표현)

    # ---- 매칭에서 쓰는 모음 ----
    def credentials(self) -> list[Credential]:
        return self.licenses + self.certifications

    def all_keywords(self) -> set[str]:
        ks: set[str] = set()
        for c in self.capabilities:
            ks.update(c.keywords)
        for t in self.track_records:
            ks.update(t.keywords)
        for p in self.patents:
            ks.update(p.keywords)
        ks.update(self.preferences.focus_domains)
        for k, alts in self.synonyms.items():
            if k in ks:
                ks.update(alts)
        return {k for k in ks if k}


def load_card(path: str | Path) -> CapabilityCard:
    with open(path, "rb") as f:
        return CapabilityCard.model_validate(tomllib.load(f))
