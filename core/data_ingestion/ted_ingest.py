"""TED API v3 ingestion (api.ted.europa.eu).

Pulls Austrian construction tender NOTICES from the official EU Tenders
Electronic Daily REST API. Legal source — no scraping of commercial
aggregators.

TED API v3 (verified live 2026-08-08):
  - POST https://api.ted.europa.eu/v3/notices/search  (GET is 405)
  - body: ``{"query": ..., "fields": [...], "page": N}``
  - query DSL: ``field=value`` with ``*`` wildcards, joined by ``AND``
    (e.g. ``classification-cpv=45*`` for the construction block); the DSL
    also supports ``SORT BY <field> DESC|ASC`` (verified live 2026-08-09)
  - response: ``{"notices": [...], "totalNoticeCount": N, ...}``; each notice
    is a FLAT dict of requested fields (language-keyed dicts for text fields,
    ISO-3 country codes like ``DEU``/``AUT``)
  - pagination via ``page``; the API caps pages at ~10 results regardless of
    requested size, so ``page_size`` only drives the client-side stop; 2
    req/sec (ToS)

The search returns results OLDEST-FIRST by default; a bounded ``--once`` run
would therefore ingest the oldest edge of the recency window. The query
appends ``TED_SORT_NEWEST_FIRST`` (``SORT BY publication-date DESC``) so a
bounded run pulls the FRESHEST notices (verified live: page 1 then returns
same-week dates).

Respects the API ToS: no bulk scraping, no commercial redistribution of raw
data, results cached locally only. ``buyer-country`` is filtered client-side
because the server rejects plain ISO-2 codes; the CPV block is filtered
server-side.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from core.data_ingestion.models import (
    ContractingAuthority,
    TenderNotice,
)
from db.models.enums import NoticeSource, ProcedureType, ThresholdType

logger = logging.getLogger(__name__)

TED_SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"
MIN_REQUEST_INTERVAL = 0.5  # seconds -> max 2 req/sec (ToS)
CONSTRUCTION_CPV_PREFIX = "45"
#: ISO-3 country codes accepted for Austria (server rejects ISO-2 "AT").
AUSTRIAN_COUNTRY_CODES = {"AUT", "AT"}
#: TED expert-query sort clause. The API returns results OLDEST-first by
#: default, so a bounded run would ingest the oldest edge of the recency
#: window; sorting DESC pulls the freshest records (verified live 2026-08-09:
#: without it, page 1 of a today(-730) query returned 2024 notices; with it,
#: the same query returns current-week notices). Shared with award_ingest so
#: a future DSL change is fixed in one place.
TED_SORT_NEWEST_FIRST = "SORT BY publication-date DESC"

#: Fields requested from the TED expert search. Names verified against the
#: live API's supported-fields allowlist.
REQUESTED_FIELDS = [
    "notice-title",
    "description-glo",
    "classification-cpv",
    "estimated-value-proc",
    "deadline",
    "publication-date",
    "buyer-name",
    "buyer-identifier",
    "buyer-country",
    "procedure-type",
    "total-value",
]


def _pick_text(value: Any) -> str | None:
    """Text fields come back as language-keyed dicts, e.g. {'deu': [...]}.

    Prefer German/English, else the first non-empty value.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        for lang in ("deu", "ger", "eng"):
            chunk = value.get(lang)
            if chunk:
                item = chunk[0] if isinstance(chunk, list) else chunk
                if item:
                    return str(item).strip()
        for chunk in value.values():
            if chunk:
                item = chunk[0] if isinstance(chunk, list) else chunk
                if item:
                    return str(item).strip()
        return None
    if isinstance(value, list):
        return str(value[0]).strip() if value else None
    return str(value).strip()


