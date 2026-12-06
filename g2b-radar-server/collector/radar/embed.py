"""로컬 임베딩(bge-m3, Ollama). Claude 에는 임베딩 기능이 없어 이 부분만 로컬로 둔다."""
from __future__ import annotations

import json
import urllib.request

import numpy as np

from .config import settings


def embed(texts: list[str], batch: int = 32) -> np.ndarray:
    cfg = settings()["embed"]
    out = []
    for i in range(0, len(texts), batch):
        body = json.dumps({"model": cfg["model"], "input": texts[i:i + batch], "truncate": True}).encode()
        req = urllib.request.Request(cfg["url"], data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            out.extend(json.loads(r.read())["embeddings"])
    arr = np.asarray(out, dtype=np.float32)
    if len(arr):
        arr /= np.linalg.norm(arr, axis=1, keepdims=True) + 1e-9
    return arr.astype(np.float16)


def chunk(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    cfg = settings()["embed"]
    size = size or int(cfg["chunk_chars"])
    overlap = overlap or int(cfg["chunk_overlap"])
    text = " ".join(text.split())
    if len(text) <= size:
        return [text] if text else []
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        i += size - overlap
    return out
