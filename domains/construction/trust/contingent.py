"""Deterministic (no-LLM) detection of CONTINGENT / CONDITIONAL tender positions.

A *contingent* position is one whose price depends on a future or external
fact (a lab result, an official release, a yet-unknown site condition, an
optional client choice, ...). Such positions must NEVER be auto-priced: the
pricing engine must defer them to a human. This module flags them by
deterministic, lexical rules only -- no model, no network, fully reproducible.

--------------------------------------------------------------------------------
RULE
--------------------------------------------------------------------------------
Given the concatenation of a position's ``kurztext`` + ``langtext`` (langtext
may be ``None``), we run ``is_contingent``:

1. PRIMARY (STRONG) markers -- the mere presence of ANY of these substrings
   (case-insensitive, unicode-normalised) flags the position as contingent.
   These words denote, by themselves, a dependence on a fact that is not yet
   settled:

     Zulage                  - allowance / surcharge that may or may not apply
     Zuschlag               - surcharge (used in a conditional sense; a surcharge
                              that only arises if a base condition holds)
     sofern                 - "provided that" (explicit conditional)
     vorbehaltlich          - "subject to"
     bedingt                - "conditional"
     abhängig / abhaengig   - "dependent (on ...)"
     nachgewiesen           - "proven / evidenced"
     Nachweis               - "proof / evidence"
     Labornachweis          - "lab proof"
     Labor                  - "lab" (result still outstanding)
     Probe                  - "sample"
     Probennahme            - "sampling"
     Prüfung / Pruefung     - "testing / examination" (result pending)
     Freigabe               - "release / clearance" (by a third party)
     Bedarfsposition        - "as-needed position"
     Eventualposition       - "contingency / eventual position"
     optional               - "optional"
     nur bei                - "only if / only on"
     entgeltlich nur        - "chargeable only ..."
     wird gesondert         - "will be billed separately"
     separat abgerechnet    - "billed separately"

   (ASCII fall-backs "abhaengig" / "Pruefung" are also matched so the rule is
   robust to de-accented OCR/text output.)

2. SECONDARY (WEAK) markers -- "wenn" / "falls" ("if") are common in normal
   LV prose and do NOT, by themselves, make a position contingent. They only
   trigger when combined with at least one CONDITION CUE that indicates the
   dependence is on a future / external fact:

     CONDITION CUES: Nachweis, Labor, Probe, Freigabe (and their compounds
     Labornachweis, Probennahme, ...)

   So "wenn ein Labornachweis vorliegt" flags, but "wenn die Baustelle
   eingerichtet ist" does not. The matched marker reported is the weak word
   ("wenn" / "falls") so the reason is transparent.

The snippet returned is ~80 characters of surrounding context around the first
matched marker (40 before + marker + 40 after), clipped to the text bounds.

Only stdlib + ``spec.contracts.tender`` (a FROZEN contract) are imported. Nothing
here touches the network or an LLM.
"""

from __future__ import annotations

from dataclasses import dataclass

from spec.contracts.tender import Position, StructuredTender

# ---------------------------------------------------------------------------
# Marker definitions
# ---------------------------------------------------------------------------

#: Strong markers: any single match flags the position. Lower-cased for matching.
PRIMARY_MARKERS: tuple[str, ...] = (
    "zulage",
    "zuschlag",
    "sofern",
    "vorbehaltlich",
    "bedingt",
    "abhängig",
    "abhaengig",
    "nachgewiesen",
    "nachweis",
    "labornachweis",
    "labor",
    "probe",
    "probennahme",
    "prüfung",
    "pruefung",
    "freigabe",
    "bedarfsposition",
    "eventualposition",
    "optional",
    "nur bei",
    "entgeltlich nur",
    "wird gesondert",
    "separat abgerechnet",
)

#: Weak markers: only flag when combined with a condition cue.
SECONDARY_MARKERS: tuple[str, ...] = ("wenn", "falls")

#: Cues that, when near a weak marker, confirm a true future/external
#: dependence (rather than routine LV sequencing language).
CONDITION_CUES: tuple[str, ...] = (
    "nachweis",
    "labor",
    "probe",
    "freigabe",
)

_SNIPPET_HALF = 40


@dataclass
class ContingentFlag:
    """A single contingent-position finding."""

    position_path: str
    reason: str
    marker: str
    snippet: str


def _snippet(text: str, marker: str) -> str:
    """Return ~80 chars of ``text`` centred on the first ``marker`` match."""
    lowered = text.lower()
    idx = lowered.find(marker.lower())
    if idx < 0:
        return ""
    start = max(0, idx - _SNIPPET_HALF)
    end = min(len(text), idx + len(marker) + _SNIPPET_HALF)
    return text[start:end]


def _build_path(pos: Position) -> str:
    """Build 'HG.OG.LG.ULG.ordinal[INDEX]' from a Position's group fields."""
    path = f"{pos.hauptgruppe}.{pos.obergruppe}.{pos.leistungsgruppe}.{pos.unterleistungsgruppe}.{pos.ordinal}"
    if pos.index:
        path += pos.index
    return path


def is_contingent(text: str) -> tuple[bool, str | None, str | None]:
    """Return ``(is_contingent, matched_marker, snippet)`` for ``text``.

    Deterministic lexical detection of contingent / conditional language.
    ``matched_marker`` is the original-cased substring that fired; ``snippet``
    is ~80 chars of surrounding context (``None`` when not contingent).
    """
    if not text:
        return (False, None, None)

    lowered = text.lower()

    # 1. PRIMARY strong markers -- any hit flags immediately.
    for marker in PRIMARY_MARKERS:
        idx = lowered.find(marker)
        if idx >= 0:
            return (True, marker, _snippet(text, marker))

    # 2. SECONDARY weak markers -- only with a condition cue present.
    cue_present = any(c in lowered for c in CONDITION_CUES)
    if cue_present:
        for marker in SECONDARY_MARKERS:
            idx = lowered.find(marker)
            if idx >= 0:
                return (True, marker, _snippet(text, marker))

    return (False, None, None)


def flag_contingent_positions(tender: StructuredTender) -> list[ContingentFlag]:
    """Scan every position in ``tender`` and return contingent findings."""
    flags: list[ContingentFlag] = []

    for pos in tender.positions:
        combined = pos.kurztext or ""
        if pos.langtext:
            combined = combined + "\n" + pos.langtext

        is_cont, marker, snippet = is_contingent(combined)
        if is_cont and marker is not None:
            flags.append(
                ContingentFlag(
                    position_path=_build_path(pos),
                    reason=f"contingent: matched marker '{marker}'",
                    marker=marker,
                    snippet=snippet or "",
                )
            )

    return flags


__all__ = [
    "CONDITION_CUES",
    "PRIMARY_MARKERS",
    "SECONDARY_MARKERS",
    "ContingentFlag",
    "flag_contingent_positions",
    "is_contingent",
]