def _parse_date(value: Any) -> datetime | None:
    """Parse a TED date string (``2016-08-09+02:00`` or ISO) into UTC."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        pass  # plain YYYY-MM-DD, handled below
    else:
        # TED emits '2016-08-09+02:00' -> normalize to ISO with T separator.
        # Only insert the T when the input has no time component yet (a full
        # datetime like '...T23:59:00+02:00' must not get a second 'T').
        text = text.replace("Z", "+00:00")
        for offset in re.findall(r"[+-]\d{2}:\d{2}$", text):
            date_part = text[: len(text) - len(offset)]
            if "T" not in date_part:
                date_part += "T00:00:00"
            text = date_part + offset
            break
    try:
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y%m%d"):
        try:
            parsed = datetime.strptime(text[:19], fmt)  # noqa: DTZ007 - TED v3 timestamps are UTC; any offset suffix is truncated by design and UTC re-attached below
            return parsed.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _parse_money(value: Any) -> tuple[Decimal | None, str | None]:
    """Extract (amount, currency) from a TED value field."""
    if value is None:
        return None, None
    if isinstance(value, dict):
        amount = value.get("value")
        if amount in (None, ""):
            return None, value.get("currency")
        return Decimal(str(amount)).quantize(Decimal("0.01")), value.get("currency")
    try:
        return Decimal(str(value)).quantize(Decimal("0.01")), None
    except (ValueError, ArithmeticError):
        return None, None


def _parse_cpv(value: Any) -> list[str]:
    """TED returns CPV codes as a plain list of strings."""
    if not value:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, dict):
        codes = value.get("codes") or value.get("cpv") or []
        return [str(item) for item in codes] if isinstance(codes, list) else []
    return [str(value)]


def _threshold_type(value: Decimal | None) -> ThresholdType:
    """Classify by EU construction threshold (€5.382M works, 2024/2025)."""
    if value is None:
        return ThresholdType.BELOW_THRESHOLD
    return ThresholdType.EU if value >= Decimal(5382000) else ThresholdType.NATIONAL


def _procedure_type(value: Any) -> ProcedureType | None:
    """TED returns a numeric procedure code (e.g. '9'); map leniently."""
    if value in (None, ""):
        return None
    text = str(value).lower()
    if text == "1" or "open" in text:
        return ProcedureType.OPEN
    if text == "2" or text == "3" or "restricted" in text:
        return ProcedureType.RESTRICTED
    if "negotiated" in text or text in ("4", "5", "6", "7", "8"):
        return ProcedureType.NEGOTIATED
    if "dialogue" in text:
        return ProcedureType.COMPETITIVE_DIALOGUE
    return None


def parse_notice(
    result: dict[str, Any],
    *,
    page: int,
    country_codes: set[str] | None = None,
) -> TenderNotice | None:
    """Parse one flat TED v3 search result into a TenderNotice (or None).

    Skips records that are not Austrian construction work. ``country_codes``
    defaults to the Austrian ISO-3/ISO-2 codes (``{"AUT", "AT"}``).
    """
    cpv_codes = _parse_cpv(result.get("classification-cpv"))
    if not any(str(c).startswith(CONSTRUCTION_CPV_PREFIX) for c in cpv_codes):
        return None  # not construction -> skip

    countries = result.get("buyer-country") or []
    if isinstance(countries, str):
        countries = [countries]
    codes = country_codes or AUSTRIAN_COUNTRY_CODES
    if not any(str(c).upper() in codes for c in countries):
        return None  # not in requested country -> skip

    title = _pick_text(result.get("notice-title"))
    if not title:
        return None

    est_value, currency = _parse_money(result.get("estimated-value-proc"))
    if est_value is None:
        est_value, currency = _parse_money(result.get("total-value"))

    buyer_name = _pick_text(result.get("buyer-name"))
    authority = None
    if buyer_name:
        authority = ContractingAuthority(
            name=buyer_name,
            identifier=_pick_text(result.get("buyer-identifier")),
        )

    source_url = ""
    links = result.get("links") or {}
    if isinstance(links, dict) and isinstance(links.get("xml"), dict):
        xml_links = [u for u in links["xml"].values() if isinstance(u, str)]
        if xml_links:
            source_url = xml_links[0]

    notice_id = str(result.get("publication-number") or result.get("notice-identifier") or "")
    if not notice_id:
        return None
    return TenderNotice(
        notice_id=notice_id,
        source=NoticeSource.TED,
        source_url=source_url or TED_SEARCH_URL,
        title=title,
        description=_pick_text(result.get("description-glo")),
        cpv_codes=cpv_codes,
        country="AT",
        contracting_authority=authority,
        estimated_value=est_value,
        currency=currency,
        deadline=_parse_date(result.get("deadline")),
        publication_date=_parse_date(result.get("publication-date")),
        threshold_type=_threshold_type(est_value),
        procedure_type=_procedure_type(result.get("procedure-type")),
        award_result=({"total_value": str(est_value)} if est_value is not None else None),
        raw_xml={"page": page, "source": "ted-v3"},
    )


async def search_notices(
    client: httpx.AsyncClient,
    *,
    country: str = "AT",
    cpv_prefix: str = CONSTRUCTION_CPV_PREFIX,
    max_pages: int = 5,
    page_size: int = 10,
    recency_days: int | None = 365,
) -> list[TenderNotice]:
    """Fetch TED construction notices page-by-page (2 req/sec ToS).

    ``cpv_prefix`` and ``buyer-country`` (ISO-3, e.g. ``AUT``) are filtered
    server-side (the API rejects ISO-2 codes like ``AT``); the client-side
    country check remains as belt-and-suspenders. ``recency_days`` adds a
    ``publication-date>=today(-N)`` clause so the ingested market data is
    recent, not the API's decade-old default. ``max_pages`` caps the run so
    a local ``--once`` invocation stays polite.

    Results are sorted newest-first (``TED_SORT_NEWEST_FIRST``): the API
    returns OLDEST-first by default, which would make a bounded run ingest
    the oldest edge of the recency window (verified live 2026-08-09).
    """
    upper = country.upper()
    country_codes = {
        "AUT" if upper in AUSTRIAN_COUNTRY_CODES else upper,
        upper,
    }
    # Server-side country clause: the response uses ISO-3 codes (AUT), which
    # the query DSL accepts (ISO-2 "AT" is rejected). Client-side filtering
    # below remains as belt-and-suspenders. For non-Austrian countries only
    # ISO-3 works (e.g. "DEU"); ISO-2 like "DE" would 400 server-side.
    if len(upper) == 2 and upper not in AUSTRIAN_COUNTRY_CODES:
        raise ValueError(
            f"TED buyer-country needs ISO-3 for non-Austrian countries, "
            f"got {country!r} (use e.g. 'DEU', not 'DE')"
        )
    server_country = "AUT" if upper in AUSTRIAN_COUNTRY_CODES else upper
    notices: list[TenderNotice] = []
    query = f"classification-cpv={cpv_prefix}*"
    if server_country:
        query += f" AND buyer-country={server_country}"
    if recency_days is not None:
        query += f" AND publication-date>=today(-{int(recency_days)})"
    query += f" {TED_SORT_NEWEST_FIRST}"
    for page in range(1, max_pages + 1):
        body = {
            "query": query,
            "fields": REQUESTED_FIELDS,
            "page": page,
        }
        try:
            response = await client.post(TED_SEARCH_URL, json=body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # 429/403 -> stop, we are being rate-limited or blocked; be polite.
            if exc.response.status_code in (403, 429):
                logger.warning(
                    "TED rate-limited/blocked (%s) at page %d; stopping ingest.",
                    exc.response.status_code,
                    page,
                )
                break
            raise
        payload = response.json()
        results = payload.get("notices") or []
        if not results:
            break
        for result in results:
            notice = parse_notice(result, page=page, country_codes=country_codes)
            if notice is not None:
                notices.append(notice)
        # The API caps pages (~10 results/page regardless of requested size),
        # so totalNoticeCount is informational only; stop on empty results or
        # when max_pages is reached.
        if len(results) < page_size:
            break
        await asyncio.sleep(MIN_REQUEST_INTERVAL)  # ToS: max 2 req/sec
    return notices


__all__ = [
    "TED_SEARCH_URL",
    "TED_SORT_NEWEST_FIRST",
    "parse_notice",
    "search_notices",
]
