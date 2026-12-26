# Certus Architecture v3.1 — Binding Addendum (supersedes Entwurf v3 on conflict)
PRINCIPLES: P1 additive (core trunk unchanged); P2 trust (every price has provenance; auto-fill =
pre-fill + human confirm until calibrated; ÖNORM/BVergG compliance gate before any export/bid);
P3 single persistence (Postgres+alembic+pgvector, RLS/tenant-consistent); P4 EU sovereignty (pricing
LLM behind env gateway; EU model = production default; "Claude" is placeholder, not a decision);
P5 hard vetoes beat scores.
DECISIONS:
D1 Integration: v1 = GAEB file exchange (ship; connector exists). Plug-in SDK only where a vendor
   offers a real SDK. Live-position interface stub now.
D2 Domain-Knowledge-Agent: curated tables regulations(id,system,ref,effective_from); classes(id,
   system,code,label,effective_from,obsolete_from); facilities(id,type,classes[],lat,lon). API:
   classify(text,date)->(class,conf,veraltet); veto(record,tender_date)->HARD flag when record.class
   obsolete at tender_date. classify conf<threshold => flag (never guess). Seed: EBV-2023 effective,
   pre-EBV Z-classes obsolete (minimal seed only).
D3 Ingestion: parse(GAEB/PDF/Excel via existing adapter)→dedupe→unit-normalize→valorize(index-adjust
   to today; index source=open, stub)→provenance(source,doc,page/line)→quality flag→embed→vault.
D4 Vault: tenant-scoped pgvector table; record=(position_text,gaeb_code,unit,price_raw,
   price_valorized,date,supplier,project,provenance,quality,embedding). Feedback: accepted/corrected
   prices written back with provenance=user-confirmed.
D5 Retrieval: hybrid semantic+GAEB-fuzzy; min-k=3 for auto-fill consideration; exact GAEB match +
   sim≥high => fast path (no CoT).
D6 Pricing agent: model-agnostic via gateway; CoT only for borderline; output suggestion+citations;
   batch + cache key (position_text+class+month).
D7 Scorer: w1*sim+w2*recency(valorized)+w3*variance; HARD vetoes (veraltet, unit mismatch, class
   mismatch, k<3) => force flag; threshold calibrated+logged (initial=open).
D8 Decision: high+no-veto => pre-fill EP+citation, human confirm (first N; then risk-based sampling);
   else flag => supplier RFQ (reuse T04/T05) or manual.
D9 Cold start: own vault → consented aggregate benchmark → supplier RFQ → manual.
D10 Disposal: geocode project+facilities; road-distance approx; cost/km-ton; Sonderabfall branch.
D11 Events: data-strategy events table; log suggestion/confidence/accept/edit/flag; edit+original-
   confidence pairing; feeds calibration.
NON-GOALS (this build): full CoT agent at scale; plug-in SDK; live SAP/DATEV; cross-tenant aggregate
layer; ANKÖ live crawl.
OPEN (human): N confirm-count; calibrated threshold; valorization index source; geocoding provider;
AI-Act classification memo.