"""Gateway hardening: empty (thinking-starved) content triggers escalation.

Anthropic's OpenAI-compat layer - like DeepSeek v4 Flash before it - can answer
HTTP 200 with an EMPTY ``choices[0].message.content`` when extended thinking
consumes the whole ``max_tokens`` budget. ``_request`` must not return that
blank string as if it were a reply; it raises ``_EmptyContentError`` and
``model_call`` retries with ``min(max_tokens * 2, 32768)``.

Pure monkeypatch - no network, no DB (env-reset style follows
``tests/test_ws7_eu_llm.py`` / ``tests/test_p4_eu_guard.py``).
"""

from __future__ import annotations

import io
import json

import pytest

from app.api import llm_gateway


def _reset(monkeypatch):
    for var in (
        "CERTUS_LLM_BASE_URL",
        "CERTUS_LLM_MODEL",
        "CERTUS_LLM_REGION",
        "CERTUS_EU_SOVEREIGN",
        "CERTUS_ALLOW_NON_EU_REAL_DATA",
        "CERTUS_LLM_API_KEY",
        "CERTUS_LLM_MAX_TOKENS",
    ):
        monkeypatch.delenv(var, raising=False)


def _install_fake_urlopen(monkeypatch, contents: list[str]) -> list:
    """Stub urlopen: feed ``contents`` one per call, record every Request.

    The last entry is reused once the list is down to one item, so an
    all-empty run can prove the full attempt budget.
    """
    pending = list(contents)
    calls: list = []

    def fake_urlopen(request, timeout=None):
        calls.append(request)
        content = pending.pop(0) if len(pending) > 1 else pending[0]
        payload = {"choices": [{"message": {"content": content}}]}
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(llm_gateway.urllib_request, "urlopen", fake_urlopen)
    return calls


@pytest.mark.parametrize("blank", ["", "   ", "\n\t "])
def test_request_raises_empty_content_error(monkeypatch, blank):
    _reset(monkeypatch)
    monkeypatch.setenv("CERTUS_LLM_BASE_URL", "https://api.anthropic.com/v1")
    monkeypatch.setenv("CERTUS_LLM_MODEL", "claude-sonnet-4-6")
    _install_fake_urlopen(monkeypatch, [blank])

    with pytest.raises(llm_gateway._EmptyContentError) as excinfo:
        llm_gateway._request("sk-ant-secret", "system", "user", max_tokens=1024)

    message = str(excinfo.value)
    assert "api.anthropic.com" in message
    assert "claude-sonnet-4-6" in message
    assert "max_tokens=1024" in message
    assert "sk-ant-secret" not in message


def _captured_max_tokens(calls: list) -> list[int]:
    return [json.loads(call_request.data.decode("utf-8"))["max_tokens"] for call_request in calls]


@pytest.mark.parametrize(
    ("start_tokens", "expected_retry_tokens"),
    [(1000, 2000), (20000, 32768), (40000, 40000)],
)
def test_model_call_escalates_max_tokens_after_empty_content(
    monkeypatch, start_tokens, expected_retry_tokens
):
    _reset(monkeypatch)
    monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
    monkeypatch.setenv("CERTUS_LLM_MAX_TOKENS", str(start_tokens))
    calls = _install_fake_urlopen(monkeypatch, ["", '{"ok": true}'])

    call = llm_gateway.build_model_call(real_customer_data=False)
    assert call is not None
    assert call("system", "user") == '{"ok": true}'

    assert len(calls) == 2
    assert _captured_max_tokens(calls) == [start_tokens, expected_retry_tokens]


def test_model_call_all_empty_exhausts_budget(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
    monkeypatch.setenv("CERTUS_LLM_MAX_TOKENS", "1000")
    calls = _install_fake_urlopen(monkeypatch, [""])

    call = llm_gateway.build_model_call(real_customer_data=False)
    assert call is not None
    with pytest.raises(llm_gateway.LLMGatewayError) as excinfo:
        call("system", "user")

    assert "_EmptyContentError" in str(excinfo.value)
    assert len(calls) == llm_gateway._MAX_ATTEMPTS
    assert _captured_max_tokens(calls) == [1000, 2000, 4000]


def test_model_call_valid_content_stays_single_attempt(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
    monkeypatch.setenv("CERTUS_LLM_MAX_TOKENS", "1234")
    calls = _install_fake_urlopen(monkeypatch, ['{"price": 84.5}'])

    call = llm_gateway.build_model_call(real_customer_data=False)
    assert call is not None
    assert call("system", "user") == '{"price": 84.5}'

    assert len(calls) == 1
    assert _captured_max_tokens(calls) == [1234]
