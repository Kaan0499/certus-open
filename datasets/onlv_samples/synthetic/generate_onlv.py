"""Deterministic synthetic .ONLV corpus generator for the T01 parser (WS-4a).

Scope
-----
Produces 33 synthetic OENORM A 2063 .ONLV files plus ``synthetic_catalog.json``:

* 17 well-formed files (expected_parse: "ok") covering all three LB libraries
  (LB-HB Hochbau, LB-HT Haustechnik, LB-VI Verkehr/Infrastruktur), all four
  Positionsarten plus Z-Positionen, deep / shallow / flat hierarchies, large
  volumes (200-500 positions), Austrian comma decimals, Kurztext edge cases,
  unit tokens, and the four accepted ``ZPos`` attribute variants.
* 16 malformed files (expected_parse: "malformed") for negative testing.

Determinism
-----------
Every random draw goes through ``random.Random(SEED)``.  The seed is a module
constant (``SEED = 20260801``) and is also recorded in ``synthetic_catalog.json``.
ElementTree serialization is deterministic, so re-running this script reproduces
the corpus byte-for-byte.

Contract notes baked into the fixtures
--------------------------------------
* Root must be ``<ONLV version="A2063">``; ``<Kopf>/<Bezeichnung>`` mandatory.
* Positions live under ``<Unterleistungsgruppen>/<Unterleistungsgruppe>/<Positionen>``.
* A Zuschlagsposition requires ``<Basis>`` naming an existing position number.
* A Pauschalposition is Menge 1,000 / Einheit PA.
* A Z-Position (``ZPos`` in 1/true/True/TRUE) requires a ``<Langtext>``.
* Quantities must have <= 3 decimals; units <= 4 chars; Kurztext <= 60 chars.
  (Quantity/unit/kurztext/duplicate/Z-invariants are enforced at contract level
  and surface as ``pydantic.ValidationError``; parser-level rules surface as
  ``ONLVFieldError`` / ``ONLVSchemaError`` / ``ONLVMalformedError``.)

The file ``0001_master_hb_deep.onlv`` is the MASTER LV quoted by the synthetic
supplier replies in ``datasets/supplier_replies/synthetic/``.  Its position
numbers mirror ``tests/fixtures/onlv/multi_level.onlv`` exactly.
"""

from __future__ import annotations

import json
import random
import xml.etree.ElementTree as ET
from pathlib import Path

SEED = 20260801
OUT = Path(__file__).resolve().parent
CATALOG_PATH = OUT / "synthetic_catalog.json"

MASTER_FILE = "0001_master_hb_deep.onlv"

# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def fmt_quantity(value: float, comma: bool = True) -> str:
    """Format a float as an OENORM Menge string.

    comma=True  -> Austrian: "1.234,567" / "250,000"
    comma=False -> Anglo:    "1,234.567" / "250.000"
    """
    s = f"{value:,.3f}"
    if comma:
        return s.replace(",", "@").replace(".", ",").replace("@", ".")
    return s


def fmt_percent(value: float) -> str:
    """Percent with exactly 2 decimal places, Austrian comma: "12,50"."""
    return f"{value:.2f}".replace(".", ",")


def xml_decl() -> str:
    return '<?xml version="1.0" encoding="UTF-8"?>\n'


# ---------------------------------------------------------------------------
# Element builders
# ---------------------------------------------------------------------------


class Pos:
    """One <Position> element plus its descriptive metadata."""

    def __init__(
        self,
        nr: str,
        art: str,
        kurztext: str,
        menge: str,
        einheit: str,
        langtext: str | None = None,
        lbref: str | None = None,
        basis: str | None = None,
        zuschlag_pct: str | None = None,
        zpos: str | None = None,
        idx: str | None = None,
    ) -> None:
        self.nr = nr
        self.art = art
        self.kurztext = kurztext
        self.menge = menge
        self.einheit = einheit
        self.langtext = langtext
        self.lbref = lbref
        self.basis = basis
        self.zuschlag_pct = zuschlag_pct
        self.zpos = zpos
        self.idx = idx

    def to_et(self) -> ET.Element:
        attrs: dict[str, str] = {"Nr": self.nr, "Positionsart": self.art}
        if self.zpos is not None:
            attrs["ZPos"] = self.zpos
        if self.idx is not None:
            attrs["Idx"] = self.idx
        e = ET.Element("Position", attrs)
        k = ET.SubElement(e, "Kurztext")
        k.text = self.kurztext
        if self.langtext:
            ET.SubElement(e, "Langtext").text = self.langtext
        m = ET.SubElement(e, "Menge")
        m.text = self.menge
        u = ET.SubElement(e, "Einheit")
        u.text = self.einheit
        if self.lbref:
            ET.SubElement(e, "LBRef").text = self.lbref
        if self.basis:
            ET.SubElement(e, "Basis").text = self.basis
        if self.zuschlag_pct:
            ET.SubElement(e, "ZuschlagProzent").text = self.zuschlag_pct
        return e


def _sub(parent: ET.Element, tag: str, attrs: dict[str, str] | None = None,
         text: str | None = None) -> ET.Element:
    el = ET.SubElement(parent, tag, attrs or {})
    if text is not None:
        el.text = text
    return el


