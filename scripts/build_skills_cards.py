"""build_skills_cards.py - the Skills-Karten operator rebuild job.

Rebuilds the anonymized per-trade price cards (``skills_cards``) from the
CONSENTED organisations' vault data (``org_consents``, kind
'skills_cards', status granted). This is the batch job the consent
template describes: consented client price data becomes anonymized
per-Gewerk aggregates that improve every org's price suggestions.

Runs on a PRIVILEGED database session (the owner role, like migrations):
it reads ``vault_records`` ACROSS tenants — the RLS-enforced app
sessions cannot do this, deliberately. The blast radius is bounded by
construction: the only cross-tenant data that leaves the job is the
anonymized aggregate (trade, unit, robust statistics, counts — see
domains/construction/skills_cards/builder.py). A revoked org drops out
of the next run automatically.

Usage:
    python scripts/build_skills_cards.py           # rebuild + report
    python scripts/build_skills_cards.py --json    # machine-readable report
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _f in list(sys.meta_path):
    if "certus_0_0_1_finder" in type(_f).__module__:
        sys.meta_path.remove(_f)

from core.persistence.config import session_factory  # noqa: E402
from domains.construction.skills_cards import (  # noqa: E402
    RebuildReport,
    rebuild_skills_cards,
)


def main() -> int:
    as_json = "--json" in sys.argv[1:]
    factory = session_factory()
    with factory() as session:
        report: RebuildReport = rebuild_skills_cards(session)
        session.commit()
    if as_json:
        print(
            json.dumps(
                {
                    "orgs_active": report.orgs_active,
                    "cards_built": report.cards_built,
                    "counts": {
                        "considered": report.counts.considered,
                        "used": report.counts.used,
                        "dropped_no_consent": report.counts.dropped_no_consent,
                        "dropped_out_of_scope": report.counts.dropped_out_of_scope,
                        "dropped_unresolved_trade": report.counts.dropped_unresolved_trade,
                        "dropped_unit": report.counts.dropped_unit,
                        "dropped_price": report.counts.dropped_price,
                        "dropped_k_anonymity": report.counts.dropped_k_anonymity,
                    },
                },
                indent=2,
            )
        )
    else:
        print(f"Skills-Karten rebuild: {report.summary()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
