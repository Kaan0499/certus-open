"""Import the connector registry (side-effect registration)."""

from __future__ import annotations

from domains.construction.connectors.connector_datev import (
    register as _reg_datev,  # noqa: F401
)
from domains.construction.connectors.connector_gaeb import register as _reg_gaeb  # noqa: F401
from domains.construction.connectors.connector_onlv import register as _reg_onlv  # noqa: F401
