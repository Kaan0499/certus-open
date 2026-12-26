"""T05: the GroundedExtractor - supplier reply text -> ExtractionResult + SupplierQuote.

Strictly per DESIGN.md. The model proposes (one JSON object); deterministic code
verifies (token, schema, citation anchors, LV position mapping, arithmetic) and
emits the frozen-contract artifacts. No PDF/workbook/OCR is ever opened here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from spec.contracts.extraction import (
    ExtractedField,
    ExtractionResult,
    SourceFormat,
)
from spec.contracts.priced import line_total
from spec.contracts.supplier import (
    PriceRequest,
    QuoteLine,
    QuoteStatus,
    SupplierQuote,
)
from spec.contracts.tender import Position

from .errors import (
    ModelOutputError,
    SourceParseError,
    UnknownTokenError,
)
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schema import GroundedExtractorOutput, LineDraft, UnmappedDraft

EXTRACTOR_ID = "grounded_extractor"

#: Model outputs below this are GROUNDED but NEEDS_REVIEW (contract logic).
#: Must stay equal to preisspiegel.AUTO_SELECT_CONFIDENCE_THRESHOLD and
#: strictly above DESCRIPTION_ONLY_CONFIDENCE_CAP (below).
REVIEW_THRESHOLD = 0.75

#: Orchestrator Task B (post-correction decision): a line matched to an LV
#: position purely by description (the source line carries NO position number)
#: is still GROUNDED, but its confidence is capped below the Preisspiegel's
#: auto-select threshold so it can never be auto-selected as the winning
#: price - it is flagged for MANDATORY human confirmation instead.
DESCRIPTION_ONLY_CONFIDENCE_CAP = 0.6

#: Remark appended to a QuoteLine whose mapping rested on the description
#: alone (no position number in the source text).
DESCRIPTION_ONLY_REMARK = (
    "Beschreibung-basierte Zuordnung ohne Positionsnummer; menschliche Bestaetigung erforderlich"
)


def _as_aware_utc(value: datetime | None) -> datetime | None:
    """Normalise a model-proposed datetime to timezone-aware UTC.

    A live model (unlike the recorded fixtures) sometimes writes a Bindefrist
    date without a UTC offset (e.g. ``"2026-09-15"``), which pydantic parses
    as a naive ``datetime``. The frozen ``SupplierQuote`` contract
    (spec/contracts/supplier.py) and the T07 rulebook's R13 check both compare
    ``valid_until`` against an aware ``received_at``/``now`` and raise
    ``TypeError: can't compare offset-naive and offset-aware datetimes`` on a
    naive value - discovered live against DeepSeek v4 Flash (WS-1/e2e-deploy).
    Never fabricated: a naive date is assumed UTC (the LV/prompt context is
    entirely Austrian, EUR, no other timezone is ever in play) - this is the
    same date-level assumption already flagged as open question C11 in
    domains/construction/compliance/DESIGN.md. Aware values pass through
    unchanged.
    """
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


_MARKER_PAGE = re.compile(r"^----\s*page\s+(\d+)\s*----$")
_MARKER_LINE = re.compile(r"^----\s*line\s+(\d+)\s*----$")
_MARKER_SHEET = re.compile(r"^----\s*([A-Za-z0-9_]+)!([A-Z]+)(\d+):([A-Z]+)(\d+)\s*----$")
_CLAUDE_LINE = re.compile(r"^L(\d+)$")
_CELL = re.compile(r"^([A-Z]+)(\d+)$")

#: A position-number-shaped token: 4-5 dot-separated 1-2 char alphanumeric
#: groups. OCR corruption (0l for 01, B for 8) still counts - the line is
#: anchored to a number, not to a description alone.
_POSITION_LIKE = re.compile(
    r"(?<!\d)[0-9lOIB]{1,2}(?:\.[0-9lOIB]{1,2}){3,4}(?!\d)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Docling export parsing
# ---------------------------------------------------------------------------


@dataclass
class Block:
    """One anchored block of the Docling text export."""

    kind: str  # "page" | "sheet" | "line"
    page: int | None = None
    sheet: str | None = None
    start_line: int | None = None
    lines: list[str] = field(default_factory=list)

    #: Once-computed normalized forms of ``lines`` (see ``normalized_lines``).
    _normalized_lines: tuple[str, ...] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def normalized_lines(self) -> tuple[str, ...]:
        """The normalized form of every line, computed at most once.

        ``_normalize`` is pure and idempotent, so a precomputed value is
        exactly what re-normalizing on every lookup would produce. The length
        guard keeps the cache correct if lines are appended between lookups
        (the parse path appends during construction; ``resolve`` runs only
        after parsing is complete).
        """
        cached = self._normalized_lines
        if cached is None or len(cached) != len(self.lines):
            cached = self._normalized_lines = tuple(_normalize(ln) for ln in self.lines)
        return cached


@dataclass
class DoclingSource:
    """Parsed, anchor-tagged text export. The ONLY input T05 consumes."""

    source_document_id: str
    source_format: SourceFormat
    blocks: list[Block]

    def resolve(
        self,
        *,
        page: int | None,
        clause: str | None,
        snippet: str | None = None,
    ) -> str | None:
        """Resolve a citation anchor (page + clause) to the exact source line.

        ``L<n>`` is 1-based within a page block, counting from the first
        non-blank text line after the marker. ``sheet!C<r>`` addresses the real
        Excel grid row. Returns None when the anchor does not resolve - a
        grounding failure.

        FIX-4 tolerance (t05_live_run_report.md): the live model miscounts
        ``L<n>`` by +/-1 on long page blocks roughly 3 times out of 4. When the
        strict line is in range but its text does not carry the citation
        snippet, the block is re-searched for a UNIQUE line carrying the
        snippet - exactly one match grounds it, zero or several fail (the
        anchor is never widened and nothing is fabricated). An out-of-range
        ``L<n>`` stays unresolvable.
        """
        if clause is None:
            return None

        # Normalize the snippet once per resolution; the same value was
        # previously recomputed inside every _snippet_matches call and every
        # _unique_snippet_line fallback scan (_normalize is pure, so the
        # result is identical).
        norm_snippet = _normalize(snippet) if snippet else None

        m_line = _CLAUDE_LINE.match(clause)
        if m_line:
            want = int(m_line.group(1))
            for block in self.blocks:
                if block.kind == "page" and block.page == page:
                    if 1 <= want <= len(block.lines):
                        line = block.lines[want - 1]
                        if norm_snippet and norm_snippet in block.normalized_lines()[want - 1]:
                            return line
                        return _unique_snippet_line(block, snippet, norm_snippet=norm_snippet)
                    # Out of range for this page block: keep scanning (page
                    # numbers are unique per source, so this is a refusal).
                    continue
                if block.kind == "line" and page is None and block.start_line is not None:
                    idx = want - block.start_line
                    if 0 <= idx < len(block.lines):
                        line = block.lines[idx]
                        if norm_snippet and norm_snippet in block.normalized_lines()[idx]:
                            return line
                        return _unique_snippet_line(block, snippet, norm_snippet=norm_snippet)
                    # Out of range for THIS line block: a multi-block line
                    # source (e.g. blocks 5-10 and 20-25) must still let a
                    # later block resolve, as the original code did.
                    continue
            return None

        if "!" in clause:
            sheet_name, cell = clause.split("!", 1)
            m_cell = _CELL.match(cell)
            if not m_cell:
                return None
            row = int(m_cell.group(2))
            for block in self.blocks:
                if block.kind == "sheet" and block.sheet == sheet_name:
                    if 1 <= row <= len(block.lines):
                        line = block.lines[row - 1]
                        if norm_snippet and norm_snippet in block.normalized_lines()[row - 1]:
                            return line
                        return _unique_snippet_line(block, snippet, norm_snippet=norm_snippet)
                    # Out of range for THIS sheet block: keep scanning so a
                    # later block with the same sheet name can still resolve
                    # (mirrors the page/line branches above).
                    continue
        return None


def parse_docling_export(text: str) -> DoclingSource:
    """Parse the anchor-tagged text export into a DoclingSource.

    Raises SourceParseError when the mandatory header is missing or malformed.
    """
    lines = [ln.rstrip("\n\r") for ln in text.splitlines()]
    source_id: str | None = None
    source_format: SourceFormat | None = None
    blocks: list[Block] = []

    current: Block | None = None

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("# DOCLING_EXPORT"):
            continue
        if stripped.startswith("source_document_id:"):
            source_id = stripped.split(":", 1)[1].strip()
            continue
        if stripped.startswith("source_format:"):
            fmt = stripped.split(":", 1)[1].strip().lower()
            try:
                source_format = SourceFormat(fmt)
            except ValueError as exc:
                raise SourceParseError(f"unknown source_format {fmt!r}") from exc
            continue

        m_page = _MARKER_PAGE.match(stripped)
        m_line = _MARKER_LINE.match(stripped)
        m_sheet = _MARKER_SHEET.match(stripped)
        if m_page:
            current = Block(kind="page", page=int(m_page.group(1)))
            blocks.append(current)
            continue
        if m_sheet:
            current = Block(kind="sheet", sheet=m_sheet.group(1))
            blocks.append(current)
            continue
        if m_line:
            current = Block(kind="line", start_line=int(m_line.group(1)))
            blocks.append(current)
            continue

        # Any other non-empty line is block content.
        if stripped:
            if current is None:
                # Content before any marker - treat as a synthetic page-1 block
                # only if we have no blocks yet; otherwise ignore stray text.
                if not blocks:
                    current = Block(kind="page", page=1)
                    blocks.append(current)
                else:
                    continue
            current.lines.append(stripped)

    if source_id is None or source_format is None:
        raise SourceParseError(
            "Docling export is missing the source_document_id / source_format header"
        )
    return DoclingSource(
        source_document_id=source_id,
        source_format=source_format,
        blocks=blocks,
    )


def _normalize(text: str) -> str:
    """Lowercase + collapse whitespace for anchor/snippet comparison."""
    return re.sub(r"\s+", " ", text.strip().lower())


def _snippet_matches(snippet: str | None, resolved_line: str) -> bool:
    """True when the citation snippet is consistent with the resolved line."""
    if not snippet:
        return False
    return _normalize(snippet) in _normalize(resolved_line)


def _unique_snippet_line(
    block: Block,
    snippet: str | None,
    *,
    norm_snippet: str | None = None,
) -> str | None:
    """The single line whose normalized text carries the citation snippet.

    Returns None when the snippet matches nothing OR more than one line - a
    grounding failure, never a guess. This is the safe tolerance for the
    dominant live failure mode (L<n> off-by-one): the model's verbatim
    reading of the line it priced is used to re-find that exact line, and
    ambiguity is refused rather than resolved.

    ``norm_snippet`` may be the already-normalized snippet (identical value;
    computed once per resolution so the per-position fallback scan never
    re-normalizes it). The per-line normalized text comes from
    ``Block.normalized_lines()`` - computed once per block instead of inside
    this scan - which is exact because ``_normalize`` is pure and idempotent.
    """
    if not snippet:
        return None
    norm = _normalize(snippet) if norm_snippet is None else norm_snippet
    hits = [
        ln for ln, nln in zip(block.lines, block.normalized_lines(), strict=True) if norm in nln
    ]
    if len(hits) == 1:
        return hits[0]
    return None


def _line_carries_position_number(line: str, position_number: str) -> bool:
    """True when the source line itself states the position number.

    Separator-tolerant: ``01 01 02 03 01`` and ``01.01.01.01-01`` count as an
    explicit anchor, not just the canonical dotted form. The Z-less bare form
    is also an anchor (a supplier quotes a Z-Position bare; the Z-trap
    normalisation resolves it to the ``Z``-prefixed canonical). A line that
    carries the number nowhere (e.g. ``Aushub Maschinell 250,000 m3 8,50
    2.125,00``) is a description-only match (orchestrator Task B).
    """
    core = position_number.removeprefix("Z")
    parts = core.lower().split(".")
    if not all(parts) or len(parts) < 2:
        return False
    # Word-boundary anchors keep ``01.01.03.01.011`` from counting as
    # carrying ``01.01.03.01.01`` (reviewer hardening; safe direction only).
    pattern = r"(?<![\d.])" + r"[\s.\-]+".join(re.escape(p) for p in parts) + r"(?![\d.])"
    return re.search(pattern, _normalize(line)) is not None


def _has_position_like_token(line: str) -> bool:
    """True when the line carries ANY position-number-shaped token.

    A number anchored to the line - including an OCR-corrupted one like
    ``0l.0l.0l.0l.0l`` for ``01.01.01.01.01`` - is NOT a description-only
    match, so the orchestrator cap must not apply to it.
    """
    return _POSITION_LIKE.search(line) is not None


# ---------------------------------------------------------------------------
# Model output validation (schema gate, one repair retry)
# ---------------------------------------------------------------------------


def _strip_code_fences(raw: str) -> str:
    """Remove markdown code fences around a JSON payload.

    Claude via the OpenAI-compatible endpoint often wraps the JSON object in
    markdown fences, sometimes preceded by a sentence ("Hier ist das JSON:");
    the fenced block is then located anywhere in the text. Only the fence is
    removed - the payload itself is untouched, so the schema gate still
    validates everything it parsed. Text without a usable fence is returned
    unchanged for the parser (and the repair retry).
    """
    text = raw.strip()
    if text.startswith("```"):
        newline = text.find("\n")
        if newline == -1:
            # A lone fence line is not a fenced JSON payload; leave it for the
            # parser (and the repair retry) rather than guessing at its content.
            return text
        text = text[newline + 1 :].strip()
    else:
        fence = text.find("```")
        if fence != -1:
            after = text[fence:]
            newline = after.find("\n")
            if newline != -1:
                text = after[newline + 1 :].strip()
    # Cut anything after the closing fence (trailing prose, a second fence
    # marker or an explanation). Line-anchored on purpose: a triple backtick
    # INSIDE a JSON string is legal payload content and must not be treated as
    # a fence (the caller parses the raw text first anyway).
    for marker in ("\n```", "\r\n```"):
        close = text.find(marker)
        if close != -1:
            return text[:close].strip()
    if text.endswith("```"):
        return text[:-3].strip()
    return text


def _loads_tolerant(raw: str) -> object:
    """``json.loads`` with a fenced-payload fallback.

    The RAW text is parsed first: a payload that is already valid JSON is never
    rewritten, so a triple backtick inside a JSON string cannot corrupt a good
    answer. Only when the raw text is not JSON is the markdown fence stripped
    and the parse retried (Claude via the OpenAI-compatible endpoint often
    wraps the object in ```json fences).
    """
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        stripped = _strip_code_fences(raw)
        if stripped == raw:
            raise
        return json.loads(stripped)


def _parse_and_validate(
    raw: str,
    model_call: Callable[[str, str], str],
    system: str,
    user: str,
) -> GroundedExtractorOutput:
    """Parse the model's JSON and validate against GroundedExtractorOutput.

    One repair-retry is allowed with the validation error appended to the user
    prompt; a second failure raises ModelOutputError.
    """
    for attempt in (1, 2):
        try:
            data = _loads_tolerant(raw)
        except json.JSONDecodeError as exc:
            if attempt == 2:
                raise ModelOutputError(f"model returned invalid JSON: {exc}") from exc
            user = _repair_prompt(user, f"JSON parse error: {exc}")
            raw = model_call(system, user)
            continue
        try:
            return GroundedExtractorOutput.model_validate(data)
        except Exception as exc:  # pydantic ValidationError or value errors
            if attempt == 2:
                raise ModelOutputError(f"model output failed schema validation: {exc}") from exc
            user = _repair_prompt(user, f"Schema validation error: {exc}")
            raw = model_call(system, user)
    raise ModelOutputError("model output could not be validated")  # pragma: no cover


def _repair_prompt(user_prompt: str, error_text: str) -> str:
    """Return the user prompt with the validation error appended for a retry."""
    return (
        f"{user_prompt}\n\n"
        f"YOUR PREVIOUS OUTPUT WAS REJECTED. Fix it and return the JSON only.\n"
        f"REJECTION REASON:\n{error_text}"
    )


# ---------------------------------------------------------------------------
# Position mapping (Z-prefix trap + disclosed subset)
# ---------------------------------------------------------------------------


def resolve_lv_position(
    proposed: str | None,
    lv_positions: dict[str, Position],
    disclosed: set[str],
) -> str | None:
    """Resolve a model-proposed position_number to a canonical LV position.

    Returns the canonical number, or None when the proposal is not a real LV
    position (never coerced, never guessed). A bare number that is the Z-less
    form of exactly one Z-Position is normalised up to the ``Z``-prefixed form.
    """
    if not proposed:
        return None
    if proposed in lv_positions and proposed in disclosed:
        return proposed
    if not proposed.startswith("Z"):
        candidate = "Z" + proposed
        if candidate in lv_positions and candidate in disclosed:
            return candidate
    return None


# ---------------------------------------------------------------------------
# Main entrypoint
# ---------------------------------------------------------------------------


def ingest_reply(
    text_export: str,
    *,
    lv_positions: list[Position],
    request: PriceRequest,
    model_call: Callable[[str, str], str],
    received_at: datetime | None = None,
) -> tuple[ExtractionResult, SupplierQuote]:
    """Turn one Docling text export into an ExtractionResult and a SupplierQuote.

    Steps (DESIGN.md §8): parse source -> model call -> schema validate (one
    repair retry) -> token resolve -> position mapping + grounding split ->
    arithmetic check -> emit contracts. Raises a typed error on any hard
    failure; never fabricates a citation and never coerces a position.

    ``received_at`` is injectable so the canonical-fixture tests can pin the
    acceptance moment next to the fixture's frozen ``valid_until`` (the
    SupplierQuote contract rejects ``valid_until < received_at`` — with the
    live default ``now()`` a frozen July fixture turns stale as the clock
    moves on). Production callers leave it None: the contract then stamps
    ``now()`` exactly as before (no behavior change).
    """
    source = parse_docling_export(text_export)
    lv = {p.position_number: p for p in lv_positions}
    disclosed = set(request.disclosed_positions or [])

    system_prompt = SYSTEM_PROMPT
    user_prompt = build_user_prompt(
        text_export=text_export,
        request=request,
        lv_positions=lv_positions,
        source_document_id=source.source_document_id,
        source_format=source.source_format.value,
    )
    raw = model_call(system_prompt, user_prompt)
    output = _parse_and_validate(raw, model_call, system_prompt, user_prompt)

    # -- 5.1 token resolution ------------------------------------------------
    if output.token != request.token:
        raise UnknownTokenError(
            f"model output token does not match the resolved PriceRequest "
            f"(expected {request.token!r}, got {output.token!r})"
        )

    # -- source consistency --------------------------------------------------
    if output.source_document_id != source.source_document_id:
        raise SourceParseError(
            f"model output source_document_id {output.source_document_id!r} does "
            f"not match the Docling header {source.source_document_id!r}"
        )
    if output.source_format is not source.source_format:
        raise SourceParseError(
            f"model output source_format {output.source_format.value!r} does not "
            f"match the Docling header {source.source_format.value!r}"
        )

    errors: list[str] = []
    fields: list[ExtractedField[object]] = []
    quote_lines: list[QuoteLine] = []

    # -- 5.2 + 5.3 mapping and grounding split -------------------------------
    for draft in output.lines:
        _map_line(
            draft=draft,
            source=source,
            lv=lv,
            disclosed=disclosed,
            fields=fields,
            quote_lines=quote_lines,
        )

    for unmapped_draft in output.unmapped:
        _map_unmapped(unmapped_draft, fields)

    # -- 5.4 arithmetic check (supplier's own total, Eventualen included) -----
    computed = _sum_grounded(quote_lines)
    stated_total = output.quote.stated_total
    if stated_total is not None and computed is not None and computed != stated_total:
        delta = computed - stated_total
        fields.append(
            ExtractedField(
                name="stated_total_mismatch",
                value=f"stated_total {stated_total} != sum(quantity x unit_price) = {computed} (delta {delta})",
                confidence=1.0,
                citation=None,
                extractor=EXTRACTOR_ID,
                notes="supplier-stated total disagrees with their own line arithmetic; kept as written",
            )
        )

    # -- 5.4 status -----------------------------------------------------------
    if output.quote.status is QuoteStatus.DECLINED:
        status = QuoteStatus.DECLINED
    elif quote_lines:
        status = QuoteStatus.PARSED
    else:
        status = QuoteStatus.RECEIVED
        attempted = len(output.lines) + len(output.unmapped)
        if attempted:
            # Content was present but nothing resolved to a grounded position.
            errors.append("OCR quality insufficient - no reliable position/price pairs")
        else:
            errors.append("no priced lines found; quote held as RECEIVED pending a follow-up")

    # -- 5.4 currency (v0 is EUR-only; a foreign-currency quote is surfaced) ---
    if output.quote.currency != "EUR":
        errors.append(
            f"quote currency {output.quote.currency} differs from EUR LV currency "
            f"- quote must not flow into an EUR Preisspiegel"
        )

    extraction = ExtractionResult(
        source_document_id=output.source_document_id,
        source_format=output.source_format,
        fields=fields,
        extractor=EXTRACTOR_ID,
        errors=errors,
    )

    # Frozen-fixture injection: absent => the contract's default_factory
    # stamps now(), exactly the pre-injection behavior (None would fail the
    # datetime field, so the kwarg is added only when pinned).
    received_kwargs: dict[str, Any] = {} if received_at is None else {"received_at": received_at}
    quote = SupplierQuote(
        request_id=request.request_id,
        token=request.token,
        tender_id=request.tender_id,
        package_id=request.package_id,
        supplier_id=request.supplier_id,
        status=status,
        valid_until=_as_aware_utc(output.quote.valid_until),
        currency=output.quote.currency,
        lines=quote_lines,
        nachlass_percent=output.quote.nachlass_percent,
        stated_total=stated_total,
        source_document_id=output.source_document_id,
        source_format=output.source_format,
        extraction_id=extraction.extraction_id,
        conditions=output.quote.conditions,
        **received_kwargs,
    )
    return extraction, quote


# ---------------------------------------------------------------------------
# Per-line mapping
# ---------------------------------------------------------------------------


def _map_line(
    *,
    draft: LineDraft,
    source: DoclingSource,
    lv: dict[str, Position],
    disclosed: set[str],
    fields: list[ExtractedField[object]],
    quote_lines: list[QuoteLine],
) -> None:
    """Map one LineDraft: verify position + citation, then split grounded/unmapped.

    Never fabricates a citation and never coerces a position number. A line that
    fails mapping is emitted as an UNGROUNDED ExtractedField (visible to the
    reviewer), not dropped and not turned into a QuoteLine.
    """
    canonical = resolve_lv_position(draft.position_number, lv, disclosed)
    anchor_ok = True
    citation = draft.citation
    resolved: str | None = None
    if citation is not None:
        resolved = source.resolve(
            page=citation.page,
            clause=citation.clause,
            snippet=citation.snippet,
        )
        anchor_ok = resolved is not None and _snippet_matches(citation.snippet or "", resolved)
        if not anchor_ok:
            # The value's evidence cannot be tied to a real source line.
            citation = None

    # F29 (security-testing 2026-09-20): a grounded line's EMITTED PRICE must
    # be verifiable against the resolved source line - the citation snippet
    # alone only proves the text was seen, not that the value is faithful.
    # A model that rewrites 12,50 -> 0,01 while citing the same line must NOT
    # enter the Preisspiegel as grounded (value-vs-source fidelity gap).
    value_grounded = True
    if canonical is not None and citation is not None and draft.unit_price is not None:
        value_grounded = _line_contains_price(resolved or "", draft.unit_price)

    # Defensive duplicate demotion (live model): a model that prices the same
    # canonical position twice in one reply must not crash the frozen
    # SupplierQuote contract (SupplierQuote._check_quote rejects a position
    # priced twice). The first satisfying line keeps its grounded status; the
    # duplicate falls through to the UNGROUNDED branch below.
    duplicate_position = canonical is not None and any(
        line.position_number == canonical for line in quote_lines
    )

    if canonical is not None and not duplicate_position and citation is not None and value_grounded:
        position = lv[canonical]
        remark = _unit_mismatch_remark(position.unit, draft.unit)
        # Orchestrator Task B: a match based purely on the description (the
        # source line carries NO position number) is still GROUNDED, but its
        # confidence is capped below the Preisspiegel auto-select threshold
        # and it is flagged for MANDATORY human confirmation - it must never
        # be auto-selected as the winning price.
        description_only = (
            resolved is not None
            and not _line_carries_position_number(resolved, canonical)
            # OCR-corrupted numbers still anchor the line to a number; only a
            # line with NO position-shaped token anywhere is description-only.
            and not _has_position_like_token(resolved)
        )
        if description_only:
            confidence = min(draft.confidence, DESCRIPTION_ONLY_CONFIDENCE_CAP)
            remark = (
                "; ".join(filter(None, [DESCRIPTION_ONLY_REMARK, remark]))
                or DESCRIPTION_ONLY_REMARK
            )
        else:
            confidence = draft.confidence
        quote_lines.append(
            QuoteLine(
                position_number=canonical,
                unit_price=draft.unit_price,
                quantity=draft.quantity,
                unit=draft.unit,
                total_price=draft.line_total,
                lead_time_days=draft.lead_time_days,
                confidence=confidence,
                citation=citation,
                alternative=draft.alternative,
                remark=remark,
            )
        )
        for name, value in (
            ("unit_price", draft.unit_price),
            ("quantity", draft.quantity),
            ("unit", draft.unit),
            ("line_total", draft.line_total),
            ("lead_time_days", draft.lead_time_days),
        ):
            if value is None:
                continue
            fields.append(
                ExtractedField(
                    name=f"line_{draft.raw_line_id}_{name}",
                    value=value,
                    confidence=confidence,
                    citation=citation,
                    extractor=EXTRACTOR_ID,
                    notes=(DESCRIPTION_ONLY_REMARK if description_only else None),
                )
            )
        return

    # -- unmapped or unverifiable -> UNGROUNDED ExtractedField ---------------
    # A line that cannot become a grounded QuoteLine is demoted to an
    # UNGROUNDED record (citation=None) so it is excluded downstream, yet kept
    # visible to the reviewer (DESIGN.md §5.2-5.3, acceptance table).
    notes = []
    if duplicate_position:
        notes.append(
            f"Position {canonical} bereits bepreist (erste Zeile behalten); Duplikat ausgeschieden"
        )
    if canonical is None:
        if draft.position_number:
            notes.append(
                "position number does not exist in the LV - never coerce to a nearest match"
            )
        else:
            notes.append("no LV position proposed")
    if not anchor_ok:
        notes.append("citation could not be verified against the source text")
    if not value_grounded:
        notes.append(
            f"unit_price {draft.unit_price} is not present in the cited source line - "
            "value rewrite rejected (F29 value-vs-source fidelity)"
        )
    fields.append(
        ExtractedField(
            name=f"line_{draft.raw_line_id}_unmapped",
            value=draft.source_text,
            confidence=draft.confidence,
            citation=None,
            extractor=EXTRACTOR_ID,
            notes="; ".join(notes) if notes else None,
        )
    )


def _map_unmapped(
    draft: UnmappedDraft,
    fields: list[ExtractedField[object]],
) -> None:
    """UnmappedDraft -> an UNGROUNDED ExtractedField (never a QuoteLine).

    Unmappable lines carry no usable LV position, so they are emitted with
    citation=None (UNGROUNDED) and kept visible to the reviewer only.
    """
    fields.append(
        ExtractedField(
            name=f"line_{draft.raw_line_id}_unmapped",
            value=draft.source_text,
            confidence=draft.confidence,
            citation=None,
            extractor=EXTRACTOR_ID,
            notes=draft.notes,
        )
    )


def _unit_mismatch_remark(lv_unit: str | None, quote_unit: str | None) -> str | None:
    """Flag a supplier-stated unit that differs from the LV unit.

    The mismatch is grounded and left for T07 to judge; it is never coerced here.
    """
    if lv_unit is None or quote_unit is None:
        return None
    if quote_unit.strip().upper() == lv_unit.strip().upper():
        return None
    return f"Einheit weicht vom LV ab (LV: {lv_unit})"


def _sum_grounded(quote_lines: list[QuoteLine]) -> Decimal | None:
    """Sum quantity x unit_price over all grounded mapped lines.

    The Eventualposition carve-out is NOT applied here: this checks the
    supplier's OWN stated total against everything they priced (DESIGN.md §5.4).
    """
    total = Decimal("0.00")
    counted = False
    for line in quote_lines:
        if line.quantity is not None:
            total += line_total(line.quantity, line.unit_price)
            counted = True
        elif line.total_price is not None:
            total += line.total_price
            counted = True
    return total if counted else None


#: One maximal number-run (F29 value grounding). Deliberately contains NO
#: whitespace class: LV columns are space-separated ("45,500 m3 12,50"),
#: so a run ends at any space/letter/semicolon. "1.250,50" (dot-thousand)
#: and "1 250,50" style space-thousands are NOT supported - the column
#: ambiguity ("30 12,50" = two numbers) is far more common than the rare
#: space-thousand form.
_PRICE_TOKEN = re.compile(r"\d[\d.,]*\d")


def _normalize_number_token(token: str) -> Decimal | None:
    """Parse one number token into a Decimal (DE-tolerant), or None.

    Handles "12,50", "12.50", "1.250,50", "1 250,50" and "1250" alike.
    Ambiguous "1.250" (3 trailing digits, more than one group) reads as a
    German thousand separator; single-dot "12.5" reads as a decimal point.
    """
    t = token.replace(" ", "")
    if not t:
        return None
    if "," in t and "." in t:
        # Last separator wins as the decimal mark (German grouping).
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    elif "." in t and len(t.split(".")[-1]) == 3 and len(t.split(".")) > 2:
        t = t.replace(".", "")  # thousand separator
    try:
        d = Decimal(t)
    except Exception:  # noqa: BLE001 - malformed token => not a price
        return None
    if not d.is_finite():
        return None
    return d


def _line_contains_price(line: str, price: Decimal) -> bool:
    """True when ``line`` carries a number token numerically equal to ``price``.

    F29 (security-testing 2026-09-20): the extraction rails only ever
    required the CITATION SNIPPET to appear in the resolved line - a model
    could emit a fabricated value (e.g. 0,01) grounded on a line whose real
    price is 12,50 and it flowed into the Preisspiegel. Grounded values must
    be verifiable against the source line.
    """
    for m in _PRICE_TOKEN.finditer(line or ""):
        normalized = _normalize_number_token(m.group(0))
        if normalized is not None and normalized == price:
            return True
    return False


__all__ = [
    "EXTRACTOR_ID",
    "DoclingSource",
    "ingest_reply",
    "parse_docling_export",
    "resolve_lv_position",
]
