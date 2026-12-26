"""T01: .ONLV -> StructuredTender parser.

Public API::

    from domains.construction.parser_onlv import (
        parse_onlv, scan_real_a2063, ONLVParseResult, RealA2063Scan,
        detect_dialect, DialectInfo, ONLVDialect,
        normalize_position_text, SYNONYM_TABLE,
        stlb_match_and_replace, suggest_canonical_text,
        normalize_unit, convert_quantity, convertible, UNIT_REGISTRY,
        diff_lv, LvDiff, PositionChange,
        check_bottom_up, ArithmeticFinding, BottomUpFindings,
        looks_like_gaeb, parse_gaeb, parse_with_fallback,
    )
    from domains.construction.parser_onlv.errors import (
        ONLVError, ONLVSchemaError, ONLVMalformedError, ONLVFieldError,
        ONLVContractEscalationError, ONLVUnsupportedDialectError,
    )
"""

from .addenda import LvDiff, PositionChange, diff_lv
from .bottomup import (
    ArithmeticFinding,
    BottomUpFindings,
    check_bottom_up,
)
from .dialects import DialectInfo, ONLVDialect, detect_dialect
from .errors import (
    ONLVContractEscalationError,
    ONLVError,
    ONLVFieldError,
    ONLVMalformedError,
    ONLVSchemaError,
    ONLVUnsupportedDialectError,
)
from .gaeb_adapter import looks_like_gaeb, parse_gaeb, parse_with_fallback
from .parser import (
    ONLVParseResult,
    RealA2063Scan,
    parse_onlv,
    scan_real_a2063,
)
from .stlb_canonical import stlb_match_and_replace, suggest_canonical_text
from .synonyms import SYNONYM_TABLE, normalize_position_text
from .units import (
    DIMENSIONS,
    UNIT_REGISTRY,
    UnitDefinition,
    convert_quantity,
    convertible,
    normalize_unit,
)

__all__ = [
    "DIMENSIONS",
    "SYNONYM_TABLE",
    "UNIT_REGISTRY",
    "ArithmeticFinding",
    "BottomUpFindings",
    "DialectInfo",
    "LvDiff",
    "ONLVContractEscalationError",
    "ONLVDialect",
    "ONLVError",
    "ONLVFieldError",
    "ONLVMalformedError",
    "ONLVParseResult",
    "ONLVSchemaError",
    "ONLVUnsupportedDialectError",
    "PositionChange",
    "RealA2063Scan",
    "UnitDefinition",
    "check_bottom_up",
    "convert_quantity",
    "convertible",
    "detect_dialect",
    "diff_lv",
    "looks_like_gaeb",
    "normalize_position_text",
    "normalize_unit",
    "parse_gaeb",
    "parse_onlv",
    "parse_with_fallback",
    "scan_real_a2063",
    "stlb_match_and_replace",
    "suggest_canonical_text",
]
