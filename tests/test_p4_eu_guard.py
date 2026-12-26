"""P4 EU config guard: real customer data must never reach a non-EU model.

See app/api/llm_gateway.py (build_model_call(real_customer_data=...),
is_eu_model, guard_real_customer_data, NonEuModelOnRealDataError). The default
model (deepseek-v4-flash-free @ opencode.ai/zen) is NON-EU; the guard raises
unless an EU-sovereign model is selected or CERTUS_ALLOW_NON_EU_REAL_DATA is set.
"""

from __future__ import annotations

import pytest

from app.api import llm_gateway
from app.api.llm_gateway import NonEuModelOnRealDataError


def _reset(monkeypatch):
    for var in (
        "CERTUS_LLM_BASE_URL",
        "CERTUS_LLM_MODEL",
        "CERTUS_LLM_REGION",
        "CERTUS_EU_SOVEREIGN",
        "CERTUS_ALLOW_NON_EU_REAL_DATA",
        "CERTUS_LLM_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


class TestGuardRealCustomerData:
    def test_default_real_data_raises(self, monkeypatch):
        # With a configured endpoint the default (non-EU deepseek) model +
        # real customer data must raise — the guard is SAFE BY DEFAULT (F28).
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
        with pytest.raises(NonEuModelOnRealDataError):
            llm_gateway.build_model_call(real_customer_data=True)

    def test_no_key_offline_returns_none_before_guard(self, monkeypatch):
        # Documented F28 design: without an API key build_model_call returns
        # None (offline stub) BEFORE the guard — no endpoint configured
        # means no data can flow, so there is nothing to guard. Callers fall
        # back to their recorded/offline model_call.
        _reset(monkeypatch)
        assert llm_gateway.build_model_call(real_customer_data=True) is None

    def test_region_eu_real_data_allowed(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_REGION", "eu")
        monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
        assert llm_gateway.build_model_call(real_customer_data=True) is not None

    def test_opt_in_allows_real_data(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_ALLOW_NON_EU_REAL_DATA", "1")
        monkeypatch.setenv("CERTUS_LLM_API_KEY", "k")
        # No raise: opt-in env permits non-EU model for real data.
        assert llm_gateway.build_model_call(real_customer_data=True) is not None

    def test_synthetic_default_no_guard(self, monkeypatch):
        _reset(monkeypatch)
        # Synthetic data skips the guard entirely: no raise for the default
        # (non-EU) model, and build_model_call proceeds regardless of model.
        llm_gateway.guard_real_customer_data(is_real_data=False)
        llm_gateway.build_model_call(real_customer_data=False)


class TestIsEuModel:
    def test_explicit_eu_base_url(self, monkeypatch):
        _reset(monkeypatch)
        assert llm_gateway.is_eu_model(base_url="https://api.scaleway.ai/v1") is True

    def test_explicit_dot_eu_host(self, monkeypatch):
        _reset(monkeypatch)
        assert llm_gateway.is_eu_model(base_url="https://provider.eu/v1") is True

    def test_default_deepseek_non_eu(self, monkeypatch):
        _reset(monkeypatch)
        assert llm_gateway.is_eu_model() is False

    def test_region_eu_is_eu(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_REGION", "eu")
        assert llm_gateway.is_eu_model() is True

    def test_opt_in_env_lets_non_eu_through(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_ALLOW_NON_EU_REAL_DATA", "true")
        # Guard is explicitly skipped via opt-in even for default non-EU model.
        llm_gateway.guard_real_customer_data(is_real_data=True)
