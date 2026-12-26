"""T02: Package LV positions into trade packages.

Deterministic classification by (library, Leistungsgruppe) code with keyword
fallback on Kurztext.  Every PackageLine carries a confidence and rationale.

The LG→Trade maps in this module are derived from the REAL, primary-source
code sets extracted from the official .onlb libraries:

- LB-HB-023-2021 (Hochbau): 59 top-level Leistungsgruppen — the map below
  covers every code that denotes a single Gewerk.  Administrative codes
  (00, 01, 06, 09, 14, 15, 16, 18, 19, 20, 25) are deliberately NOT mapped
  to any trade — they are cross-cutting cost/condition groups.  Codes 05 and
  17 do not exist in LB-HB at all (confirmed gaps).
- LB-HT-014-2021 (Haustechnik): 50 top-level Leistungsgruppen.  The SAME
  2-digit codes mean DIFFERENT trades in LB-HT (e.g. 11 = Beleuchtung here,
  but 11 = Estricharbeiten in LB-HB).  The LB-HT map is therefore applied
  ONLY to positions tagged LB-HT via ``lb_reference``.
- LB-VI (Verkehr/Infrastruktur): a PAID FSV dataset whose code table is not
  publicly verifiable — its codes are NEVER guessed.  LB-VI positions fall
  back to keyword rules only, flagged as partially-validated.

Ground truth: ``datasets/lb_libraries/lg_to_trade_map.json``.

The PARTITION INVARIANT is enforced: every position appears in exactly one
TradePackage or in TradePackageSet.unassigned.  Self-check after packaging;
fail loudly if invariant is violated.
"""

from __future__ import annotations

from collections import defaultdict

from spec.contracts.packaging import (
    PackageLine,
    PackageStatus,
    Trade,
    TradePackage,
    TradePackageSet,
)
from spec.contracts.tender import Position, StructuredTender

# ---------------------------------------------------------------------------
# REAL LB-HB-023-2021 LG → Trade mapping
# ---------------------------------------------------------------------------
# 59 real LGs; the 11 administrative codes and the 2 gap codes (05, 17) are
# deliberately absent — an unmapped code must fall through to keyword rules /
# unassigned, never be force-assigned.  Trade.SONSTIGES marks honest enum gaps
# (Metallbau, Stahlbau, Fassaden, ...) that have no dedicated Trade member.

_LB_HB_LG_MAP: dict[str, Trade] = {
    "02": Trade.ABBRUCH,
    "03": Trade.ERDBAU,
    "04": Trade.GERUEST,
    "07": Trade.BETON,
    "08": Trade.MAURER,
    "10": Trade.MAURER,
    "11": Trade.ESTRICH,
    "12": Trade.ABDICHTUNG,
    "13": Trade.AUSSENANLAGEN,
    "21": Trade.ABDICHTUNG,
    "22": Trade.DACHDECKER,
    "23": Trade.SPENGLER,
    "24": Trade.FLIESEN,
    "27": Trade.FLIESEN,
    "28": Trade.MAURER,
    "29": Trade.MAURER,
    "30": Trade.FENSTER,
    "31": Trade.SONSTIGES,
    "32": Trade.SONSTIGES,
    "34": Trade.FENSTER,
    "35": Trade.SONSTIGES,
    "36": Trade.ZIMMERER,
    "37": Trade.FENSTER,
    "38": Trade.BODENBELAG,
    "39": Trade.TROCKENBAU,
    "42": Trade.FENSTER,
    "43": Trade.FENSTER,
    "44": Trade.MALER,
    "47": Trade.MALER,
    "48": Trade.MALER,
    "49": Trade.MALER,
    "50": Trade.BODENBELAG,
    "55": Trade.FENSTER,
    "56": Trade.FENSTER,
    "57": Trade.FENSTER,
    "58": Trade.AUSSENANLAGEN,
    "59": Trade.AUSSENANLAGEN,
    "61": Trade.SONSTIGES,
    "65": Trade.FENSTER,
    "67": Trade.FENSTER,
    "68": Trade.SONSTIGES,
    "69": Trade.SONSTIGES,
    "71": Trade.FENSTER,
    "72": Trade.FENSTER,
    "73": Trade.FENSTER,
    "74": Trade.FENSTER,
    "75": Trade.FENSTER,
    "80": Trade.ABDICHTUNG,
}


