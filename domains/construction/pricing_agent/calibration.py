"""Engine calibration from D11 events (ARCHITECTURE_v3.1 milestone 3).

D11 logs every suggestion -> confidence -> accept/edit/flag. This module turns
that trail into per-org (or all-orgs) calibration statistics and an ADVISORY
recommendation for the two open engine constants:

- ``CERTUS_PRICING_THRESHOLD`` (D7 pre-fill gate, default 0.75)
- ``CERTUS_PRICING_CONFIRM_N`` (D8 first-N confirm window, default 5)

CALIBRATION IS ADVISORY. Nothing here writes the constants, changes scorer.py
defaults or touches any env default; the recommendation travels as data (CLI
report, GET /api/v1/pricing/calibration) and an explicit apply path (env
exports) is the operator's decision.

THRESHOLD FORMULA (exact, deterministic)
----------------------------------------
    outcomes    = accepts + edits            (flags carry no price judgment)
    accept_rate = accepts / outcomes
    edit_rate   = edits / outcomes
    recommended = clamp(
        round(DEFAULT_THRESHOLD + NUDGE_ALPHA * (edit_rate - accept_rate), 4),
        THRESHOLD_MIN, THRESHOLD_MAX,
    )

Direction comes from the OUTCOME BALANCE alone: every edit is evidence the
model was over-confident (raise the gate, more human review), every accept
evidence it was under-confident (lower the gate, less manual work). The nudge
is bounded to +/- NUDGE_ALPHA so one calibration window can never swing the
engine far, and the hard clamps keep the result inside [0.55, 0.90].

Why NOT anchor the step on the accepted-events confidence percentile, despite
how natural that reads: accepted events pair with SUGGESTION events, and the
engine only lets suggestions with score >= threshold through unflagged (D7) -
so observed accept confidences are structurally censored at the current
threshold. A percentile-anchored step would therefore push the threshold UP
for every org whose accepts cluster above the default, exactly cancelling the
lowering an accept-heavy org has earned. The balance nudge is monotone in the
edit share instead, which is the behaviour D11 actually asks for. The
confidence bands ARE computed and reported (p25 accepted / p75 edited) so the
operator can sanity-check the recommendation against them.

CONFIRM-COUNT N FORMULA (D8 window, exact, deterministic)
---------------------------------------------------------
Look at the trailing TRAILING_WINDOW outcome events (accepts+edits, newest
first, by created_at). Let ``rate`` be the accept share and ``k`` the sample:

- k >= TRAILING_MIN_SAMPLE and rate >= TRAILING_TARGET_RATE
      -> the org has PROVEN the quality bar: the first-N window can release;
         recommend N = N_FLOOR (1), clamped into [N_MIN, N_MAX].
- k >= TRAILING_MIN_SAMPLE but rate < TRAILING_TARGET_RATE
      -> enough data, quality NOT proven: tighten the window, recommend
         N = N_CEILING (20), clamped into [N_MIN, N_MAX].
- k < TRAILING_MIN_SAMPLE
      -> not enough trailing evidence: NO N recommendation (None); keep the
         current default.

Sample-size guard: fewer than MIN_SAMPLE_EVENTS outcome events overall ->
``insufficient_data``: full observed stats, NO recommendation of any kind.

All pure math lives on plain :class:`EventFact` rows; the only I/O is
:func:`collect_event_facts` / :func:`calibration_report` reading
``pricing_events`` for the caller.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models.data_strategy_events import PricingEvent
from db.models.enums import PricingEventType
from domains.construction.pricing_agent.scorer import SCORE_THRESHOLD

#: Current default the recommendation starts from (read-only mirror of the
#: env-driven scorer constant; this module NEVER writes it).
DEFAULT_THRESHOLD = SCORE_THRESHOLD

#: Hard clamps: the recommendation may never leave this window.
THRESHOLD_MIN = 0.55
THRESHOLD_MAX = 0.90

#: One calibration window moves the threshold at most this much (advisory,
#: deliberately conservative).
NUDGE_ALPHA = 0.10

#: Hard clamps for the D8 confirm-count recommendation.
N_MIN = 1
N_MAX = 20
N_FLOOR = 1  # released: sampling can take over after the next confirm
N_CEILING = 20  # not proven: every early position needs a human

#: Minimum outcome events (accepts+edits+flags) before ANY recommendation.
MIN_SAMPLE_EVENTS = 30

#: Trailing window for the D8 confirm-count rule.
TRAILING_WINDOW = 20
TRAILING_MIN_SAMPLE = 10
TRAILING_TARGET_RATE = 0.9

_STATUS_OK = "ok"
_STATUS_INSUFFICIENT = "insufficient_data"


@dataclass(frozen=True)
class EventFact:
    """One D11 outcome event, flattened for the pure math.

    ``suggested_price``/``corrected_price`` are the PAIRED prices of an edit
    (edit event vs its original suggestion event) in float space; both are
    None for accepts and flags. ``created_at`` orders the trailing window.
    """

    event_type: str  # accept | edit | flag
    original_confidence: float | None
    confidence: float | None
    suggested_price: float | None
    corrected_price: float | None
    created_at: datetime


@dataclass(frozen=True)
class CalibrationStats:
    """Observed per-org (or all-orgs) D11 statistics."""

    total_suggestions: int
    accepts: int
    edits: int
    flags: int
    sample_size: int  # outcome events = accepts + edits + flags
    accept_rate: float
    edit_rate: float
    flag_rate: float
    mean_confidence_accepted: float | None
    mean_confidence_edited: float | None
    p25_confidence_accepted: float | None
    p75_confidence_edited: float | None
    mean_price_deviation: float | None  # mean |corrected - suggested| / |suggested|
    #: D8 trailing window: the last TRAILING_WINDOW accept/edit events (by
    #: created_at) - the sample the confirm-count rule judges.
    trailing_sample_size: int
    trailing_accept_rate: float


@dataclass(frozen=True)
class CalibrationRecommendation:
    """Advisory recommendation for the two engine constants."""

    threshold: float
    confirm_count_n: int | None
    rationale: str


@dataclass(frozen=True)
class CalibrationReport:
    """What the CLI and the API both return (report-only, never applied)."""

    status: str  # ok | insufficient_data
    stats: CalibrationStats
    recommendation: CalibrationRecommendation | None


def compute_stats(facts: Iterable[EventFact]) -> CalibrationStats:
    """Aggregate D11 outcome events into observed statistics (pure)."""
    records = list(facts)
    accepts = [f for f in records if f.event_type == PricingEventType.ACCEPT.value]
    edits = [f for f in records if f.event_type == PricingEventType.EDIT.value]
    flags = [f for f in records if f.event_type == PricingEventType.FLAG.value]
    outcomes = len(accepts) + len(edits) + len(flags)
    total_suggestions = outcomes  # every outcome implies one priced suggestion

    acc_conf: list[float] = []
    for f in accepts:
        conf = _confidence_of(f)
        if conf is not None:
            acc_conf.append(conf)
    edit_conf: list[float] = []
    for f in edits:
        conf = _confidence_of(f)
        if conf is not None:
            edit_conf.append(conf)
    deviations = [
        abs(f.corrected_price - f.suggested_price) / abs(f.suggested_price)
        for f in edits
        if f.corrected_price is not None
        and f.suggested_price is not None
        and f.suggested_price != 0.0
    ]

    # D8 trailing window: the most recent accept/edit outcomes by created_at.
    trailing = sorted(
        (f for f in records if f.event_type in _TRAILING_TYPES),
        key=lambda f: f.created_at,
    )[-TRAILING_WINDOW:]
    trailing_accepts = sum(1 for f in trailing if f.event_type == PricingEventType.ACCEPT.value)
    trailing_size = len(trailing)

    return CalibrationStats(
        total_suggestions=total_suggestions,
        accepts=len(accepts),
        edits=len(edits),
        flags=len(flags),
        sample_size=outcomes,
        accept_rate=round(len(accepts) / outcomes, 4) if outcomes else 0.0,
        edit_rate=round(len(edits) / outcomes, 4) if outcomes else 0.0,
        flag_rate=round(len(flags) / outcomes, 4) if outcomes else 0.0,
        mean_confidence_accepted=_mean(acc_conf),
        mean_confidence_edited=_mean(edit_conf),
        p25_confidence_accepted=_percentile(acc_conf, 0.25),
        p75_confidence_edited=_percentile(edit_conf, 0.75),
        mean_price_deviation=_mean(deviations),
        trailing_sample_size=trailing_size,
        trailing_accept_rate=round(trailing_accepts / trailing_size, 4) if trailing_size else 0.0,
    )


def recommend(stats: CalibrationStats) -> CalibrationRecommendation | None:
    """Recommend threshold + confirm-count N from observed stats (pure).

    Returns ``None`` while the sample is too small to judge (insufficient
    data) - the caller then reports stats only.
    """
    if stats.sample_size < MIN_SAMPLE_EVENTS:
        return None

    threshold = _recommend_threshold(stats)
    confirm_n, n_rationale = _recommend_confirm_n(stats)
    rationale = (
        f"outcome balance: {stats.accepts} accepts / {stats.edits} edits / "
        f"{stats.flags} flags (accept_rate={stats.accept_rate}, "
        f"edit_rate={stats.edit_rate}, flag_rate={stats.flag_rate})"
    )
    if n_rationale:
        rationale = f"{rationale}; N: {n_rationale}"
    return CalibrationRecommendation(
        threshold=threshold,
        confirm_count_n=confirm_n,
        rationale=rationale,
    )


def calibrate(facts: Iterable[EventFact]) -> CalibrationReport:
    """Pure composition: stats + recommendation (or insufficient_data)."""
    stats = compute_stats(facts)
    return CalibrationReport(
        status=_STATUS_OK if stats.sample_size >= MIN_SAMPLE_EVENTS else _STATUS_INSUFFICIENT,
        stats=stats,
        recommendation=recommend(stats),
    )


# -- I/O boundary ---------------------------------------------------------------


def collect_event_facts(session: Session, org_id: str | None = None) -> list[EventFact]:
    """Load the D11 outcome trail for one org (or all orgs) from the DB.

    Edit events are PAIRED with their original suggestion event (D11's
    ``original_event_id``) to recover the suggested price for the deviation
    statistic. Only outcome events are returned; bare suggestions carry no
    human judgment and do not count toward the sample.
    """
    query = select(PricingEvent).where(
        PricingEvent.event_type.in_(
            [
                PricingEventType.ACCEPT.value,
                PricingEventType.EDIT.value,
                PricingEventType.FLAG.value,
            ]
        )
    )
    if org_id is not None:
        query = query.where(PricingEvent.org_id == uuid.UUID(str(org_id)))
    rows = session.scalars(query.order_by(PricingEvent.created_at)).all()

    original_ids = {row.original_event_id for row in rows if row.original_event_id}
    originals: dict[uuid.UUID, PricingEvent] = {}
    if original_ids:
        originals = {
            row.id: row
            for row in session.scalars(
                select(PricingEvent).where(PricingEvent.id.in_(original_ids))
            ).all()
        }

    facts: list[EventFact] = []
    for row in rows:
        suggested_price: float | None = None
        corrected_price: float | None = None
        if row.event_type == PricingEventType.EDIT.value:
            corrected_price = _price_of(row.suggestion, "corrected_price")
            original = originals.get(row.original_event_id) if row.original_event_id else None
            suggested_price = _price_of(original.suggestion if original else None, "price")
        facts.append(
            EventFact(
                event_type=row.event_type,
                original_confidence=row.original_confidence,
                confidence=row.confidence,
                suggested_price=suggested_price,
                corrected_price=corrected_price,
                created_at=row.created_at,
            )
        )
    return facts


def calibration_report(session: Session, org_id: str | None = None) -> CalibrationReport:
    """One-shot: read the org's trail and calibrate (the API/CLI entry)."""
    return calibrate(collect_event_facts(session, org_id))


