"""USP eProcurement (ausschreibungen.usp.gv.at) ingestion.

Respectful, requests-level scraping of Austria's official tender portal
(USP eProcurement, operated by BMDW). No known public REST API exists, so
this module scrapes the PUBLIC listing surface politely — never a commercial
aggregator, never behind a login.

Live probe (2026-09-09, one polite session, plain httpx):

- No ``robots.txt`` (404) and NO bot protection (no JS challenge, no
  captcha): plain requests-level fetches succeed.
- The listing page ``GET /public/tenderlist`` (server-rendered HTML) contains
  only the search form + an EMPTY table shell — rows are rendered client-side
  by DataTables from the page's own JSON data endpoint
  ``GET /public/api/tenderlist``. Parsing the listing HTML would therefore
  yield zero rows; the data path uses that JSON endpoint (the exact same
  request the public page itself makes — no JS is ever executed here).
- Detail pages (``/public/tender-detail?object=…`` /
  ``/public/notice-detail?object=…``) ARE server-rendered HTML; their
  ``dl.publication-data`` blocks carry CPV codes, the buyer's Stammzahl and
  the NUTS region. Detail fetching is optional (``fetch_details=False`` by
  default) because it costs one request per notice.

Politeness contract (non-negotiable, mirrored from the stub's rules):

1. ``robots.txt`` is fetched and honored (``urllib.robotparser``) before any
   scrape; a 404 means "no published restrictions", but a robots fetch that
   is rate-limited (403/429) or unreachable aborts the run conservatively.
2. Descriptive User-Agent including a contact URL (``USER_AGENT``).
3. >= ``CERTUS_USP_MIN_DELAY`` seconds between requests (default 5 s,
   env-tunable) — slower than the site's own front-end self-limit (1 s).
4. Request timeout (``REQUEST_TIMEOUT``, default 30 s).
5. Max 2 retries with exponential backoff on transport errors / 5xx.
6. Immediate full-stop of the whole run on 403/429 (we are rate-limited or
   blocked — the polite move is to leave).
7. Bounded page budget (``max_pages`` × ``PAGE_LENGTH`` rows) — never walk
   the full listing (170k+ records).

Limitation: everything above is requests-level only. If USP ever introduces a
JS challenge, this module cannot follow (by design — no headless browser);
the run degrades to an empty result and logs the block.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel

from core.data_ingestion.models import ContractingAuthority, TenderNotice
from core.data_ingestion.ted_ingest import _parse_date
from db.models.enums import NoticeSource

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Centralized page-structure constants ("selectors").
#
# USP WILL change its markup someday. Everything that knows about the page
# layout lives in this one block — URLs, the listing-JSON row layout and the
# detail-HTML class/id names — so a future fix is a one-block diff.
# ---------------------------------------------------------------------------
USP_BASE_URL = "https://ausschreibungen.usp.gv.at"
USP_CONTEXT_PATH = "/at.gv.bmdw.eproc-p"  # servlet context path (seen in 404s + links)
USP_LISTING_URL = f"{USP_BASE_URL}{USP_CONTEXT_PATH}/public/tenderlist"
#: The listing page's own JSON data endpoint (DataTables server-side source).
USP_LISTING_API_URL = f"{USP_BASE_URL}{USP_CONTEXT_PATH}/public/api/tenderlist"
USP_TENDER_DETAIL_URL = f"{USP_BASE_URL}{USP_CONTEXT_PATH}/public/tender-detail"
USP_NOTICE_DETAIL_URL = f"{USP_BASE_URL}{USP_CONTEXT_PATH}/public/notice-detail"
USP_ROBOTS_URL = f"{USP_BASE_URL}/robots.txt"

#: Rows per listing request — matches the site's own front-end default (25).
PAGE_LENGTH = 25

# -- Listing JSON row layout (row-index selectors, verified live 2026-09-09):
# [0] Bezeichnung (title), [1] Organisation (buyer), [2] "Veröffentlicht am"
# (publication date, YYYY-MM-DD), [3] Angebotsfrist (offer deadline; tenders),
# [4] object id (stable record key, also used by the detail URLs),
# [5] notice flag (truthy = Bekanntgabe, falsy = plain tender),
# [6] Angebotsfrist (notices), [7] Teilnahmeantragsfrist (notices).
ROW_TITLE = 0
ROW_ORGANISATION = 1
ROW_PUBLISHED = 2
ROW_DEADLINE = 3
ROW_OBJECT_ID = 4
ROW_IS_NOTICE = 5
ROW_OFFER_DEADLINE = 6
ROW_PARTICIPATION_DEADLINE = 7
ROW_FIELDS = 8

# -- Listing request parameters (the page's own DataTables contract):
LISTING_ORDER_COLUMN = "2"  # "Veröffentlicht am" — newest first, like TED
LISTING_ORDER_DIR = "desc"

# -- Detail-page HTML selectors (server-rendered):
DETAIL_PUBLICATION_DATA_CLASS = "publication-data"
DETAIL_KDD_GROUP_CLASS = "kdd-group"
DETAIL_CPV_DT_LABEL = "CPV Hauptteil:"
DETAIL_PLACE_DT_LABEL = "Erfüllungsort:"
DETAIL_STAMMZAHL_DT_LABEL = "Stammzahl:"

USER_AGENT = (
    "CertusBot/0.1 (+https://certustender.example.com/bot; contact: bot@certustender.example.com)"
)
DEFAULT_MIN_DELAY = 5.0  # seconds between requests (stub rule: max 1 req/sec; we are slower)
REQUEST_TIMEOUT = 30.0
MAX_RETRIES = 2
RETRY_BACKOFF_BASE = 2.0  # seconds; doubles per retry

_MIN_DELAY_ENV = "CERTUS_USP_MIN_DELAY"
_CPV_CODE_RE = re.compile(r"\d{8}")
_NUTS_RE = re.compile(r"^[A-Z]{2}\d{1,3}")


def _min_delay() -> float:
    """Politeness floor between two requests (env-tunable, default 5 s)."""
    raw = os.environ.get(_MIN_DELAY_ENV)
    if not raw:
        return DEFAULT_MIN_DELAY
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_MIN_DELAY


async def _sleep(seconds: float) -> None:
    """Indirection so tests can observe/zero the polite delay."""
    if seconds > 0:
        await asyncio.sleep(seconds)


def content_hash(title: str, organisation: str, published: str, object_id: str) -> str:
    """Stable content hash of a listing entry (provenance + dedup debugging).

    The persistence-level dedup key is ``notice_id`` (``usp:<object_id>``,
    stable like TED's publication number); this sha256 additionally captures
    the parsed content so re-ingestion runs can detect drift.
    """
    return hashlib.sha256(f"{title}|{organisation}|{published}|{object_id}".encode()).hexdigest()


def parse_listing_entry(
    row: list[Any],
    *,
    page: int = 1,
) -> TenderNotice | None:
    """Parse one listing-JSON row into a TenderNotice (or None).

    Skips rows without a title or object id (the two fields every downstream
    consumer needs). ``notice_id`` is ``usp:<object_id>`` — unique and stable
    across runs, mirroring TED's publication-number key.
    """
    if not isinstance(row, list) or len(row) < ROW_FIELDS:
        return None
    title = str(row[ROW_TITLE]).strip() if row[ROW_TITLE] is not None else ""
    organisation = str(row[ROW_ORGANISATION]).strip() if row[ROW_ORGANISATION] is not None else ""
    published = str(row[ROW_PUBLISHED]).strip() if row[ROW_PUBLISHED] is not None else ""
    object_id = str(row[ROW_OBJECT_ID]).strip() if row[ROW_OBJECT_ID] is not None else ""
    if not title or not object_id:
        return None

    is_notice = bool(row[ROW_IS_NOTICE])
    detail_url = (
        f"{USP_NOTICE_DETAIL_URL if is_notice else USP_TENDER_DETAIL_URL}?object={object_id}"
    )
    # Offer deadline: tenders carry it in row[3], notices in row[6].
    deadline_raw = row[ROW_OFFER_DEADLINE] or row[ROW_DEADLINE]
    participation = row[ROW_PARTICIPATION_DEADLINE]
    authority = ContractingAuthority(name=organisation) if organisation else None
    return TenderNotice(
        notice_id=f"usp:{object_id}",
        source=NoticeSource.USP,
        source_url=detail_url,
        title=title,
        cpv_codes=[],  # CPV lives on the detail page (fetch_details), not the listing
        country="AT",
        contracting_authority=authority,
        deadline=_parse_date(deadline_raw) if deadline_raw else None,
        publication_date=_parse_date(published) if published else None,
        raw_xml={
            "page": page,
            "source": "usp-listing-api",
            "is_notice": is_notice,
            "participation_deadline": str(participation) if participation else None,
            "usp_content_hash": content_hash(title, organisation, published, object_id),
        },
    )


def parse_listing_json(
    payload: dict[str, Any],
    *,
    page: int = 1,
) -> list[TenderNotice]:
    """Parse one listing-API response (``{"data": [[...], ...]}``) into notices.

    Dedups within the response on ``notice_id`` (a live pagination shift can
    repeat a row across pages).
    """
    notices: list[TenderNotice] = []
    seen: set[str] = set()
    for row in payload.get("data") or []:
        notice = parse_listing_entry(row, page=page)
        if notice is None or notice.notice_id in seen:
            continue
        seen.add(notice.notice_id)
        notices.append(notice)
    return notices


class _PublicationDataParser(HTMLParser):
    """Collect ``(dt-label, dd-value)`` pairs from ``dl.publication-data`` blocks.

    Real USP detail markup (verified 2026-09-09)::

        <dl class="mx-2 publication-data ...">
          <div class="kdd-group">
            <dt>CPV Hauptteil:</dt>
            <dd>45211100 (Bauarbeiten für Wohnhäuser)</dd>
          </div>
          ...
        </dl>

    Pairs are only recorded while inside a ``dl`` whose class contains
    ``publication-data``; nested inline tags inside ``<dd>`` (links, mailto)
    are folded into the value text.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pairs: list[tuple[str, str]] = []
        self._in_publication_data = False
        self._current_tag: str | None = None
        self._buffer: list[str] = []
        self._label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "dl":
            class_value = next((v for k, v in attrs if k == "class"), None) or ""
            self._in_publication_data = DETAIL_PUBLICATION_DATA_CLASS in class_value.split()
            return
        if not self._in_publication_data:
            return
        if tag == "dt":
            self._current_tag = "dt"
            self._buffer = []
        elif tag == "dd":
            if self._current_tag == "dt":
                self._label = "".join(self._buffer).strip()
            self._current_tag = "dd"
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "dl":
            self._in_publication_data = False
            self._current_tag = None
            return
        if not self._in_publication_data or self._current_tag is None:
            return
        if tag == "dt":
            self._label = "".join(self._buffer).strip()
            self._current_tag = None
        elif tag == "dd":
            value = " ".join("".join(self._buffer).split()).strip()
            if self._label:
                self.pairs.append((self._label, value))
            self._label = ""
            self._current_tag = None

    def handle_data(self, data: str) -> None:
        if self._in_publication_data and self._current_tag is not None:
            self._buffer.append(data)


class UspDetail(BaseModel):
    """Fields parsed from one USP detail page (all optional — partial pages exist)."""

    cpv_codes: list[str] = []
    region: str | None = None
    stammzahl: str | None = None


def parse_detail_html(html: str) -> UspDetail:
    """Parse a server-rendered USP detail page into :class:`UspDetail`.

    Extracts CPV codes (``CPV Hauptteil:`` → leading 8-digit code), the NUTS
    region (``Erfüllungsort:`` e.g. ``AT130 / Wien`` → NUTS-2 ``AT13``) and
    the buyer's Stammzahl. Tolerates partial blocks (returns whatever is
    present) and pages without any ``publication-data`` block (empty detail).
    """
    parser = _PublicationDataParser()
    parser.feed(html)
    parser.close()

    cpv_codes: list[str] = []
    region: str | None = None
    stammzahl: str | None = None
    for label, value in parser.pairs:
        if label == DETAIL_CPV_DT_LABEL:
            match = _CPV_CODE_RE.search(value)
            if match and match.group(0) not in cpv_codes:
                cpv_codes.append(match.group(0))
        elif label == DETAIL_PLACE_DT_LABEL and region is None:
            nuts = _NUTS_RE.match(value)
            # NUTS-3 ("AT130") normalized to the 4-char NUTS-2 prefix ("AT13"),
            # same convention as award_ingest.
            region = nuts.group(0)[:4] if nuts else None
        elif label == DETAIL_STAMMZAHL_DT_LABEL and stammzahl is None:
            stammzahl = value or None
    return UspDetail(cpv_codes=cpv_codes, region=region, stammzahl=stammzahl)


def _enrich_with_detail(notice: TenderNotice, detail: UspDetail) -> TenderNotice:
    """Fold detail-page fields into a listing notice (in place, returns it)."""
    if detail.cpv_codes:
        notice.cpv_codes = detail.cpv_codes
    if detail.region:
        notice.raw_xml = {**(notice.raw_xml or {}), "region": detail.region}
    if detail.stammzahl and notice.contracting_authority is not None:
        notice.contracting_authority.identifier = detail.stammzahl
    return notice


class _PoliteSession:
    """robots-gated, rate-limited GET machinery shared by all USP requests.

    One instance per ingest run: fetches ``robots.txt`` once, then serves
    ``get()`` with the politeness contract (min delay, timeout via the
    client, retry-with-backoff, hard stop on 403/429).
    """

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._robot_parser: RobotFileParser | None = None
        self._last_request_at: float | None = None
        self.stopped = False

    async def _throttle(self) -> None:
        now = time.monotonic()
        if self._last_request_at is not None:
            wait = _min_delay() - (now - self._last_request_at)
            if wait > 0:
                await _sleep(wait)
        self._last_request_at = time.monotonic()

    async def _get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
        """GET with retry/backoff. Raises on final transport failure / non-retryable."""
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            await self._throttle()
            try:
                response = await self._client.get(url, params=params)
            except httpx.TransportError as exc:
                last_error = exc
                logger.warning("USP transport error (%s) on %s; attempt %d", exc, url, attempt + 1)
                if attempt < MAX_RETRIES:
                    await _sleep(RETRY_BACKOFF_BASE * (2**attempt))
                    continue
                raise
            if response.status_code in (403, 429):
                # Rate-limited or blocked: full stop, no retries, be polite.
                self.stopped = True
                logger.warning(
                    "USP responded %s on %s; stopping ingest (politeness rule).",
                    response.status_code,
                    url,
                )
                return response
            if 500 <= response.status_code < 600:
                last_error = httpx.HTTPStatusError(
                    f"USP 5xx: {response.status_code}", request=response.request, response=response
                )
                logger.warning("USP %s on %s; attempt %d", response.status_code, url, attempt + 1)
                if attempt < MAX_RETRIES:
                    await _sleep(RETRY_BACKOFF_BASE * (2**attempt))
                    continue
                raise last_error
            return response
        raise (
            last_error if last_error else RuntimeError("unreachable retry state")
        )  # pragma: no cover

    async def load_robots(self) -> bool:
        """Fetch + parse robots.txt. False = must not scrape (or cannot verify).

        404 -> allowed (no published restrictions). 403/429 or transport
        failure -> NOT allowed (conservative: an unverifiable politeness
        contract means we don't scrape).
        """
        response = await self._get(USP_ROBOTS_URL)
        if self.stopped:
            return False
        if response.status_code == 404:
            # No published restrictions. NOTE: an UNFED RobotFileParser answers
            # can_fetch() False on Python >= 3.12.7 (conservative-by-default
            # after the robots-parser hardening), so feed empty lines to mark
            # the "no robots.txt" state explicitly.
            parser = RobotFileParser()
            parser.parse([])
            self._robot_parser = parser
            return True
        if response.status_code != 200:
            logger.warning(
                "USP robots.txt returned %s; aborting run conservatively.", response.status_code
            )
            return False
        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        self._robot_parser = parser
        return True

    def allowed(self, url: str) -> bool:
        if self._robot_parser is None:
            return False
        return self._robot_parser.can_fetch(USER_AGENT, url)

    async def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response | None:
        """robots-checked GET. None = disallowed / blocked (session.stopped)."""
        if not self.allowed(url):
            logger.warning("USP robots.txt disallows %s; skipping.", url)
            return None
        if self.stopped:
            return None
        response = await self._get(url, params=params)
        return None if self.stopped else response


async def _fetch_details(
    session: _PoliteSession,
    notices: list[TenderNotice],
) -> None:
    """Enrich notices with CPV/region/Stammzahl from their detail pages."""
    for notice in notices:
        response = await session.get(notice.source_url)
        if response is None:
            if session.stopped:
                return
            continue
        detail = parse_detail_html(response.text)
        _enrich_with_detail(notice, detail)


async def ingest_usp_notices(
    *,
    country: str = "AT",
    max_pages: int = 3,
    recency_days: int | None = None,
    fetch_details: bool = False,
    client: httpx.AsyncClient | None = None,
    **_: object,
) -> list[TenderNotice]:
    """One polite USP listing pass. Returns ``list[TenderNotice]``.

    ``country`` must be "AT" (USP is the Austrian portal; other values are
    rejected like TED rejects non-Austrian buyers). ``max_pages`` bounds the
    run to ``max_pages`` x ``PAGE_LENGTH`` listing rows. ``recency_days``
    adds the page's own ``fromdate`` filter so a daily run sees the fresh
    edge, not the 170k-record archive. ``fetch_details`` enables the
    one-request-per-notice detail enrichment (CPV/region) — off by default
    to keep the daily pass light.

    Graceful: blocked/rate-limited/disallowed runs return [] with a warning,
    never raise.
    """
    if country.upper() not in ("AT", "AUT"):
        logger.warning("USP is Austria-only; ignoring country=%s.", country)
        return []

    if client is None:
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
        ) as own_client:
            return await ingest_usp_notices(
                country=country,
                max_pages=max_pages,
                recency_days=recency_days,
                fetch_details=fetch_details,
                client=own_client,
            )

    session = _PoliteSession(client)
    notices: list[TenderNotice] = []
    try:
        if not await session.load_robots():
            logger.warning("USP robots.txt unavailable/disallowing; skipping this run.")
            return []
        for page in range(1, max_pages + 1):
            params: dict[str, str] = {
                "draw": str(page),
                "start": str((page - 1) * PAGE_LENGTH),
                "length": str(PAGE_LENGTH),
                "orderColumn": LISTING_ORDER_COLUMN,
                "orderDir": LISTING_ORDER_DIR,
            }
            if recency_days is not None:
                params["fromdate"] = (date.today() - timedelta(days=int(recency_days))).isoformat()
            response = await session.get(USP_LISTING_API_URL, params=params)
            if response is None:
                break  # robots-disallowed or rate-limited -> stop politely
            try:
                payload = response.json()
            except ValueError:
                logger.warning("USP listing API returned a non-JSON body; stopping ingest.")
                break
            page_notices = parse_listing_json(payload, page=page)
            if not page_notices:
                break
            known = {n.notice_id for n in notices}
            notices.extend(n for n in page_notices if n.notice_id not in known)

        if notices and fetch_details:
            await _fetch_details(session, notices)
    except httpx.HTTPError as exc:
        # Exhausted retries on a listing/detail request: report what we have
        # instead of taking the scheduler's daily pass down (USP is a
        # secondary source next to TED).
        logger.warning("USP listing fetch failed after retries (graceful): %s", exc)
    return notices


__all__ = [
    "PAGE_LENGTH",
    "REQUEST_TIMEOUT",
    "USER_AGENT",
    "USP_BASE_URL",
    "USP_LISTING_API_URL",
    "USP_LISTING_URL",
    "UspDetail",
    "content_hash",
    "ingest_usp_notices",
    "parse_detail_html",
    "parse_listing_entry",
    "parse_listing_json",
]
