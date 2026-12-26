"""WS-5 i18n: completeness, English-leakage and string freeze.

- COMPLETENESS: every locale carries EXACTLY the canonical de key set.
- NO-ENGLISH-LEAKAGE (de): a German value that is byte-identical to its
  English translation must be allowlisted (proper nouns / neutral tokens);
  everything else is treated as untranslated leakage.
- FREEZE: locale files are hash-pinned per release via freeze_manifest.json;
  drift fails (the same gate runs in CI).
"""

from __future__ import annotations

import json
import os

import pytest

from core.i18n import (
    CANONICAL_LOCALE,
    LOCALE_DIR,
    SUPPORTED_LOCALES,
    available_locales,
    catalog,
    render_email_template,
    translate,
)

ALLOWLIST = {  # identical in every language by design
    "app.name",
    "common.none",  # em-dash placeholder
    "common.optional",
    "common.status",
    "common.details",
    "common.next",
    "severity.KO",
    "item.Grundposition",  # Austrian tender terminology stays German
    "item.Eventualposition",
    "item.Pauschalposition",
    "item.Zuschlagsposition",
    "discovery.cpv",  # CPV code system (proper noun)
    "discovery.sourceTed",  # TED portal name
    "discovery.sourceUsp",  # USP portal name
    "discovery.sourceEforms",  # eForms standard name
    "nav.discovery",  # Discovery feature name (product proper noun)
    "nav.team",  # "Team" is the German B2B loanword, identical by design
    "team.col.name",  # "Name" is German, identical by coincidence
    "team.col.status",  # neutral status token, identical by design
    "team.role.admin",  # "Admin" is the German B2B loanword, identical by design
    "team.role.reviewer",  # "Reviewer" is the German B2B loanword, identical by design
    "pricing.calibration.status.ok",  # neutral status token, identical by design
    "pricing.atlas.material",  # "Material" is the German loanword, identical by design
    "ps.atlas.column",  # Atlas (proper noun)
    "ps.atlas.noRange",  # em-dash placeholder
    "vault.col.gaeb",  # GAEB standard (proper noun)
    "pricing.citation.gaeb",  # GAEB standard (proper noun)
    "review.col.position",  # "Position" is German, identical by coincidence
}


def _load(name: str) -> dict:
    with open(os.path.join(LOCALE_DIR, name), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def de_catalog() -> dict:
    return _load("de.json")


class TestCompleteness:
    @pytest.mark.parametrize(
        "locale", [line for line in SUPPORTED_LOCALES if line != CANONICAL_LOCALE]
    )
    def test_no_missing_keys_vs_canonical(self, de_catalog, locale):
        other = _load(f"{locale}.json")
        missing = set(de_catalog) - set(other)
        extra = set(other) - set(de_catalog)
        assert not missing, f"{locale} missing keys: {sorted(missing)}"
        assert not extra, f"{locale} has extra keys: {sorted(extra)}"

    def test_all_values_nonempty(self):
        for locale in SUPPORTED_LOCALES:
            table = _load(f"{locale}.json")
            empty = [k for k, v in table.items() if not str(v).strip()]
            assert not empty, f"{locale}: empty values {empty}"

    def test_backend_and_email_namespaces_present(self, de_catalog):
        assert any(k.startswith("backend.") for k in de_catalog)
        assert any(k.startswith("email.") for k in de_catalog)


class TestNoEnglishLeakageInDe:
    def test_de_values_differ_from_en_unless_allowlisted(self):
        de_cat = _load("de.json")
        en_cat = _load("en.json")
        leaked = [k for k, v in de_cat.items() if k not in ALLOWLIST and v == en_cat.get(k)]
        assert not leaked, f"English leaked into de: {leaked}"

    def test_german_umlauts_actually_used_in_de(self, de_catalog):
        """The canonical catalogue must be real German, not ASCII stubs."""
        sample = [v for k, v in de_catalog.items() if k.startswith(("gate.", "email."))]
        assert sample
        assert any(c in "".join(sample) for c in "üäöß")


class TestFreeze:
    def test_freeze_manifest_covers_every_locale_file(self):
        from scripts.check_string_freeze import check

        # the manifest committed with this wave must match the files exactly
        problems = check()
        assert problems == []

    def test_gate_detects_drift(self, tmp_path, monkeypatch):
        """A one-byte change to any frozen file must fail the gate."""
        import scripts.check_string_freeze as gate

        manifest = gate.load_manifest()
        name = "en.json"
        monkeypatch.setattr(gate, "MANIFEST", str(tmp_path / "m.json"))
        broken = {"release": manifest["release"], "files": dict(manifest["files"])}
        broken["files"][name] = "0" * 64
        import json as _json

        (tmp_path / "m.json").write_text(_json.dumps(broken), encoding="utf-8")
        problems = gate.check()
        assert any(p.startswith("frozen_string_drift:" + name) for p in problems)


class TestBackendTranslator:
    def test_translate_de_canonical(self):
        assert translate("backend.error.unauthorized") == "Nicht angemeldet."

    def test_translate_locale_switch(self):
        en = translate("backend.billing.disabled", locale="en")
        fr = translate("backend.billing.disabled", locale="fr")
        assert en == "Billing is disabled."
        assert fr == "La facturation est désactivée."

    def test_unknown_key_falls_back_to_key_itself(self):
        assert translate("backend.no.such.key") == "backend.no.such.key"
        assert translate("backend.no.such.key", locale="fr") == "backend.no.such.key"

    def test_unknown_locale_falls_back_to_de(self):
        assert translate("backend.error.unauthorized", locale="xx") == "Nicht angemeldet."

    def test_email_rfq_rendering_all_locales(self):
        for locale in SUPPORTED_LOCALES:
            mail = render_email_template(
                "rfq",
                locale,
                reference="LV-42/26",
                project="Bauhof Nord",
                due_date="01.10.2026",
                sender="office@certus.example.com",
            )
            assert mail["subject"]
            assert "LV-42/26" in mail["subject"]
            assert "Bauhof Nord" in mail["intro"]
            assert "\n" in mail["signature"]

    def test_reminder_template(self):
        mail = render_email_template("reminder", "it", reference="LV-7", due_date="2026-09-30")
        assert "LV-7" in mail["body"]

    def test_unknown_template_raises(self):
        with pytest.raises(KeyError):
            render_email_template("newsletter", "de")

    def test_available_locales_lists_all_four(self):
        assert set(available_locales()) >= {"de", "en", "fr", "it"}

    def test_catalog_is_a_copy(self):
        cat = catalog("de")
        cat["injected"] = True
        assert "injected" not in catalog("de")