# -- private math (pure) --------------------------------------------------------

#: Outcome types judged by the D8 trailing window (accepts + edits; flags
#: carry no price judgment and are excluded from the confirm-count rule).
_TRAILING_TYPES = (PricingEventType.ACCEPT.value, PricingEventType.EDIT.value)


def _recommend_threshold(stats: CalibrationStats) -> float:
    """Balance nudge, bounded to one step, hard-clamped (see module doc)."""
    direction = stats.edit_rate - stats.accept_rate
    raw = DEFAULT_THRESHOLD + NUDGE_ALPHA * direction
    return round(min(max(raw, THRESHOLD_MIN), THRESHOLD_MAX), 4)


def _recommend_confirm_n(stats: CalibrationStats) -> tuple[int | None, str]:
    """D8 window rule over the trailing accept/edit slice (see module doc)."""
    if stats.trailing_sample_size < TRAILING_MIN_SAMPLE:
        return None, (
            f"only {stats.trailing_sample_size} accept/edit outcomes "
            f"(< {TRAILING_MIN_SAMPLE}) in the trailing window - keep the "
            "current default N"
        )
    rate = stats.trailing_accept_rate
    if rate >= TRAILING_TARGET_RATE:
        return (
            min(max(N_FLOOR, N_MIN), N_MAX),
            (
                f"trailing accept-rate {rate} >= {TRAILING_TARGET_RATE} "
                f"over {stats.trailing_sample_size} outcomes - quality proven, "
                "window releases"
            ),
        )
    return (
        min(max(N_CEILING, N_MIN), N_MAX),
        (
            f"trailing accept-rate {rate} < {TRAILING_TARGET_RATE} "
            f"over {stats.trailing_sample_size} outcomes - quality not proven, "
            "window tightens"
        ),
    )