def build_onlv(
    title: str,
    auftraggeber: str,
    hg_specs: list[dict],
    *,
    version: str = "A2063",
    root_tag: str = "ONLV",
) -> str:
    """Serialize a full ONLV document from nested Hauptgruppe specs.

    hg_spec: {nr, name, ogs: [{nr, name, lgs: [{nr, name,
              ulgs: [{nr, name, positions: [Pos, ...]}]}]}]}
    """
    root = ET.Element(root_tag, {"version": version, "sprachcode": "de"})
    kopf = _sub(root, "Kopf")
    _sub(kopf, "Bezeichnung", text=title)
    _sub(kopf, "Auftraggeber", text=auftraggeber)
    _sub(kopf, "Waehrung", text="EUR")

    hgs = _sub(root, "Hauptgruppen")
    for hg in hg_specs:
        hg_el = _sub(hgs, "Hauptgruppe", {"Nr": hg["nr"], "Bezeichnung": hg["name"]})
        if hg.get("ogs"):
            ogs_el = _sub(hg_el, "Obergruppen")
            for og in hg["ogs"]:
                og_el = _sub(ogs_el, "Obergruppe",
                             {"Nr": og["nr"], "Bezeichnung": og["name"]})
                if og.get("lgs"):
                    lgs_el = _sub(og_el, "Leistungsgruppen")
                    for lg in og["lgs"]:
                        lg_el = _sub(lgs_el, "Leistungsgruppe",
                                     {"Nr": lg["nr"], "Bezeichnung": lg["name"]})
                        if lg.get("ulgs"):
                            ulgs_el = _sub(lg_el, "Unterleistungsgruppen")
                            for ulg in lg["ulgs"]:
                                ulg_el = _sub(ulgs_el, "Unterleistungsgruppe",
                                              {"Nr": ulg["nr"], "Bezeichnung": ulg["name"]})
                                positions = ulg.get("positions", [])
                                if positions:
                                    posc = _sub(ulg_el, "Positionen")
                                    for p in positions:
                                        posc.append(p.to_et())

    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return xml_decl() + body + "\n"


# ---------------------------------------------------------------------------
# Name / content pools per master library
# ---------------------------------------------------------------------------

CITIES = ["Linz", "Wien", "Salzburg", "Graz", "Innsbruck", "Klagenfurt"]
AUTHORS = [
    "Stadt Linz - Magistrat",
    "Amt der Noe Landesregierung",
    "Stadt Wien - MA 29",
    "DEMOFIN Bau Management GmbH",
    "Land Salzburg - Abteilung 5",
]

# (kurztext, einheit) pools.  All Kurztexte < 60 chars, single-line, no markup.
POOLS: dict[str, dict] = {
    "lb-hb": {
        "title": ["Neubau Buerogebaeude {city}", "Wohnbauanlage {city}",
                  "Umbau und Sanierung {city}"],
        "hg": ["Baustelleneinrichtung", "Erdarbeiten", "Beton- und Stahlbetonarbeiten",
               "Mauerarbeiten", "Putz- und Stuckarbeiten", "Estricharbeiten",
               "Bodenbelagsarbeiten", "Tischlerarbeiten", "Dachdeckerarbeiten",
               "Malerarbeiten"],
        "og": ["Rohbau", "Ausbau", "Allgemeine Baustelle", "Fertigstellung"],
        "lg": ["Erdarbeiten", "Schalungsarbeiten", "Bewehrungsarbeiten",
               "Betonarbeiten", "Mauerwerk", "Verputzarbeiten", "Estricharbeiten",
               "Bodenbelaege"],
        "ulg": ["Erdaushub", "Ortbeton", "Ziegelmauerwerk", "Innenputz",
                "Zementestrich", "Fliesenbelag", "Deckenverkleidung",
                "Bautischlerarbeit"],
        "pos": [
            ("Aushub Maschinell", "m3"),
            ("Schottertragschicht", "m3"),
            ("Beton C25/30 liefern und einbauen", "m3"),
            ("Bewehrung Betonstahl B500B", "kg"),
            ("Mauerwerk in Vollziegel 25 cm", "m2"),
            ("Innenputz Kalk-Zement", "m2"),
            ("Estrich schwimmend 6 cm", "m2"),
            ("Fliesenbelag Steinzeug 30x30", "m2"),
            ("Deckenverkleidung Gipskarton", "m2"),
            ("Anstrich Dispersionsfarbe", "m2"),
        ],
    },
    "lb-ht": {
        "title": ["Haustechnikinstallation {city}", "Sanitaer- und Heizungstechnik {city}",
                  "Elektrotechnik und Gebaeudeautomation {city}"],
        "hg": ["Heizungstechnik", "Sanitaertechnik", "Lueftungstechnik",
               "Elektrotechnik", "Gebaeudeautomation"],
        "og": ["Waermeversorgung", "Wasserinstallation", "Luftfuehrung",
               "Starkstrom", "Schwachstrom"],
        "lg": ["Heizkoerper", "Rohrleitungen", "Sanitaerobjekte", "Kanaele",
               "Installationsmaterial", "Meldeanlagen"],
        "ulg": ["Heizkoerperanlagen", "Kalt- und Warmwasser", "Abwasser",
                "Zuluftsystem", "Kabelverlegung", "Automatisierungsstation"],
        "pos": [
            ("Heizkoerper Typ 22", "Stk"),
            ("Rohrleitung PE-X", "lfm"),
            ("Waermepumpen-Ausseneinheit", "Stk"),
            ("Waschtisch mit Unterbau", "Stk"),
            ("WC-Tiefspueler", "Stk"),
            ("Lueftungskanal verzinkt", "m2"),
            ("Leitungsschutzschalter", "Stk"),
            ("Kabeltrasse", "lfm"),
            ("Unterverteilung", "Stk"),
            ("Rauchwarnmelder", "Stk"),
        ],
    },
    "lb-vi": {
        "title": ["Strassenbauprojekt {city}", "Verkehrsbau B{route}",
                  "Infrastrukturbau {city}"],
        "hg": ["Strassenbau", "Asphaltarbeiten", "Erdarbeiten", "Entwaesserung",
               "Kunstbauten", "Strassenausstattung"],
        "og": ["Oberbau", "Unterbau", "Erdbau", "Kanalbau", "Ausstattung"],
        "lg": ["Asphaltdeckschicht", "Tragschichten", "Erdaushub", "Kanalrohr",
               "Randeinfassungen", "Markierung"],
        "ulg": ["Deckschichtarbeiten", "Schottertragschicht", "Bodenaushub",
                "Rohrgraben", "Randsteine", "Leitmarkierung"],
        "pos": [
            ("Asphaltdeckschicht AC 11", "m2"),
            ("Asphalttragschicht", "m2"),
            ("Schottertragschicht", "m3"),
            ("Oberboden abtragen", "m3"),
            ("Bodenaushub", "m3"),
            ("Kanalrohr DN 300", "lfm"),
            ("Einstiegsschacht", "Stk"),
            ("Randstein Granit", "lfm"),
            ("Leitplanke", "lfm"),
            ("Bodenmarkierung", "m2"),
        ],
    },
}