# ---------------------------------------------------------------------------
# REAL LB-HT-014-2021 LG → Trade mapping
# ---------------------------------------------------------------------------
# The five "Haustechnik" trades (ELEKTRO/HEIZUNG/LUEFTUNG/SANITAER/AUFZUG)
# that LB-HB does NOT contain live here.  Codes overlap with LB-HB but mean
# different things — this map is applied ONLY for LB-HT-tagged positions.

_LB_HT_LG_MAP: dict[str, Trade] = {
    "02": Trade.ABBRUCH,
    "04": Trade.ELEKTRO,
    "05": Trade.ELEKTRO,
    "06": Trade.ELEKTRO,
    "08": Trade.ELEKTRO,
    "09": Trade.ELEKTRO,
    "10": Trade.ELEKTRO,
    "11": Trade.ELEKTRO,
    "12": Trade.ELEKTRO,
    "14": Trade.ELEKTRO,
    "17": Trade.ELEKTRO,
    "18": Trade.ELEKTRO,
    "19": Trade.ELEKTRO,
    "21": Trade.ELEKTRO,
    "26": Trade.ELEKTRO,
    "27": Trade.ELEKTRO,
    "28": Trade.ELEKTRO,
    "35": Trade.HEIZUNG,
    "36": Trade.HEIZUNG,
    "38": Trade.HEIZUNG,
    "50": Trade.LUEFTUNG,
    "54": Trade.LUEFTUNG,
    "55": Trade.LUEFTUNG,
    "59": Trade.SANITAER,
    "61": Trade.SANITAER,
    "62": Trade.SANITAER,
    "63": Trade.SANITAER,
    "64": Trade.SANITAER,
    "65": Trade.SANITAER,
    "67": Trade.LUEFTUNG,
    "68": Trade.SANITAER,
    "79": Trade.HEIZUNG,
    "80": Trade.SONSTIGES,
    "81": Trade.SONSTIGES,
    "82": Trade.SONSTIGES,
    "83": Trade.SONSTIGES,
    "84": Trade.ELEKTRO,
    "85": Trade.ELEKTRO,
    "86": Trade.ELEKTRO,
    "87": Trade.ELEKTRO,
    "88": Trade.ELEKTRO,
    "91": Trade.ELEKTRO,
    "96": Trade.AUFZUG,
    "98": Trade.ELEKTRO,
}


#: Administrative / cross-cutting codes that are deliberately NOT a trade.
_ADMIN_LB_HB: frozenset[str] = frozenset(
    {"00", "01", "06", "09", "14", "15", "16", "18", "19", "20", "25"}
)
_ADMIN_LB_HT: frozenset[str] = frozenset({"00", "01", "30", "48", "90", "95"})

#: Library prefix → LG map.
_REAL_LG_MAPS: dict[str, dict[str, Trade]] = {
    "LB-HB": _LB_HB_LG_MAP,
    "LB-HT": _LB_HT_LG_MAP,
}

#: Default library assumed for positions without an explicit lb_reference.
DEFAULT_LIBRARY = "LB-HB"


def _library_of(position: Position) -> str | None:
    """Resolve the source library from ``lb_reference`` (e.g. 'LB-HB 040')."""
    ref = (position.lb_reference or "").strip().upper()
    for prefix in ("LB-HB", "LB-HT", "LB-VI"):
        if ref.startswith(prefix):
            return prefix
    return None


