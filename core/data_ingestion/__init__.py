"""Public tender notice ingestion (legal sources only: TED, USP.gv.at, eForms).

This package pulls structured MARKET metadata about Austrian construction
tenders from open government sources — it does NOT ingest .ONLV files (that
is core/dataset/) and never touches commercial aggregators (DTAD, Vergabe24,
ausschreibung.at), which are protected under §87a UrhG.
"""

from __future__ import annotations

__all__: list[str] = []