def _lib(library: str, rng: random.Random, route: int) -> dict:
    pool = POOLS[library]
    title = rng.choice(pool["title"]).format(city=rng.choice(CITIES), route=route)
    return {
        "library": library,
        "title": title,
        "auftraggeber": rng.choice(AUTHORS),
        "pool": pool,
    }


def _seed_positions(rng: random.Random, pool: dict, first_path: tuple[str, ...],
                    comma: bool, lbref_prefix: str) -> list[Pos]:
    """Deterministic 4-position seed covering all four Positionsarten."""
    hg, og, lg, ulg = first_path
    first_num = f"{hg}.{og}.{lg}.{ulg}.01"
    p1_text, p1_unit = pool["pos"][0]
    return [
        Pos(nr="01", art="Grundposition", kurztext=p1_text,
            menge=fmt_quantity(rng.uniform(50, 800), comma), einheit=p1_unit,
            lbref=f"{lbref_prefix} {rng.randrange(1, 999):03d}"),
        Pos(nr="02", art="Zuschlagsposition", kurztext="Zuschlag fuer Position 01",
            menge=fmt_quantity(rng.uniform(50, 800), comma), einheit=p1_unit,
            basis=first_num, zuschlag_pct=fmt_percent(rng.uniform(2, 25))),
        Pos(nr="03", art="Pauschalposition",
            kurztext="Pauschal fuer die komplette ULG",
            menge="1,000", einheit="PA"),
        Pos(nr="04", art="Grundposition", zpos="1",
            kurztext=rng.choice(pool["pos"])[0],
            langtext="Frei formulierte Leistung: Umfang und Ausfuehrung gem. "
                     "Leistungsbeschreibung. Regiearbeiten und Nebenkosten "
                     "sind eingerechnet.",
            menge=fmt_quantity(rng.uniform(1, 500), comma),
            einheit=rng.choice(pool["pos"])[1]),
    ]


def _random_positions(rng: random.Random, pool: dict, n: int, comma: bool,
                      lbref_prefix: str) -> list[Pos]:
    """n additional positions with a mix of types (Grund/Eventual/Z)."""
    out: list[Pos] = []
    for i in range(n):
        nr = f"{i + 5:02d}"  # start at 05
        kurztext, unit = rng.choice(pool["pos"])
        roll = rng.random()
        if roll < 0.15:
            out.append(Pos(nr=nr, art="Eventualposition", kurztext=kurztext,
                           menge=fmt_quantity(rng.uniform(1, 500), comma),
                           einheit=unit))
        elif roll < 0.23:
            out.append(Pos(nr=nr, art="Grundposition", zpos="1", kurztext=kurztext,
                           langtext=f"Frei formulierte Z-Position: {kurztext}. "
                                    "Umfang laut Sonderbeschreibung.",
                           menge=fmt_quantity(rng.uniform(1, 500), comma),
                           einheit=unit))
        else:
            out.append(Pos(nr=nr, art="Grundposition", kurztext=kurztext,
                           menge=fmt_quantity(rng.uniform(1, 500), comma),
                           einheit=unit, lbref=f"{lbref_prefix} {rng.randrange(1, 999):03d}"))
    return out


def build_generic_lv(
    library: str,
    rng: random.Random,
    *,
    hg_n: int, og_n: int, lg_n: int, ulg_n: int,
    pos_each: int,
    comma: bool = True,
    route: int = 0,
    first_idx: str | None = None,
) -> tuple[str, dict]:
    """Build a large well-formed ONLV from library pools.

    Returns (xml, catalog_meta).  Guarantees unique hierarchy paths, declared
    parents, and unique position numbers; every Zuschlag references the file's
    first position number.
    """
    lib = _lib(library, rng, route)
    pool = lib["pool"]
    lbref_prefix = "LB-" + {"lb-hb": "HB", "lb-ht": "HT", "lb-vi": "VI"}[library]

    hg_specs: list[dict] = []
    first_path: tuple[str, ...] | None = None
    position_count = 0
    types: set[str] = set()

    hg_names = rng.sample(pool["hg"], hg_n)
    for h_i in range(hg_n):
        hg_nr = f"{h_i + 1:02d}"
        og_names = rng.sample(pool["og"], min(og_n, len(pool["og"])))
        ogs: list[dict] = []
        for o_i in range(og_n):
            og_nr = f"{o_i + 1:02d}"
            lg_names = rng.sample(pool["lg"], min(lg_n, len(pool["lg"])))
            lgs: list[dict] = []
            for l_i in range(lg_n):
                lg_nr = f"{l_i + 1:02d}"
                ulg_names = rng.sample(pool["ulg"], min(ulg_n, len(pool["ulg"])))
                ulgs: list[dict] = []
                for u_i in range(ulg_n):
                    ulg_nr = f"{u_i + 1:02d}"
                    path = (hg_nr, og_nr, lg_nr, ulg_nr)
                    if first_path is None:
                        first_path = path
                        positions = _seed_positions(rng, pool, path, comma, lbref_prefix)
                        if first_idx is not None:
                            # Index goes on the Z-Position (seed index 3), NOT on
                            # position 01: the Zuschlagsposition's <Basis> must
                            # keep pointing at the unchanged 01.01.01.01.01.
                            positions[3].idx = first_idx
                    else:
                        positions = _random_positions(rng, pool, pos_each, comma, lbref_prefix)
                    for p in positions:
                        position_count += 1
                        types.add(p.art)
                        if p.zpos in ("1", "true", "True", "TRUE"):
                            types.add("Z-Position")
                    ulgs.append({"nr": ulg_nr, "name": ulg_names[u_i], "positions": positions})
                lgs.append({"nr": lg_nr, "name": lg_names[l_i], "ulgs": ulgs})
            ogs.append({"nr": og_nr, "name": og_names[o_i], "lgs": lgs})
        hg_specs.append({"nr": hg_nr, "name": hg_names[h_i], "ogs": ogs})

    xml = build_onlv(lib["title"], lib["auftraggeber"], hg_specs)
    meta = {
        "library": library,
        "title": lib["title"],
        "auftraggeber": lib["auftraggeber"],
        "position_count": position_count,
        "position_types": sorted(types),
        "hg": hg_n, "og": og_n, "lg": lg_n, "ulg": ulg_n,
    }
    return xml, meta