# ---------------------------------------------------------------------------
# Keyword → Trade rules (fallback when the LG code is unmapped / library code
# unknown).  Corrected per WS-3: removed the bare 'tr' false-positive keyword,
# moved 'wdvs' to MALER (facade insulation is Maler/Stuckateur-family work),
# added 'putz'/'naturstein'/'kunststein' to MAURER, 'terrazzo' to FLIESEN,
# 'injektion' to ABDICHTUNG, 'tor'/'tischler'/'glaser' to FENSTER,
# 'tapete'/'beschichtung' to MALER, 'holzfussboden' to BODENBELAG,
# 'sportanlage' to AUSSENANLAGEN, 'holzbau' to ZIMMERER.
# ---------------------------------------------------------------------------

_KW_RULES: list[tuple[Trade, list[str]]] = [
    (Trade.ERDBAU, ["erd", "ausheb", "aushub", "verfüll", "baugrube"]),
    (Trade.ABBRUCH, ["abbruch", "abriss", "schlepp", "rückbau"]),
    (Trade.BETON, ["beton", "stahlbeton", "bewehr", "fundament", "sturz"]),
    (
        Trade.MAURER,
        [
            "mauer",
            "ziegel",
            "block",
            "steinsetz",
            "putz",
            "naturstein",
            "kunststein",
        ],
    ),
    (
        Trade.ZIMMERER,
        [
            "holz",
            "zimm",
            "bohlen",
            "bretter",
            "schnittholz",
            "holzbau",
        ],
    ),
    (Trade.DACHDECKER, ["dach", "eindeck", "ziegel", "schiefer", "traufe"]),
    (
        Trade.SPENGLER,
        [
            "blech",
            "dachrinne",
            "fallrohr",
            "spengler",
            "trapezblech",
        ],
    ),
    (
        Trade.ABDICHTUNG,
        [
            "abdicht",
            "bitumen",
            "dichtbahn",
            "schweißbahn",
            "nassabdicht",
            "injektion",
        ],
    ),
    (
        Trade.FENSTER,
        [
            "fenster",
            "tuer",
            "tür",
            "rahmen",
            "glas",
            "tor",
            "tischler",
            "glaser",
        ],
    ),
    (Trade.TROCKENBAU, ["trockenbau", "gipskarton", "rigips"]),
    (Trade.ESTRICH, ["estrich", "fließestrich", "ebettung"]),
    (Trade.FLIESEN, ["flies", "fläsch", "platten", "keramik", "terrazzo"]),
    (
        Trade.MALER,
        [
            "maler",
            "anstrich",
            "lackier",
            "streichen",
            "tapete",
            "beschichtung",
            "wdvs",
        ],
    ),
    (
        Trade.BODENBELAG,
        [
            "bodenbelag",
            "teppich",
            "parkett",
            "laminat",
            "holzfussboden",
        ],
    ),
    (Trade.ELEKTRO, ["elektro", "kabel", "verkabelung", "schalt", "led"]),
    (Trade.HEIZUNG, ["heizung", "heizkörp", "wärme", "kessel", "therme"]),
    (
        Trade.LUEFTUNG,
        [
            "lüft",
            "lueft",
            "ventilat",
            "klima",
            "luftfilter",
        ],
    ),
    (
        Trade.SANITAER,
        [
            "sanitär",
            "sanitaer",
            "wasser",
            "rohr",
            "armatur",
            "abfluss",
        ],
    ),
    (Trade.AUFZUG, ["aufzug", "fahrstuhl", "seilbahn"]),
    (Trade.GERUEST, ["gerüst", "geruest", "steiger"]),
    (
        Trade.AUSSENANLAGEN,
        [
            "garten",
            "landschaft",
            "pflaster",
            "rasen",
            "zaun",
            "einfahrt",
            "sportanlage",
        ],
    ),
]


# ---------------------------------------------------------------------------
# TradeClassifier
# ---------------------------------------------------------------------------


