"""WS-2 OAuth connector framework: full connect flow + sync logic against
fake transports. No network, no dev accounts - the provider endpoints are
exercised via recorded-shape fakes; live verification is DEFERRED (SEAMS.md).
"""

from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlparse

import pytest


# --------------------------------------------------------------------------
# unit level: PKCE + state
# --------------------------------------------------------------------------
class TestPkceAndState:
    def test_pkce_pair_is_s256(self):
        from core.oauth import generate_pkce_pair

        verifier, challenge = generate_pkce_pair()
        import hashlib

        derived = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        assert challenge == derived
        assert verifier != challenge

    def test_state_roundtrip_and_tamper(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "state-roundtrip-secret-0002")
        from core.oauth import OAuthError, create_state, verify_and_parse_state

        state = create_state("org-1", "google")
        org, provider = verify_and_parse_state(state)
        assert (org, provider) == ("org-1", "google")
        tampered = state[:-4] + "0000"
        with pytest.raises(OAuthError):
            verify_and_parse_state(tampered)

    def test_state_expiry(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "k" * 40)
        import time as _t

        from core.oauth import OAuthError, create_state, verify_and_parse_state

        old = create_state("org-1", "google", now=_t.time() - 9999)
        with pytest.raises(OAuthError, match="expired"):
            verify_and_parse_state(old)


class TestCrypto:
    def test_encrypt_decrypt_roundtrip(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "s" * 40)
        from core.oauth import decrypt_secret, encrypt_secret

        ct = encrypt_secret("ya29.super-secret-token")
        assert "super-secret" not in ct  # ciphertext at rest
        assert decrypt_secret(ct) == "ya29.super-secret-token"

    def test_no_secret_refuses_to_encrypt(self, monkeypatch):
        for var in ("SECRET_KEY", "CERTUS_OAUTH_ENCRYPTION_KEY"):
            monkeypatch.delenv(var, raising=False)
        from core.oauth import EncryptionUnavailableError, encrypt_secret

        with pytest.raises(EncryptionUnavailableError):
            encrypt_secret("x")

    def test_dedicated_key_wins_over_derived(self, monkeypatch):
        from cryptography.fernet import Fernet

        dedicated = Fernet.generate_key().decode()
        monkeypatch.setenv("SECRET_KEY", "fallback")
        monkeypatch.setenv("CERTUS_OAUTH_ENCRYPTION_KEY", dedicated)
        from core.oauth import decrypt_secret, encrypt_secret

        ct = encrypt_secret("tok")
        assert decrypt_secret(ct) == "tok"


