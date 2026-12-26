"""Wave 3a (Superform sprint) — German/Austrian disposal-regulation knowledge.

Encodes four domain-knowledge compliance rules (R15–R18) as pure functions over
the ``StructuredTender``, following the exact rulebook convention (signature,
``Violation`` construction) used by ``rulebook.py`` for R1–R14. They are
registered in ``rulebook.py``'s catalog/dispatch.

CRITICAL SAFETY RULE: these rules emit **WARNING or INFO only — never KO** —
so the export gate (``ComplianceReport.export_blocked`` / ``assert_exportable``)
behaviour is unchanged.

Domain tag: the frozen ``RuleDomain`` enum has no WASTE member, so the waste
category is encoded in the ``WASTE_*`` rule-code prefix and the violations use
``RuleDomain.COMPLETENESS`` (missing disposal-compliance metadata).

Statutory accuracy note (AltholzV, verified against the statute text): the
Altholzkategorien are **A I–A IV plus PCB-Altholz as a separate category**
(§ 2 Z 4 iVm Anhang III AltholzV); "A V" is the common industry shorthand for
PCB-Altholz and is accepted as a category token (``ALTHOLZ_CATEGORY_ALIASES``).
A IV is regularly hazardous waste (AVV 17 02 04*); PCB-Altholz is disposed of
as Sonderabfall. In case of doubt, allocation goes to the next-higher category.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import SupplierQuote
from spec.contracts.tender import Position, StructuredTender

# ---------------------------------------------------------------------------
# Sources (provenance for every rule_reference below)
# ---------------------------------------------------------------------------

SOURCES: tuple[str, ...] = (
    (
        "AVV/EAK — Europäisches Abfallverzeichnis, Kapitel 17 (Abfälle aus dem "
        "Abbruch und Rückbau von Gebäuden sowie sonstige Bau- und Abbruchabfälle); "
        "AT: Abfallverzeichnisverordnung idgF"
    ),
    (
        "LAGA Mitteilung 20 — Einbau-/Zuordnungsklassen Z0–Z2 für mineralische "
        "Abfälle (DE); überholt mit EBV-2023 (Ersatzbaustoffverordnung, "
        "Mantelverordnung-Paket, in Kraft 2023-08-01; BM-/RC-Klassen — cf. "
        "domains/construction/domain_knowledge D2 corpus)"
    ),
    (
        "AltholzV — Verordnung über Anforderungen an die Verwertung und Beseitigung "
        "von Altholz, BGBl. I S. 3302 idgF: Altholzkategorien A I–A IV und "
        "PCB-Altholz (Anhang III); Deklaration nach Kategorie und Menge (§ 11)"
    ),
    (
        "DepV — Deponieverordnung (AT), BGBl. II Nr. 164/2008 idgF: Deponieklassen "
        "DK 0–DK 5; (DE Deponieverordnung: DK 0, DK I–III)"
    ),
    (
        "EBV — Entsorgungsbeweisverordnung (AT) idgF; AWG 2002 §§ 14 f. "
        "(Entsorgungsnachweis- und Andienungspflicht für gefährliche Abfälle); "
        "ARCHITECTURE_v3.1 D10 (Sonderabfall-Routing)"
    ),
)

_SRC_LAGA = SOURCES[0] + "; " + SOURCES[1]
_SRC_ALTHOLZ = SOURCES[2]
_SRC_DEP = SOURCES[3]
_SRC_EBV = SOURCES[4]

# ---------------------------------------------------------------------------
# Curated data tables
# ---------------------------------------------------------------------------

#: AVV/EAK chapter 17 — four-digit groups (Abfallverzeichnis Kapitel 17).
AVV_CHAPTER_17: dict[str, str] = {
    "17 01": "Beton, Ziegel, Kacheln, Fliesen und Keramik",
    "17 02": "Holz, Glas und Kunststoff",
    "17 03": "Bitumen, Teer und teerhaltige Produkte",
    "17 04": "Metalle (einschließlich Legierungen)",
    "17 05": "Boden (einschließlich Aushub von verunreinigtem Boden), Steine und Schlacke",
    "17 06": "Isoliermaterialien und asbesthaltige Baumaterialien",
    "17 07": "Gemische aus Beton, Ziegeln, Kacheln, Fliesen und Keramik",
    "17 08": "Gipshaltige Baumaterialien",
    "17 09": "Sonstige Abfälle aus dem Abbruch und Rückbau von Gebäuden",
}

#: Curated six-digit AVV codes for demolition/abatement positions. A trailing
#: ``*`` marks a gefährlicher Abfall (hazardous) per the AVV.
AVV_WASTE_CODES: dict[str, str] = {
    "17 01 01": "Beton sowie Betonabbruch",
    "17 01 02": "Ziegel",
    "17 01 03": "Kacheln, Fliesen und Keramik",
    "17 02 01": "Holz",
    "17 02 02": "Glas",
    "17 02 03": "Kunststoff",
    "17 02 04*": "Altholz mit Holzschutzmitteln behandelt (gefährlich)",
    "17 03 01": "Asphaltabfälle",
    "17 03 02*": "Teer und teerhaltige Produkte (gefährlich)",
    "17 04 05": "Eisen und Stahl",
    "17 04 07": "Gemische aus Metallen",
    "17 05 01*": "Boden und Steine, die gefährliche Stoffe enthalten (gefährlich)",
    "17 05 04": "Boden und Steine, ausgenommen 17 05 01*",
    "17 06 01*": "Isoliermaterialien, die Asbest enthalten (gefährlich)",
    "17 06 03*": "Sonstige Isoliermaterialien, die gefährliche Stoffe enthalten (gefährlich)",
    "17 06 04": "Isoliermaterialien, ausgenommen 17 06 01* und 17 06 03*",
    "17 09 04*": "Gemische aus Bau- und Abbruchabfällen, die gefährliche "
    "Stoffe enthalten (gefährlich)",
}

#: AltholzV Altholzkategorien (Anhang III). PCB-Altholz is a SEPARATE statute
#: category — not "A V" (that is the common industry shorthand, see aliases).
ALTHOLZ_CATEGORIES: dict[str, str] = {
    "A I": "Naturbelassenes oder mechanisch bearbeitetes Altholz, praktisch nicht verunreinigt",
    "A II": "Verarbeitetes Altholz (verleimt, gestrichen, lackiert, "
    "beschichtet) ohne halogenorganische Verbindungen und ohne Holzschutzmittel",
    "A III": "Altholz mit halogenorganischen Verbindungen in der Beschichtung, "
    "ohne Holzschutzmittel",
    "A IV": "Mit Holzschutzmitteln behandeltes Altholz (z. B. Bahnschwellen, "
    "Fenster, Zäune); regelmäßig gefährlicher Abfall (AVV 17 02 04*)",
    "PCB-Altholz": "PCB-haltiges Altholz; Beseitigung als Sonderabfall",
}

#: Industry shorthand "A V" = PCB-Altholz (accepted category token).
ALTHOLZ_CATEGORY_ALIASES: dict[str, str] = {"A V": "PCB-Altholz"}

#: Categories with Sonderabfall-relevance (higher-visibility wording).
ALTHOLZ_SONDERABFALL: frozenset[str] = frozenset({"A IV", "PCB-Altholz"})

#: AT DepV Deponieklassen (DK 0–DK 5).
DEPONIEKLASSEN: dict[str, str] = {
    "DK 0": "Inertabfälle mit keinem Wasserkontakt",
    "DK 1": "Inertabfälle (mit Wasserkontakt)",
    "DK 2": "Baureststoffe (mineralische Baurestmassen)",
    "DK 3": "Massenabfälle, biologisch behandelbar (Bauschutt organik)",
    "DK 4": "Reststoffe",
    "DK 5": "Sonderabfälle",
}

#: LAGA M20 Einbau-/Zuordnungsklassen für mineralische Abfälle (DE; pre-EBV,
#: obsolete seit 2023-08-01, superseded by the EBV BM-/RC-Klassen).
LAGA_M20_CLASSES: dict[str, str] = {
    "Z0": "Einbauklasse Z0 (unbelastetes Bodenmaterial)",
    "Z0*": "Einbauklasse Z0* (leicht belastetes Bodenmaterial)",
    "Z1": "Einbauklasse Z1",
    "Z1.1": "Einbauklasse Z1.1",
    "Z1.2": "Einbauklasse Z1.2 (kontaminierter Boden)",
    "Z2": "Einbauklasse Z2",
}

# ---------------------------------------------------------------------------
# Keyword matchers (case-insensitive, umlaut-normalised substrings)
# ---------------------------------------------------------------------------

#: Normalised keyword -> human-readable display form.
_DISPLAY: dict[str, str] = {
    "abbruch": "Abbruch",
    "rueckbau": "Rückbau",
    "entsorgung": "Entsorgung",
    "demontage": "Demontage",
    "altholz": "Altholz",
    "bodenaushub": "Bodenaushub",
    "holzabbau": "Holzabbau",
    "ausbau von holz": "Ausbau von Holz",
    "sonderabfall": "Sonderabfall",
    "gefaehrlich": "gefährlich",
    "asbest": "Asbest",
    "pcb": "PCB",
    "schwermetallbelastet": "schwermetallbelastet",
    "kohlenwasserstoffbelastet": "kohlenwasserstoffbelastet",
}

#: R15/R17 — disposal / disassembly wording.
_DISPOSAL_KEYWORDS: tuple[str, ...] = (
    "abbruch",
    "rueckbau",
    "entsorgung",
    "demontage",
    "altholz",
    "bodenaushub",
)

#: R16 — wood-disposal wording.
_WOOD_DISPOSAL_KEYWORDS: tuple[str, ...] = ("altholz", "holzabbau", "ausbau von holz")

#: R16 — indicators that the wood is A IV / PCB-Altholz territory.
_HAZARDOUS_WOOD_INDICATORS: tuple[str, ...] = (
    "pcb",
    "pcp",
    "lindan",
    "holzschutzmittel",
    "halogenorganisch",
)

#: R18 — hazardous-fraction wording (EBV disposal-proof).
_HAZARDOUS_KEYWORDS: tuple[str, ...] = (
    "sonderabfall",
    "gefaehrlich",
    "asbest",
    "pcb",
    "schwermetallbelastet",
    "kohlenwasserstoffbelastet",
)

#: R15 — plausible AVV chapter hint per material term (checked in order).
_MATERIAL_HINTS: tuple[tuple[str, str], ...] = (
    ("altholz", "17 02"),
    ("bodenaushub", "17 05"),
    ("beton", "17 01"),
    ("ziegel", "17 01"),
    ("asbest", "17 06"),
    ("isolier", "17 06"),
)

#: AVV waste-code token, e.g. "17 01 01", "170101", "17-01-01", "17.01.01",
#: "AVV 17 09" (chapter-level also accepted).
_AVV_CODE_RE: re.Pattern[str] = re.compile(r"\b17[ .\-/]?0[1-9](?:[ .\-/]?\d{2})?\b")

#: Altholz category token, e.g. "A I" .. "A IV" and the shorthand "A V".
_ALTHOLZ_CAT_RE: re.Pattern[str] = re.compile(r"\bA\s?(?:I{1,3}|IV|V)\b")

#: Deponieklasse token, e.g. "DK 0".."DK 5" (AT) or "DK I".."DK III" (DE).
_DK_RE: re.Pattern[str] = re.compile(r"\bDK\s?[-–]?\s?(?:0|[1-5]|I{1,3})\b", re.IGNORECASE)

#: Long-form "Deponieklasse 3" / "Deponieklasse II".
_DEPONIEKLASSE_RE: re.Pattern[str] = re.compile(
    r"\bDeponieklasse\s?[-–]?\s?(?:0|[1-5]|I{1,3})\b", re.IGNORECASE
)

#: R17 — quantity above this tonnage without a Deponieklasse escalates INFO->WARNING.
_DK_WARNING_TONNES: Decimal = Decimal(100)

#: R17 — units measured in tonnes (case-insensitive).
_TONNE_UNITS: frozenset[str] = frozenset({"T", "TO"})


def _normalise(text: str) -> str:
    """Lowercase + umlaut transliteration so 'Rückbau' matches 'rueckbau'."""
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


def _field_of(p: Position, needle: str) -> str:
    """Which field carries the match — for the audit field_path."""
    if needle in _normalise(p.kurztext):
        return "kurztext"
    return "langtext"


def _kw_display(keyword: str) -> str:
    return _DISPLAY.get(keyword, keyword)


def _has_avv_code(p: Position) -> bool:
    return _AVV_CODE_RE.search(_position_text(p)) is not None


def _has_altholz_category(p: Position) -> bool:
    return _ALTHOLZ_CAT_RE.search(_position_text(p)) is not None or (
        "pcb-altholz" in _normalise(_position_text(p))
    )


def _has_deponieklasse(p: Position) -> bool:
    text = _position_text(p)
    return _DK_RE.search(text) is not None or _DEPONIEKLASSE_RE.search(text) is not None


def _avv_hint(norm: str) -> str:
    for term, chapter in _MATERIAL_HINTS:
        if term in norm:
            return chapter
    return "17 09"


# ---------------------------------------------------------------------------
# R15 — WASTE_LAGA_M20_AVV_CODE_MISSING (INFO)
# ---------------------------------------------------------------------------


def waste_avv_class(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Disposal-worded positions without an AVV/LAGA waste-class token (INFO)."""
    del plv, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for p in tender.positions:
        text = _position_text(p)
        norm = _normalise(text)
        keyword = next((kw for kw in _DISPOSAL_KEYWORDS if kw in norm), None)
        if keyword is None or _has_avv_code(p):
            continue
        chapter = _avv_hint(norm)
        hint = f" Vermutlich AVV-Kapitel {chapter} ({AVV_CHAPTER_17[chapter]})."
        violations.append(
            Violation(
                code="WASTE_LAGA_M20_AVV_CODE_MISSING",
                severity=Severity.INFO,
                domain=RuleDomain.COMPLETENESS,
                message=(
                    f"Position {p.position_number} entsorgungsrelevant "
                    f"({_kw_display(keyword)}), aber ohne AVV-/LAGA-Abfallklasse. "
                    "Abfallverzeichnis-Code (AVV 17 xx xx) bzw. LAGA-M20-Klasse vor dem "
                    f"Entsorgungsrouting zuweisen.{hint}"
                ),
                position_number=p.position_number,
                field_path=f"positions[{p.position_number}].{_field_of(p, keyword)}",
                rule_reference=_SRC_LAGA,
                observed=f"kein AVV-Abfallcode im Positionstext (Stichwort: {_kw_display(keyword)})",
                expected="AVV-Abfallcode (17 xx xx) bzw. LAGA-M20-Klasse zugewiesen",
                remediation=(
                    "AVV-Abfallcode der Position zuweisen (Kapitel-Verzeichnis AVV 17); "
                    "mineralische Fraktionen (DE) zusätzlich nach LAGA M20 bzw. "
                    "EBV-2023-Klasse (BM/RC) einstufen"
                ),
            )
        )
    return violations


