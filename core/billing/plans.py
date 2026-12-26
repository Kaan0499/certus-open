"""Plan catalogue - CONFIG-DRIVEN, never hardcoded in business logic.

Example values (EUR), change them to your own: Starter 199/mo incl. 10 tenders,
Pro 299/mo incl. 50 tenders, overage 49 per additional tender.

Every number is overridable without code changes:

- ``CERTUS_BILLING_PLANS`` - full JSON override of the plan map.
- ``STRIPE_PRICE_IDS``     - JSON mapping plan name -> Stripe price id
                             (TEST-mode price ids are safe to configure; they
                             are identifiers, not secrets).

The defaults exist so tests/dev work with zero configuration.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Plan:
    name: str
    display_name: str
    monthly_amount_cents: int
    currency: str
    included_tenders: int
    overage_per_tender_cents: int
    stripe_price_id: str = ""  # filled from STRIPE_PRICE_IDS when set
    features: tuple[str, ...] = field(default_factory=tuple)

    def public(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "monthly_amount_cents": self.monthly_amount_cents,
            "currency": self.currency,
            "included_tenders": self.included_tenders,
            "overage_per_tender_cents": self.overage_per_tender_cents,
            "features": list(self.features),
            "configured_price_id": bool(self.stripe_price_id),
        }


DEFAULT_PLANS: dict[str, Plan] = {
    "starter": Plan(
        name="starter",
        display_name="Certus Starter",
        monthly_amount_cents=19900,
        currency="eur",
        included_tenders=10,
        overage_per_tender_cents=4900,
        features=("onlv_import", "pipeline", "gaeb_export", "email_support"),
    ),
    "pro": Plan(
        name="pro",
        display_name="Certus Pro",
        monthly_amount_cents=29900,
        currency="eur",
        included_tenders=50,
        overage_per_tender_cents=3900,
        features=(
            "onlv_import",
            "pipeline",
            "gaeb_export",
            "analytics_dashboards",
            "priority_support",
        ),
    ),
}


def _load_json_env(name: str) -> dict | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def load_plans() -> dict[str, Plan]:
    """Effective plan catalogue: env JSON > built-in defaults."""
    plans = dict(DEFAULT_PLANS.items())
    override = _load_json_env("CERTUS_BILLING_PLANS")
    if override:
        for key, spec in override.items():
            base = plans.get(key)
            merged = {
                "name": key,
                "display_name": spec.get("display_name", base.display_name if base else key),
                "monthly_amount_cents": int(
                    spec.get("monthly_amount_cents", base.monthly_amount_cents if base else 0)
                ),
                "currency": spec.get("currency", base.currency if base else "eur"),
                "included_tenders": int(
                    spec.get("included_tenders", base.included_tenders if base else 0)
                ),
                "overage_per_tender_cents": int(
                    spec.get(
                        "overage_per_tender_cents", base.overage_per_tender_cents if base else 0
                    )
                ),
                "features": tuple(spec.get("features", base.features if base else ())),
            }
            plans[key] = Plan(**merged)
    price_ids = _load_json_env("STRIPE_PRICE_IDS") or {}
    for key, plan in plans.items():
        pid = str(price_ids.get(key, "") or "")
        if pid:
            plans[key] = Plan(
                name=plan.name,
                display_name=plan.display_name,
                monthly_amount_cents=plan.monthly_amount_cents,
                currency=plan.currency,
                included_tenders=plan.included_tenders,
                overage_per_tender_cents=plan.overage_per_tender_cents,
                stripe_price_id=pid,
                features=plan.features,
            )
    return plans


def get_plan(name: str) -> Plan | None:
    return load_plans().get(name)


def stripe_configured() -> bool:
    return bool(os.environ.get("STRIPE_SECRET_KEY", "").strip())


__all__ = ["DEFAULT_PLANS", "Plan", "get_plan", "load_plans", "stripe_configured"]
