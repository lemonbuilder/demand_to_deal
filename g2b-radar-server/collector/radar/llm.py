"""Claude 호출 한 곳에 모음.

backend = "claude-cli": 내 Mac 에서 Claude Code 구독으로 `claude -p` 실행(개인 사용 범위).
backend = "api":        ANTHROPIC_API_KEY 로 Messages API 호출(클라우드·공유 단계, 4차).
설정 하나(config.toml [llm].backend)만 바꾸면 전환된다.
"""
from __future__ import annotations

import json
import contextvars
import subprocess
import tempfile
import threading

from .config import secret, settings

_api_client = None
_api_lock = threading.Lock()


class LLMError(RuntimeError):
    pass


class NoKey(LLMError):
    """API 방식인데 이 요청에 사용자 개인 키가 없고 서버 키 사용도 꺼져 있음 — AI 단계를 건너뛴다."""


# 요청별 사용자 개인 키(X-Anthropic-Key). 서버에 저장·기록하지 않고 그 요청을 처리하는 동안만 쓴다.
_req_key: contextvars.ContextVar[str | None] = contextvars.ContextVar("radar_req_key", default=None)


def enabled() -> bool:
    """[llm] enabled = false 면 서버 전체에서 Claude 호출 안 함(2026-12-11 사용자 결정: Claude API 없이 운영)."""
    return bool(settings()["llm"].get("enabled", True))


def search_ai() -> bool:
    """[llm] search_ai = false 면 검색의 AI 단계(질의 해석·재순위·정밀 판정)는 키가 있어도 쓰지 않음(2026-12-11 사용자 결정)."""
    return enabled() and bool(settings()["llm"].get("search_ai", True))


def use_key(key: str | None):
    """이 요청에서 쓸 개인 키를 지정(엔드포인트 첫머리에서 호출). Claude 미사용이면 키를 받아도 쓰지 않음."""
    return _req_key.set(((key or "").strip() or None) if enabled() else None)


def has_key() -> bool:
    if not enabled():
        return False
    return bool(_req_key.get()) or settings()["llm"]["backend"] != "api" or bool(settings()["llm"].get("server_key", True))


def ctx_map(ex, fn, items):
    """ThreadPoolExecutor.map 에 요청 문맥(개인 키)을 함께 넘긴다(작업 스레드는 문맥을 물려받지 않음)."""
    ctx = contextvars.copy_context()
    return ex.map(lambda x: ctx.copy().run(fn, x), items)


class UsageLimit(LLMError):
    """구독 사용 한도 도달 — 재시도하지 말고 한도가 풀릴 때까지 LLM 작업을 멈춘다."""


_paused_until = 0.0


def paused() -> bool:
    import time
    return time.time() < _paused_until


def _pause_from(msg: str):
    """'resets 4:40am' 을 읽어 그 시각까지(못 읽으면 30분) LLM 호출을 멈춘다."""
    global _paused_until
    import re
    import time
    from datetime import datetime, timedelta
    until = datetime.now() + timedelta(minutes=30)
    m = re.search(r"resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)", msg, re.I)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        t = datetime.now().replace(hour=h, minute=int(m.group(2) or 0), second=0, microsecond=0) + timedelta(minutes=1)
        if t < datetime.now():
            t += timedelta(days=1)
        until = t
    _paused_until = until.timestamp()


def _cli(model: str, system: str, prompt: str, schema: dict, effort: str | None, timeout: int) -> dict:
    cmd = ["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence",
           "--setting-sources", "", "--system-prompt", system,
           "--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False)]
    if effort:
        cmd += ["--effort", effort]
    with tempfile.TemporaryDirectory() as d:  # 빈 폴더에서 실행(프로젝트 파일 접근 없음)
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=d)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise LLMError(f"claude -p 출력 해석 실패(rc={r.returncode}): {(r.stderr or r.stdout)[:300]}")
    _log_usage(model, out)
    if out.get("is_error") or out.get("subtype") != "success":
        msg = str(out.get("result") or "")
        if "hit your" in msg and "limit" in msg:
            _pause_from(msg)
            raise UsageLimit(msg[:300])
        raise LLMError(f"claude -p 오류: {str(out.get('result') or out.get('api_error_status'))[:300]}")
    so = out.get("structured_output")
    if so is None:
        try:
            so = json.loads(out.get("result") or "")
        except json.JSONDecodeError:
            raise LLMError("구조화 출력 없음")
    return so


