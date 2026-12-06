"""사용자 검색 우선: 검색이 진행되는 동안 뒤에서 하는 판독·임베딩은 잠시 멈춘다(로컬 CPU·GPU·DB 경합 제거)."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_n = 0
_lock = threading.Lock()


@contextmanager
def searching():
    global _n
    with _lock:
        _n += 1
    try:
        yield
    finally:
        with _lock:
            _n -= 1


def active() -> bool:
    return _n > 0


def wait_idle(max_wait: float = 900):
    """검색 중이면 끝날 때까지(최대 max_wait초) 기다린다. 뒤에서 도는 작업만 부른다."""
    t = time.time()
    while _n > 0 and time.time() - t < max_wait:
        time.sleep(0.5)
