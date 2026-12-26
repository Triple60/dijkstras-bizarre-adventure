"""Data types shared by the search engine, the price providers and the interfaces."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class Segment:
    """One takeoff and landing. Times are local to each airport."""

    airline: str
    number: str
    origin: str
    destination: str
    departs: datetime
    arrives: datetime


@dataclass(frozen=True)
class Flight:
    """A bookable one-way fare. It has several segments if it includes layovers."""

    price: float
    segments: tuple[Segment, ...]

    @property
    def departs(self) -> datetime:
        return self.segments[0].departs

    @property
    def arrives(self) -> datetime:
        return self.segments[-1].arrives

    @property
    def airports(self) -> set[str]:
        return {code for s in self.segments for code in (s.origin, s.destination)}


@dataclass(frozen=True)
class Fare:
    """The cheapest price found for a route on a day, without flight times."""

    destination: str
    price: float
    arrives: date


class ProviderError(Exception):
    """A lookup failed. This is not the same as finding no flights."""


class RateLimited(ProviderError):
    """The source asked us to slow down, so this kind of lookup should stop."""


class Provider(Protocol):
    #: Identifies the source and its settings; used to keep cached results apart.
    cache_key: str | None

    def explore(self, origin: str, day: date) -> list[Fare]:
        """Cheapest fares from one airport to anywhere."""

    def flights(self, origin: str, destination: str, day: date) -> list[Flight]:
        """Every known flight on one route and day."""


@dataclass(frozen=True)
class Query:
    origin: str
    destination: str
    start: date
    end: date
    budget: float
    max_stops: int = 1
    min_nights: int = 1
    max_nights: int | None = None
    exclude: frozenset[str] = frozenset()
    #: If set, only these airports may be stops.
    only: frozenset[str] = frozenset()
    #: Without `only`, how many different stopover airports to search onward from.
    max_airports: int = 8
    max_lookups: int = 300
    max_results: int = 100
    #: Return every flight combination, not just the cheapest for each set of airports and dates.
    all_flights: bool = False

    def __post_init__(self) -> None:
        problems = []
        for code in {self.origin, self.destination, *self.exclude, *self.only}:
            if len(code) != 3 or not code.isalnum() or code != code.upper():
                problems.append(f"{code!r} is not a 3-letter airport code")
        if self.end < self.start:
            problems.append("The end date is before the start date")
        if not self.budget > 0:
            problems.append("The budget must be more than 0")
        if not 0 <= self.max_stops <= 4:
            problems.append("The number of stops must be between 0 and 4")
        if self.min_nights < 1:
            problems.append("The minimum stay must be at least 1 night")
        if self.max_nights is not None and self.max_nights < self.min_nights:
            problems.append("The maximum stay is shorter than the minimum stay")
        if self.origin == self.destination and self.max_stops == 0:
            problems.append("A trip that starts and ends at one airport needs at least 1 stop")
        if {self.origin, self.destination} & self.exclude:
            problems.append("The start or end airport is on the exclude list")
        if min(self.max_airports, self.max_lookups, self.max_results) < 1:
            problems.append("Search limits must be at least 1")
        if problems:
            raise ValueError("; ".join(problems))


@dataclass(frozen=True)
class Leg:
    """An edge in the search graph. `flight` is None while only a quick fare is known."""

    origin: str
    destination: str
    departs: date
    arrives: date
    price: float
    flight: Flight | None = None
    #: The exact flight could not be looked up, so the quick fare is final.
    estimated: bool = False


@dataclass(frozen=True)
class Route:
    legs: tuple[Leg, ...]

    @property
    def cost(self) -> float:
        return round(sum(leg.price for leg in self.legs), 2)


@dataclass
class Summary:
    routes: int = 0
    lookups: int = 0
    failed: int = 0
    #: Why the results may not include every route. Empty means nothing was cut short.
    notes: list[str] = field(default_factory=list)