# ---------------------------------------------------------------------------
# R16 — WASTE_ALTHOLZ_CATEGORY_MISSING (WARNING)
# ---------------------------------------------------------------------------


def waste_altholz_category(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Wood-disposal positions without an AltholzV category token (WARNING)."""
    del plv, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for p in tender.positions:
        text = _position_text(p)
        norm = _normalise(text)
        keyword = next((kw for kw in _WOOD_DISPOSAL_KEYWORDS if kw in norm), None)
        if keyword is None or _has_altholz_category(p):
            continue
        hazardous = any(ind in norm for ind in _HAZARDOUS_WOOD_INDICATORS)
        if hazardous:
            message = (
                f"Position {p.position_number}: Altholz mit Schadstoff-Bezug "
                f"({_kw_display(keyword)}) ohne Altholzkategorie. Altholzkategorie gemäß "
                "AltholzV zuweisen — A IV (Holzschutzmittel; regelmäßig gefährlicher Abfall, "
                "AVV 17 02 04*) und PCB-Altholz sind Sonderabfall (Sonderabfall-Deponierung)."
            )
            observed = (
                f"Altholz-Stichwort {_kw_display(keyword)} ohne Kategorieangabe; "
                "Schadstoff-Bezug im Text"
            )
            remediation = (
                "Altholzkategorie zuweisen; A IV/PCB-Altholz → Sonderabfall-Entsorgung mit "
                "Entsorgungsnachweis/Andienung (EBV) einplanen; im Zweifel nächsthöhere Kategorie"
            )
        else:
            message = (
                f"Position {p.position_number}: Altholz ({_kw_display(keyword)}) ohne "
                "Altholzkategorie. Altholzkategorie (A I–A IV bzw. PCB-Altholz) gemäß "
                "AltholzV vor dem Entsorgungsrouting zuweisen; Deklaration nach Kategorie "
                "und Menge (§ 11 AltholzV)."
            )
            observed = f"Altholz-Stichwort {_kw_display(keyword)} ohne Kategorieangabe"
            remediation = (
                "Altholzkategorie zuweisen (A I naturbelassen, A II verarbeitet unbehandelt, "
                "A III halogenorganische Beschichtung ohne Holzschutzmittel, A IV "
                "Holzschutzmittel, PCB-Altholz); im Zweifel nächsthöhere Kategorie"
            )
        violations.append(
            Violation(
                code="WASTE_ALTHOLZ_CATEGORY_MISSING",
                severity=Severity.WARNING,
                domain=RuleDomain.COMPLETENESS,
                message=message,
                position_number=p.position_number,
                field_path=f"positions[{p.position_number}].{_field_of(p, keyword)}",
                rule_reference=_SRC_ALTHOLZ,
                observed=observed,
                expected="Altholzkategorie A I–A IV bzw. PCB-Altholz zugewiesen",
                remediation=remediation,
            )
        )
    return violations


# ---------------------------------------------------------------------------
# R17 — WASTE_DEPONIEKLASSE_MISSING (INFO / WARNING > 100 t)
# ---------------------------------------------------------------------------


def waste_deponieklasse(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Disposal positions without a target Deponieklasse (INFO; > 100 t WARNING)."""
    del plv, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for p in tender.positions:
        text = _position_text(p)
        norm = _normalise(text)
        keyword = next((kw for kw in _DISPOSAL_KEYWORDS if kw in norm), None)
        if keyword is None or _has_deponieklasse(p):
            continue
        heavy = p.unit.upper() in _TONNE_UNITS and p.quantity > _DK_WARNING_TONNES
        if heavy:
            message = (
                f"Position {p.position_number}: Abbruch-/Entsorgungsmenge {p.quantity} "
                f"{p.unit} ohne Ziel-Deponieklasse. Deponieklasse (DK 0–DK 5) gemäß DepV "
                "zuweisen."
            )
            remediation = (
                "Ziel-Deponieklasse je Fraktion gemäß DepV bestimmen (z. B. mineralische "
                "Baurestmassen → DK 2 Baureststoffe; biologisch behandelbare Massenabfälle "
                "→ DK 3); Zieldeponie im Entsorgungskonzept verankern"
            )
        else:
            message = (
                f"Position {p.position_number} entsorgungsrelevant "
                f"({_kw_display(keyword)}) ohne Ziel-Deponieklasse. Ziel-Deponieklasse "
                "(DK 0–DK 5) gemäß DepV zuweisen."
            )
            remediation = (
                "Ziel-Deponieklasse gemäß DepV zuweisen (DK 0 Inert ohne Wasserkontakt, "
                "DK 1 Inert, DK 2 Baureststoffe, DK 3 biologisch behandelbar, DK 4 "
                "Reststoff, DK 5 Sonderabfall)"
            )
        violations.append(
            Violation(
                code="WASTE_DEPONIEKLASSE_MISSING",
                severity=Severity.WARNING if heavy else Severity.INFO,
                domain=RuleDomain.COMPLETENESS,
                message=message,
                position_number=p.position_number,
                field_path=f"positions[{p.position_number}].{_field_of(p, keyword)}",
                rule_reference=_SRC_DEP,
                observed=f"kein Ziel-Deponieklasse-Vermerk (Menge {p.quantity} {p.unit})",
                expected="Deponieklasse DK 0–DK 5 (AT) bzw. DK 0/DK I–III (DE) zugewiesen",
                remediation=remediation,
            )
        )
    return violations


# ---------------------------------------------------------------------------
# R18 — WASTE_EBV_DISPOSAL_PROOF_REQUIRED (WARNING)
# ---------------------------------------------------------------------------


def waste_ebv_disposal_proof(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None,
    preisspiegel: Preisspiegel | None,
    quotes: list[SupplierQuote] | None,
    now: datetime | None,
) -> list[Violation]:
    """Hazardous-fraction wording requires EBV disposal-proof routing (WARNING)."""
    del plv, unpriced_ids, preisspiegel, quotes, now
    violations: list[Violation] = []
    for p in tender.positions:
        norm = _normalise(_position_text(p))
        keyword = next((kw for kw in _HAZARDOUS_KEYWORDS if kw in norm), None)
        if keyword is None:
            continue
        violations.append(
            Violation(
                code="WASTE_EBV_DISPOSAL_PROOF_REQUIRED",
                severity=Severity.WARNING,
                domain=RuleDomain.COMPLETENESS,
                message=(
                    f"Position {p.position_number} mit gefährlichem Abfall "
                    f"({_kw_display(keyword)}): Entsorgungsnachweis/Andienung gemäß "
                    "Entsorgungsbeweisverordnung (EBV) erforderlich; Sonderabfall-Routing "
                    "gemäß ARCHITECTURE_v3.1 D10 anwenden."
                ),
                position_number=p.position_number,
                field_path=f"positions[{p.position_number}].{_field_of(p, keyword)}",
                rule_reference=_SRC_EBV,
                observed=f"gefährlich-Abfall-Stichwort im Positionstext: {_kw_display(keyword)}",
                expected=(
                    "Entsorgungsnachweis (EBV) sichergestellt; Andienung an die zuständige "
                    "Landesabfallbehörde"
                ),
                remediation=(
                    "Entsorgungsnachweis vor Angebotsabgabe verankern; zugelassenes "
                    "Sonderabfall-Entsorgungsunternehmen beauftragen; Andienungspflichten "
                    "der Landesabfallbehörde prüfen"
                ),
            )
        )
    return violations


#: The four waste-knowledge rule functions in rulebook order (R15–R18). They
#: are ALSO registered in the T07 rulebook dispatch (``rulebook.py``) — this
#: list exists as an opt-in module-level handle for callers that want to run
#: the knowledge rules without the full rulebook.
WASTE_KNOWLEDGE_RULES: list[Callable[..., list[Violation]]] = [
    waste_avv_class,
    waste_altholz_category,
    waste_deponieklasse,
    waste_ebv_disposal_proof,
]

__all__ = [
    "ALTHOLZ_CATEGORIES",
    "ALTHOLZ_CATEGORY_ALIASES",
    "ALTHOLZ_SONDERABFALL",
    "AVV_CHAPTER_17",
    "AVV_WASTE_CODES",
    "DEPONIEKLASSEN",
    "LAGA_M20_CLASSES",
    "SOURCES",
    "WASTE_KNOWLEDGE_RULES",
    "waste_altholz_category",
    "waste_avv_class",
    "waste_deponieklasse",
    "waste_ebv_disposal_proof",
]
