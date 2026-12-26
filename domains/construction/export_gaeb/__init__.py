"""GAEB DA86 export: StructuredTender + PricedLV -> priced GAEB DA86 XML.

Sibling of :mod:`domains.construction.export_onlv` for the GAEB DA-XML
award dialect. Public API::

    from domains.construction.export_gaeb import (
        export_gaeb, verify_export, ExportGateNotPassedError,
    )

``ExportGateNotPassedError`` is REUSED from the ONLV exporter - one gate,
one error type across both priced-export formats. ``verify_export`` (the
T08 sibling) checks DA86 shape and proves every PricedLV price survives
into the exported XML to the cent.
"""

from .exporter import GAEB_NS, ExportGateNotPassedError, export_gaeb
from .verify import verify_export

__all__ = ["GAEB_NS", "ExportGateNotPassedError", "export_gaeb", "verify_export"]
