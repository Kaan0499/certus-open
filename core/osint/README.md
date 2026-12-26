# OSINT Intelligence Layer

Competitive and market intelligence for the Certus construction tender
platform — built from **public procurement records only** (the "alpha"
layer that helps a contractor decide *whether* to bid, *how* to price, and
*who* they are competing against).

## What it does

- **Award data collection** — pulls Austrian construction **contract-award
  notices** (who won, at what value) from the official EU TED API, in
  addition to the existing tender-notice ingestion.
- **Entity resolution** — links every company-name spelling encountered
  (`Bau GmbH`, `Bau Gesellschaft mbH`, `Bau Ges.m.b.H.`) to a single
  canonical `Entity` (conservative: never merges below confidence 0.7).
- **Contractor profiles** — per-contractor computed intelligence: win
  counts, award values, active regions/CPV sectors, quarterly trends,
  active/inactive classification.
- **Market intelligence** — aggregated snapshots (Austrian overview, one per
  federal state), seasonality, and trending sectors.
- **Intelligence API** — 7 authenticated endpoints exposing all of the above
  to the product UI.

## Legal constraints (non-negotiable)

Data comes **only** from open/public sources:

- ✅ TED (api.ted.europa.eu) — tender notices *and* award notices
- ✅ USP.gv.at — Austrian procurement portal
- ✅ eForms XML (EU 2019/1780)
- ✅ Austrian Firmenbuch / public company registry
- ✅ Public news / press releases / certification databases / Statistik Austria

Prohibited:

- ❌ DTAD, Vergabe24, ausschreibung.at, Subreport, or any aggregator
  protected under §87a UrhG (database-maker rights)
- ❌ Any source whose robots.txt/ToS forbids it; never exceed **2 req/sec**;
  stop on 429/403
- ❌ Personal data beyond what is public in procurement records (company
  names only; individuals only as public-registry directors)
- All data stored in EU-region storage; GDPR-clean by construction

## How to run the ingestion cycle

```bash
# 1. Pull fresh TED tender notices AND award notices
python -m core.data_ingestion.scheduler --once

# 2. Resolve all pending entity aliases
python -m core.osint.resolver_pipeline --resolve-all

# 3. Build/refresh contractor profiles
python -m core.osint.profile_builder --rebuild-all

# 4. Compute market snapshots + seasonality + trends
python -m core.osint.market_intel --compute-all
```

Notes:

- The scheduler also ingests award notices (see
  `core/data_ingestion/award_ingest.py`).
- During award ingestion, aliases are resolved **inline** via
  `get_or_create_entity`, so step 2 typically has little to do on a fresh
  run — it picks up stragglers and is idempotent.
- Runs are **idempotent** (dedupe on `notice_id + winner + award_date`),
  rate-limited (2 req/sec), and fail gracefully if TED is unreachable.

## How entity resolution works

`core/osint/` implements a conservative pipeline:

1. **`normalizer.py`** — lowercase, strip punctuation; fold legal suffixes
   (`GmbH`, `Ges.m.b.H.`, `AG`, `KG`, `e.U.`…) away for comparison (kept for
   display); normalize umlauts (`ä→ae`, `ö→oe`, `ü→ue`); expand common
   abbreviations (`Bau Ges. → Bau Gesellschaft`).
2. **`matcher.py`** — similarity tiers using `rapidfuzz`:
   - exact (after normalization) → 1.0
   - fuzzy (Levenshtein ≤ 2) → 0.9
   - token-overlap (same words, different order) → 0.8
   - prefix → 0.7
   - **below 0.7 → never auto-resolve**; left as `unresolved` for manual
     review (a false merge is worse than a missed merge).
3. **`entity_resolver.py`** — batch resolution against existing entities;
   creates new `Entity` rows on no-match; merges duplicate entities when
   discovered (e.g. same `registry_id`); logs every decision.
4. **`resolver_pipeline.py`** — `resolve_all_pending()`,
   `resolve_batch(names)`, `get_or_create_entity(name, source)`, and stats
   (entity count, resolution rate, unresolved count).

## Querying the intelligence API

All endpoints live under `/api/v1/intelligence/`, require the standard
`certus_session` cookie auth, and return typed JSON:

| Endpoint | Purpose |
| --- | --- |
| `GET /intelligence/contractors` | List contractor profiles (filter: `region`, `cpv_code`, `active_only`, `limit`, `offset`) |
| `GET /intelligence/contractors/{entity_id}` | Full profile with quarterly trends |
| `GET /intelligence/competitors` | **Key product feature** — contractors for a tender (`cpv_codes` CSV, `region`, `value_min`, `value_max`), ranked by relevance |
| `GET /intelligence/market/overview` | Latest Austrian construction snapshot |
| `GET /intelligence/market/regional` | 9 federal-state snapshots |
| `GET /intelligence/market/trends` | Trending sectors + seasonality (`months`) |
| `GET /intelligence/awards` | Award records (`winner_name`, `cpv_code`, `region`, `date_from`, `date_to`) |

The underlying query functions (`core/osint/queries.py`) are also usable
directly: `competitors_for_tender(...)`, `contractors_in_region(...)`,
`top_contractors(...)`, `market_share_estimate(...)`.

## Data freshness expectations

- **TED** publishes daily; the scheduler (`--once`) pulls newest-first
  (`SORT BY publication-date DESC` — verified live 2026-08-09: without it
  TED returns results oldest-first, and a bounded run would ingest the
  *oldest* edge of the recency window).
- **Notices**: recency window default 365 days; **awards**: 730 days
  (2 years of award history).
- **Contractor profiles** recompute on demand (`--rebuild-all`); schedule a
  weekly rebuild for production freshness.
- **Market snapshots** recompute on demand (`--compute-all`); the overview
  and regional endpoints recompute lazily if no snapshot is stored yet.

## Schema (Phase 1)

| Table | Purpose |
| --- | --- |
| `entities` | Resolved company entities (canonical name, variants, type, registry_id, confidence) |
| `entity_aliases` | Raw name→entity mappings feeding resolution |
| `award_records` | Who won what (tender title, CPV, authority, winner, value, region, source) |
| `contractor_profiles` | Computed per-contractor intelligence |
| `market_intelligence` | Aggregated market snapshots |

Migration: `db/migrations/versions/0003_osint_intelligence.py`.

## Tests

```bash
python -m pytest tests/test_osint_schema.py tests/test_award_ingest.py \
  tests/test_entity_resolution.py tests/test_profile_builder.py \
  tests/test_market_intel.py tests/test_api_intelligence.py -q
```
