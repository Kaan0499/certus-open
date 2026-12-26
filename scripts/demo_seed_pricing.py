"""demo_seed_pricing.py - seed the "Alpenbau Demo GmbH" PRICING VAULT.

The prefill-engine demo. Prerequisite:
    .venv/Scripts/python.exe scripts/run_stack_native.py up --model offline

What it does (all over the real HTTP API, nothing fabricated server-side):
  1. Register/login the demo owner (same account as demo_seed.py).
  2. Seed the org's pricing vault (POST /api/v1/vault/ingest) with a staged,
     CURATED demo dataset: realistic position texts + demo prices inside the
     certified gate-fee corridors (KB §5.1), provenance documents clearly
     labeled "demo-lv-2025.xlsx" (the UI shows a "Demodaten" banner for them).

The four staged demo scenarios (paste lines printed at the end):
  A) SOFORT-ABGLEICH : exact GAEB match -> fast path, zero LLM calls
  B) STATISTISCH     : similar comparables, no code -> median of the vault
  C) VETO            : obsolete class (Z2) -> hard veto -> supplier inquiry
  D) KALTSTART       : no comparables (Asphalt) -> manual

The vault seed is idempotent: when the vault already has records, seeding is
skipped (no duplicates; re-run after a fresh DB to restore the demo state).

DE tenant (--market de or --tenant musterbau): seeds the German "Musterbau GmbH"
vault (demo@musterbau.example.com, market=de) with ~10 historical priced tenders
(scripts/demo_data/musterbau-*.xlsx) spanning the Musterbau trades (Abbruch/Rückbau,
Entsorgung, Rohbau, Zimmerer/Dämmung, Baustelleneinrichtung) — prices inside
the KB §5.1 gate-fee corridors, dates 2022-2025, mixed units incl. Rm/Psch.
Each tender is its own source_doc; already-seeded source docs are skipped
(idempotent). Without a flag the Austrian "Alpenbau Demo GmbH" seeding runs
exactly as before.

Usage:
    .venv/Scripts/python.exe scripts/demo_seed_pricing.py              # AT
    .venv/Scripts/python.exe scripts/demo_seed_pricing.py --market de  # Musterbau
    .venv/Scripts/python.exe scripts/demo_seed_pricing.py --tenant musterbau
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _f in list(sys.meta_path):
    if "certus_0_0_1_finder" in type(_f).__module__:
        sys.meta_path.remove(_f)

import httpx  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

API = "http://127.0.0.1:8000/api/v1"

DEMO_OWNER = {
    "name": "Alpenbau Demo GmbH",
    "email": "demo@alpenbau-demo.example.com",
    "password": "Alpenbau-Demo-2026!",
}

#: Demo tenants (P5): market -> owner account. The DEFAULT stays the Austrian
#: Alpenbau world; ``--market de`` selects the Musterbau one (same pattern as
#: scripts/demo_seed.py TENANTS).
TENANTS = {
    "at": {
        "name": DEMO_OWNER["name"],
        "email": DEMO_OWNER["email"],
        "password": DEMO_OWNER["password"],
        "market": "at",
    },
    "de": {
        "name": "Musterbau GmbH",
        "email": "demo@musterbau.example.com",
        "password": "Musterbau-Demo-2026!",
        "market": "de",
    },
}

#: Staged demo vault: position texts from real ONLV samples (Aushub, Asphalt,
#: Bauschutt — the prefill engine's home turf), demo prices INSIDE the
#: certified KB §5.1 corridors where one exists (Bauschutt 40-60 €/t).
#: Provenance documents are clearly demo-labeled ("demo-lv-2025.xlsx").
VAULT_SEED = [
    {
        "position_text": "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        "gaeb_code": "01.01.001",
        "unit": "t",
        "price_raw": "45.00",
        "date": "2025-03-10",
    },
    {
        "position_text": "Bauschutt BM-1 Recycling-Baustoff Container 7m³",
        "gaeb_code": "01.01.002",
        "unit": "t",
        "price_raw": "48.00",
        "date": "2025-06-15",
    },
    {
        "position_text": "Bauschutt BM-1 Abbruch Baustoff entsorgen",
        "gaeb_code": "01.01.003",
        "unit": "t",
        "price_raw": "52.00",
        "date": "2025-09-01",
    },
    {
        "position_text": "Bodenaushub Aushub Maschinell inkl. Laden und Abtransport",
        "gaeb_code": "02.01.001",
        "unit": "m³",
        "price_raw": "9.50",
        "date": "2025-04-20",
    },
    {
        "position_text": "Aushub Maschinell inkl. Verladen, Bodenklasse 3-5",
        "gaeb_code": "02.01.002",
        "unit": "m³",
        "price_raw": "12.00",
        "date": "2025-07-10",
    },
    {
        "position_text": "Bodenaushub unbelastet Deponieanlieferung",
        "gaeb_code": "02.02.001",
        "unit": "t",
        "price_raw": "8.00",
        "date": "2025-05-05",
    },
    {
        "position_text": "Abbruchmaterial Betonabbruch entsorgen",
        "gaeb_code": "03.01.001",
        "unit": "t",
        "price_raw": "55.00",
        "date": "2025-08-12",
    },
    {
        # The VETO story: a Z2 price from 2022 — legally valid THEN (pre-EBV),
        # obsolete NOW (EBV 2023-08-01). The engine must refuse it.
        "position_text": "Bauschutt Z2 Einbauklasse 0 entsorgen",
        "gaeb_code": "01.01.009",
        "unit": "t",
        "price_raw": "38.00",
        "date": "2022-06-01",
    },
]

#: The four staged demo positions — paste EXACTLY these lines into the UI.
STAGED_POSITIONS = [
    (
        "Bodenaushub Aushub Maschinell inkl. Laden und Abtransport | m³ | 02.01.001",
        "SOFORT-ABGLEICH",
    ),
    ("Bauschutt Recycling-Baustoff Container 7m³ | t", "STATISTISCH"),
    ("Bauschutt Z2 gemäß Klassifizierung | t", "VETO"),
    ("Asphaltdeckschicht AC 11 | m²", "KEIN TREFFER"),
]


def _pos(text: str, code: str, unit: str, price: str, date: str) -> dict:
    """One DE vault position row (KB-corridor price, German wording)."""
    return {
        "position_text": text,
        "gaeb_code": code,
        "unit": unit,
        "price_raw": price,
        "date": date,
    }


#: The DE (Musterbau) staged vault: ~10 historical priced tenders, one ingest
#: call (= one provenance document) per tender, 4-10 positions each. The
#: trades mirror the Musterbau demo LV (scripts/demo_data/musterbau-demo-lv.x86:
#: Baustelleneinrichtung, Abbruch/Rückbau, Entsorgung, Zimmerer, Dämmung) so
#: the pricing demo finds grounded comparables for the Musterbau positions.
#: Disposal prices sit INSIDE the KB §5.1 corridors (Germany 2024-2026):
#: Bauschutt 40-60, Bodenaushub (unbelastet) 5-15, Altholz A III 50-80,
#: A IV 100-200, Asbest 300-600, Restmüll 100-200, Gips 60-100 €/t. Older
#: (2022) prices sit deliberately at the pre-index low end — the BPI
#: valorization carries them toward today's corridor.
DE_VAULT_SEED: list[dict] = [
    {
        "source_doc": "musterbau-rueckbau-2022.xlsx",
        "positions": [
            _pos(
                "Abbrechen massiver Wände, Mauerwerk 24 bis 36,5 cm",
                "01.01.002",
                "m²",
                "18.00",
                "2022-06-14",
            ),
            _pos(
                "Abtrag von Bodenbelägen und Estrich inkl. Kleberreste",
                "01.01.003",
                "m²",
                "9.50",
                "2022-06-14",
            ),
            _pos(
                "Abbruch des Garagenanbaus inkl. Fundamente",
                "01.01.004",
                "m³",
                "75.00",
                "2022-06-14",
            ),
            # The VETO story: a Z2 price from 2022 — valid THEN (pre-EBV),
            # obsolete NOW (EBV 2023-08-01). Z2/BM-F3 corridor: 40-150 €/t.
            _pos(
                "Bauschutt Z2 Einbauklasse 0 entsorgen",
                "01.02.001",
                "t",
                "45.00",
                "2022-06-01",
            ),
            _pos(
                "Abtransport von Bauschutt zur Verwertungsanlage",
                "01.02.002",
                "t",
                "38.00",
                "2022-06-01",
            ),
        ],
        "supplier": "Abbruchtechnik Wagnyr GmbH",
        "project": "Rückbau Verwaltungshaus Musterstadt",
    },
    {
        "source_doc": "musterbau-hallenabbruch-2023.xlsx",
        "positions": [
            _pos(
                "Betonabbruch mit Trennung der Bewehrung, Abtransport",
                "01.03.001",
                "t",
                "42.00",
                "2023-04-12",
            ),
            _pos(
                "Ziegelbruch und Mauerwerksabbruch abfahren",
                "01.03.002",
                "t",
                "40.00",
                "2023-04-12",
            ),
            _pos(
                "Abbrechen von Deckenauflagen bis 10 cm dick",
                "01.03.003",
                "m²",
                "12.50",
                "2023-04-12",
            ),
            _pos(
                "Ausbauen von Fenstern und Innentüren inkl. Zargen",
                "01.03.004",
                "Stk",
                "45.00",
                "2023-04-12",
            ),
            _pos(
                "Kernbohrungen in WU-Beton, DN 100",
                "01.03.005",
                "Stk",
                "120.00",
                "2023-04-12",
            ),
            _pos(
                "Demontage der Hallenkrananlage inkl. Abspannung",
                "01.03.006",
                "Stk",
                "1250.00",
                "2023-04-12",
            ),
            # Near-variants of the SOFORT-ABGLEICH position — the same job
            # priced in earlier tenders. They keep the fast-path score above
            # the production threshold (mean similarity over the top-3) and
            # make the citation story honest: the exact-code record wins.
            _pos(
                "Rückbau der Bodenplatte inkl. Aufbrechen der Bewehrung",
                "01.03.007",
                "m²",
                "24.00",
                "2023-04-12",
            ),
            _pos(
                "Aufbrechen von Bodenplatten inkl. Rückbau der Bewehrung",
                "01.03.008",
                "m²",
                "25.00",
                "2023-04-12",
            ),
        ],
        "supplier": "Abbruchtechnik Wagnyr GmbH",
        "project": "Abbruch Lagerhalle Musterdorf Ost",
    },
    {
        "source_doc": "musterbau-entsorgung-2025.xlsx",
        "positions": [
            _pos(
                "Abtransport von Bauschutt zur Verwertungsanlage",
                "02.01.001",
                "t",
                "44.00",
                "2025-02-14",
            ),
            _pos(
                "Entsorgung von Altholz A II bis A III inkl. Nachweis",
                "02.02.001",
                "t",
                "65.00",
                "2025-02-14",
            ),
            _pos(
                "Transport und Entsorgung von Bodenaushub, unbelastet",
                "02.01.002",
                "t",
                "12.00",
                "2025-02-14",
            ),
            _pos(
                "Bauschutt in Absetzcontainern 30 m³ bereitstellen",
                "02.01.003",
                "Stk",
                "185.00",
                "2025-02-14",
            ),
            _pos(
                "Bereitstellen und Abholen von Abfallcontainern 20 m³",
                "02.01.004",
                "Stk",
                "165.00",
                "2025-02-14",
            ),
            _pos(
                "Entsorgung von Metallschrott inkl. Verwertung",
                "02.02.002",
                "t",
                "25.00",
                "2025-02-14",
            ),
            _pos(
                "Entsorgung von Mineralwolledämmstoff, dokumentiert",
                "02.01.005",
                "m³",
                "85.00",
                "2025-02-14",
            ),
        ],
        "supplier": "Containerdienst Muster GmbH",
        "project": "Containerdienst Umladefläche Ost",
    },
    {
        "source_doc": "musterbau-rohbau-2023.xlsx",
        "positions": [
            _pos(
                "Beton C25/30 einbauen inkl. Verdichten",
                "03.01.001",
                "m³",
                "118.00",
                "2023-09-20",
            ),
            _pos(
                "Bewehrungsstahl B500B liefern und verlegen",
                "03.01.002",
                "kg",
                "1.32",
                "2023-09-20",
            ),
            _pos(
                "Ortbetonschalung für Wände und Decken",
                "03.01.003",
                "m²",
                "38.00",
                "2023-09-20",
            ),
            _pos(
                "Mauerwerk Kalksandstein 17,5 cm versetzen",
                "03.01.004",
                "m²",
                "62.00",
                "2023-09-20",
            ),
            _pos(
                "Fundamentplatte in WU-Beton herstellen",
                "03.01.005",
                "m³",
                "145.00",
                "2023-09-20",
            ),
        ],
        "supplier": "Süddeutsche Betonbau GmbH",
        "project": "Rohbau Neubau Betriebsgebäude",
    },
    {
        "source_doc": "musterbau-holzbau-2024.xlsx",
        "positions": [
            _pos(
                "Liefern und Einbinden von Kanthölzern C 24, gehobelt",
                "04.01.001",
                "Rm",
                "158.00",
                "2024-04-15",
            ),
            _pos(
                "Poltern von Resthölzern als Brennholz, stapeln",
                "04.01.002",
                "Rm",
                "28.00",
                "2024-04-15",
            ),
            _pos(
                "Liefern und Setzen von Stellholz und Zwischenlagen",
                "04.01.003",
                "Rm",
                "32.00",
                "2024-04-15",
            ),
            _pos(
                "Einbringen von Sparren 8/20 cm, einfach liegend",
                "04.01.004",
                "m",
                "22.50",
                "2024-04-15",
            ),
            _pos(
                "Beidseitige Verschalung der Giebelflächen",
                "04.01.005",
                "m²",
                "46.00",
                "2024-04-15",
            ),
            _pos(
                "Aufdopplung von Stuhlsäulen mit KVH 12/12",
                "04.01.006",
                "Stk",
                "85.00",
                "2024-04-15",
            ),
            _pos(
                "Streichen der horizontalen Hölzer mit Holzschutzmittel",
                "04.01.007",
                "m²",
                "9.80",
                "2024-04-15",
            ),
        ],
        "supplier": "Holzbau Ammox GmbH",
        "project": "Zimmerer Dachstuhl Musterdorf",
    },
    {
        "source_doc": "musterbau-daemmung-2024.xlsx",
        "positions": [
            _pos(
                "Zwischensparrendämmung Mineralwolle WLG 035, 20 cm",
                "05.01.001",
                "m²",
                "34.50",
                "2024-07-02",
            ),
            _pos(
                "Verlegen der Dampfbremse mit 10 cm Überlappung",
                "05.01.002",
                "m²",
                "9.80",
                "2024-07-02",
            ),
            _pos(
                "Aufsparrendämmung aus PU-Hartschaum 12 cm",
                "05.01.003",
                "m²",
                "92.00",
                "2024-07-02",
            ),
            _pos(
                "Innendämmung mit Leichtlehmplatten 6 cm dick",
                "05.01.004",
                "m²",
                "55.00",
                "2024-07-02",
            ),
            _pos(
                "Einblasen von Zellulosedämmung in Ständerwerke",
                "05.01.005",
                "m³",
                "78.00",
                "2024-07-02",
            ),
            _pos(
                "Anbringen der Dachlattung 24/40 mm, Fassade",
                "05.01.006",
                "m",
                "14.50",
                "2024-07-02",
            ),
        ],
        "supplier": "Dämm-Technik Bayern GmbH",
        "project": "Dämmung Sanierung Mietwohnhaus",
    },
    {
        "source_doc": "musterbau-erde-2025.xlsx",
        "positions": [
            _pos(
                "Bodenaushub Aushub Maschinell inkl. Laden und Abtransport",
                "06.01.001",
                "m³",
                "11.50",
                "2025-03-18",
            ),
            _pos(
                "Aushub Maschinell inkl. Verladen, Bodenklasse 3-5",
                "06.01.002",
                "m³",
                "13.00",
                "2025-03-18",
            ),
            _pos(
                "Bodenaushub unbelastet Deponieanlieferung",
                "06.01.003",
                "t",
                "9.00",
                "2025-03-18",
            ),
            _pos(
                "Oberboden abtragen und zwischenslagern",
                "06.01.004",
                "m³",
                "8.50",
                "2025-03-18",
            ),
            _pos(
                "Herstellen und Verdichten des Planums",
                "06.01.005",
                "m²",
                "4.20",
                "2025-03-18",
            ),
        ],
        "supplier": "Kies- und Transportwerk Wex KG",
        "project": "Erdarbeiten Neubau Beispielort",
    },
    {
        "source_doc": "musterbau-abbruch-2025.xlsx",
        "positions": [
            # The SOFORT-ABGLEICH story: this exact position (text + code) is
            # IN the Musterbau demo LV (LG 02 / 001) and carries a grounded price.
            _pos(
                "Rückbau der Bodenplatte inkl. Aufbrechen Bewehrung",
                "01.01.001",
                "m²",
                "26.50",
                "2025-05-12",
            ),
            _pos(
                "Abbruch von Innenwänden in Gipskartonbauweise",
                "01.01.002",
                "m²",
                "14.00",
                "2025-05-12",
            ),
            _pos(
                "Rückbau des Flachdachaufbaus inkl. Dämmstoffe",
                "01.01.003",
                "m²",
                "21.00",
                "2025-05-12",
            ),
            _pos(
                "Abbau der Fassadenbekleidung Faserzement, sortenrein",
                "01.01.004",
                "m²",
                "18.50",
                "2025-05-12",
            ),
            _pos(
                "Freischneiden von Bewehrung, Trenn- und Sägearbeiten",
                "01.01.005",
                "m",
                "12.50",
                "2025-05-12",
            ),
            _pos(
                "Abtransport von Bauschutt zur Verwertungsanlage",
                "01.02.001",
                "t",
                "45.00",
                "2025-05-12",
            ),
            _pos(
                "Entsorgung nicht sortenreiner Restfraktionen",
                "01.02.003",
                "t",
                "130.00",
                "2025-05-12",
            ),
        ],
        "supplier": "Abbruchtechnik Wagnyr GmbH",
        "project": "Rückbau Filiale Beispielstadt",
    },
    {
        "source_doc": "musterbau-schadstoff-2025.xlsx",
        "positions": [
            _pos(
                "Entsorgung von Asbestzementplatten (Zementasbest)",
                "07.01.001",
                "t",
                "385.00",
                "2025-08-20",
            ),
            _pos(
                "Entsorgung von Altholz A IV (Holzschutzmittel)",
                "07.01.002",
                "t",
                "155.00",
                "2025-08-20",
            ),
            _pos(
                "Entsorgung von Altholz A I naturbelassen inkl. Verwertung",
                "07.01.003",
                "t",
                "6.50",
                "2025-08-20",
            ),
            _pos(
                "Entsorgung von Gipskartonplatten, getrennt gehalten",
                "07.01.004",
                "t",
                "78.00",
                "2025-08-20",
            ),
            _pos(
                "Abtransport von Bauschutt zur Verwertungsanlage",
                "07.02.001",
                "t",
                "46.00",
                "2025-08-20",
            ),
        ],
        "supplier": "Sonderabfall-Logistik Bayern GmbH",
        "project": "Schadstoff-Rückbau Werkstatthalle",
    },
    {
        "source_doc": "musterbaustelle-2025.xlsx",
        "positions": [
            _pos(
                "Einrichten der Baustelle einschließlich Rückbau der Einrichtung",
                "00.01.001",
                "Psch",
                "850.00",
                "2025-09-10",
            ),
            _pos(
                "Bereitstellen eines Baustromverteilers 63 A inkl. Anschluss",
                "00.01.002",
                "Stk",
                "320.00",
                "2025-09-10",
            ),
            _pos(
                "Verkehrssicherung der Baustelle, 6 Monate",
                "00.01.003",
                "Psch",
                "2400.00",
                "2025-09-10",
            ),
            _pos(
                "Führen eines digitalen Bautagebuchs",
                "00.01.004",
                "Psch",
                "480.00",
                "2025-09-10",
            ),
            _pos(
                "Mieten und Unterhalten eines Kranstellplatzes",
                "00.01.005",
                "Psch",
                "1200.00",
                "2025-09-10",
            ),
            _pos(
                "Bereitstellen von Arbeitsschutzkleidung",
                "00.01.006",
                "Stk",
                "145.00",
                "2025-09-10",
            ),
        ],
        "supplier": "Baustellenservice Kamyx GmbH",
        "project": "Umbau Landgasthof Musterau",
    },
]

#: The four staged demo positions for the Musterbau/DE vault — paste EXACTLY
#: these lines into the UI. Mapping:
#:   A) "Rückbau der Bodenplatte … | m² | 01.01.001" -> exact GAEB fast path
#:      (the position IS in the Musterbau demo LV, LG 02/001).
#:   B) "Abtransport von Bauschutt zur Verwertungsanlage | t" -> three recent
#:      Bauschutt-t comparables (44/45/46 €/t) -> median.
#:   C) "Bauschutt Z2 gemäß Klassifizierung | t" -> matches the Z2-2022
#:      record -> veraltet veto (EBV 2023-08-01) -> Anfrage.
#:   D) "Asphaltdeckschicht AC 11 | m²" -> no comparables -> Anfrage.
DE_STAGED_POSITIONS = [
    (
        "Rückbau der Bodenplatte inkl. Aufbrechen Bewehrung | m² | 01.01.001",
        "SOFORT-ABGLEICH",
    ),
    ("Abtransport von Bauschutt zur Verwertungsanlage | t", "STATISTISCH"),
    ("Bauschutt Z2 gemäß Klassifizierung | t", "VETO"),
    ("Asphaltdeckschicht AC 11 | m²", "KEIN TREFFER"),
]

#: Scenario -> expected suggest()-shape for the DE staged lines (the seeder
#: verifies this mapping LIVE against POST /pricing/suggest after seeding).
DE_EXPECTED = {
    "SOFORT-ABGLEICH": {"mode": "fast_path", "action": "prefill_confirm"},
    "STATISTISCH": {"mode": "offline_stub", "action": "prefill_confirm"},
    "VETO": {"action": "supplier_rfq", "veto_contains": "veraltet:"},
    "KEIN TREFFER": {"action": "supplier_rfq"},
}


class DemoApi:
    def __init__(self, market: str = "at") -> None:
        self.market = market
        self.owner = TENANTS.get(market, TENANTS["at"])
        self.client = httpx.Client(base_url=API, timeout=httpx.Timeout(120.0, connect=15.0))

    def ensure_user(self) -> dict:
        body = {
            "name": self.owner["name"],
            "email": self.owner["email"],
            "password": self.owner["password"],
        }
        if self.market == "de":
            body["market"] = "de"
        r = self.client.post("/auth/register", json=body)
        if r.status_code == 409:
            r = self.client.post(
                "/auth/login",
                json={"email": self.owner["email"], "password": self.owner["password"]},
            )
        r.raise_for_status()
        return r.json()

    def seed_vault(self) -> tuple[int, bool]:
        """POST the staged vault; returns (record_count, seeded_now)."""
        existing = self.client.get("/vault")
        existing.raise_for_status()
        records = existing.json().get("records", [])
        if records:
            return len(records), False
        body = {
            "source_doc": "demo-lv-2025.xlsx",
            "positions": [
                {
                    "position_text": v["position_text"],
                    "gaeb_code": v["gaeb_code"],
                    "unit": v["unit"],
                    "price_raw": v["price_raw"],
                    "date": v["date"],
                }
                for v in VAULT_SEED
            ],
        }
        r = self.client.post("/vault/ingest", json=body)
        r.raise_for_status()
        return r.json().get("ingested", 0), True

    def seed_vault_de(self) -> tuple[int, list[str]]:
        """POST each staged DE tender not yet in the vault (idempotent per source_doc).

        Returns (ingested_now, seeded_source_docs). Tenders already present
        (matched by provenance doc) are skipped — no duplicates on re-run.
        """
        existing = self.client.get("/vault")
        existing.raise_for_status()
        records = existing.json().get("records", [])
        existing_docs = {str((r.get("provenance") or {}).get("doc") or "") for r in records}
        ingested = 0
        seeded_docs: list[str] = []
        for tender in DE_VAULT_SEED:
            doc = tender["source_doc"]
            if doc in existing_docs:
                continue
            body = {
                "source_doc": doc,
                "positions": [
                    {
                        "position_text": p["position_text"],
                        "gaeb_code": p["gaeb_code"],
                        "unit": p["unit"],
                        "price_raw": p["price_raw"],
                        "date": p["date"],
                        "supplier": tender["supplier"],
                        "project": tender["project"],
                    }
                    for p in tender["positions"]
                ],
            }
            r = self.client.post("/vault/ingest", json=body)
            r.raise_for_status()
            ingested += r.json().get("ingested", 0)
            seeded_docs.append(doc)
        return ingested, seeded_docs

    def vault_overview(self) -> tuple[list[dict], set[str], list[dict]]:
        """(records, distinct source_docs, Rm-unit records)."""
        existing = self.client.get("/vault")
        existing.raise_for_status()
        records = existing.json().get("records", [])
        docs = {str((r.get("provenance") or {}).get("doc") or "") for r in records}
        rm = [r for r in records if (r.get("unit") or "") == "Rm"]
        return records, docs, rm

    def suggest_staged(self) -> list[dict]:
        """Run the four staged paste lines through POST /pricing/suggest."""
        body = {
            "positions": [
                {
                    "position_text": line.split(" | ")[0],
                    "unit": line.split(" | ")[1],
                    **({"gaeb_code": line.split(" | ")[2]} if len(line.split(" | ")) > 2 else {}),
                }
                for line, _scenario in DE_STAGED_POSITIONS
            ]
        }
        r = self.client.post("/pricing/suggest", json=body)
        r.raise_for_status()
        return r.json().get("suggestions", [])


def verify_staged_de(suggestions: list[dict]) -> None:
    """Assert the staged A-D mapping live; exit non-zero on any mismatch.

    The demo story depends on exact routing: A fast-path confirm, B statistical
    confirm, C veraltet veto -> Anfrage, D kein Treffer -> Anfrage. A seeder
    that prints a wrong expectation would sabotage the demo — fail loud here.
    """
    failures: list[str] = []
    for (line, scenario), sug in zip(DE_STAGED_POSITIONS, suggestions, strict=True):
        expected = DE_EXPECTED[scenario]
        problems = []
        if "mode" in expected and sug.get("mode") != expected["mode"]:
            problems.append(f"mode {sug.get('mode')!r} != {expected['mode']!r}")
        if "action" in expected and sug.get("action") != expected["action"]:
            problems.append(f"action {sug.get('action')!r} != {expected['action']!r}")
        if "veto_contains" in expected and not any(
            expected["veto_contains"] in v for v in (sug.get("vetoes") or [])
        ):
            problems.append(
                f"no veto matching {expected['veto_contains']!r} in {sug.get('vetoes')}"
            )
        if problems:
            failures.append(f"[{scenario}] {line}: " + "; ".join(problems))
    if failures:
        print("STAGED-SZENARIEN FEHLERHAFT gemappt:")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)


def seed_domain_knowledge() -> None:
    """Seed the curated class corpus into the app DB (idempotent upsert).

    A fresh database has empty ``regulation_classes`` — without them the
    classifier cannot classify anything (flagged, never guessed). The demo
    seeder ensures the corpus is present, using the SAME database URL the
    backend was started with (DATABASE_URL / CERTUS_DATABASE_URL / default).
    """
    from core.persistence.config import session_factory
    from domains.construction.domain_knowledge import seed as seed_domain

    url = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("CERTUS_DATABASE_URL")
        or "postgresql+psycopg://certus@localhost:5433/certus"
    )
    session: Session = session_factory(url)()
    try:
        seed_domain(session)
        session.commit()
        print("[demo-seed-pricing] Domain-Korpus (Klassen/Regelwerk) gesichert.")
    finally:
        session.close()


def main(market: str = "at") -> None:
    seed_domain_knowledge()
    api = DemoApi(market)
    user = api.ensure_user()
    print(f"[demo-seed-pricing] tenant ready: {user['user']['email']} (market {market})")
    if market == "de":
        main_de(api)
        return
    count, seeded = api.seed_vault()
    if seeded:
        print(f"[demo-seed-pricing] Vault befüllt: {count} Demopositionen (Preis-Engine)")
    else:
        print(f"[demo-seed-pricing] Vault bereits befüllt ({count} Einträge) — nichts geändert.")
    print()
    print("Staged Demo-Szenarien — exakt diese Zeilen in die UI (Preisfindung) einfügen:")
    for line, scenario in STAGED_POSITIONS:
        print(f"  [{scenario:14}] {line}")
    print()
    print("Erwartete Resultate:")
    print("  A) SOFORT-ABGLEICH: Preis 9,50 €/m³ (Beleg demo-lv-2025, Zeile 1) — kein LLM-Aufruf")
    print("  B) STATISTISCH    : Preis 48,00 €/t (Median Ihrer 3 Bauschutt-Preise)")
    print(
        "  C) VETO           : Ihr Z2-Preis von 2022 ist veraltet (EBV seit 2023-08-01) -> Anfrage"
    )
    print("  D) KEIN TREFFER    : keine passenden Vergleichspreise -> Anfrage statt Rateversuch")
    print()
    print("Danach: Bestätigen (A) und Korrigieren (B) -> Vault wächst mit 'user-confirmed'.")


def main_de(api: DemoApi) -> None:
    """Seed + verify the Musterbau (DE) vault and print the staged demo lines."""
    ingested, seeded_docs = api.seed_vault_de()
    records, docs, rm_rows = api.vault_overview()
    if seeded_docs:
        print(
            f"[demo-seed-pricing] Musterbau-Vault befüllt: {ingested} Positionen "
            f"in {len(seeded_docs)} Belegen neu ({', '.join(seeded_docs)})"
        )
    else:
        print("[demo-seed-pricing] Musterbau-Vault bereits befüllt — nichts geändert.")
    print(
        f"[demo-seed-pricing] Vault: {len(records)} Datensätze, "
        f"{len(docs)} Belegdokumente, {len(rm_rows)} Rm-Positionen"
    )

    suggestions = api.suggest_staged()
    verify_staged_de(suggestions)
    print()
    print("Staged Demo-Szenarien (Musterbau/DE) — exakt diese Zeilen in die UI einfügen:")
    for line, scenario in DE_STAGED_POSITIONS:
        print(f"  [{scenario:14}] {line}")
    print()
    print("Erwartete Resultate (live gegen die Preis-Engine verifiziert):")
    for (_line, scenario), sug in zip(DE_STAGED_POSITIONS, suggestions, strict=True):
        price = sug.get("price")
        mode = sug.get("mode")
        action = sug.get("action")
        vetoes = ", ".join(sug.get("vetoes") or []) or "—"
        citation = (sug.get("citation") or {}).get("provenance") or {}
        beleg = citation.get("doc") or "—"
        if sug.get("price") is None:
            print(
                f"  {scenario:14} -> kein Preis | Modus {mode} | Aktion {action} "
                f"| Vetos: {vetoes} | Beleg-Kontext: {beleg}"
            )
        else:
            print(
                f"  {scenario:14} -> Preis {price} | Modus {mode} | Aktion {action} "
                f"| Beleg: {beleg}"
            )
    print()
    print("Danach: Bestätigen (A) und Korrigieren (B) -> Vault wächst mit 'user-confirmed'.")


def main_cli() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--market",
        default=None,
        choices=sorted(TENANTS),
        help="demo tenant market (default: at / Alpenbau; de = Musterbau GmbH)",
    )
    ap.add_argument(
        "--tenant",
        default=None,
        choices=["alpenbau", "musterbau"],
        help="tenant alias (musterbau == --market de)",
    )
    args = ap.parse_args()
    market = args.market
    if args.tenant is not None:
        market = {"alpenbau": "at", "musterbau": "de"}[args.tenant]
    main(market or "at")


if __name__ == "__main__":
    main_cli()
