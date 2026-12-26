"""Unified per-position TRUST / FLAG report for the Certus LV pipeline (P5).

Consumes the deterministic trust layers built in this sprint:
  * P1  contingent.contingent   — CONTINGENT/CONDITIONAL positions (never auto-priced)
  * P2  conformance.conformance — standard-text conformance gate (Austrian LB corpus)
  * P3  grounding status        — a position with no priced-reply grounding is FLAGGED

The central guarantee: **no position is silently wrong**. Every
position is either classified AUTO_PRICED (the system is confident enough to
auto-price) or FLAGGED with an explicit, human-readable reason. Nothing is
guessed: a contingent, non-conforming, or ungrounded position is surfaced, never
auto-filled with a fabricated value.

This module is deterministic and LLM-free. It reads `spec/contracts` (frozen) and
the sibling trust modules only; it never modifies a contract.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum

from spec.contracts.tender import Position, StructuredTender

from .conformance import classify_text
from .contingent import flag_contingent_positions


class PositionTrust(str, Enum):
    """Per-position trust verdict for the review/preview surface."""

    AUTO_PRICED = "AUTO_PRICED"  # low-risk: standard text, not contingent -> may auto-price
    FLAGGED = "FLAGGED"  # uncertain -> human must review (never auto-filled)


#: Reason tags emitted in `PositionFlag.reasons`. Each is deterministic.
REASON_CONTINGENT = "CONTINGENT"  # P1
REASON_NON_CONFORMING = "NON_CONFORMING"  # P2
REASON_UNGROUNDED = "UNGROUNDED"  # P3


@dataclass
class PositionFlag:
    """One position's trust verdict + the explicit reasons it was flagged."""

    position_path: str
    kurztext: str
    trust: PositionTrust
    reasons: list[str] = field(default_factory=list)

    @property
    def is_flagged(self) -> bool:
        return self.trust is PositionTrust.FLAGGED