class TradeClassifier:
    """Deterministic position → Trade classifier, grounded in real LB codes.

    Classification order:
    1. Zuschlagsposition → co-locate with zuschlag_basis (handled externally).
    2. Source library resolved from ``lb_reference`` (LB-HB / LB-HT / LB-VI).
       Unlabelled positions assume DEFAULT_LIBRARY (LB-HB).
    3. LB-VI → NEVER code-mapped (paid FSV dataset, codes unverifiable);
       keyword rules only, flagged as partially-validated.
    4. Library LG code → direct Trade mapping (confidence 1.0).
    5. Kurztext keyword rules (first match wins, confidence 0.7).
    6. None → caller decides (unassigned).
    """

    def __init__(
        self,
        lg_map: dict[str, Trade] | None = None,
        kw_rules: list[tuple[Trade, list[str]]] | None = None,
        lg_maps: dict[str, dict[str, Trade]] | None = None,
    ) -> None:
        """Backward-compatible ``lg_map=`` (plain LB-HB map) is supported and
        takes precedence over ``lg_maps=`` if both are given (callers should
        pass one or the other).
        """
        if lg_map is not None:
            self.lg_maps = {"LB-HB": dict(lg_map)}
        else:
            self.lg_maps = dict(lg_maps or _REAL_LG_MAPS)
        self.kw_rules = kw_rules or _KW_RULES

    def classify(
        self, position: Position, resolved_numbers: set[str] | None = None
    ) -> tuple[Trade | None, float, str]:
        """Classify a single position.

        Returns:
            (trade, confidence, rationale) where trade is None if unclassifiable.
        """
        resolved_numbers = resolved_numbers or set()

        # -- LB-VI: never guess codes --------------------------------------
        library = _library_of(position)
        if library == "LB-VI":
            trade, conf, reason = self._keyword_classify(position)
            return (
                trade,
                conf,
                reason + " [LB-VI: code table is a paid FSV dataset, "
                "not publicly verifiable — keyword fallback only]",
            )

        # -- Library-aware LG code match -----------------------------------
        tagged = library is not None
        library = library or DEFAULT_LIBRARY
        lg_code = position.leistungsgruppe
        lib_map = self.lg_maps.get(library, {})
        if lg_code in lib_map:
            trade = lib_map[lg_code]
            assumed = "" if tagged else " (library assumed from DEFAULT_LIBRARY)"
            return (
                trade,
                1.0,
                f"LG code {lg_code} ({library}{assumed}) maps to {trade.value}",
            )

        # -- Keyword fallback on Kurztext ----------------------------------
        trade, conf, reason = self._keyword_classify(position)
        if trade is not None:
            return trade, conf, reason
        return (
            None,
            0.4,
            (
                f"no classification rule matched LG={lg_code} "
                f"({library}), kurztext='{position.kurztext}'"
            ),
        )

    def _keyword_classify(self, position: Position) -> tuple[Trade | None, float, str]:
        """Keyword-only fallback (used for LB-VI and unmapped LG codes)."""
        kurz_lower = position.kurztext.lower()
        for trade, keywords in self.kw_rules:
            for kw in keywords:
                if kw in kurz_lower:
                    return (
                        trade,
                        0.7,
                        f"kurztext keyword '{kw}' matched {trade.value}",
                    )
        return (None, 0.4, "no kurztext keyword matched")


# ---------------------------------------------------------------------------
# Package builder
# ---------------------------------------------------------------------------