# ---------------------------------------------------------------------------
# Specific well-formed fixtures
# ---------------------------------------------------------------------------

def build_master(rng: random.Random) -> tuple[str, dict]:
    """0001: the MASTER LV — mirrors tests/fixtures/onlv/multi_level.onlv numbers."""
    pos_a = Pos(nr="01", art="Grundposition", kurztext="Aushub Maschinell",
                menge="250,000", einheit="m3", lbref="LB-HB 010")
    pos_b = Pos(nr="02", art="Eventualposition", kurztext="Sonderbodensondierung",
                menge="10,000", einheit="m2", lbref="LB-HB 012")
    pos_c = Pos(nr="01", art="Grundposition",
                kurztext="Stahlbeton C25/30 liefern und einbauen",
                menge="45,500", einheit="m3", lbref="LB-HB 020")
    pos_d = Pos(nr="02", art="Zuschlagsposition", kurztext="Betonpumpenzuschlag",
                menge="45,500", einheit="m3",
                basis="01.01.02.03.01", zuschlag_pct="12,50")
    pos_e = Pos(nr="01", art="Pauschalposition",
                kurztext="Pauschal fuer Gehwegpflaster",
                menge="1,000", einheit="PA")
    pos_f = Pos(nr="02", art="Grundposition", zpos="1",
                kurztext="Spezialpflaster Naturstein",
                langtext="Natursteinpflaster Granit 8cm verlegen auf 20cm "
                         "Schotterbett, inkl. Fugenmittel und Randsteinen. "
                         "Lieferung und Einbau komplett.",
                menge="120,000", einheit="m2")

    hg_specs = [
        {"nr": "01", "name": "Hochbau", "ogs": [
            {"nr": "01", "name": "Rohbau", "lgs": [
                {"nr": "01", "name": "Erdarbeiten", "ulgs": [
                    {"nr": "01", "name": "Aushub und Abtransport",
                     "positions": [pos_a, pos_b]},
                ]},
                {"nr": "02", "name": "Betonarbeiten", "ulgs": [
                    {"nr": "03", "name": "Ortbeton", "positions": [pos_c, pos_d]},
                ]},
            ]},
        ]},
        {"nr": "02", "name": "Aussenanlagen", "ogs": [
            {"nr": "01", "name": "Wegebau", "lgs": [
                {"nr": "01", "name": "Pflasterarbeiten", "ulgs": [
                    {"nr": "01", "name": "Pflasterarbeiten",
                     "positions": [pos_e, pos_f]},
                ]},
            ]},
        ]},
    ]
    xml = build_onlv("Neubau Buerogebaeude Linz", "Stadt Linz - Magistrat", hg_specs)
    meta = {
        "library": "lb-hb",
        "title": "Neubau Buerogebaeude Linz",
        "auftraggeber": "Stadt Linz - Magistrat",
        "position_count": 6,
        "position_types": ["Eventualposition", "Grundposition",
                           "Pauschalposition", "Z-Position", "Zuschlagsposition"],
        "hg": 2, "og": 2, "lg": 3, "ulg": 3,
    }
    return xml, meta


def build_units(rng: random.Random) -> tuple[str, dict]:
    """0015: one position per unit token (PA, Psch, Stk, m2, m3, lfm, kg)."""
    units = ["PA", "Psch", "Stk", "m2", "m3", "lfm", "kg"]
    positions = [
        Pos(nr=f"{i + 1:02d}", art="Grundposition",
            kurztext=f"Leistung mit Einheit {u}", menge="12,500", einheit=u)
        for i, u in enumerate(units)
    ]
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Rohbau", "lgs": [
            {"nr": "01", "name": "Einheiten", "ulgs": [
                {"nr": "01", "name": "Einheiten-Sammlung", "positions": positions},
            ]},
        ]},
    ]}]
    xml = build_onlv("Einheiten-Sammlung", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": len(positions),
            "position_types": ["Grundposition"], "hg": 1, "og": 1, "lg": 1, "ulg": 1}
    return xml, meta


def build_zpos_variants(rng: random.Random) -> tuple[str, dict]:
    """0017: the four accepted ZPos attribute variants, each with Langtext."""
    variants = ["1", "true", "True", "TRUE"]
    positions = []
    for i, v in enumerate(variants):
        positions.append(Pos(
            nr=f"{i + 1:02d}", art="Grundposition", zpos=v,
            kurztext=f"Frei formulierte Leistung {i + 1}",
            langtext=f"Z-Position mit ZPos-Attribut {v!r}. "
                     "Umfang laut Sonderbeschreibung.",
            menge="25,000", einheit="m2"))
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Ausbau", "lgs": [
            {"nr": "01", "name": "Z-Positionen", "ulgs": [
                {"nr": "01", "name": "ZPos-Varianten", "positions": positions},
            ]},
        ]},
    ]}]
    xml = build_onlv("ZPos-Varianten", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": len(positions),
            "position_types": ["Z-Position", "Grundposition"],
            "hg": 1, "og": 1, "lg": 1, "ulg": 1}
    return xml, meta


def build_zpos_nonstandard(rng: random.Random) -> tuple[str, dict]:
    """0018: ZPos='ja' is NOT in the accepted set => treated as a normal position."""
    positions = [
        Pos(nr="01", art="Grundposition", zpos="ja",
            kurztext="Position mit ZPos=ja",
            langtext="Unbekanntes ZPos-Attribut; der Parser stuft das als "
                     "keine Z-Position ein und parst sie als Grundposition.",
            menge="10,000", einheit="Stk"),
    ]
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Ausbau", "lgs": [
            {"nr": "01", "name": "Z-Positionen", "ulgs": [
                {"nr": "01", "name": "ZPos-ja", "positions": positions},
            ]},
        ]},
    ]}]
    xml = build_onlv("ZPos Nicht-Standard", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": 1,
            "position_types": ["Grundposition"], "hg": 1, "og": 1, "lg": 1, "ulg": 1}
    return xml, meta