def _confidence_of(fact: EventFact) -> float | None:
    """The confidence calibration judges: the PAIRED original (D11), else own."""
    return fact.original_confidence if fact.original_confidence is not None else fact.confidence


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def _percentile(sorted_source: list[float], q: float) -> float | None:
    """Linear-interpolated percentile on the sorted copy (pure, deterministic)."""
    if not sorted_source:
        return None
    values = sorted(sorted_source)
    if len(values) == 1:
        return round(values[0], 4)
    position = q * (len(values) - 1)
    low = int(position)
    high = min(low + 1, len(values) - 1)
    fraction = position - low
    return round(values[low] + (values[high] - values[low]) * fraction, 4)


def _price_of(suggestion: dict | None, key: str) -> float | None:
    """Read a price string out of a suggestion payload (Decimal -> str writer)."""
    if not suggestion:
        return None
    raw = suggestion.get(key)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


__all__ = [
    "DEFAULT_THRESHOLD",
    "MIN_SAMPLE_EVENTS",
    "N_MAX",
    "N_MIN",
    "THRESHOLD_MAX",
    "THRESHOLD_MIN",
    "CalibrationRecommendation",
    "CalibrationReport",
    "CalibrationStats",
    "EventFact",
    "calibrate",
    "calibration_report",
    "collect_event_facts",
    "compute_stats",
    "recommend",
]