def _log_usage(model: str, out: dict):
    """사용량 기록(구독 사용량 감시용). 실패해도 본 작업에는 영향 없음."""
    try:
        from .db import tx
        u = out.get("usage") or {}
        err = None if (not out.get("is_error") and out.get("subtype") == "success") else f"{out.get('subtype')}: {out.get('result') or out.get('api_error_status') or ''}"[:300]
        with tx() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS llm_usage(ts TEXT DEFAULT (datetime('now','localtime')), model TEXT,
                         input INTEGER, output INTEGER, cache_read INTEGER, cache_write INTEGER, cost_usd REAL, error TEXT)""")
            c.execute("INSERT INTO llm_usage(model,input,output,cache_read,cache_write,cost_usd,error) VALUES (?,?,?,?,?,?,?)",
                      (model, u.get("input_tokens"), u.get("output_tokens"), u.get("cache_read_input_tokens"),
                       u.get("cache_creation_input_tokens"), out.get("total_cost_usd"), err))
    except Exception:
        pass


def _api(model: str, system: str, prompt: str, schema: dict, effort: str | None, timeout: int,
         api_key: str | None = None) -> dict:
    global _api_client
    import anthropic
    if api_key:   # 사용자가 익스텐션에 넣은 개인 키: 이 요청에만 쓰고 저장·기록하지 않음
        client = anthropic.Anthropic(api_key=api_key, max_retries=1)
    else:
        with _api_lock:
            if _api_client is None:
                key = secret("g2b-radar-anthropic", "ANTHROPIC_API_KEY")
                _api_client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
        client = _api_client
    oc = {"format": {"type": "json_schema", "schema": schema}}
    if effort:
        oc["effort"] = effort
    with client.beta.messages.stream(
        model=model, max_tokens=32000, system=system,
        messages=[{"role": "user", "content": prompt}],
        output_config=oc,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",  # 거절 시 서버 측 대체 모델
        timeout=timeout,
    ) as s:
        resp = s.get_final_message()
    if resp.stop_reason == "refusal":
        raise LLMError("모델이 요청을 거절함")
    if resp.stop_reason == "max_tokens":
        raise LLMError("출력 길이 초과")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return json.loads(text)


class BadKey(LLMError):
    """사용자 개인 API 키 오류(인증 실패·권한 없음·잔액 부족 등) — 재시도하지 않는다."""


def call_with_key(api_key: str, model: str, system: str, prompt: str, schema: dict,
                  effort: str | None = None, timeout: int = 240) -> dict:
    """사용자 개인 키로 Messages API 1회 호출(구독 일시 중지와 무관)."""
    if not enabled():
        raise NoKey("서버가 Claude API를 쓰지 않도록 설정되어 있습니다")
    import anthropic
    try:
        return _api(model, system, prompt, schema, effort, timeout, api_key=api_key)
    except anthropic.AuthenticationError:
        raise BadKey("API 키가 올바르지 않습니다")
    except anthropic.PermissionDeniedError as e:
        raise BadKey(f"이 API 키로는 호출 권한이 없습니다: {getattr(e, 'message', e)}"[:300])
    except anthropic.RateLimitError:
        raise LLMError("API 키의 사용 한도(분당 요청)에 걸렸습니다. 잠시 뒤 다시 시도해 주세요")
    except anthropic.BadRequestError as e:
        msg = str(getattr(e, "message", e))
        if "credit" in msg.lower() or "billing" in msg.lower():
            raise BadKey("API 키의 크레딧(잔액)이 부족합니다")
        raise LLMError(f"요청 오류: {msg[:300]}")
    except anthropic.APIConnectionError:
        raise LLMError("Claude API 에 연결하지 못했습니다")
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API 오류({e.status_code})")


def call(model: str, system: str, prompt: str, schema: dict, effort: str | None = None,
         timeout: int = 600, retries: int = 2) -> dict:
    if not enabled():
        raise NoKey("서버가 Claude API를 쓰지 않도록 설정되어 있습니다")
    backend = settings()["llm"]["backend"]
    key = _req_key.get() if backend == "api" else None
    if backend == "api" and not key and not settings()["llm"].get("server_key", True):
        raise NoKey("Claude API 키가 없습니다(설정 화면에 개인 키 입력)")
    if paused() and not key:
        raise UsageLimit("사용 한도로 일시 중지 중")
    if key:
        fn = lambda *a: call_with_key(key, *a)
    else:
        fn = _cli if backend == "claude-cli" else _api
    last = None
    for _ in range(retries + 1):
        try:
            return fn(model, system, prompt, schema, effort, timeout)
        except (UsageLimit, BadKey):
            raise
        except (LLMError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            last = e
        except Exception as e:  # API 일시 오류 등
            last = e
    raise LLMError(str(last))
