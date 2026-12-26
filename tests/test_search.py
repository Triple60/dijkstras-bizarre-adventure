"""The search is checked against a brute-force version that shares none of its code."""

import random
from datetime import date, datetime, timedelta

import pytest

from dijkstra_adventure.cache import Cache
from dijkstra_adventure.models import Fare, Flight, ProviderError, Query, RateLimited, Segment
from dijkstra_adventure.search import MAX_CONSECUTIVE_FAILURES, find_routes

START = date(2030, 5, 1)
AIRPORTS = ["JFK", "LHR", "CDG", "LAX", "HND"]


def flight(origin, destination, day, price, lands_after=0, via=None):
    leaves = datetime(day.year, day.month, day.day, 9)
    lands = leaves + timedelta(days=lands_after, hours=3)
    points = [origin, *([via] if via else []), destination]
    return Flight(
        float(price),
        tuple(
            Segment("Air", "A1", a, b, leaves, lands)
            for a, b in zip(points, points[1:], strict=False)
        ),
    )


class World:
    cache_key = None

    def __init__(self, table):
        self.table = table
        self.calls = 0

    def flights(self, origin, destination, day):
        self.calls += 1
        return self.table.get((origin, destination, day), [])

    def explore(self, origin, day):
        self.calls += 1
        fares = []
        for (a, b, d), options in self.table.items():
            if (a, d) == (origin, day) and options:
                best = min(options, key=lambda f: f.price)
                fares.append(Fare(b, best.price, best.arrives.date()))
        return fares


def random_world(seed, days=6):
    rng = random.Random(seed)
    table = {}
    for a in AIRPORTS:
        for b in AIRPORTS:
            for n in range(days):
                day = START + timedelta(days=n)
                # Only flights over the date line can land the day before they leave.
                landings = [-1, 0, 1] if (a, b) == ("HND", "LAX") else [0, 0, 1, 2]
                if a != b and rng.random() < 0.5:
                    table[a, b, day] = [
                        flight(a, b, day, rng.randint(20, 300), rng.choice(landings))
                        for _ in range(rng.randint(1, 2))
                    ]
    return World(table)


def brute_force(world, q):
    found = []

    def walk(at, path):
        if path and at == q.destination:
            found.append(path)
            return
        if len(path) > q.max_stops:
            return
        for (a, b, day), options in world.table.items():
            if a != at or b in q.exclude or not q.start <= day <= q.end:
                continue
            if b != q.destination and b in {q.origin, *(f.segments[-1].destination for f in path)}:
                continue
            for f in options:
                if path:
                    nights = (day - path[-1].arrives.date()).days
                    if nights < q.min_nights or (q.max_nights and nights > q.max_nights):
                        continue
                walk(b, [*path, f])

    walk(q.origin, [])
    return [
        p for p in found if sum(f.price for f in p) <= q.budget and p[-1].arrives.date() <= q.end
    ]


def describe(flights):
    return repr([(f.segments, f.price) for f in flights])


def make_query(**changes):
    base = dict(
        origin="JFK",
        destination="LHR",
        start=START,
        end=START + timedelta(days=5),
        budget=500,
        max_stops=2,
        max_lookups=10**6,
        max_results=10**6,
    )
    return Query(**(base | changes))


VARIANTS = [
    {},
    {"min_nights": 2},
    {"max_nights": 1},
    {"exclude": frozenset({"CDG"})},
    {"destination": "JFK"},
    {"max_stops": 3, "budget": 350},
]


@pytest.mark.parametrize("changes", VARIANTS, ids=str)
@pytest.mark.parametrize("seed", range(12))
def test_matches_brute_force(seed, changes):
    world = random_world(seed)
    query = make_query(all_flights=True, **changes)
    routes, summary = find_routes(query, world)
    expected = brute_force(world, query)
    assert sorted(describe(leg.flight for leg in r.legs) for r in routes) == sorted(
        map(describe, expected)
    )
    assert summary.notes == []


@pytest.mark.parametrize("seed", range(12))
def test_default_mode_keeps_cheapest_for_each_set_of_airports_and_dates(seed):
    world = random_world(seed)
    query = make_query()
    routes, _ = find_routes(query, world)
    expected = {}
    for path in brute_force(world, query):
        key = tuple((f.segments[0].origin, f.departs.date()) for f in path)
        cost = sum(f.price for f in path)
        expected[key] = min(cost, expected.get(key, cost))
    assert {tuple((x.origin, x.departs) for x in r.legs): r.cost for r in routes} == expected
    assert len(routes) == len(expected)


