"""German-market LV knowledge — R21 ancillary-cost
visibility.

Encodes rule R21 as a pure function over the ``StructuredTender``, following
the exact rulebook convention (signature, ``Violation`` construction) used by
``rulebook.py`` for R1–R20 and by ``knowledge_de_at.py`` for R15–R18. It is
registered in ``rulebook.py``'s catalog/dispatch.

PARAPHRASE ONLY — no verbatim standard text. DIN 18299 and VOB/B (DIN 1961)
are licensed publications (DIN Media AGB §5.6); this module therefore encodes
paraphrased, standard-level knowledge ONLY: standards are cited at standard
level ("DIN 18299", "VOB/B (DIN 1961)"), never clause-by-clause. No full text is included.

CRITICAL PRODUCT CONSTRAINT: the pricing semantics of
ancillary/disposal cost items (implied-by-reference per the DIN 18299
pattern vs percentage surcharge) differs between
contracts. This rule encodes NO pricing semantics whatsoever — it is
a pure VISIBILITY rule: positions whose wording looks like ancillary /
disposal cost items are surfaced for HUMAN review, marked explicitly as
"semantics not decided".

CRITICAL SAFETY RULE: this rule emits **INFO only — never KO, never
WARNING** — so the export gate (``ComplianceReport.export_blocked`` /
``assert_exportable``) behaviour is unchanged. A reviewer sees the flagged
positions and decides.

Market scope: DE only — the indicators reflect German-market LV wording
(DIN 18299 / VOB/B context); no Austrian relevance is claimed.
"""

from __future__ import annotations

import re
from datetime import datetime

from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import SupplierQuote
from spec.contracts.tender import Position, StructuredTender

# ---------------------------------------------------------------------------
# Rule code
# ---------------------------------------------------------------------------

R21 = "COMPLETENESS_IMPLIED_ANCILLARY_COST"

# ---------------------------------------------------------------------------
# Sources (provenance for every rule_reference below)
# ---------------------------------------------------------------------------

SOURCES: tuple[str, ...] = (
    (
        "DIN 18299 — Allgemeine Regelungen für Bauarbeiten aller Art "
        "(Vergabe- und Vertragsmodul; Neben-/Sonderkosten-Positionen im "
        "Leistungsverzeichnis); PARAPHRASE auf Standard-Ebene: kein Wortlaut, "
        "keine Klauselzitate"
    ),
    (
        "VOB/B (DIN 1961) — Vergabe- und Vertragsordnung für Bauleistungen, "
        "Teil B (Vertragsordnung); PARAPHRASE auf Standard-Ebene: kein "
        "Wortlaut, keine Paragraphenzitate"
    ),
    ("DIN Media AGB §5.6 (Lizenzpflicht des Normtextes); hier wird kein Normtext wiedergegeben"),
)

_SRC_DIN_VOB = SOURCES[0] + "; " + SOURCES[1]

# ---------------------------------------------------------------------------
# Curated indicator table
# ---------------------------------------------------------------------------

#: Curated German ancillary-cost indicators for DE-market LV wording. Keys
#: are umlaut-normalised lowercase stems; values are human-readable display
#: forms for the violation message. Deliberately HIGH PRECISION, low recall:
#: the goal is reviewer visibility of ancillary/disposal-cost-adjacent
#: positions, not completeness. Generic surcharge wording ("Zuschlag",
#: "Pauschale") and bare work material ("Kleber") are intentionally absent.
ANCILLARY_COST_INDICATORS: dict[str, str] = {
    "entsorgung": "Entsorgung",
    "altmaterial": "Altmaterial",
    "anfallend": "anfallendes Material",
    "kleinmaterial": "Kleinmaterial",
    "restmuell": "Restmüll",
    "sondermuell": "Sondermüll",
    "altkleber": "Altkleber",
    "nebenkosten": "Nebenkosten",
    "sonderkosten": "Sonderkosten",
}

#: Compiled word-boundary pattern per indicator, in table order. German
#: morphology continues stems into inflections and suffix compounds
#: ("anfallendes", "Entsorgungskosten", "Altmaterialentsorgung"), so only
#: the leading boundary is anchored. Prefix compounds ("Abfallentsorgung")
#: therefore do NOT match — a deliberate precision choice.
_ANCILLARY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (indicator, re.compile(rf"\b{re.escape(indicator)}")) for indicator in ANCILLARY_COST_INDICATORS
)


def _normalise(text: str) -> str:
    """Lowercase + umlaut transliteration so 'Restmüll' matches 'restmuell'."""
    for src, dst in (
        ("ä", "ae"),
        ("ö", "oe"),
        ("ü", "ue"),
        ("ß", "ss"),
        ("Ä", "ae"),
        ("Ö", "oe"),
        ("Ü", "ue"),
    ):
        text = text.replace(src, dst)
    return text.lower()


def _position_text(p: Position) -> str:
    return f"{p.kurztext} {p.langtext or ''}"


# ---------------------------------------------------------------------------
# R21 — COMPLETENESS_IMPLIED_ANCILLARY_COST (INFO, DE only)
# ---------------------------------------------------------------------------


def _r21(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Ancillary-cost-adjacent positions need human review (INFO, DE only).

    One INFO violation per matching position (dedup by position): the first
    matching indicator wins, multiple indicators on one position do not
    stack. Emits no pricing semantics — the implied-by-reference vs
    surcharge question stays open because contracts differ.
    """
    del plv, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for p in tender.positions:
        norm = _normalise(_position_text(p))
        hit = next(
            ((ind, rx) for ind, rx in _ANCILLARY_PATTERNS if rx.search(norm)),
            None,
        )
        if hit is None:
            continue
        indicator, pattern = hit
        display = ANCILLARY_COST_INDICATORS[indicator]
        field = "kurztext" if pattern.search(_normalise(p.kurztext)) else "langtext"
        violations.append(
            Violation(
                code=R21,
                severity=Severity.INFO,
                domain=RuleDomain.COMPLETENESS,
                message=(
                    f"Position {p.position_number} ist nebenkostenrelevant "
                    f"({display}): Neben-/Sonderkosten-Bezug erkannt. Die "
                    "Kalkulationssemantik (implizite Anrechnung nach dem "
                    "DIN-18299-Muster oder Zuschlagsabrechnung) ist offen bis "
                    "zur Bestätigung durch den Kunden. Prüfen Sie die "
                    "Position manuell."
                ),
                position_number=p.position_number,
                field_path=f"positions[{p.position_number}].{field}",
                rule_reference=_SRC_DIN_VOB,
                observed=f"Neben-/Sonderkosten-Indikator im Positionstext: {display}",
                expected=(
                    "Position von einem Menschen geprüft; Neben-/Sonderkosten-"
                    "Semantik mit dem Kunden geklärt"
                ),
                remediation=(
                    "Position manuell prüfen lassen und mit dem Kunden klären, "
                    "ob die Leistung implizit über Verweiskalkulation (DIN 18299) "
                    "oder als Zuschlag abgerechnet wird. Die Semantik ist offen "
                    "bis zur Kundenbestätigung."
                ),
            )
        )
    return violations


__all__ = [
    "ANCILLARY_COST_INDICATORS",
    "R21",
    "SOURCES",
]
