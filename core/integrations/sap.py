"""SAP integration (WS-3): documented OData + IDoc exchange shapes.

Two independent surfaces:

1. **OData client** - reads entity sets from an SAP gateway service using the
   documented OData V2 query conventions (``$filter`` / ``$top`` /
   ``$format=json``) and builds OData POST payloads. The HTTP call itself goes
   through the same ``request`` seam as every other connector, so tests run
   against recorded-shape samples.

2. **IDoc flat file** - parses the classic IDoc text-file representation
   (control record ``EDIDC`` + data segments ``E2...``, segment name at
   character offset 3, records newline-separated). The default segment field
   layout shipped here is a **SYNTHESIZED ORDERS05-style sample layout**
   (marked); real certification requires the actual SAP segment definitions.

Certification itself is out of scope here.
"""

from __future__ import annotations

from typing import Any

from core.integrations.base import IntegrationError, IntegrationTransport

PROVIDER = "sap"

__all__ = [
    "SYNTHETIC_ORDERS05_LAYOUT",
    "IntegrationError",
    "build_purchase_order_payload",
    "odata_fetch",
    "parse_idoc_file",
]


# ---------------------------------------------------------------------------
# OData (V2 conventions as used by SAP Gateway)
# ---------------------------------------------------------------------------
def odata_fetch(
    request: IntegrationTransport,
    *,
    service_url: str,
    entity_set: str,
    filter_expr: str = "",
    top: int = 0,
) -> list[dict[str, Any]]:
    """GET an entity set; returns the ``d.results`` collection."""
    params: dict[str, str] = {"$format": "json"}
    if filter_expr:
        params["$filter"] = filter_expr
    if top:
        params["$top"] = str(top)
    url = f"{service_url.rstrip('/')}/{entity_set.lstrip('/')}"
    status, body = request("GET", url, params=params)
    if status >= 300:
        raise IntegrationError(PROVIDER, status, "odata_fetch_failed")
    data = body.get("d", body) if isinstance(body, dict) else {}
    results = data.get("results", data if isinstance(data, list) else [])
    return list(results)


def build_purchase_order_payload(
    *,
    vendor_number: str,
    position_number: str,
    short_text: str,
    quantity: str | int | float,
    unit_price: str | int | float,
    currency: str = "EUR",
) -> dict[str, Any]:
    """Award -> SAP purchase-order item payload (documented PO shape)."""
    return {
        "Vendor": vendor_number,
        "PoNumber": position_number,
        "ShortText": short_text[:40],  # SAP Txz01 40-char limit
        "Quantity": str(quantity),
        "NetPrice": str(unit_price),
        "Currency": currency,
    }


# ---------------------------------------------------------------------------
# IDoc flat file
# ---------------------------------------------------------------------------
#: SYNTHETIC sample layout for ORDERS05-style segments: segment name ->
#: [(offset, length, field-name), ...] within the record AFTER the name.
#: MARKED SYNTHETIC - see module docstring.
SYNTHETIC_ORDERS05_LAYOUT: dict[str, tuple] = {
    "EDIDC": ((0, 6, "docnum"), (6, 8, "idoctyp"), (14, 4, "mestyp")),
    "E2EDK01001": ((0, 6, "belnr"), (6, 10, "netvalue")),
    "E2EDP01001": ((0, 6, "posnr"), (6, 18, "menge"), (24, 14, "matnr"), (38, 15, "preis")),
}


def parse_idoc_file(text: str, *, layout: dict[str, tuple] | None = None) -> list[dict[str, Any]]:
    """Parse an IDoc flat file into per-segment dicts.

    Convention: each line starts with a 2-character record prefix; the
    segment name is the first whitespace-delimited token after it (the
    classic fixed-position file pads names with spaces). Field offsets in the
    layout are relative to the data area right after that single separator.
    Unknown segments are kept with their raw remainder so nothing is silently
    dropped.
    """
    layout = layout if layout is not None else SYNTHETIC_ORDERS05_LAYOUT
    records: list[dict] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if len(raw) < 3:
            raise IntegrationError(PROVIDER, 0, f"idoc_record_too_short:{raw!r}")
        body = raw[2:]
        if " " in body:
            seg, rest = body.split(" ", 1)
        else:
            seg, rest = body, ""
        fields: dict[str, str] = {}
        for offset, length, name in layout.get(seg, ()):
            fields[name] = rest[offset : offset + length].strip()
        if seg not in layout:
            fields["_raw"] = rest.strip()
        records.append({"segment": seg, **fields})
    return records
