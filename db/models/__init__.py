"""All persistence models. Importing this module registers every table on
``db.base.Base.metadata`` (used by Alembic autogenerate and by tests).
"""

from __future__ import annotations

from db.models.api_key import ApiKey
from db.models.audit_log import AuditLog
from db.models.award_records import AwardRecord
from db.models.billing import Subscription, UsageReport
from db.models.compliance_report import ComplianceReport
from db.models.contractor_profiles import ContractorProfile
from db.models.data_strategy_events import PricingEvent
from db.models.dataset_artifact import DatasetArtifact
from db.models.domain_knowledge import Facility, Regulation, RegulationClass
from db.models.entities import Entity
from db.models.entity_aliases import EntityAlias
from db.models.enums import (
    ArtifactType,
    AuditEvent,
    AuditRole,
    AwardSource,
    ConsentStatus,
    EntityType,
    MasterLibrary,
    NoticeSource,
    PipelineStage,
    PriceRequestStatus,
    PricingEventType,
    ProcedureType,
    QuoteStatus,
    ResolutionMethod,
    Split,
    TenderStatus,
    ThresholdType,
    UserRole,
    VaultFeedbackAction,
)
from db.models.export_record import ExportRecord
from db.models.feature_flag import FeatureFlag
from db.models.market_intelligence import MarketSnapshot
from db.models.oauth_connection import OAuthConnection
from db.models.org_branding import OrgBranding
from db.models.org_consent import CONSENT_KIND_SKILLS_CARDS, OrgConsent
from db.models.organization import Organization
from db.models.outbox_entry import OutboxEntryRow
from db.models.pipeline import PipelineRun
from db.models.position_feedback import PositionComment, PositionOverride
from db.models.price_request import PriceRequest
from db.models.priced_lv import PricedLV
from db.models.pricing_reference import KalkulationRule, PricingAtlas, StlbText
from db.models.saved_search import SavedSearch
from db.models.skills_card import MIN_CARD_ORGS, MIN_CARD_SAMPLES, SkillsCard
from db.models.supplier import Supplier
from db.models.supplier_quote import SupplierQuote
from db.models.team_invite import TeamInvite
from db.models.tender import Tender
from db.models.tender_notice import TenderNotice
from db.models.trade_package import TradePackage
from db.models.user import User
from db.models.vault import VaultFeedback, VaultRecord
from db.models.webhook import Webhook

__all__ = [
    "CONSENT_KIND_SKILLS_CARDS",
    "MIN_CARD_ORGS",
    "MIN_CARD_SAMPLES",
    "ApiKey",
    "ArtifactType",
    "AuditEvent",
    "AuditLog",
    "AuditRole",
    "AwardRecord",
    "AwardSource",
    "ComplianceReport",
    "ConsentStatus",
    "ContractorProfile",
    "DatasetArtifact",
    "Entity",
    "EntityAlias",
    "EntityType",
    "ExportRecord",
    "Facility",
    "FeatureFlag",
    "KalkulationRule",
    "MarketSnapshot",
    "MasterLibrary",
    "NoticeSource",
    "OAuthConnection",
    "OrgBranding",
    "OrgConsent",
    "Organization",
    "OutboxEntryRow",
    "PipelineRun",
    "PipelineStage",
    "PositionComment",
    "PositionOverride",
    "PriceRequest",
    "PriceRequestStatus",
    "PricedLV",
    "PricingAtlas",
    "PricingEvent",
    "PricingEventType",
    "ProcedureType",
    "QuoteStatus",
    "Regulation",
    "RegulationClass",
    "ResolutionMethod",
    "SavedSearch",
    "SkillsCard",
    "Split",
    "StlbText",
    "Subscription",
    "Supplier",
    "SupplierQuote",
    "TeamInvite",
    "Tender",
    "TenderNotice",
    "TenderStatus",
    "ThresholdType",
    "TradePackage",
    "UsageReport",
    "User",
    "UserRole",
    "VaultFeedback",
    "VaultFeedbackAction",
    "VaultRecord",
    "Webhook",
]