def test_routes_are_emitted_cheapest_first():
    costs = []
    find_routes(
        make_query(), random_world(1), lambda k, v: costs.append(v.cost) if k == "route" else None
    )
    assert len(costs) > 5
    assert costs == sorted(costs)


def test_named_stops_find_routes_that_explore_misses():
    world = random_world(3)
    world.explore = lambda origin, day: []
    query = make_query(only=frozenset({"CDG", "LAX"}))
    routes, _ = find_routes(query, world)
    stops = {leg.destination for r in routes for leg in r.legs[:-1]}
    assert stops == {"CDG", "LAX"}


def test_excluded_airport_is_rejected_as_a_layover():
    table = {("JFK", "LHR", START): [flight("JFK", "LHR", START, 50, via="CDG")]}
    assert find_routes(make_query(), World(table))[0]
    assert not find_routes(make_query(exclude=frozenset({"CDG"})), World(table))[0]


def test_lookup_limit_is_respected_and_reported():
    world = random_world(2)
    _, summary = find_routes(make_query(max_lookups=5), world)
    assert world.calls == summary.lookups == 5
    assert "limit of 5" in summary.notes[0]


def test_unavailable_exact_price_becomes_an_estimate():
    world = random_world(2)
    real = world.flights

    def flaky(origin, destination, day):
        if destination != "LHR":
            raise ProviderError("refused")
        return real(origin, destination, day)

    world.flights = flaky
    routes, summary = find_routes(make_query(max_stops=1), world)
    legs = [leg for r in routes for leg in r.legs[:-1]]
    assert legs and all(leg.estimated for leg in legs)
    assert summary.failed


def test_gives_up_after_repeated_failures():
    world = random_world(2)
    calls = []

    def refuse(*args):
        calls.append(args)
        raise ProviderError("refused")

    world.explore = world.flights = refuse
    routes, summary = find_routes(make_query(), world)
    assert not routes
    assert len(calls) <= 2 * MAX_CONSECUTIVE_FAILURES
    assert any("failures in a row" in note for note in summary.notes)


def test_quick_fares_are_enough_when_exact_lookups_are_down():
    world = random_world(2)
    calls = []

    def refuse(*args):
        calls.append(args)
        raise ProviderError("refused")

    world.flights = refuse
    routes, _ = find_routes(make_query(max_stops=1), world)
    assert {len(r.legs) for r in routes} == {1, 2}
    assert all(leg.estimated for r in routes for leg in r.legs)
    assert len(calls) == MAX_CONSECUTIVE_FAILURES


def test_backs_off_at_once_when_rate_limited():
    world = random_world(2)
    calls = []

    def refuse(*args):
        calls.append(args)
        raise RateLimited("slow down")

    world.flights = refuse
    routes, summary = find_routes(make_query(max_stops=1), world)
    assert len(calls) == 1
    assert routes and "limiting requests" in summary.notes[0]


def test_can_be_stopped():
    _, summary = find_routes(make_query(), random_world(2), cancelled=lambda: True)
    assert summary.notes == ["The search was stopped early"]


def test_cache_gives_same_routes_without_lookups():
    world = random_world(4)
    world.cache_key = "test"
    cache = Cache(":memory:")
    first, _ = find_routes(make_query(), world, cache=cache)
    second, summary = find_routes(make_query(), world, cache=cache)
    assert first and first == second
    assert summary.lookups == 0


def test_expired_cache_is_ignored():
    cache = Cache(":memory:", max_age_hours=-1)
    cache.put("k", "explore", [])
    assert cache.get("k", "explore") is None


@pytest.mark.parametrize(
    "changes",
    [
        {"origin": "jfk"},
        {"end": START - timedelta(days=1)},
        {"budget": 0},
        {"budget": float("nan")},
        {"min_nights": 0},
        {"min_nights": 3, "max_nights": 2},
        {"max_stops": 5},
        {"destination": "JFK", "max_stops": 0},
        {"exclude": frozenset({"LHR"})},
    ],
    ids=str,
)
def test_bad_queries_are_rejected(changes):
    with pytest.raises(ValueError):
        make_query(**changes)