def build_shallow(rng: random.Random) -> tuple[str, dict]:
    """0005: shallow — one full chain plus partial groups without positions."""
    p1 = Pos(nr="01", art="Grundposition", kurztext="Aushub Maschinell",
             menge="250,000", einheit="m3", lbref="LB-HB 010")
    p2 = Pos(nr="02", art="Grundposition", kurztext="Schottertragschicht",
             menge="180,000", einheit="m3", lbref="LB-HB 011")
    hg_specs = [
        {"nr": "01", "name": "Hochbau", "ogs": [
            {"nr": "01", "name": "Rohbau", "lgs": [
                {"nr": "01", "name": "Erdarbeiten", "ulgs": [
                    {"nr": "01", "name": "Aushub und Abtransport",
                     "positions": [p1, p2]},
                ]},
            ]},
        ]},
        # Partial branch: only an Obergruppe, no deeper levels -> no positions.
        {"nr": "02", "name": "Aussenanlagen", "ogs": [
            {"nr": "01", "name": "Wegebau", "lgs": []},
        ]},
        # Bare Hauptgruppe with no Obergruppen at all -> no positions.
        {"nr": "03", "name": "Reserve", "ogs": []},
    ]
    xml = build_onlv("Shallow Projekt", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": 2,
            "position_types": ["Grundposition"], "hg": 3, "og": 2, "lg": 1, "ulg": 1}
    return xml, meta


def build_flat(rng: random.Random) -> tuple[str, dict]:
    """0006: flat — one HG/OG/LG, two ULGs, many positions (wide, not deep)."""
    positions_1 = [
        Pos(nr=f"{i + 1:02d}", art="Grundposition",
            kurztext=f"Flat Position {i + 1:02d}",
            menge=fmt_quantity(rng.uniform(10, 900), comma=False),
            einheit=rng.choice(["m2", "m3", "Stk"]),
            lbref=f"LB-HB {rng.randrange(1, 999):03d}")
        for i in range(6)
    ]
    positions_2 = [
        Pos(nr=f"{i + 1:02d}", art="Grundposition",
            kurztext=f"Flat Position B{i + 1:02d}",
            menge=fmt_quantity(rng.uniform(10, 900), comma=False),
            einheit=rng.choice(["m2", "m3", "lfm"]),
            lbref=f"LB-HB {rng.randrange(1, 999):03d}")
        for i in range(6)
    ]
    positions_2[0].idx = "A"  # one single-letter Positionsindex variant
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Rohbau", "lgs": [
            {"nr": "01", "name": "Flachbau", "ulgs": [
                {"nr": "01", "name": "Untergruppe 1", "positions": positions_1},
                {"nr": "02", "name": "Untergruppe 2", "positions": positions_2},
            ]},
        ]},
    ]}]
    xml = build_onlv("Flachprojekt", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": 12,
            "position_types": ["Grundposition"], "hg": 1, "og": 1, "lg": 1, "ulg": 2}
    return xml, meta


def build_kurztext_edge(rng: random.Random, tag: str, kurztexte: list[str],
                        zpos: str | None = None, langtext: str | None = None,
                        menge: str = "10,000") -> tuple[str, dict]:
    """Generic single-position Kurztext edge fixture."""
    positions = [
        Pos(nr=f"{i + 1:02d}", art="Grundposition", kurztext=kt,
            menge=menge, einheit="m2", zpos=zpos,
            langtext=langtext if (zpos in ("1", "true", "True", "TRUE")) else None)
        for i, kt in enumerate(kurztexte)
    ]
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Ausbau", "lgs": [
            {"nr": "01", "name": "Kurztexte", "ulgs": [
                {"nr": "01", "name": tag, "positions": positions},
            ]},
        ]},
    ]}]
    xml = build_onlv(f"Kurztext {tag}", "Stadt Linz - Magistrat", hg_specs)
    meta = {"library": "lb-hb", "position_count": len(positions),
            "position_types": ["Grundposition"], "hg": 1, "og": 1, "lg": 1, "ulg": 1}
    return xml, meta


# ---------------------------------------------------------------------------
# Malformed fixtures
# ---------------------------------------------------------------------------