def package_trade_positions(
    tender: StructuredTender,
    classifier: TradeClassifier | None = None,
) -> TradePackageSet:
    """Group a StructuredTender's positions into a TradePackageSet.

    The partition invariant is enforced: every position appears in exactly one
    TradePackage or in TradePackageSet.unassigned.  If this cannot be
    satisfied the function raises rather than producing a partial result.

    Zuschlagspositionen are packaged with the position named in
    ``zuschlag_basis``, regardless of their own LG code.
    """
    if classifier is None:
        classifier = TradeClassifier()

    if not tender.positions:
        return TradePackageSet(
            tender_id=tender.tender_id,
            packages=[],
            unassigned=[],
        )

    # -- Phase 1: Resolve Zuschlagspositionen ----------------------------
    # They are packaged with their base position.  The base position's
    # trade classification applies.

    zuschlag_map: dict[str, str] = {}
    for pos in tender.positions:
        if pos.zuschlag_basis:
            zuschlag_map[pos.position_number] = pos.zuschlag_basis

    # -- Phase 2: Classify non-Zuschlag positions ------------------------
    # (Zuschlagspositionen will be classified via their base later.)

    trade_groups: dict[Trade, list[Position]] = defaultdict(list)
    unassigned: list[str] = []
    resolved_numbers: set[str] = set()

    for pos in tender.positions:
        if pos.position_number in zuschlag_map:
            continue

        trade, _confidence, _rationale = classifier.classify(pos, resolved_numbers)
        if trade is not None:
            resolved_numbers.add(pos.position_number)
            trade_groups[trade].append(pos)
        else:
            unassigned.append(pos.position_number)

    # -- Phase 3: Attach Zuschlagspositionen to their base's package -----
    for pos in tender.positions:
        if pos.position_number not in zuschlag_map:
            continue
        base_num = zuschlag_map[pos.position_number]
        # Find which trade the base was classified into.
        base_trade: Trade | None = None
        for trade, positions in trade_groups.items():
            if any(p.position_number == base_num for p in positions):
                base_trade = trade
                break
        if base_trade is not None:
            trade_groups[base_trade].append(pos)
            resolved_numbers.add(pos.position_number)
        else:
            # Base not classified; Zuschlagsposition goes unassigned
            unassigned.append(pos.position_number)

    # -- Phase 4: Build TradePackages ------------------------------------
    packages: list[TradePackage] = []
    for trade, positions in sorted(trade_groups.items(), key=lambda t: t[0].value):
        lines = [
            PackageLine(
                position_number=p.position_number,
                confidence=1.0
                if p.zuschlag_basis
                else (classifier.classify(p, resolved_numbers)[1]),
                rationale=(
                    f"Zuschlagsposition to {p.zuschlag_basis}"
                    if p.zuschlag_basis
                    else classifier.classify(p, resolved_numbers)[2]
                ),
            )
            for p in positions
        ]
        pkg_name = trade.value
        packages.append(
            TradePackage(
                tender_id=tender.tender_id,
                trade=trade,
                name=pkg_name,
                status=PackageStatus.DRAFT,
                lines=lines,
            )
        )

    # -- Phase 5: Partition invariant self-check -------------------------
    packaged_numbers = {n for pkg in packages for n in pkg.position_numbers}
    tender_numbers = set(tender.position_numbers)

    missing = tender_numbers - packaged_numbers - set(unassigned)
    if missing:
        raise ValueError(
            f"partition invariant violated: {sorted(missing)} not in any "
            f"package and not in unassigned"
        )

    extra = packaged_numbers & set(unassigned)
    if extra:
        raise ValueError(
            f"partition invariant violated: {sorted(extra)} in both a package and unassigned"
        )

    overlap = packaged_numbers & tender_numbers
    if len(overlap) != len(packaged_numbers):
        raise ValueError(
            "partition invariant violated: package contains position numbers not in tender"
        )

    return TradePackageSet(
        tender_id=tender.tender_id,
        packages=packages,
        unassigned=unassigned,
    )


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------


def available_trades() -> list[Trade]:
    """Return all Trade enum members."""
    return list(Trade)


def trade_package_by_trade(package_set: TradePackageSet, trade: Trade) -> TradePackage | None:
    """Look up a single package by its Trade enum value."""
    for pkg in package_set.packages:
        if pkg.trade is trade:
            return pkg
    return None
