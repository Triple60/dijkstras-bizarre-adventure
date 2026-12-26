"""Dijkstra's algorithm over a flight graph that is downloaded as it is explored.

A node is "standing in an airport having arrived on a particular flight", and an edge is a
flight out of that airport after the minimum stay. Taking the cheapest unfinished path off a
heap each time is Dijkstra's algorithm. Classic Dijkstra then marks the airport as done, which
leaves one cheapest path. We want every path within budget, so each path stays its own node.

Edges start as quick "cheapest that day" fares. Only when a whole route is the cheapest thing
on the heap are its quick fares swapped for real flights. If the real price is higher, the route
goes back on the heap at that price. Routes therefore come out cheapest first, and exact
lookups are not wasted on routes that never fit the budget.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable
from datetime import date, timedelta
from itertools import count

from .airports import major_airports
from .cache import Cache
from .models import (
    Fare,
    Flight,
    Leg,
    Provider,
    ProviderError,
    Query,
    RateLimited,
    Route,
    Summary,
)

#: Stop asking after this many failures in a row: the source is down or refusing us.
MAX_CONSECUTIVE_FAILURES = 5
#: Guards memory and time when a large budget allows an enormous number of paths.
MAX_PATHS = 1_000_000

Emit = Callable[[str, object], None]


class Cancelled(Exception):
    """The user stopped the search."""


class _Lookups:
    """Fetches prices once each, within the lookup limit, and records what went wrong."""

    def __init__(self, query, provider, cache, summary, emit, cancelled):
        self.query: Query = query
        self.provider: Provider = provider
        self.cache: Cache | None = cache if provider.cache_key else None
        self.summary: Summary = summary
        self.emit: Emit = emit
        self.cancelled: Callable[[], bool] = cancelled
        self.memo: dict[tuple, list | None] = {}
        # Counted per kind, because one can break while the other still works.
        self.failures_in_a_row = {"explore": 0, "flights": 0}
        self.closed: set[str] = set()

    def explore(self, origin: str, day: date) -> list[Fare] | None:
        return self._get("explore", origin, "", day)

    def flights(self, origin: str, destination: str, day: date) -> list[Flight] | None:
        return self._get("flights", origin, destination, day)

    def _get(self, kind: str, origin: str, destination: str, day: date) -> list | None:
        """Return the results, or None if they could not be fetched."""
        key = (kind, origin, destination, day)
        if key not in self.memo:
            if self.cancelled():
                raise Cancelled
            self.memo[key] = self._load(*key)
        return self.memo[key]

    def _load(self, kind, origin, destination, day) -> list | None:
        cache_key = f"{self.provider.cache_key}|{kind}|{origin}|{destination}|{day}"
        if self.cache and (hit := self.cache.get(cache_key, kind)) is not None:
            return hit
        if kind in self.closed:
            return None
        if self.summary.lookups >= self.query.max_lookups:
            self.closed = {"explore", "flights"}
            self.summary.notes.append(
                f"The limit of {self.query.max_lookups} price lookups was reached"
            )
            return None

        self.summary.lookups += 1
        self.emit(
            "progress",
            {
                "lookups": self.summary.lookups,
                "limit": self.query.max_lookups,
                "message": f"{origin} → {destination or 'anywhere'} on {day}",
            },
        )
        try:
            if kind == "explore":
                result = self.provider.explore(origin, day)
            else:
                result = self.provider.flights(origin, destination, day)
        except ProviderError as error:
            self.summary.failed += 1
            self.failures_in_a_row[kind] += 1
            self.emit("warning", f"{origin} → {destination or 'anywhere'} on {day}: {error}")
            limited = isinstance(error, RateLimited)
            if limited or self.failures_in_a_row[kind] >= MAX_CONSECUTIVE_FAILURES:
                self.closed.add(kind)
                name = "Exact flight" if kind == "flights" else "Quick fare"
                reason = (
                    "because the price source is limiting requests. Try again later"
                    if limited
                    else f"after {MAX_CONSECUTIVE_FAILURES} failures in a row"
                )
                self.summary.notes.append(f"{name} lookups stopped {reason}")
            return None
        self.failures_in_a_row[kind] = 0
        if self.cache:
            self.cache.put(cache_key, kind, result)
        return result


def find_routes(
    query: Query,
    provider: Provider,
    emit: Emit = lambda kind, value: None,
    cache: Cache | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> tuple[list[Route], Summary]:
    """Find routes within budget, cheapest first. Each is also sent to `emit` once found."""
    summary = Summary()
    routes: list[Route] = []
    try:
        _run(query, _Lookups(query, provider, cache, summary, emit, cancelled), routes, emit)
    except Cancelled:
        summary.notes.append("The search was stopped early")
    # Exact prices can undercut the quick fares they replace, so tidy up the final order.
    routes.sort(key=lambda route: route.cost)
    summary.routes = len(routes)
    if summary.failed:
        summary.notes.append(f"{summary.failed} price lookups failed")
    return routes, summary


def _run(query: Query, lookups: _Lookups, routes: list[Route], emit: Emit) -> None:
    notes = lookups.summary.notes
    order = count()  # breaks ties so the heap never compares paths
    heap: list[tuple[float, int, tuple[Leg, ...]]] = [(0.0, next(order), ())]
    searched_from: set[str] = set()
    seen: set[tuple] = set()
    airports_skipped = False
    pushed = 0

    def push(legs: tuple[Leg, ...]) -> None:
        nonlocal pushed
        cost = round(sum(leg.price for leg in legs), 2)
        if cost <= query.budget and _dates_fit(query, legs):
            pushed += 1
            heapq.heappush(heap, (cost, next(order), legs))

    for popped in count(1):
        if not heap:
            break
        if pushed > MAX_PATHS:
            notes.append("There were too many possible paths to check them all")
            break
        if popped % 1000 == 0 and lookups.cancelled():
            raise Cancelled

        _, _, legs = heapq.heappop(heap)
        at = legs[-1].destination if legs else query.origin

        if legs and at == query.destination:
            if not query.all_flights and _signature(legs) in seen:
                continue
            unresolved = next(
                (i for i, leg in enumerate(legs) if not leg.flight and not leg.estimated), None
            )
            if unresolved is None:
                seen.add(_signature(legs))
                route = Route(legs)
                routes.append(route)
                emit("route", route)
                if len(routes) >= query.max_results:
                    if heap:
                        notes.append(f"Only the first {query.max_results} routes are shown")
                    break
                continue
            quick = legs[unresolved]
            for leg in _exact_legs(query, lookups, quick.origin, quick.destination, quick.departs):
                push((*legs[:unresolved], leg, *legs[unresolved + 1 :]))
            continue

        if legs and not query.only and at not in searched_from:
            if len(searched_from) >= query.max_airports:
                airports_skipped = True
                continue
            searched_from.add(at)

        visited = {query.origin, query.destination, *(leg.destination for leg in legs)}
        for day in _departure_days(query, legs):
            if at != query.destination:
                for leg in _exact_legs(query, lookups, at, query.destination, day):
                    push((*legs, leg))
            if len(legs) < query.max_stops and _can_stop_after(query, day):
                for leg in _legs_to_stops(query, lookups, at, day, visited):
                    push((*legs, leg))

    if airports_skipped:
        notes.append(f"Only the {query.max_airports} cheapest stopover airports were searched")


def _signature(legs: tuple[Leg, ...]) -> tuple:
    return tuple((leg.origin, leg.destination, leg.departs) for leg in legs)


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _stay_window(query: Query, leg: Leg) -> tuple[date, date]:
    """First and last day you could leave the airport that `leg` flies to."""
    if leg.flight or leg.estimated:
        earliest = latest = leg.arrives
    else:
        # Another flight that day may land earlier or later than the cheapest one, so allow
        # for it here. The real arrival is checked once the exact flight is known.
        earliest = leg.departs - timedelta(days=_can_land_the_day_before(leg))
        latest = max(leg.arrives, leg.departs + timedelta(days=2))
    first = earliest + timedelta(days=query.min_nights)
    if query.max_nights is None:
        return first, query.end
    return first, min(query.end, latest + timedelta(days=query.max_nights))


def _can_land_the_day_before(leg: Leg) -> bool:
    """True for flights east over the date line, such as Tokyo to Los Angeles after midnight."""
    airports = major_airports()
    origin, destination = airports.get(leg.origin), airports.get(leg.destination)
    if leg.arrives < leg.departs:
        return True
    return bool(origin and destination and origin.lon > 90 and destination.lon < -60)


def _departure_days(query: Query, legs: tuple[Leg, ...]) -> list[date]:
    return _days(*(_stay_window(query, legs[-1]) if legs else (query.start, query.end)))


def _can_stop_after(query: Query, day: date) -> bool:
    # Flying east over the date line can land the day before departure.
    return day + timedelta(days=query.min_nights - 1) <= query.end


def _dates_fit(query: Query, legs: tuple[Leg, ...]) -> bool:
    if (legs[-1].flight or legs[-1].estimated) and legs[-1].arrives > query.end:
        return False
    for leg, following in zip(legs, legs[1:], strict=False):
        first, last = _stay_window(query, leg)
        if not first <= following.departs <= last:
            return False
    return True


def _exact_legs(
    query: Query, lookups: _Lookups, origin: str, destination: str, day: date
) -> list[Leg]:
    """Real flights on a route, or its quick fare marked as an estimate if they can't be fetched."""
    flights = lookups.flights(origin, destination, day)
    if flights is None:
        return [
            Leg(origin, destination, day, fare.arrives, fare.price, estimated=True)
            for fare in lookups.explore(origin, day) or ()
            if fare.destination == destination
        ]
    legs = [
        Leg(origin, destination, f.departs.date(), f.arrives.date(), f.price, f)
        for f in sorted(flights, key=lambda f: f.price)
        if f.departs.date() == day and not f.airports & query.exclude
    ]
    if query.all_flights:
        return legs
    # A dearer flight only helps if it lands on a different day, which changes the stay.
    cheapest: dict[date, Leg] = {}
    for leg in legs:
        cheapest.setdefault(leg.arrives, leg)
    return list(cheapest.values())


def _legs_to_stops(
    query: Query, lookups: _Lookups, origin: str, day: date, visited: set[str]
) -> list[Leg]:
    if query.only:
        # Quick fares leave routes out, so check airports the user named one by one.
        return [
            leg
            for stop in sorted(query.only - visited - query.exclude)
            for leg in _exact_legs(query, lookups, origin, stop, day)
        ]
    return [
        Leg(origin, fare.destination, day, fare.arrives, fare.price)
        for fare in lookups.explore(origin, day) or ()
        if fare.destination in major_airports()
        and fare.destination not in visited
        and fare.destination not in query.exclude
    ]
