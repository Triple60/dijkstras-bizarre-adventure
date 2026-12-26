"""Where prices come from: Google Flights through Fli, or made-up data for trying the app."""

from __future__ import annotations

import logging
import math
import random
import time
from datetime import date, datetime, timedelta

from .airports import major_airports
from .models import Fare, Flight, ProviderError, RateLimited, Segment


class FliProvider:
    """Google Flights through the unofficial Fli library.

    Requests go out one at a time and spaced apart, to keep the load on Google low.
    """

    def __init__(
        self, currency: str = "USD", allow_layovers: bool = False, seconds_between: float = 1.0
    ):
        # Imported here because Fli is slow to load and the demo does not need it.
        from fli.models import Airport
        from fli.search import SearchExplore, SearchFlights

        # Fli warns about booking features that this app does not use.
        logging.getLogger("fli").setLevel(logging.ERROR)
        self.currency = currency.upper()
        self.cache_key = f"fli|{self.currency}|{'any' if allow_layovers else 'nonstop'}"
        self._airports = Airport
        self._allow_layovers = allow_layovers
        self._seconds_between = seconds_between
        self._last_request = 0.0
        self._explore = SearchExplore()
        self._flights = SearchFlights()

    def explore(self, origin: str, day: date) -> list[Fare]:
        from fli.models import ExploreSearchFilters

        filters = self._build(
            lambda: ExploreSearchFilters(
                origin=self._airport(origin), departure_date=day.isoformat(), stops=self._stops()
            )
        )
        result = self._call(lambda: self._explore.search(filters, currency=self.currency))
        return [
            Fare(
                d.destination_airport,
                d.price,
                date.fromisoformat(d.arrival_date) if d.arrival_date else day,
            )
            for d in result.destinations
            if d.destination_airport
            and d.price
            and self._currency_ok(d.currency)
            and (self._allow_layovers or not d.stops)
        ]

    def flights(self, origin: str, destination: str, day: date) -> list[Flight]:
        from fli.models import FlightSearchFilters, FlightSegment, PassengerInfo, SortBy

        filters = self._build(
            lambda: FlightSearchFilters(
                passenger_info=PassengerInfo(adults=1),
                flight_segments=[
                    FlightSegment(
                        departure_airport=[[self._airport(origin), 0]],
                        arrival_airport=[[self._airport(destination), 0]],
                        travel_date=day.isoformat(),
                    )
                ],
                stops=self._stops(),
                sort_by=SortBy.CHEAPEST,
            )
        )
        results = self._call(lambda: self._flights.search(filters, currency=self.currency))
        flights = [
            Flight(
                r.price,
                tuple(
                    Segment(
                        leg.airline.value,
                        f"{_code(leg.airline)} {leg.flight_number}",
                        _code(leg.departure_airport),
                        _code(leg.arrival_airport),
                        leg.departure_datetime,
                        leg.arrival_datetime,
                    )
                    for leg in r.legs
                ),
            )
            for r in results or ()
            if r.legs
            and r.price
            and self._currency_ok(r.currency)
            and (self._allow_layovers or len(r.legs) == 1)
        ]
        # Google sometimes offers a neighbouring airport; that would break the route.
        return [
            f
            for f in flights
            if f.segments[0].origin == origin and f.segments[-1].destination == destination
        ]

    def _stops(self):
        from fli.models import MaxStops

        return MaxStops.ANY if self._allow_layovers else MaxStops.NON_STOP

    def _airport(self, code: str):
        # Fli prefixes codes that start with a digit, because they are Python names.
        for name in (code, f"_{code}"):
            if name in self._airports.__members__:
                return self._airports[name]
        raise ProviderError(f"Fli does not know the airport {code}")

    def _currency_ok(self, currency: str | None) -> bool:
        if currency and currency.upper() != self.currency:
            raise ProviderError(f"Google returned prices in {currency}, not {self.currency}")
        return True

    @staticmethod
    def _build(make):
        try:
            return make()
        except ValueError as error:
            raise ProviderError(str(error)) from error

    def _call(self, request):
        from fli.search import SearchClientError

        wait = self._last_request + self._seconds_between - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return request()
        except SearchClientError as error:
            if getattr(error, "status_code", None) == 429:
                raise RateLimited("Google is limiting requests from this connection") from error
            raise ProviderError(str(error)) from error
        finally:
            self._last_request = time.monotonic()


def _code(member) -> str:
    return member.name.removeprefix("_")


class DemoProvider:
    """Invented but repeatable flights between a few airports. Uses no network."""

    cache_key = None
    HUBS = "JFK LAX ORD LHR CDG AMS FRA MAD LIS IST DXB SIN HND ICN SYD KEF".split()
    AIRLINES = (("Speedwagon Air", "SW"), ("Zeppeli Airways", "ZP"), ("Crusader Lines", "CR"))

    def explore(self, origin: str, day: date) -> list[Fare]:
        fares = []
        for hub in self.HUBS:
            if flights := self.flights(origin, hub, day):
                best = min(flights, key=lambda f: f.price)
                fares.append(Fare(hub, best.price, best.arrives.date()))
        return fares

    def flights(self, origin: str, destination: str, day: date) -> list[Flight]:
        a, b = major_airports().get(origin), major_airports().get(destination)
        if not a or not b or a == b:
            return []
        km = _distance_km(a, b)
        rng = random.Random(f"{origin}{destination}{day}")
        flights = []
        for _ in range(rng.randint(0, 3)):
            airline, code = rng.choice(self.AIRLINES)
            departs = datetime(day.year, day.month, day.day, rng.randint(6, 22), rng.randrange(60))
            air_time = timedelta(minutes=round(40 + km / 14))
            clock_change = timedelta(hours=round(b.lon / 15) - round(a.lon / 15))
            flights.append(
                Flight(
                    float(round(35 + km * rng.uniform(0.04, 0.09))),
                    (
                        Segment(
                            airline,
                            f"{code} {rng.randint(100, 999)}",
                            origin,
                            destination,
                            departs,
                            departs + air_time + clock_change,
                        ),
                    ),
                )
            )
        return flights


def _distance_km(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(h))
