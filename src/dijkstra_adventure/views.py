"""Turn routes into plain data for the web page and `--json`."""

from __future__ import annotations

import urllib.parse

from .airports import major_airports
from .models import Leg, Route


def google_flights_url(leg: Leg, currency: str) -> str:
    query = f"One way flights from {leg.origin} to {leg.destination} on {leg.departs}"
    return "https://www.google.com/travel/flights?" + urllib.parse.urlencode(
        {"q": query, "curr": currency}
    )


def city(code: str) -> str:
    airport = major_airports().get(code)
    return airport.city or airport.name if airport else code


def route_data(route: Route, currency: str) -> dict:
    legs = route.legs
    return {
        "cost": route.cost,
        "currency": currency,
        "airports": [legs[0].origin, *(leg.destination for leg in legs)],
        "cities": [city(legs[0].origin), *(city(leg.destination) for leg in legs)],
        "nights": [
            (after.departs - before.arrives).days
            for before, after in zip(legs, legs[1:], strict=False)
        ],
        "legs": [
            {
                "origin": leg.origin,
                "destination": leg.destination,
                "date": leg.departs.isoformat(),
                "price": leg.price,
                "estimated": leg.estimated,
                "url": google_flights_url(leg, currency),
                "segments": [
                    {
                        "airline": s.airline,
                        "number": s.number,
                        "origin": s.origin,
                        "destination": s.destination,
                        "departs": s.departs.isoformat(timespec="minutes"),
                        "arrives": s.arrives.isoformat(timespec="minutes"),
                    }
                    for s in (leg.flight.segments if leg.flight else ())
                ],
            }
            for leg in legs
        ],
    }