def build_malformed() -> list[tuple[str, str, dict]]:
    """Return [(filename, content_or_bytes, catalog_meta), ...] for malformed files."""
    out: list[tuple[str, str | bytes, dict]] = []

    def add(name: str, content: str | bytes, notes: str) -> None:
        out.append((name, content, {
            "library": "malformed", "position_count": None,
            "position_types": [], "hg": 0, "og": 0, "lg": 0, "ulg": 0,
            "notes": notes,
        }))

    add("0101_truncated_xml.onlv",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ONLV version="A2063" sprachcode="de">\n'
        '  <Kopf>\n    <Bezeichnung>Abgeschnitten</Bezeichnung>\n'
        '  </Kopf>\n  <Hauptgruppen>\n    <Hauptgruppe Nr="01"',
        "File cut mid-document; no closing tags. Parser: ET.ParseError -> ONLVMalformedError.")

    add("0102_wrong_root.onlv",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Tender version="A2063">\n'
        '  <Kopf><Bezeichnung>X</Bezeichnung></Kopf>\n'
        '  <Hauptgruppen/>\n'
        '</Tender>\n',
        "Root element is <Tender>, not <ONLV>. Parser: ONLVSchemaError.")

    add("0103_unknown_positionsart.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Regieposition">\n'
                               '                      <Kurztext>Regie</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>Std</Einheit>\n'
                               '                    </Position>'),
        "Positionsart 'Regieposition' is not in the enum. Parser: ONLVFieldError.")

    add("0104_quantity_4decimals.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Menge vier Nachkommastellen</Kurztext>\n'
                               '                      <Menge>10,1234</Menge>\n'
                               '                      <Einheit>m3</Einheit>\n'
                               '                    </Position>'),
        "Quantity 10,1234 has 4 decimals; contract Quantity rejects >3. "
        "Contract-level pydantic.ValidationError.")

    add("0105_kurztext_over60.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>' + ("y" * 61) + '</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m2</Einheit>\n'
                               '                    </Position>'),
        "Kurztext is 61 chars (> OENORM limit 60). Parser: ONLVFieldError.")

    add("0106_blank_kurztext.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext></Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m2</Einheit>\n'
                               '                    </Position>'),
        "Blank mandatory <Kurztext>. Parser: ONLVFieldError.")

    add("0107_z_no_langtext.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition" ZPos="1">\n'
                               '                      <Kurztext>Z ohne Langtext</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m2</Einheit>\n'
                               '                    </Position>'),
        "Z-Position without <Langtext>. Contract-level pydantic.ValidationError "
        "(a Z-Position requires a langtext).")

    add("0108_zuschlag_no_basis.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Zuschlagsposition">\n'
                               '                      <Kurztext>Zuschlag ohne Basis</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m3</Einheit>\n'
                               '                    </Position>'),
        "Zuschlagsposition without <Basis>. Parser: ONLVFieldError.")

    add("0109_duplicate_position_nr.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Doppelte Nr</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m3</Einheit>\n'
                               '                    </Position>\n'
                               '                    <Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Doppelte Nr 2</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m3</Einheit>\n'
                               '                    </Position>'),
        "Two positions share Nr=01 in the same ULG -> duplicate position_number. "
        "Contract-level pydantic.ValidationError.")

    add("0110_decimal_garbage.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Komma-Muell</Kurztext>\n'
                               '                      <Menge>12,34,5</Menge>\n'
                               '                      <Einheit>m3</Einheit>\n'
                               '                    </Position>'),
        "Menge '12,34,5' is not a parseable number. Parser: ONLVFieldError.")

    add("0111_invalid_utf8.onlv",
        b'\xff\xfe<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<ONLV><Kopf><Bezeichnung>Kaputt</Bezeichnung></Kopf><Hauptgruppen/></ONLV>\n',
        "Raw bytes are not valid UTF-8 (leading 0xff 0xfe). Parser: "
        "ONLVMalformedError (UnicodeDecodeError caught).")

    add("0112_empty_file.onlv",
        b"",
        "Zero-byte file. Parser: ET.ParseError on empty input -> ONLVMalformedError.")

    add("0113_hg_no_positions.onlv",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ONLV version="A2063">\n'
        '  <Kopf><Bezeichnung>Keine Positionen</Bezeichnung></Kopf>\n'
        '  <Hauptgruppen>\n'
        '    <Hauptgruppe Nr="01" Bezeichnung="Leere Gruppe"/>\n'
        '  </Hauptgruppen>\n'
        '</ONLV>\n',
        "Only a Hauptgruppe, no positions anywhere. Parser: ONLVSchemaError "
        "(no <Position> elements found).")

    add("0114_kurztext_newline.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Zeile eins\nZeile zwei</Kurztext>\n'
                               '                      <Menge>10,000</Menge>\n'
                               '                      <Einheit>m2</Einheit>\n'
                               '                    </Position>'),
        "Kurztext contains a newline. Parser: ONLVFieldError (single line only).")

    add("0115_unit_too_long.onlv",
        _with_pos(position_xml='<Position Nr="01" Positionsart="Grundposition">\n'
                               '                      <Kurztext>Pauschaleinheit</Kurztext>\n'
                               '                      <Menge>1,000</Menge>\n'
                               '                      <Einheit>pauschal</Einheit>\n'
                               '                    </Position>'),
        "Unit 'pauschal' is 8 chars (> UnitOfMeasure max 4). Contract-level "
        "pydantic.ValidationError. (Negative test for the unit-token battery.)")

    add("0116_blank_title.onlv",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ONLV version="A2063">\n'
        '  <Kopf><Bezeichnung></Bezeichnung></Kopf>\n'
        '  <Hauptgruppen/>\n'
        '</ONLV>\n',
        "Blank mandatory <Kopf>/<Bezeichnung>. Parser: ONLVFieldError (title).")

    return out


