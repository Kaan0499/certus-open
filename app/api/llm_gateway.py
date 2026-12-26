"""T05 LLM gateway: environment-configured chat-completions adapter.

CONFIG GUARD (WS-7 / phase P4 — the "EU decision")

    REAL CUSTOMER DATA must never be routed to a NON-EU (non-sovereign) LLM
    model without an explicit, auditable opt-in. The default model is
    ``deepseek-v4-flash-free`` at ``https://opencode.ai/zen/v1`` — a dev /
    synthetic-only, NON-EU endpoint. ``CERTUS_LLM_REGION=eu`` (or
    ``CERTUS_EU_SOVEREIGN=1``) switches the DEFAULTS to an EU-sovereign
    provider so real data is allowed there; explicit EU providers are also
    recognised via a host allowlist (any ``.eu`` host, ``api.scaleway.ai``,
    ``api.mistral.ai``, ``api.ovh.ai`` and known EU deployments).

    ``build_model_call(real_customer_data=True)`` raises
    ``NonEuModelOnRealDataError`` when real customer data would be sent to a
    non-EU model **unless** the opt-in env var ``CERTUS_ALLOW_NON_EU_REAL_DATA``
    is set to a truthy value ("1"/"true"/"yes"/"on"). Synthetic/test data
    (``real_customer_data=False``) is never guarded. This sprint MUST NOT route
    any real file to DeepSeek; callers processing real LV tenders must pass
    ``real_customer_data=True`` and rely on the guard.

    See ``is_eu_model`` and ``guard_real_customer_data`` below.

 Sends the ``(system_prompt, user_prompt)`` pair produced by
``domains/construction/response_ingest`` to an OpenAI-compatible
``/chat/completions`` endpoint and returns the raw
``choices[0].message.content`` string - the exact contract
``ingest_reply`` expects (domains/construction/response_ingest/extractor.py).
The content is NEVER post-processed: the shipped prompts already embed the
output JSON Schema and the citation ``L<n>`` convention (FIX-4), and any
fence/schema meddling here would mask real model drift.

Configuration (all optional, sane defaults):

    CERTUS_LLM_API_KEY     primary key (fallbacks: OPENCODE_API_KEY,
                           DEEPSEEK_API_KEY). No key -> build_model_call()
                           returns None and the pipeline stays in its
                           recorded-call / offline mode.
    CERTUS_LLM_BASE_URL    default https://opencode.ai/zen/v1
    CERTUS_LLM_MODEL       default deepseek-v4-flash-free
    CERTUS_LLM_TIMEOUT_S   default 120
    CERTUS_LLM_TEMPERATURE default 0.0
    CERTUS_LLM_MAX_TOKENS  default 16384. DeepSeek v4 Flash is a reasoning
                           model: on long replies its chain-of-thought alone
                           can exhaust a smaller cap (8192 produced an EMPTY
                           answer on a 6-position reply - finish_reason
                           "length", nothing left for the JSON once reasoning
                           consumed the budget). 16384 completes it cleanly
                           (see docs/LLM_MODEL.md).
    CERTUS_LLM_REGION      "eu" switches the DEFAULTS to an EU-sovereign
                           provider (Mistral via Scaleway, EU data residency)
                           in one variable. Explicit CERTUS_LLM_MODEL /
                           CERTUS_LLM_BASE_URL still win over the region
                           default; the API key is always required regardless.

Anthropic / Claude (OpenAI-compat)

    Anthropic's OpenAI-compatible surface is driven by the same knobs:
    ``CERTUS_LLM_BASE_URL=https://api.anthropic.com/v1/`` with
    ``CERTUS_LLM_MODEL=claude-sonnet-4-6`` (any Claude id the compat layer
    serves). ``response_format`` is IGNORED by that layer - Certus's own JSON
    repair retry + fence-strip (``domains/construction/response_ingest``)
    cover the schema guarantee instead, which is why the request body below
    never sends one. The compat layer can also answer HTTP 200 with EMPTY
    ``choices[0].message.content`` when extended thinking consumes the whole
    ``max_tokens`` budget (the DeepSeek 8192 failure mode described above);
    the gateway detects that (``_EmptyContentError``) and automatically
    retries with ``min(max_tokens * 2, 32768)`` instead of surfacing a blank
    answer as if it were a model reply.

Stdlib only (urllib.request) - the repo keeps a light-dependency contract
(pyproject.toml); an architect decision is recorded in tasks/ledger.jsonl.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlparse

#: The exact callable shape ``ingest_reply`` needs
#: (domains/construction/response_ingest/extractor.py:381).
ModelCall = Callable[[str, str], str]

#: Some gateways (opencode.ai/zen behind Cloudflare) reject the default
#: ``Python-urllib`` User-Agent with HTTP 403 error 1010. A browser-like
#: User-Agent is required transport detail, not content post-processing.
_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})
_MAX_ATTEMPTS = 3

_DEFAULT_BASE_URL = "https://opencode.ai/zen/v1"
_DEFAULT_MODEL = "deepseek-v4-flash-free"
_DEFAULT_TIMEOUT_S = 120.0
_DEFAULT_TEMPERATURE = 0.0

#: EU-sovereign defaults activated by CERTUS_LLM_REGION=eu (WS-7): Mistral
#: Large via Scaleway Generative APIs - Paris/Amsterdam data residency, French
#: company, DPA available (DSGVO Art. 28). A single env var routes the gateway
#: to an EU provider; explicit CERTUS_LLM_MODEL/BASE_URL still win.
_EU_BASE_URL = "https://api.scaleway.ai/v1"
_EU_MODEL = "mistral-large-latest"
# DeepSeek v4 Flash is a reasoning model: its chain-of-thought is billed out of
# the SAME max_tokens budget as the visible answer. Verified live (WS-1): an
# 8192 cap produced an EMPTY content string on a 6-position reply after ~150s
# (finish_reason "length", nothing left for the JSON answer once reasoning
# consumed the budget) -> ingest_reply correctly raised ModelOutputError
# rather than fabricate anything. 16384 completed the same reply cleanly.
# Kept overridable per CERTUS_LLM_MAX_TOKENS for other/production models.
_DEFAULT_MAX_TOKENS = 16384

#: Escalation ceiling for the empty-content retry: a model that spent the whole
#: budget on reasoning gets ``min(max_tokens * 2, cap)``. The guard is
#: ``max_tokens < cap`` on purpose — a configured budget ABOVE the ceiling is
#: left untouched, so an empty reply can never DOWNGRADE it.
_EMPTY_CONTENT_ESCALATION_CAP = 32768

#: EU-sovereign provider host allowlist used by ``is_eu_model``. Any host
#: ending in ``.eu`` is implicitly EU; the entries below cover the explicit
#: EU providers we ship default routing to (Scaleway/Mistral, OVH) and other
#: known EU-sovereign OpenAI-compatible endpoints. DeepSeek / opencode.ai/zen
#: is deliberately NOT in this list (non-EU, dev-synthetic-only).
_EU_ALLOWLIST_HOSTS = (
    "api.scaleway.ai",
    "api.mistral.ai",
    "api.ovh.ai",
    "inference.eu.deployments.app.ovhcloud.com",
)

#: Names of env vars whose truthy value opts real customer data into a
#: non-EU model. Kept as a tuple so future aliases can be added in one place.
_NON_EU_REAL_DATA_OPT_IN_ENVS = ("CERTUS_ALLOW_NON_EU_REAL_DATA",)


class LLMGatewayError(RuntimeError):
    """A hard, non-retryable failure of the T05 LLM gateway.

    Raised after the retry budget on transient HTTP 429/502/503/504 and
    network errors is exhausted, or immediately for any other HTTP status.
    The message never contains the API key.
    """


class NonEuModelOnRealDataError(RuntimeError):
    """Raised when real-customer data would be sent to a non-EU model without explicit opt-in."""


def _truthy(env_value: str | None) -> bool:
    return str(env_value or "").strip().lower() in {"1", "true", "yes", "on"}


def _host_is_eu(base_url: str | None) -> bool:
    if not base_url:
        return False
    host = urlparse(base_url).hostname or ""
    if host.endswith(".eu"):
        return True
    return host in _EU_ALLOWLIST_HOSTS


def is_eu_model(
    model: str | None = None,
    base_url: str | None = None,
) -> bool:
    """Return True when the resolved (or given) model/base_url is EU-sovereign.

    EU = ``CERTUS_LLM_REGION=eu`` is active OR the base_url host is in the EU
    allowlist (any ``.eu`` host, ``api.scaleway.ai``, ``api.mistral.ai``,
    ``api.ovh.ai`` and known EU deployments). DeepSeek / ``opencode.ai/zen`` is
    non-EU. The ``model`` argument is accepted for symmetry but the decisive
    signal is the region switch and the base_url host allowlist.
    """
    if _eu_region_enabled():
        return True
    return bool(_host_is_eu(base_url))


def guard_real_customer_data(
    *,
    is_real_data: bool,
    model: str | None = None,
    base_url: str | None = None,
    opt_in_env: str = "CERTUS_ALLOW_NON_EU_REAL_DATA",
) -> None:
    """Raise ``NonEuModelOnRealDataError`` if real data would hit a non-EU model.

    Raises only when ALL of:
      * ``is_real_data`` is True, and
      * ``is_eu_model(model, base_url)`` is False, and
      * ``os.environ.get(opt_in_env)`` is not truthy.

    Synthetic/test data (``is_real_data=False``) is never guarded. A truthy
    opt-in env (``1``/``true``/``yes``/``on``) explicitly permits a non-EU
    model for real data.
    """
    if not is_real_data:
        return
    if is_eu_model(model, base_url):
        return
    if _truthy(os.environ.get(opt_in_env)):
        return
    raise NonEuModelOnRealDataError(
        "Refusing to send REAL CUSTOMER DATA to a non-EU (non-sovereign) model "
        f"({model or model_name()} @ {base_url or base_url()}). Set "
        f"{opt_in_env}=1 to explicitly opt in, or route real data through an "
        "EU-sovereign model (CERTUS_LLM_REGION=eu)."
    )


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise LLMGatewayError(
            f"{name} is not a valid number: {raw!r} (expected e.g. {default:g})"
        ) from exc


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise LLMGatewayError(
            f"{name} is not a valid integer: {raw!r} (expected e.g. {default})"
        ) from exc


def api_key() -> str | None:
    """The configured API key, or None when no env var is set."""
    for name in ("CERTUS_LLM_API_KEY", "OPENCODE_API_KEY", "DEEPSEEK_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _eu_region_enabled() -> bool:
    """True when CERTUS_LLM_REGION is 'eu' (accepts 1/true/yes variants)."""
    value = os.environ.get("CERTUS_LLM_REGION", "").strip().lower()
    if value in {"eu", "1", "true", "yes", "on"}:
        return True
    return os.environ.get("CERTUS_EU_SOVEREIGN", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def base_url() -> str:
    """The configured chat-completions base URL (env, EU default, or dev default)."""
    explicit = os.environ.get("CERTUS_LLM_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    if _eu_region_enabled():
        return _EU_BASE_URL
    return _DEFAULT_BASE_URL


def model_name() -> str:
    """The configured model id (env, EU default, or dev default)."""
    explicit = os.environ.get("CERTUS_LLM_MODEL", "").strip()
    if explicit:
        return explicit
    if _eu_region_enabled():
        return _EU_MODEL
    return _DEFAULT_MODEL


def _request(
    key: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int,
) -> str:
    """One chat-completions POST; raises LLMGatewayError on any failure.

    ``max_tokens`` is caller-supplied (``model_call`` resolves it from
    ``CERTUS_LLM_MAX_TOKENS`` / ``_DEFAULT_MAX_TOKENS``) so the empty-content
    retry can escalate the budget without re-reading the environment.
    """
    url = f"{base_url()}/chat/completions"
    body = json.dumps(
        {
            "model": model_name(),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": _env_float("CERTUS_LLM_TEMPERATURE", _DEFAULT_TEMPERATURE),
            "max_tokens": max_tokens,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib_request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": _DEFAULT_USER_AGENT,
        },
    )
    timeout = _env_float("CERTUS_LLM_TIMEOUT_S", _DEFAULT_TIMEOUT_S)
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError(f"CERTUS_LLM_BASE_URL must be http(s), got {url.split(':')[0]}:")
    try:
        # stdlib-only transport is an architect decision (D12); the URL comes
        # from operator configuration, never from model output or user input.
        with urllib_request.urlopen(request, timeout=timeout) as response:  # nosec B310 - operator-configured http(s) endpoint, scheme-guarded above
            payload = response.read().decode("utf-8")
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500].strip()
        if exc.code in _RETRYABLE_STATUSES:
            raise _TransientError(f"HTTP {exc.code} from {url}: {detail}") from exc
        raise LLMGatewayError(
            f"LLM gateway HTTP {exc.code} from {url} (not retryable): {detail}"
        ) from exc
    except urllib_error.URLError as exc:
        raise _TransientError(f"network error calling {url}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise _TransientError(f"timeout after {timeout:g}s calling {url}") from exc

    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LLMGatewayError(
            f"LLM gateway returned non-JSON from {url}: {payload[:500]!r}"
        ) from exc
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMGatewayError(
            f"LLM gateway response from {url} has no choices[0].message.content: {payload[:500]!r}"
        ) from exc
    if not isinstance(content, str):
        raise LLMGatewayError(
            f"LLM gateway content from {url} is not a string: {type(content).__name__}"
        )
    if content.strip() == "":
        raise _EmptyContentError(
            f"LLM gateway returned EMPTY content from {url} "
            f"(model {model_name()}, max_tokens={max_tokens}): the token budget "
            "was likely consumed by reasoning/thinking"
        )
    return content


class _TransientError(RuntimeError):
    """Internal marker: retryable (rate limit / 5xx / network / timeout)."""


class _EmptyContentError(_TransientError):
    """Retryable: HTTP 200 but ``choices[0].message.content`` is empty/blank.

    Anthropic's OpenAI-compat layer - and reasoning models generally - can
    spend the entire ``max_tokens`` budget on thinking and return an empty
    content string (the DeepSeek 8192 failure mode, see ``_DEFAULT_MAX_TOKENS``).
    Treated as transient so ``model_call`` can retry with an escalated
    ``max_tokens`` instead of handing a blank answer to the caller as if it
    were a model reply. The message carries base URL + model + max_tokens,
    never the API key.
    """


def build_model_call(
    *,
    real_customer_data: bool = True,
) -> ModelCall | None:
    """Build the live model callable from the environment.

    Returns None when no API key is configured, so callers can fall back to
    their recorded/offline model_call (tests stay deterministic). The
    returned callable has the exact ``(system_prompt, user_prompt) -> raw
    content`` contract of ``ingest_reply``.

    SAFE BY DEFAULT: ``real_customer_data`` defaults to True - the guard
    raises ``NonEuModelOnRealDataError`` whenever a configured endpoint is
    non-EU and ``CERTUS_ALLOW_NON_EU_REAL_DATA`` is not set, so supplier
    replies cannot reach a non-EU model by accident. Synthetic/test callers pass
    ``real_customer_data=False`` explicitly (the offline path - no key -
    skips the guard entirely, since no data can flow without an endpoint).
    """
    key = api_key()
    if key is None:
        return None
    resolved_model = model_name()
    resolved_base_url = base_url()
    guard_real_customer_data(
        is_real_data=real_customer_data,
        model=resolved_model,
        base_url=resolved_base_url,
    )

    def model_call(system_prompt: str, user_prompt: str) -> str:
        max_tokens = max(1, _env_int("CERTUS_LLM_MAX_TOKENS", _DEFAULT_MAX_TOKENS))
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                return _request(key, system_prompt, user_prompt, max_tokens=max_tokens)
            except _EmptyContentError as exc:
                # HTTP 200 with blank content (thinking consumed the budget):
                # the remedy is a bigger cap, not rate-limit backoff. Escalate
                # before the next attempt is sent; capped so a pathological
                # loop cannot request an unbounded budget.
                last_exc = exc
                if attempt < _MAX_ATTEMPTS and max_tokens < _EMPTY_CONTENT_ESCALATION_CAP:
                    max_tokens = min(max_tokens * 2, _EMPTY_CONTENT_ESCALATION_CAP)
            except _TransientError as exc:
                last_exc = exc
                if attempt < _MAX_ATTEMPTS:
                    time.sleep(2**attempt)
        assert last_exc is not None
        raise LLMGatewayError(
            f"LLM gateway failed after {_MAX_ATTEMPTS} attempts "
            f"({type(last_exc).__name__}: {last_exc})"
        ) from last_exc

    return model_call


__all__ = [
    "LLMGatewayError",
    "ModelCall",
    "NonEuModelOnRealDataError",
    "api_key",
    "base_url",
    "build_model_call",
    "guard_real_customer_data",
    "is_eu_model",
    "model_name",
]
