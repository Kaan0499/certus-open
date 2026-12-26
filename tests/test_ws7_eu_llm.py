"""WS-7 acceptance: the one-env-var EU-sovereign LLM switch.

``CERTUS_LLM_REGION=eu`` (or its alias ``CERTUS_EU_SOVEREIGN=1``) points the
gateway at an EU-sovereign provider by changing the DEFAULTS; explicit
``CERTUS_LLM_MODEL``/``CERTUS_LLM_BASE_URL`` still win over the region default.
The API key requirement is unchanged.
"""

from __future__ import annotations

from app.api import llm_gateway


def _reset(monkeypatch):
    for var in (
        "CERTUS_LLM_BASE_URL",
        "CERTUS_LLM_MODEL",
        "CERTUS_LLM_REGION",
        "CERTUS_EU_SOVEREIGN",
    ):
        monkeypatch.delenv(var, raising=False)


class TestEuRegionSwitch:
    def test_default_is_dev_gateway(self, monkeypatch):
        _reset(monkeypatch)
        assert llm_gateway.base_url() == "https://opencode.ai/zen/v1"
        assert llm_gateway.model_name() == "deepseek-v4-flash-free"

    def test_region_eu_uses_eu_defaults(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_REGION", "eu")
        assert llm_gateway.base_url() == "https://api.scaleway.ai/v1"
        assert llm_gateway.model_name() == "mistral-large-latest"

    def test_alias_env_also_enables_eu(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_EU_SOVEREIGN", "1")
        assert llm_gateway.model_name() == "mistral-large-latest"

    def test_explicit_overrides_region_default(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_REGION", "eu")
        monkeypatch.setenv("CERTUS_LLM_MODEL", "custom-model")
        monkeypatch.setenv("CERTUS_LLM_BASE_URL", "https://eu.provider.example/v1")
        assert llm_gateway.model_name() == "custom-model"
        assert llm_gateway.base_url() == "https://eu.provider.example/v1"

    def test_region_unset_but_model_set(self, monkeypatch):
        _reset(monkeypatch)
        monkeypatch.setenv("CERTUS_LLM_MODEL", "some-model")
        assert llm_gateway.base_url() == "https://opencode.ai/zen/v1"
        assert llm_gateway.model_name() == "some-model"
