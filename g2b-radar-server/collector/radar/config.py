"""설정·경로·비밀값"""
from __future__ import annotations

import os
import subprocess
import tomllib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("RADAR_DATA", ROOT / "data"))
DOCS = DATA / "docs"
DB_PATH = DATA / "radar.db"
LOG_DIR = DATA / "logs"
for _p in (DATA, DOCS, LOG_DIR):
    _p.mkdir(parents=True, exist_ok=True)


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@lru_cache
def settings() -> dict:
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    for extra in (ROOT / "config.local.toml", Path(os.environ["RADAR_CONFIG"]) if os.environ.get("RADAR_CONFIG") else None):
        if extra and extra.exists():
            cfg = _merge(cfg, tomllib.loads(extra.read_text()))
    if os.environ.get("RADAR_EMBED_URL"):
        cfg["embed"]["url"] = os.environ["RADAR_EMBED_URL"]
    return cfg


def secret(service: str, env: str | None = None) -> str | None:
    """키체인(macOS) → 환경변수 순서로 비밀값 조회. 클라우드(리눅스)에서는 환경변수 사용."""
    if env and os.environ.get(env):
        return os.environ[env]
    try:
        r = subprocess.run(["security", "find-generic-password", "-a", "g2b-radar", "-s", service, "-w"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return r.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def datagokr_key() -> str:
    k = secret("g2b-radar-datagokr", "DATAGOKR_KEY")
    if not k:
        raise RuntimeError("공공데이터포털 인증키가 없습니다 (키체인 g2b-radar-datagokr 또는 DATAGOKR_KEY)")
    return k