@dataclass
class FlagReport:
    """The full per-position flag report + review-worksheet data."""

    source_document_id: str
    total: int
    auto_priced: int
    flagged: int
    positions: list[PositionFlag]
    #: Tally of reason tags across flagged positions.
    reason_counts: dict[str, int] = field(default_factory=dict)
    #: Grounding was assessed (True) or skipped because no priced replies exist.
    grounding_assessed: bool = False

    # ---- serialization ----------------------------------------------------
    def to_json(self) -> str:
        return json.dumps(
            {
                "source_document_id": self.source_document_id,
                "total": self.total,
                "auto_priced": self.auto_priced,
                "flagged": self.flagged,
                "grounding_assessed": self.grounding_assessed,
                "reason_counts": self.reason_counts,
                "positions": [
                    {
                        "position_path": p.position_path,
                        "kurztext": p.kurztext,
                        "trust": p.trust.value,
                        "reasons": p.reasons,
                    }
                    for p in self.positions
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    def to_markdown(self) -> str:
        lines = [
            f"# Flag report — `{self.source_document_id}`",
            "",
            f"- Total positions: **{self.total}**",
            f"- AUTO_PRICED (confident enough to auto-price): **{self.auto_priced}**",
            f"- FLAGGED (must be reviewed): **{self.flagged}**",
            f"- Grounding assessed: {'yes' if self.grounding_assessed else 'no (awaiting priced replies)'}",
            "",
            "## Reasons (flagged positions)",
        ]
        if self.reason_counts:
            for reason, n in sorted(self.reason_counts.items(), key=lambda kv: -kv[1]):
                lines.append(f"- `{reason}`: {n}")
        else:
            lines.append("- (none)")
        lines += ["", "## Flagged positions", ""]
        lines.append("| Position | Kurztext | Reasons |")
        lines.append("|---|---|---|")
        for p in self.positions:
            if p.is_flagged:
                reasons = "; ".join(r.split(":", 1)[0] for r in p.reasons)
                lines.append(f"| `{p.position_path}` | {p.kurztext[:50]} | {reasons} |")
        return "\n".join(lines)

    def review_worksheet(self, seconds_per_flag: int = 15) -> str:
        """A timed-review worksheet for the reviewer: estimated review effort.

        `seconds_per_flag` is the assumed human review time per flagged position
        (the measurement the reviewer will actually time). The point of the worksheet is
        to contrast 'review + correct the draft' (only the flagged set) against
        'estimate from scratch' (every position).
        """
        flagged = [p for p in self.positions if p.is_flagged]
        review_secs = len(flagged) * seconds_per_flag
        from datetime import timedelta

        lines = [
            "# Review worksheet",
            "",
            f"Source: `{self.source_document_id}` — {self.total} positions.",
            "",
            "## Measurement setup (for the reviewer)",
            (
                f"- Draft produced by Certus: every position auto-classified; "
                f"**{self.flagged} flagged** with explicit reasons, "
                f"**{self.auto_priced} auto-priced** candidates."
            ),
            (
                f"- Task A — 'review + correct the draft': only the {self.flagged} flagged "
                f"positions need a human look. Est. {timedelta(seconds=review_secs)} "
                f"(@ {seconds_per_flag}s each, placeholder — the reviewer times the real run)."
            ),
            (
                f"- Task B — 'estimate from scratch': all {self.total} positions must be "
                f"read and priced by hand. (Record the real duration; the draft should "
                f"beat it because {self.auto_priced} needed no re-derivation.)"
            ),
            "",
            "## Flagged positions grouped by reason",
        ]
        by_reason: dict[str, list[PositionFlag]] = {}
        for p in flagged:
            key = p.reasons[0].split(":", 1)[0] if p.reasons else "OTHER"
            by_reason.setdefault(key, []).append(p)
        for reason, group in sorted(by_reason.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"### {reason} — {len(group)} positions")
            for p in group[:25]:
                lines.append(f"- `{p.position_path}` — {p.kurztext[:60]}")
            if len(group) > 25:
                lines.append(f"- … ({len(group) - 25} more)")
            lines.append("")
        return "\n".join(lines)


def build_path(pos: Position) -> str:
    """Build 'HG.OG.LG.ULG.ordinal[INDEX]' from a Position's group fields.

    Mirrors `contingent._build_path` so the contingent + conformance + grounding
    reasons line up on the same key.
    """
    path = f"{pos.hauptgruppe}.{pos.obergruppe}.{pos.leistungsgruppe}.{pos.unterleistungsgruppe}.{pos.ordinal}"
    if pos.index:
        path += pos.index
    return path


def build_flag_report(
    tender: StructuredTender,
    *,
    grounded_paths: set[str] | None = None,
    assess_grounding: bool = False,
) -> FlagReport:
    """Classify every position into AUTO_PRICED or FLAGGED-with-reason.

    Args:
        tender: the parsed StructuredTender.
        grounded_paths: when ``assess_grounding`` is True, the set of position
            paths that have a priced-reply grounding. Positions outside it are
            FLAGGED UNGROUNDED. When None while ``assess_grounding`` is True,
            EVERY position is treated as ungrounded (no priced replies exist yet).
        assess_grounding: whether to apply the P3 grounding check. Set False when
            the pipeline has not yet received priced supplier replies (the normal
            state for an unpriced Entwurfs-LV) — grounding is then reported as
            pending, not as a flag.

    The guarantee: any position that is not AUTO_PRICED carries at least one
    explicit reason. No value is ever fabricated.
    """
    contingent_paths = {f.position_path for f in flag_contingent_positions(tender)}
    positions: list[PositionFlag] = []
    # Memoize conformance verdicts: LV texts repeat heavily (e.g. "Baustelle
    # einrichten" dozens of times), so each distinct text is classified once.
    verdict_cache: dict[tuple[str, str], bool] = {}

    def _conforms(kurz: str, lang: str) -> bool:
        """True when kurztext (or langtext) matches the standard library."""
        key = (kurz, lang)
        hit = verdict_cache.get(key)
        if hit is None:
            v_kurz = classify_text(kurz)
            ok = v_kurz.verdict == "LOW_RISK"
            if not ok and lang:
                ok = classify_text(lang).verdict == "LOW_RISK"
            verdict_cache[key] = ok
            return ok
        return hit

    for pos in tender.positions:
        path = build_path(pos)
        reasons: list[str] = []

        # P1 — contingent / conditional (never auto-price)
        if path in contingent_paths:
            reasons.append(
                f"{REASON_CONTINGENT}: position depends on a future/external fact "
                f"(lab result, release, option) — must be reviewed, never auto-priced"
            )

        # P2 — standard-text conformance gate
        if not _conforms(pos.kurztext or "", pos.langtext or ""):
            reasons.append(
                f"{REASON_NON_CONFORMING}: text deviates from the standard "
                f"library (no near-exact match) — human review required"
            )

        # P3 — grounding (only when the priced-reply stage has run)
        if assess_grounding:
            if grounded_paths is None:
                reasons.append(
                    f"{REASON_UNGROUNDED}: no priced-reply grounding available "
                    f"(await supplier replies)"
                )
            elif path not in grounded_paths:
                reasons.append(f"{REASON_UNGROUNDED}: position was not matched to a supplier price")

        trust = PositionTrust.FLAGGED if reasons else PositionTrust.AUTO_PRICED
        positions.append(
            PositionFlag(
                position_path=path,
                kurztext=(pos.kurztext or "")[:80],
                trust=trust,
                reasons=reasons,
            )
        )

    flagged = [p for p in positions if p.is_flagged]
    reason_counts: dict[str, int] = {}
    for p in flagged:
        for r in p.reasons:
            key = r.split(":", 1)[0]
            reason_counts[key] = reason_counts.get(key, 0) + 1

    return FlagReport(
        source_document_id=tender.source_document_id,
        total=len(positions),
        auto_priced=len(positions) - len(flagged),
        flagged=len(flagged),
        positions=positions,
        reason_counts=reason_counts,
        grounding_assessed=assess_grounding,
    )


__all__ = [
    "FlagReport",
    "PositionFlag",
    "PositionTrust",
    "build_flag_report",
    "build_path",
]