# --------------------------------------------------------------------------
# client level: authorize URL + token exchange vs fake transport
# --------------------------------------------------------------------------
@pytest.fixture()
def google_cfg(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid_test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret_test")
    from core.oauth.providers import get_provider

    return get_provider("google")


class FakeTokenTransport:
    """Records token posts; returns a Google-shaped token response."""

    def __init__(self, *, with_refresh=True):
        self.calls = []
        self._with_refresh = with_refresh

    def __call__(self, url, form):
        self.calls.append((url, dict(form)))
        resp = {
            "access_token": "ya29.fake",
            "expires_in": 3600,
            "scope": " ".join(form.get("scope", "").split()) or "openid",
        }
        if self._with_refresh:
            resp["refresh_token"] = "1//refresh-fake"
        return resp


def _client_for_transport(fake):
    from core.oauth.client import OAuthClient

    return OAuthClient(lambda url, form: fake(url, form))


class TestOAuthClient:
    def test_authorize_url_contains_pkce_and_scopes(self, google_cfg):
        from core.oauth.client import generate_pkce_pair

        fake = FakeTokenTransport()
        client = _client_for_transport(fake)
        verifier, _ = generate_pkce_pair()
        url = client.build_authorization_url(
            google_cfg, redirect_uri="https://app/cb", state="st.ate", pkce_verifier=verifier
        )
        q = parse_qs(urlparse(url).query)
        assert q["client_id"] == ["cid_test"]
        assert q["code_challenge_method"] == ["S256"]
        assert "gmail.send" in q["scope"][0]

    def test_exchange_code_posts_documented_form(self, google_cfg):
        fake = FakeTokenTransport()
        client = _client_for_transport(fake)
        pair = client.exchange_code(
            google_cfg, code="abc", redirect_uri="https://app/cb", verifier="v" * 32
        )
        assert pair.access_token == "ya29.fake"
        _url, form = fake.calls[0]
        assert form["grant_type"] == "authorization_code"
        assert form["code_verifier"] == "v" * 32
        assert form["client_secret"] == "csecret_test"
        assert pair.refresh_token == "1//refresh-fake"

    def test_provider_error_is_typed(self, google_cfg):
        client = _client_for_transport(lambda url, form: {"error": "invalid_grant"})
        from core.oauth.client import OAuthError

        with pytest.raises(OAuthError, match="invalid_grant"):
            client.exchange_code(google_cfg, code="bad", redirect_uri="https://app/cb")


# --------------------------------------------------------------------------
# API level: the connect flow through the real app + real Postgres
# --------------------------------------------------------------------------
@pytest.fixture()
def integ_client(make_app, monkeypatch, bootstrap_org):
    monkeypatch.setenv("SECRET_KEY", "integration-test-secret-key-0001")
    client = make_app()

    fake_token = FakeTokenTransport()
    client.app.state.oauth_transport = lambda: fake_token
    # connector-level recording fake
    calls = []

    def fake_request(token):
        def request(method, url, *, json=None, params=None, json_override=None):
            calls.append(
                {"token": token, "method": method, "url": url, "payload": json_override or json}
            )
            if "salesforce.com" in url and method == "PATCH":
                return 204, {}
            if "hubapi" in url:
                return 201, {"id": "hs-contact-1"}
            if "graph.microsoft.com" in url:
                return 202, {}
            return 200, {"id": "gen-id-1"}

        return request

    client.app.state.connector_request = fake_request
    client.app.state._connector_calls = calls
    client.headers.update({"X-Org-Id": bootstrap_org})

    from core.persistence.config import CERTUS_TEST_DATABASE_URL
    from core.persistence.config import session_factory as sf
    from db.models import FeatureFlag

    with sf(CERTUS_TEST_DATABASE_URL)() as s:
        s.add(FeatureFlag(name="integrations", org_id=None, enabled=True))
        s.commit()
    return client, fake_token


def _flag_envs(monkeypatch, provider="google"):
    prefix = {
        "google": "GOOGLE",
        "microsoft": "MICROSOFT",
        "salesforce": "SALESFORCE",
        "hubspot": "HUBSPOT",
    }[provider]
    monkeypatch.setenv(f"{prefix}_CLIENT_ID", f"{prefix.lower()}-id")
    monkeypatch.setenv(f"{prefix}_CLIENT_SECRET", f"{prefix.lower()}-secret")


class TestConnectFlow:
    def test_full_google_flow_connect_callback_sync(
        self,
        integ_client,
        monkeypatch,
    ):
        client, _fake_token = integ_client
        _flag_envs(monkeypatch, "google")

        listing = client.get("/api/v1/integrations").json()["integrations"]
        g = next(i for i in listing if i["provider"] == "google")
        assert g["configured"] is True
        assert g["connection"]["status"] == "disconnected"

        r = client.get("/api/v1/integrations/google/connect")
        assert r.status_code == 200, r.text
        auth_url = r.json()["authorization_url"]
        q = parse_qs(urlparse(auth_url).query)
        assert q["response_type"] == ["code"]
        state = q["state"][0]
        assert "accounts.google.com" in auth_url

        # callback exchanges the code -> tokens stored ENCRYPTED
        r = client.get(
            "/api/v1/integrations/callback/google", params={"code": "real-code", "state": state}
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "connected", "provider": "google"}

        from core.persistence.config import CERTUS_TEST_DATABASE_URL
        from core.persistence.config import session_factory as sf
        from db.models import OAuthConnection

        with sf(CERTUS_TEST_DATABASE_URL)() as s:
            row = s.query(OAuthConnection).one()
            assert row.status == "connected"
            assert "ya29" not in (row.access_token_enc or "")
            assert row.pkce_verifier_enc is None

        # sync dispatches an RFQ email through the recorded transport
        r = client.post(
            "/api/v1/integrations/google/sync",
            json={
                "to": "bauleiter@baumeister.example.com",
                "subject": "RFQ LV 42/26",
                "body": "Sehr geehrte Damen und Herren, ...",
            },
        )
        assert r.status_code == 200, r.text
        results = r.json()["results"]
        assert results["email"]["message_id"] == "gen-id-1"

        # calendar deadline sync
        r = client.post(
            "/api/v1/integrations/google/sync",
            json={"deadlines": [{"title": "Frist LV 42/26", "deadline": "2026-09-01"}]},
        )
        assert r.status_code == 200
        assert r.json()["results"]["calendar"][0]["event_id"] == "gen-id-1"

        listing = client.get("/api/v1/integrations").json()["integrations"]
        g = next(i for i in listing if i["provider"] == "google")
        assert g["connection"]["status"] == "connected"

    def test_microsoft_outlook_sync_shape(self, integ_client, monkeypatch):
        client, _ = integ_client
        _flag_envs(monkeypatch, "microsoft")
        r = client.get("/api/v1/integrations/microsoft/connect")
        state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
        client.get(
            "/api/v1/integrations/callback/microsoft", params={"code": "cb-code", "state": state}
        )
        r = client.post(
            "/api/v1/integrations/microsoft/sync",
            json={"deadlines": [{"title": "Abgabefrist", "deadline": "2026-09-15T17:00:00+02:00"}]},
        )
        assert r.status_code == 200
        payload = client.app.state._connector_calls[-1]["payload"]
        assert payload["start"]["dateTime"].startswith("2026-09-15T08:00:00")

    def test_salesforce_contact_upsert_uses_instance_url(
        self,
        integ_client,
        monkeypatch,
    ):
        client, _ = integ_client
        _flag_envs(monkeypatch, "salesforce")
        r = client.get("/api/v1/integrations/salesforce/connect")
        state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
        cb = client.get(
            "/api/v1/integrations/callback/salesforce", params={"code": "sf-code", "state": state}
        )
        assert cb.status_code == 200
        r = client.post(
            "/api/v1/integrations/salesforce/sync",
            json={
                "instance_url": "https://test.my.salesforce.com",
                "suppliers": [
                    {
                        "id": "sup-1",
                        "name": "Anna Bauer",
                        "email": "anna@bauerbau.example.com",
                        "company": "Bauer Bau GmbH",
                    },
                ],
            },
        )
        assert r.status_code == 200, r.text
        call = client.app.state._connector_calls[-1]
        assert call["method"] == "PATCH"
        assert call["url"].endswith("Contact/Certus_Ref__c/sup-1")
        assert call["url"].startswith("https://test.my.salesforce.com")

    def test_hubspot_contact_upsert(self, integ_client, monkeypatch):
        client, _ = integ_client
        _flag_envs(monkeypatch, "hubspot")
        r = client.get("/api/v1/integrations/hubspot/connect")
        state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
        client.get(
            "/api/v1/integrations/callback/hubspot", params={"code": "hs-code", "state": state}
        )
        r = client.post(
            "/api/v1/integrations/hubspot/sync",
            json={
                "suppliers": [
                    {
                        "id": "sup-9",
                        "name": "Max Hubex",
                        "email": "max@hubex.example.com",
                        "company": "Hubex Bau",
                    }
                ]
            },
        )
        assert r.status_code == 200
        assert r.json()["results"]["contacts"][0]["contact_id"] == "hs-contact-1"

    def test_bad_state_rejected(self, integ_client, monkeypatch):
        client, _ = integ_client
        _flag_envs(monkeypatch, "google")
        r = client.get(
            "/api/v1/integrations/callback/google", params={"code": "c", "state": "forged.sig"}
        )
        assert r.status_code == 400

    def test_unconfigured_provider_conflict(self, integ_client, monkeypatch):
        for var in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
            monkeypatch.delenv(var, raising=False)
        client, _ = integ_client
        r = client.get("/api/v1/integrations/google/connect")
        assert r.status_code == 409

    def test_flag_off_hides_surface(self, make_app, bootstrap_org):
        client = make_app()
        client.headers.update({"X-Org-Id": bootstrap_org})
        assert client.get("/api/v1/integrations").status_code == 404

    def test_disconnect_clears_tokens(self, integ_client, monkeypatch):
        client, _ = integ_client
        _flag_envs(monkeypatch, "google")
        r = client.get("/api/v1/integrations/google/connect")
        state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
        client.get("/api/v1/integrations/callback/google", params={"code": "c2", "state": state})
        r = client.post("/api/v1/integrations/google/disconnect")
        assert r.json()["disconnected"] is True
        from core.persistence.config import CERTUS_TEST_DATABASE_URL
        from core.persistence.config import session_factory as sf
        from db.models import OAuthConnection

        with sf(CERTUS_TEST_DATABASE_URL)() as s:
            row = s.query(OAuthConnection).one()
            assert row.status == "disconnected"
            assert row.access_token_enc is None
            assert row.refresh_token_enc is None