def _with_pos(position_xml: str) -> str:
    """Wrap a raw <Position> fragment in a minimal valid ONLV skeleton."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ONLV version="A2063" sprachcode="de">\n'
        '  <Kopf>\n    <Bezeichnung>Malformed Fixture</Bezeichnung>\n'
        '    <Auftraggeber>Test AG</Auftraggeber>\n    <Waehrung>EUR</Waehrung>\n'
        '  </Kopf>\n'
        '  <Hauptgruppen>\n'
        '    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">\n'
        '      <Obergruppen>\n'
        '        <Obergruppe Nr="01" Bezeichnung="Rohbau">\n'
        '          <Leistungsgruppen>\n'
        '            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">\n'
        '              <Unterleistungsgruppen>\n'
        '                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">\n'
        '                  <Positionen>\n'
        + position_xml + '\n'
        '                  </Positionen>\n'
        '                </Unterleistungsgruppe>\n'
        '              </Unterleistungsgruppen>\n'
        '            </Leistungsgruppe>\n'
        '          </Leistungsgruppen>\n'
        '        </Obergruppe>\n'
        '      </Obergruppen>\n'
        '    </Hauptgruppe>\n'
        '  </Hauptgruppen>\n'
        '</ONLV>\n'
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    rng = random.Random(SEED)
    entries: list[dict] = []

    def write_and_record(filename: str, content: str | bytes, meta: dict,
                         *, expected: str, features: list[str], notes: str,
                         library: str | None = None, depth: str) -> None:
        path = OUT / filename
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        entries.append({
            "file": filename,
            "library": library or meta.get("library", "unknown"),
            "position_types": meta.get("position_types", []),
            "position_count": meta.get("position_count"),
            "depth": depth,
            "features": features,
            "expected_parse": expected,
            "notes": notes,
        })

    # ---- Well-formed -----------------------------------------------------
    xml, meta = build_master(rng)
    write_and_record(MASTER_FILE, xml, meta, expected="ok",
                     features=["master", "deep-5-level", "lb-hb", "all-position-types",
                               "z-position", "austrian-comma", "zuschlag-with-basis"],
                     notes="MASTER LV quoted by the synthetic supplier replies. "
                           "Position numbers mirror tests/fixtures/onlv/multi_level.onlv: "
                           "01.01.01.01.01, 01.01.01.01.02, 01.01.02.03.01, "
                           "01.01.02.03.02, 02.01.01.01.01, Z02.01.01.01.02. "
                           "Zuschlagsposition surcharges 01.01.02.03.01 at 12,50%.",
                     depth="deep-5-level")

    xml, meta = build_generic_lv("lb-ht", rng, hg_n=2, og_n=2, lg_n=2, ulg_n=2,
                                 pos_each=3, route=1)
    write_and_record("0002_lb_ht_haustechnik.onlv", xml, meta, expected="ok",
                     features=["lb-ht", "haustechnik", "deep-5-level", "all-position-types"],
                     notes="LB-HT (Haustechnik): Heizung/Sanitaer/Lueftung/Elektro "
                           "positions. Seeded 4-position ULG covers all four "
                           "Positionsarten; remaining positions mix Grund/Eventual/Z.",
                     depth="deep-5-level")

    xml, meta = build_generic_lv("lb-vi", rng, hg_n=2, og_n=2, lg_n=2, ulg_n=2,
                                 pos_each=3, route=8)
    write_and_record("0003_lb_vi_verkehr.onlv", xml, meta, expected="ok",
                     features=["lb-vi", "verkehr-infrastruktur", "deep-5-level",
                               "all-position-types"],
                     notes="LB-VI (Verkehr/Infrastruktur): road/asphalt/earthwork/"
                           "drainage positions.",
                     depth="deep-5-level")

    xml, meta = build_generic_lv("lb-hb", rng, hg_n=3, og_n=2, lg_n=2, ulg_n=2,
                                 pos_each=2, route=2, first_idx="A")
    write_and_record("0004_deep_5level.onlv", xml, meta, expected="ok",
                     features=["deep-5-level", "multi-branch", "lb-hb", "positionsindex"],
                     notes="Full 5-level tree, 3x2x2x2 branches. The first position "
                           "carries a single-letter Positionsindex Idx='A', so its "
                           "position_number ends in 'A'.",
                     depth="deep-5-level")

    xml, meta = build_shallow(rng)
    write_and_record("0005_shallow_1level.onlv", xml, meta, expected="ok",
                     features=["shallow", "minimal-chain", "partial-hierarchy"],
                     notes="One full HG->OG->LG->ULG chain with 2 positions; a "
                           "second HG stops at Obergruppe level and a third HG is "
                           "bare. Parser tolerates partial-depth groups as long as "
                           "at least one branch carries positions.",
                     depth="shallow")

    xml, meta = build_flat(rng)
    write_and_record("0006_flat_wide.onlv", xml, meta, expected="ok",
                     features=["flat", "wide", "dot-decimals", "positionsindex"],
                     notes="Flat: single HG/OG/LG, two ULGs, 12 positions. Uses "
                           "Anglo dot-decimal quantities (1234.567) to prove the "
                           "parser handles both comma and dot notation. Position "
                           "07 in ULG 2 has Idx='A'.",
                     depth="flat")

    xml, meta = build_generic_lv("lb-hb", rng, hg_n=5, og_n=2, lg_n=2, ulg_n=2,
                                 pos_each=6, route=3)
    write_and_record("0007_large_250.onlv", xml, meta, expected="ok",
                     features=["large", "volume", "lb-hb"],
                     notes="Large file: 5x2x2x2 = 40 ULGs; first ULG seeded with 4 "
                           "positions, remaining ULGs get 6 -> "
                           f"{meta['position_count']} positions total.",
                     depth="deep-5-level")

    xml, meta = build_generic_lv("lb-hb", rng, hg_n=6, og_n=3, lg_n=2, ulg_n=2,
                                 pos_each=6, route=4)
    write_and_record("0008_large_480_mixed.onlv", xml, meta, expected="ok",
                     features=["large", "volume", "mixed-libraries"],
                     notes="Large mixed-libraries file (pools from LB-HB): "
                           "6x3x2x2 = 72 ULGs x 6 positions = "
                           f"{meta['position_count']} positions.",
                     depth="deep-5-level")

    # Austrian comma with dot thousands separators: 12,500 and 1.234,567.
    lib = _lib("lb-hb", rng, 5)
    pool = lib["pool"]
    positions = [
        Pos(nr=f"{i + 1:02d}", art="Grundposition",
            kurztext=f"Komma-Dezimal {i + 1:02d}",
            menge=["12,500", "1.234,567", "987,654", "45,500", "250,000",
                   "3.000,125", "77,070", "5,005"][i % 8],
            einheit=rng.choice(["m3", "m2", "lfm"]),
            lbref="LB-HB 999")
        for i in range(8)
    ]
    hg_specs = [{"nr": "01", "name": "Hochbau", "ogs": [
        {"nr": "01", "name": "Rohbau", "lgs": [
            {"nr": "01", "name": "Erdarbeiten", "ulgs": [
                {"nr": "01", "name": "Komma-Mengen", "positions": positions},
            ]},
        ]},
    ]}]
    xml = build_onlv("Komma-Dezimal Projekt", lib["auftraggeber"], hg_specs)
    write_and_record("0009_comma_decimal.onlv", xml,
                     {"library": "lb-hb", "position_count": 8,
                      "position_types": ["Grundposition"],
                      "hg": 1, "og": 1, "lg": 1, "ulg": 1},
                     expected="ok",
                     features=["austrian-comma", "thousands-dot", "edge"],
                     notes="Quantities use Austrian comma-with-dot-thousands: "
                           "12,500 (=12.5), 1.234,567, 3.000,125. The parser's "
                           "_parse_decimal must produce the right Decimal for each.",
                     depth="flat")

    xml, meta = build_kurztext_edge(rng, "k60",
                                    ["0123456789" * 6])
    write_and_record("0010_kurztext_60.onlv", xml, meta, expected="ok",
                     features=["kurztext-60", "edge"],
                     notes="Kurztext is EXACTLY 60 chars (10x6) - the OENORM hard "
                           "limit. Must parse cleanly (accepted, not truncated).",
                     depth="flat")

    xml, meta = build_kurztext_edge(rng, "k59",
                                    ["0123456789" * 5 + "012345678"])
    write_and_record("0011_kurztext_59.onlv", xml, meta, expected="ok",
                     features=["kurztext-59", "edge"],
                     notes="Kurztext is exactly 59 chars - one below the limit.",
                     depth="flat")

    umlaut_texts = [
        "Stahlbeton uebergangsfrei mit Oel-Spalttisch",
        "Daemmung aus oesterreichischem Zellulosefaserstoff",
        "Straenabfluss mit Fussverdraenger aus Gusseisen",
        "Fugenmittel auf Zementbasis fuer Natursteinbelaege",
        "Gewoehlte Decke in Klinker mit Traegerrost",
    ]
    # NOTE: real umlauts are intentional here (ä ö ü ß) - kept verbatim below.
    xml, meta = build_kurztext_edge(rng, "umlauts",
        ["Stahlbeton übergangsfrei mit Öl-Schalung",
         "Dämmung aus österreichischem Zellulosefaserstoff",
         "Straßenabfluss mit Fußverdränger aus Gusseisen",
         "Fugenmittel auf Zementbasis für Natursteinbeläge",
         "Gewölbte Decke in Klinker mit Trägerrost"])
    write_and_record("0012_kurztext_umlauts.onlv", xml, meta, expected="ok",
                     features=["umlauts", "edge", "utf8"],
                     notes="Kurztexte contain the full umlaut set ä ö ü ß plus "
                           "scharfes s. File is UTF-8; parser must round-trip them.",
                     depth="flat")

    xml, meta = build_kurztext_edge(rng, "ws",
        ["  Aushub Maschinell  ", "Schottertragschicht   ", "  Oberboden abtragen"])
    write_and_record("0013_kurztext_whitespace.onlv", xml, meta, expected="ok",
                     features=["kurztext-whitespace", "edge"],
                     notes="Kurztexte carry leading/trailing whitespace; the parser "
                           "strips via _child_text (and str_strip_whitespace). "
                           "Stored value is the stripped text.",
                     depth="flat")

    xml, meta = build_kurztext_edge(rng, "single",
        ["Aushub", "Putz", "Estrich", "Markierung", "Spachtelung"])
    write_and_record("0014_kurztext_single_word.onlv", xml, meta, expected="ok",
                     features=["kurztext-single-word", "edge"],
                     notes="Single-word Kurztexte - the degenerate minimum.",
                     depth="flat")

    xml, meta = build_units(rng)
    write_and_record("0015_units_multi.onlv", xml, meta, expected="ok",
                     features=["units", "multi-unit", "unit-tokens"],
                     notes="One position per unit token: PA, Psch, Stk, m2, m3, "
                           "lfm, kg (all <= 4 chars). 'pauschal' (8 chars) is "
                           "deliberately NOT here - see 0115_unit_too_long.onlv.",
                     depth="flat")

    xml, meta = build_zpos_variants(rng)
    write_and_record("0017_zpos_variants.onlv", xml, meta, expected="ok",
                     features=["zpos-variants", "edge"],
                     notes="All four accepted ZPos attribute values: '1', 'true', "
                           "'True', 'TRUE'. Each position has a Langtext, so all "
                           "four parse as Z-Positionen (position_number gains a "
                           "leading Z).",
                     depth="flat")

    xml, meta = build_zpos_nonstandard(rng)
    write_and_record("0018_zpos_nonstandard.onlv", xml, meta, expected="ok",
                     features=["zpos-nonstandard", "edge"],
                     notes="ZPos='ja' is NOT in the accepted set "
                           "(1/true/True/TRUE), so the parser treats the position "
                           "as a normal Grundposition (no Z prefix). Parses cleanly; "
                           "documents that unknown ZPos values are ignored, not "
                           "fatal.",
                     depth="flat")

    # ---- Malformed -------------------------------------------------------
    for name, content, meta in build_malformed():
        write_and_record(name, content, meta, expected="malformed",
                         features=["malformed"], notes=meta["notes"],
                         depth="malformed")

    catalog = {
        "seed": SEED,
        "description": "Deterministic synthetic .ONLV corpus for the T01 parser "
                       "(domains/construction/parser_onlv). "
                       "Well-formed files parse cleanly; malformed files raise "
                       "ONLVError or a contract-level pydantic.ValidationError.",
        "generator": "datasets/onlv_samples/synthetic/generate_onlv.py",
        "master_file": MASTER_FILE,
        "master_note": "0001_master_hb_deep.onlv is the LV quoted by the replies "
                       "in datasets/supplier_replies/synthetic/.",
        "error_model": "Parser-level failures raise ONLVFieldError/ONLVSchemaError/"
                       "ONLVMalformedError (all subclasses of ONLVError). "
                       "Contract-level invariants (quantity scale, unit length, "
                       "duplicate numbers, Z requires langtext, Pauschal 1 PA) "
                       "raise pydantic.ValidationError from the frozen contracts.",
        "files": entries,
    }
    CATALOG_PATH.write_text(json.dumps(catalog, ensure_ascii=False, indent=2),
                            encoding="utf-8")

    ok = [e for e in entries if e["expected_parse"] == "ok"]
    bad = [e for e in entries if e["expected_parse"] == "malformed"]
    print(f"Wrote {len(entries)} .ONLV files to {OUT}")
    print(f"  well-formed: {len(ok)}")
    print(f"  malformed:   {len(bad)}")
    print(f"  total positions in well-formed files: "
          f"{sum(e['position_count'] or 0 for e in ok)}")
    print(f"Catalog: {CATALOG_PATH}")


if __name__ == "__main__":
    main()
