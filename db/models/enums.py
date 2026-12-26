"""Shared SQLAlchemy enum types for the Certus persistence layer.

Enums are stored as VARCHAR + CHECK (``native_enum=False``) so the same schema
works on SQLite (dev/tests) and PostgreSQL (Supabase) without CREATE TYPE.

Every enum value mirrors the frozen contract layer where one exists
(spec/contracts/) - persistence mirrors, never redefines.
"""

from __future__ import annotations

import enum

import sqlalchemy as sa

#: Valid organization market values ("de" | "at"). Shared between core
#: (core/organizations.py) and the domain layer — domains must NOT import
#: core (import-linter layering: app -> core -> domains), so the market
#: constants live here in the persistence layer both sides may import.
MARKETS = frozenset({"at", "de"})

#: Fallback market for unset/unknown orgs — the Austrian path stays default.
DEFAULT_MARKET = "at"


def enum_column(enum_cls: type[enum.Enum], length: int = 64):
    """Portable ``sa.Enum`` storing the member *values* (not names).

    ``validate_strings=True`` rejects unknown string literals at the DB layer
    (defense-in-depth; the contract layer already validates upstream).
    """
    return sa.Enum(
        enum_cls,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [m.value for m in cls],
        validate_strings=True,
    )


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    REVIEWER = "reviewer"
    ESTIMATOR = "estimator"


class MasterLibrary(str, enum.Enum):
    LB_HB = "LB_HB"
    LB_HT = "LB_HT"
    LB_VI = "LB_VI"


class TenderStatus(str, enum.Enum):
    UPLOADED = "uploaded"
    PARSING = "parsing"
    PARSED = "parsed"
    FAILED = "failed"


class PipelineStage(str, enum.Enum):
    """Mirrors ``core.orchestration.PipelineStage`` value-for-value.

    Decision (ledger "database-layer"): the DB stores the orchestrator's own
    stage strings (created/ingested/packaged/.../halted) rather than a
    coarser derived set, so pipeline state round-trips losslessly.
    """

    CREATED = "created"
    INGESTED = "ingested"
    PACKAGED = "packaged"
    MATCHED = "matched"
    DISPATCHED = "dispatched"
    REPLIES_INGESTED = "replies_ingested"
    RECONCILED = "reconciled"
    COMPLIANCE_CHECKED = "compliance_checked"
    HUMAN_CONFIRMED = "human_confirmed"
    EXPORTED = "exported"
    HALTED = "halted"


class PriceRequestStatus(str, enum.Enum):
    """Mirrors ``spec.contracts.supplier.RequestStatus`` (incl. FAILED)."""

    DRAFT = "draft"
    SENT = "sent"
    OPENED = "opened"
    RESPONDED = "responded"
    DECLINED = "declined"
    EXPIRED = "expired"
    FAILED = "failed"


class QuoteStatus(str, enum.Enum):
    """Mirrors ``spec.contracts.supplier.QuoteStatus``."""

    RECEIVED = "received"
    PARSED = "parsed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DECLINED = "declined"


class AuditRole(str, enum.Enum):
    """Mirrors ``spec.contracts.ledger.Role``."""

    ARCHITECT = "architect"
    WORKER = "worker"
    REVIEWER = "reviewer"
    INTEGRATOR = "integrator"
    HUMAN = "human"


class AuditEvent(str, enum.Enum):
    """Mirrors ``spec.contracts.ledger.Event``."""

    STARTED = "started"
    PROGRESS = "progress"
    DECISION = "decision"
    BLOCKED = "blocked"
    HANDOFF = "handoff"
    REVIEW_REQUESTED = "review_requested"
    REVIEW_PASSED = "review_passed"
    REVIEW_FAILED = "review_failed"
    COMPLETED = "completed"
    FAILED = "failed"
    ESCALATED = "escalated"
    HUMAN_OVERRIDE = "human_override"


class ArtifactType(str, enum.Enum):
    ONLV = "onlv"
    SUPPLIER_REPLY = "supplier_reply"
    EXPECTED_OUTPUT = "expected_output"


class ConsentStatus(str, enum.Enum):
    PENDING = "pending"
    GRANTED = "granted"
    REVOKED = "revoked"


class Split(str, enum.Enum):
    TRAIN = "train"
    EVAL = "eval"
    HOLDOUT = "holdout"


class NoticeSource(str, enum.Enum):
    TED = "TED"
    USP = "USP"
    EFORMS = "eForms"


class ThresholdType(str, enum.Enum):
    EU = "EU"
    NATIONAL = "national"
    BELOW_THRESHOLD = "below_threshold"


class ProcedureType(str, enum.Enum):
    OPEN = "open"
    RESTRICTED = "restricted"
    NEGOTIATED = "negotiated"
    COMPETITIVE_DIALOGUE = "competitive_dialogue"


class EntityType(str, enum.Enum):
    """The resolved role of an OSINT entity (Phase: OSINT layer)."""

    CONTRACTOR = "contractor"
    SUPPLIER = "supplier"
    AUTHORITY = "authority"
    CONSORTIUM = "consortium"
    UNKNOWN = "unknown"


class AwardSource(str, enum.Enum):
    """Where an award record came from - public/legal sources only."""

    TED = "TED"
    USP = "USP"
    EFORMS = "eForms"
    NEWS = "news"


class ResolutionMethod(str, enum.Enum):
    """How an EntityAlias was linked to an Entity."""

    EXACT = "exact"
    FUZZY = "fuzzy"
    MANUAL = "manual"
    UNRESOLVED = "unresolved"


class VaultFeedbackAction(str, enum.Enum):
    """ARCHITECTURE_v3.1 D4 feedback write-back actions."""

    ACCEPTED = "accepted"
    CORRECTED = "corrected"


class PricingEventType(str, enum.Enum):
    """ARCHITECTURE_v3.1 D11 data-strategy events."""

    SUGGESTION = "suggestion"
    CONFIDENCE = "confidence"
    ACCEPT = "accept"
    EDIT = "edit"
    FLAG = "flag"


__all__ = [
    "ArtifactType",
    "AuditEvent",
    "AuditRole",
    "AwardSource",
    "ConsentStatus",
    "EntityType",
    "MasterLibrary",
    "NoticeSource",
    "PipelineStage",
    "PriceRequestStatus",
    "PricingEventType",
    "ProcedureType",
    "QuoteStatus",
    "ResolutionMethod",
    "Split",
    "TenderStatus",
    "ThresholdType",
    "UserRole",
    "VaultFeedbackAction",
    "enum_column",
]
