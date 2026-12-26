"""Disposal distance/cost logic skeleton (ARCHITECTURE_v3.1 D10, WS-6).

> D10 Disposal: geocode project+facilities; road-distance approx;
> cost/km-ton; Sonderabfall branch.

Skeleton scope (open decisions documented, no hidden claims):
- Geocoding: the PROVIDER is an OPEN human decision -> ``Geocoder`` protocol
  + ``NullGeocoder`` (returns None — loud, not guessed).
- Road distance: haversine * ROAD_DETOUR_FACTOR (1.3, documented approx).
- Cost: cost = distance_km * rate_per_km_ton * tons (rate source OPEN).
- Sonderabfall branch: hazardous-class facilities force a flag + a
  surcharge factor (rate OPEN — skeleton keeps it explicit, never hidden).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

#: Straight-line -> road approximation factor (documented approximation).
ROAD_DETOUR_FACTOR = 1.3

#: Facility type marking the Sonderabfall (hazardous waste) branch.
SONDERABFALL_TYPES = frozenset({"sonderabfall", "hazardous", "special_waste"})


class Geocoder(Protocol):
    """Address -> (lat, lon) or None. Provider = OPEN human decision (D10)."""

    def geocode(self, address: str) -> tuple[float, float] | None: ...


class NullGeocoder:
    """Loud no-op geocoder: no provider is configured in this build."""

    def geocode(self, address: str) -> tuple[float, float] | None:
        return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km (standard haversine, earth radius 6371)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def road_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Approximate road distance: haversine * detour factor (D10 stub)."""
    return round(haversine_km(lat1, lon1, lat2, lon2) * ROAD_DETOUR_FACTOR, 3)


@dataclass
class DisposalRoute:
    """One disposal route: project -> facility (D10 skeleton)."""

    project_address: str
    project_lat: float | None
    project_lon: float | None
    facility_name: str
    facility_type: str
    facility_lat: float | None
    facility_lon: float | None
    facility_classes: list[str]

    @property
    def is_sonderabfall(self) -> bool:
        """The D10 Sonderabfall branch: hazardous facility or class marker."""
        return self.facility_type.lower() in SONDERABFALL_TYPES or any(
            "sonderabfall" in c.lower() or "hazardous" in c.lower() for c in self.facility_classes
        )

    def distance_km(self, *, geocoder: Geocoder | None = None) -> float:
        """Road distance via stored coords; geocoding hook for missing ones.

        Raises ValueError when neither stored nor geocoded coordinates exist
        — an invented distance would be a guess (P2). The geocoder itself is
        an OPEN decision; ``NullGeocoder`` keeps that visible.
        """
        lat_p, lon_p = self.project_lat, self.project_lon
        lat_f, lon_f = self.facility_lat, self.facility_lon
        if lat_p is None or lon_p is None or lat_f is None or lon_f is None:
            geocoder = geocoder or NullGeocoder()
            if lat_p is None or lon_p is None:
                geocoded = geocoder.geocode(self.project_address)
                if geocoded:
                    lat_p, lon_p = geocoded
            if lat_f is None or lon_f is None:
                geocoded = geocoder.geocode(self.facility_name)
                if geocoded:
                    lat_f, lon_f = geocoded
        if lat_p is None or lon_p is None or lat_f is None or lon_f is None:
            raise ValueError(
                "disposal route needs coordinates for project and facility "
                "(geocoding provider is an OPEN decision; nothing guessed)"
            )
        return road_distance_km(lat_p, lon_p, lat_f, lon_f)

    def transport_cost(self, *, rate_per_km_ton: float, tons: float) -> Decimal:
        """cost = road distance * rate/km/t * tons (rate source OPEN).

        The Sonderabfall branch adds a flagged surcharge stub (x2) — the
        flag travels with the cost so no hazardous haul is ever silently
        priced like normal waste.
        """
        distance = self.distance_km()
        base = Decimal(str(distance)) * Decimal(str(rate_per_km_ton)) * Decimal(str(tons))
        if self.is_sonderabfall:
            return (base * Decimal(2)).quantize(Decimal("0.01"))
        return base.quantize(Decimal("0.01"))


__all__ = [
    "ROAD_DETOUR_FACTOR",
    "SONDERABFALL_TYPES",
    "DisposalRoute",
    "Geocoder",
    "NullGeocoder",
    "haversine_km",
    "road_distance_km",
]
