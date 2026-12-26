"""Skills-Karten end to end: resolver, builder, rebuild service, agent
overlay, API consent lifecycle.

The product concept from the Musterbau consent template
(a written consent template) becomes the
engineering contract, pinned here link by link:

- the resolver uses the packager's own rules (no invented mappings);
- the builder anonymizes structurally (only trade/unit/statistics/counts
  ever leave) and enforces the k-anonymity guards (>= 2 orgs, >= 8 samples);
- the rebuild is exact (revoked orgs drop out; no consents => no cards,
  never stale cards);
- the pricing agent attaches the card as a reference overlay and fills
  ONLY the cold start (no candidates) at a deliberately low confidence;
- the consent API is admin-gated, audited, and validates the trade scope.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from db.models import AuditLog, Organization, SkillsCard, VaultRecord
from db.models.enums import ConsentStatus
from db.models.org_consent import CONSENT_KIND_SKILLS_CARDS, OrgConsent
from domains.construction.pricing_agent.agent import _CACHE, PricingAgent
from domains.construction.pricing_agent.retrieval import PricingQuery
from domains.construction.skills_cards import (
    BuildCounts,
    CardAggregate,
    ConsentRow,
    build_cards,
    lookup_card,
    rebuild_skills_cards,
    resolve_trade,
)
from spec.contracts.packaging import Trade

JWT_SECRET = "skills-cards-test-secret-0123456789"  # >= 32 chars
PASSWORD = "Skills-Cards-2026!"


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _row(
    org: str,
    *,
    price: str,
    unit: str = "m3",
    when: date = date(2026, 3, 1),
    gaeb: str = "00.00.03.01.01",  # LG 03 -> ERDBAU
    text: str = "Erdarbeiten Aushub",
) -> ConsentRow:
    return ConsentRow(
        org_id=org,
        gaeb_code=gaeb,
        position_text=text,
        unit=unit,
        price=Decimal(price),
        date=when,
    )


# ---------------------------------------------------------------------------
# 1. Resolver — the packager's own rules, nothing invented
# ---------------------------------------------------------------------------


class TestResolver:
    def test_five_segment_number_uses_the_real_lg_map(self) -> None:
        # LG 07 = "Beton-u.Stahlbetonarbeiten" (real LB-HB map, WS-3)
        trade, rationale = resolve_trade("00.00.07.01.01", "irgendein text")
        assert trade is Trade.BETON
        assert "LG 07" in rationale

    def test_three_segment_numbers_never_guess_a_segment(self) -> None:
        # 3-segment pilot/demo numbering has NO agreed LG segment — a text
        # that also matches no keyword must stay unresolved, never coerced.
        trade, _ = resolve_trade("01.01.001", "??? unverifiable ???")
        assert trade is None

    def test_keyword_fallback_uses_the_packager_rules(self) -> None:
        trade, rationale = resolve_trade("01.01.001", "Mauerwerk errichten")
        assert trade is Trade.MAURER
        assert "keyword" in rationale

    def test_unresolvable_is_none_not_sonstiges(self) -> None:
        trade, _ = resolve_trade(None, "Sonnenblumen pflanzen")
        assert trade is None  # never forced into SONSTIGES (packager honesty)


# ---------------------------------------------------------------------------
# 2. Builder — pure aggregation, structural anonymization, k-anonymity
# ---------------------------------------------------------------------------


class TestBuilderAggregation:
    def test_median_and_quartiles_are_exact_decimals(self) -> None:
        rows = [_row("org-a", price=str(p)) for p in (10, 20, 30, 40)]
        rows += [_row("org-b", price=str(p)) for p in (50, 60, 70, 80)]
        cards, counts = build_cards(rows, {"org-a": {Trade.ERDBAU}, "org-b": {Trade.ERDBAU}})
        assert [c.trade for c in cards] == ["Erdarbeiten"]
        assert counts.used == 8
        card = cards[0]
        # statistics.quantiles(..., method="inclusive") on [10..80]:
        # P25 = 20 + 0.75*(30-20) = 27.5, median = 45, P75 = 62.5
        assert (card.price_low, card.price_mid, card.price_high) == (
            Decimal("27.50"),
            Decimal("45.00"),
            Decimal("62.50"),
        )
        assert card.sample_size == 8 and card.org_count == 2
        assert card.unit == "m³"  # canonical spelling (units.py registry)
        assert card.date_from == date(2026, 3, 1) and card.date_to == date(2026, 3, 1)

    def test_unit_spellings_canonicalize_into_one_card(self) -> None:
        rows = [_row("org-a", price=str(10 + i), unit="m³") for i in range(4)]
        rows += [_row("org-b", price=str(50 + i), unit="m3") for i in range(4)]
        cards, _ = build_cards(rows, {"org-a": {Trade.ERDBAU}, "org-b": {Trade.ERDBAU}})
        assert len(cards) == 1  # "m³" and "m3" are the SAME canonical unit
        assert cards[0].unit == "m³"

    def test_date_window_is_min_max_of_all_samples(self) -> None:
        rows = [_row("org-a", price="10", when=date(2024, 1, 15))] * 4
        rows += [_row("org-b", price="20", when=date(2026, 6, 2))] * 4
        cards, _ = build_cards(rows, {"org-a": {Trade.ERDBAU}, "org-b": {Trade.ERDBAU}})
        assert (cards[0].date_from, cards[0].date_to) == (date(2024, 1, 15), date(2026, 6, 2))


class TestBuilderGuards:
    def test_single_org_never_yields_a_card(self) -> None:
        # 8 samples from ONE org: a "card" would be that client's price list.
        rows = [_row("org-a", price=str(p)) for p in range(10, 90, 10)]
        cards, counts = build_cards(rows, {"org-a": {Trade.ERDBAU}})
        assert cards == []
        assert counts.dropped_k_anonymity == 8

    def test_below_min_samples_never_yields_a_card(self) -> None:
        rows = [_row("org-a", price="10")] * 3 + [_row("org-b", price="20")] * 4
        cards, _ = build_cards(rows, {"org-a": {Trade.ERDBAU}, "org-b": {Trade.ERDBAU}})
        assert cards == []

    def test_out_of_scope_trade_is_dropped(self) -> None:
        # record resolves MAURER (LG 08) but the org consented ERDBAU only
        rows = [_row("org-a", price="10", gaeb="00.00.08.01.01", text="Mauerwerk")] * 8
        cards, counts = build_cards(rows, {"org-a": {Trade.ERDBAU}})
        assert cards == []
        assert counts.dropped_out_of_scope == 8

    def test_org_without_consent_is_dropped(self) -> None:
        rows = [_row("org-ghost", price="10")] * 8
        cards, counts = build_cards(rows, {"org-a": {Trade.ERDBAU}})
        assert cards == []
        assert counts.dropped_no_consent == 8

    def test_unknown_unit_is_dropped_never_coerced(self) -> None:
        rows = [_row("org-a", price="10", unit="xyz")] * 4
        rows += [_row("org-b", price="20", unit="xyz")] * 4
        cards, counts = build_cards(rows, {"org-a": {Trade.ERDBAU}, "org-b": {Trade.ERDBAU}})
        assert cards == []
        assert counts.dropped_unit == 8

    def test_card_aggregate_has_no_identifying_fields(self) -> None:
        """Structural anonymization: the aggregate TYPE cannot even carry
        text, GAEB codes, supplier, project or org references."""
        fields = {f.name for f in dataclasses.fields(CardAggregate)}
        assert fields == {
            "trade",
            "unit",
            "sample_size",
            "org_count",
            "price_low",
            "price_mid",
            "price_high",
            "date_from",
            "date_to",
        }
        # and every count is honest accounting
        counts = BuildCounts()
        assert "considered" in counts.summary() and "k_anonymity" in counts.summary()


# ---------------------------------------------------------------------------
# 3. Rebuild service — exact rebuild semantics (DB)
# ---------------------------------------------------------------------------


def _add_org(session, slug: str) -> Organization:
    org = Organization(name=f"Org {slug}", slug=slug)
    session.add(org)
    session.flush()
    return org


def _add_consent(session, org: Organization, trades: list[str]) -> None:
    session.add(
        OrgConsent(
            org_id=org.id,
            kind=CONSENT_KIND_SKILLS_CARDS,
            status=ConsentStatus.GRANTED,
            scope_trades=trades,
        )
    )


def _add_vault(
    session,
    org: Organization,
    *,
    prices: list[str],
    unit: str = "m3",
    text: str = "Erdarbeiten Aushub Baugrube",
    gaeb: str = "00.00.03.01.01",
) -> None:
    for p in prices:
        session.add(
            VaultRecord(
                org_id=org.id,
                position_text=text,
                gaeb_code=gaeb,
                unit=unit,
                price_raw=Decimal(p),
                date=date(2026, 3, 1),
                provenance={"source": "own_lv", "doc": "lv-2026"},
                quality=[],
            )
        )
    session.flush()


class TestRebuildService:
    def test_rebuild_builds_cards_from_consented_orgs_only(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            org_c = _add_org(session, "skills-c")  # NO consent — never included
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            _add_vault(session, org_c, prices=["999"])
            session.commit()

            report = rebuild_skills_cards(session)
            session.commit()

            assert report.orgs_active == 2
            assert report.cards_built == 1
            card = session.scalars(select(SkillsCard)).unique().one()
            assert card.trade == "Erdarbeiten" and card.unit == "m³"
            assert card.sample_size == 8 and card.org_count == 2

    def test_revocation_drops_the_org_on_the_next_rebuild(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            session.commit()
            rebuild_skills_cards(session)
            session.commit()

            # revoke org_b (consent §6: keine weitere Verarbeitung)
            consent_b = session.scalars(
                select(OrgConsent).where(
                    OrgConsent.org_id == org_b.id,
                    OrgConsent.kind == CONSENT_KIND_SKILLS_CARDS,
                )
            ).one()
            consent_b.status = ConsentStatus.REVOKED
            session.commit()

            report = rebuild_skills_cards(session)
            session.commit()
            assert report.orgs_active == 1
            # 4 records from ONE org stay below the k-anonymity guard —
            # the card is GONE, not degraded to a single-client price list.
            assert report.cards_built == 0
            assert session.scalars(select(SkillsCard)).unique().all() == []

    def test_empty_consent_world_clears_stale_cards(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            session.commit()
            rebuild_skills_cards(session)
            session.commit()
            assert session.scalars(select(SkillsCard)).unique().all()

            # every consent revoked => the card table must be empty (exact
            # rebuild semantics: never serve STALE cards)
            for consent in session.scalars(select(OrgConsent)).unique():
                consent.status = ConsentStatus.REVOKED
            session.commit()
            report = rebuild_skills_cards(session)
            session.commit()
            assert report.cards_built == 0
            assert session.scalars(select(SkillsCard)).unique().all() == []

    def test_lookup_card_finds_by_trade_and_canonical_unit(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            session.commit()
            rebuild_skills_cards(session)
            session.commit()

            ref = lookup_card(session, Trade.ERDBAU, "m³")
            assert ref is not None and ref.sample_size == 8
            assert ref.price_mid == Decimal("45.00")
            assert lookup_card(session, Trade.BETON, "m³") is None
            assert session.scalars(select(SkillsCard)).unique().one().trade == "Erdarbeiten"


# ---------------------------------------------------------------------------
# 4. Pricing agent overlay — reference + cold-start fill
# ---------------------------------------------------------------------------


class TestAgentOverlay:
    @pytest.fixture(autouse=True)
    def _clear_cache(self):
        _CACHE.clear()
        yield
        _CACHE.clear()

    def test_cold_start_fills_from_the_card_at_low_confidence(
        self, db_session_factory, db_isolation
    ):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            session.commit()
            rebuild_skills_cards(session)
            session.commit()

            # org_c has an EMPTY vault: no candidates => today: flagged.
            org_c = _add_org(session, "skills-c")
            session.commit()
            agent = PricingAgent(session, str(org_c.id))
            _CACHE.clear()
            suggestion = agent.suggest(
                PricingQuery(
                    position_text="Erdarbeiten Aushub Baugrube",
                    gaeb_code="00.00.03.01.01",
                    unit="m3",
                ),
                date(2026, 12, 1),
            )
            assert suggestion.mode == "skills_card"
            assert suggestion.price == Decimal("45.00")
            assert suggestion.confidence == 0.30
            assert "skills-card-cold-start" in suggestion.flags
            assert suggestion.citation is not None
            assert suggestion.citation["skills_card"]["trade"] == "Erdarbeiten"
            assert suggestion.citation["skills_card"]["sample_size"] == 8
            assert suggestion.candidates_used == 0

    def test_cached_cold_start_keeps_the_card(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_a = _add_org(session, "skills-a")
            org_b = _add_org(session, "skills-b")
            _add_consent(session, org_a, ["Erdarbeiten"])
            _add_consent(session, org_b, ["Erdarbeiten"])
            _add_vault(session, org_a, prices=["10", "20", "30", "40"])
            _add_vault(session, org_b, prices=["50", "60", "70", "80"])
            session.commit()
            rebuild_skills_cards(session)
            session.commit()

            org_c = _add_org(session, "skills-c")
            session.commit()
            agent = PricingAgent(session, str(org_c.id))
            _CACHE.clear()
            query = PricingQuery(
                position_text="Erdarbeiten Aushub Baugrube",
                gaeb_code="00.00.03.01.01",
                unit="m3",
            )
            first = agent.suggest(query, date(2026, 12, 1))
            second = agent.suggest(query, date(2026, 12, 1))
            assert second.cached is True
            assert second.mode == "skills_card"
            assert second.price == first.price
            assert second.skills_card is not None
            assert second.skills_card.price_mid == Decimal("45.00")

    def test_no_card_stays_a_loud_refusal(self, db_session_factory, db_isolation):
        with db_session_factory() as session:
            org_c = _add_org(session, "skills-c")
            session.commit()
            agent = PricingAgent(session, str(org_c.id))
            _CACHE.clear()
            suggestion = agent.suggest(
                PricingQuery(
                    position_text="Sonnenblumen pflanzen",  # resolves to no trade
                    gaeb_code=None,
                    unit="m3",
                ),
                date(2026, 12, 1),
            )
            assert suggestion.mode == "flagged"
            assert suggestion.price is None
            assert suggestion.skills_card is None


# ---------------------------------------------------------------------------
# 5. API — consent lifecycle (admin-gated, audited) + cards read
# ---------------------------------------------------------------------------


class TestConsentAPI:
    def test_get_before_consent_is_404_and_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        assert client.get("/api/v1/org/skills-consent").status_code == 401
        client.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        assert client.get("/api/v1/org/skills-consent").status_code == 404

    def test_admin_grant_persists_and_is_audited(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        client.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        r = client.put(
            "/api/v1/org/skills-consent",
            json={
                "trades": ["Erdarbeiten", "Abbrucharbeiten"],
                "consent_doc_ref": "consent-example-1",
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "granted"
        assert body["trades"] == ["Abbrucharbeiten", "Erdarbeiten"]  # sorted, unique
        assert body["revoked_at"] is None
        # GET agrees
        assert client.get("/api/v1/org/skills-consent").json()["status"] == "granted"
        # the consent mutation left an audit trail (P2 - belegt und prüfbar)
        with db_session_factory() as session:
            entries = (
                session.scalars(select(AuditLog).where(AuditLog.task_id == "skills-consent"))
                .unique()
                .all()
            )
        assert len(entries) == 1
        assert "GRANTED" in entries[0].summary
        assert "Erdarbeiten" in entries[0].summary

    def test_invalid_trade_is_a_422_naming_the_valid_values(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        client.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        r = client.put(
            "/api/v1/org/skills-consent",
            json={"trades": ["Erdarbeiten", "Fliegenbinden"]},
        )
        assert r.status_code == 422
        assert r.json()["detail"]["invalid"] == ["Fliegenbinden"]
        assert "Erdarbeiten" in r.json()["detail"]["valid"]

    def test_revoke_sets_status_and_timestamp(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        client.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        client.put("/api/v1/org/skills-consent", json={"trades": ["Erdarbeiten"]})
        r = client.post("/api/v1/org/skills-consent/revoke", json={"note": "Kunde widerruft"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "revoked"
        assert r.json()["revoked_at"] is not None

    def test_estimator_cannot_grant_the_org_consent(self, make_app):
        admin = make_app(jwt_secret=JWT_SECRET)
        admin.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        invited = admin.post(
            "/api/v1/team/invites", json={"email": "kalk@certus.example.com", "role": "estimator"}
        )
        assert invited.status_code == 201, invited.text
        estimator = make_app(jwt_secret=JWT_SECRET)
        accepted = estimator.post(
            "/api/v1/team/invites/accept",
            json={
                "token": invited.json()["accept_token"],
                "name": "Anna Kalkulatorin",
                "password": "Estimator-2026!",
            },
        )
        assert accepted.status_code in (200, 201), accepted.text
        r = estimator.put("/api/v1/org/skills-consent", json={"trades": ["Erdarbeiten"]})
        assert r.status_code == 403, r.text


class TestCardsAPI:
    def test_cards_endpoint_lists_anonymized_cards(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        client.post(
            "/api/v1/auth/register",
            json={"name": "Kim", "email": "kim@certus.example.com", "password": PASSWORD},
        )
        r = client.get("/api/v1/pricing/skills-cards")
        assert r.status_code == 200, r.text
        cards = r.json()
        # empty until the operator rebuild runs — the endpoint is honest
        assert isinstance(cards, list)

    def test_cards_endpoint_is_authenticated(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        assert client.get("/api/v1/pricing/skills-cards").status_code == 401
