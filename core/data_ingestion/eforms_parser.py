"""eForms XML parser (EU Regulation 2019/1780).

Parses standard eForms notice XML (UBL-based) into a ``TenderNotice``. Works
on any eForms file, not just TED results.

Extracts (BT codes per the eForms semantic model):
  BT-01     procedure identifier
  BT-04     procedure type
  BT-21     title
  BT-24     description
  BT-27     estimated value
  BT-5141   CPV codes
  BT-1311   deadline
  BT-500    winner name
  BT-720    winning price
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import Decimal

from core.data_ingestion.models import ContractingAuthority, TenderNotice
from db.models.enums import NoticeSource, ProcedureType, ThresholdType
from domains.construction.parser_onlv.errors import ONLVMalformedError
from domains.construction.parser_onlv.secure_xml import fromstring_secure

logger = logging.getLogger(__name__)

# UBL default namespaces (eForms builds on UBL 2.3). Paths are matched on
# LOCAL tag names only, so the namespace map is informational.
NS = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "efac": "https://data.europa.eu/a4g/ontology",
    "efbc": "https://data.europa.eu/a4g/ontology",
}


def _local(tag: str) -> str:
    """Strip the ``{namespace}`` prefix from an XML tag."""
    return tag.rsplit("}", 1)[-1] if tag.startswith("{") else tag


def _first(el: ET.Element | None, *path: str) -> ET.Element | None:
    """First descendant matching the dotted LOCAL-name path.

    Every path part is a local tag name (namespace-agnostic): e.g.
    ``("ProcurementProject", "Name")`` finds the first ``ProcurementProject``
    anywhere under ``el``, then the first ``Name`` under it.
    """
    current = el
    for part in path:
        if current is None:
            return None
        found: ET.Element | None = None
        for child in current.iter():
            if _local(child.tag) == part:
                found = child
                break
        current = found
    return current


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    text = el.text.strip()
    return text or None


def _iso_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            return None


def _decimal(value: str | None) -> Decimal | None:
    if not value:
        return None
    try:
        return Decimal(value.replace(",", ".")).quantize(Decimal("0.01"))
    except (ValueError, ArithmeticError):
        return None


def _procedure_type(value: str | None) -> ProcedureType | None:
    if not value:
        return None
    text = value.lower()
    if "open" in text:
        return ProcedureType.OPEN
    if "restricted" in text:
        return ProcedureType.RESTRICTED
    if "negotiated" in text:
        return ProcedureType.NEGOTIATED
    if "dialogue" in text:
        return ProcedureType.COMPETITIVE_DIALOGUE
    return None


def parse_eforms_xml(xml_bytes: bytes, *, source_url: str = "") -> TenderNotice | None:
    """Parse an eForms notice XML document into a TenderNotice.

    Returns ``None`` for non-construction / non-Austrian notices or when the
    document does not look like an eForms notice. Never raises on malformed
    input: a parse error is logged and ``None`` returned so the scheduler
    keeps going.
    """
    try:
        # External feed: same XXE/entity-bomb posture as uploaded .ONLV (M3).
        root = fromstring_secure(xml_bytes)
    except ONLVMalformedError as exc:
        logger.warning("eForms parse error: %s", exc)
        return None

    notice_id = _text(_first(root, "ID")) or ""
    title = _text(_first(root, "ProcurementProject", "Name"))
    if not title:
        return None

    cpv_codes = [
        code
        for node in _collect(root, "ItemClassificationCode")
        if (code := _text(node)) and code.startswith("45")
    ]
    if not cpv_codes:
        return None  # not construction -> skip

    country = _text(_first(root, "ContractingParty", "Party", "PostalAddress", "CountrySubentity"))
    if country and country.upper() not in ("AT", "ÖSTERREICH", "AUSTRIA"):
        return None

    est_node = _first(root, "ProcurementProject", "BudgetAmount", "EstimatedOverallContractAmount")
    est_value = _decimal(_text(est_node))
    currency = None
    if est_node is not None and est_node.attrib:
        currency = est_node.attrib.get("currencyID")

    winner_name = _text(
        _first(
            root,
            "TenderingProcess",
            "AwardingCriterion",
            "WinningParty",
            "Party",
            "PartyName",
            "Name",
        )
    ) or _text(_first(root, "Result", "WinningParty", "Party", "PartyName", "Name"))

    auth_name = _text(_first(root, "ContractingParty", "Party", "PartyName", "Name"))
    auth_id = _text(_first(root, "ContractingParty", "Party", "PartyIdentification", "ID"))

    deadline = _iso_date(_text(_first(root, "TenderingTerms", "TenderDeadlinePeriod", "EndDate")))
    pub_date = _iso_date(_text(_first(root, "IssueDate")))

    return TenderNotice(
        notice_id=notice_id or title,
        source=NoticeSource.EFORMS,
        source_url=source_url,
        title=title,
        description=_text(_first(root, "ProcurementProject", "Description")),
        cpv_codes=cpv_codes,
        country=(
            "AT"
            if not country or country.upper() in ("ÖSTERREICH", "AUSTRIA")
            else country.upper()[:2]
        ),
        contracting_authority=(
            ContractingAuthority(name=auth_name, identifier=auth_id) if auth_name else None
        ),
        estimated_value=est_value,
        currency=currency,
        deadline=deadline,
        publication_date=pub_date,
        threshold_type=_threshold_type(est_value),
        procedure_type=_procedure_type(
            _text(_first(root, "ProcurementProject", "ProcurementProcess", "ProcedureCode"))
        ),
        award_result={"winner_name": winner_name} if winner_name else None,
        raw_xml={"root_tag": _local(root.tag)},
    )


def _threshold_type(value: Decimal | None) -> ThresholdType:
    if value is None:
        return ThresholdType.BELOW_THRESHOLD
    return ThresholdType.EU if value >= Decimal(5382000) else ThresholdType.NATIONAL


def _collect(root: ET.Element, local_name: str) -> list[ET.Element]:
    return [node for node in root.iter() if _local(node.tag) == local_name]


__all__ = ["parse_eforms_xml"]
