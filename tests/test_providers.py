"""Checks the Fli adapter with Fli's own types but no network."""

from datetime import date, datetime, timedelta

import pytest
from fli.models import Airline, Airport, ExploreDestination, ExploreResult, FlightLeg, FlightResult
from fli.search import SearchHTTPError, SearchRejectedError

from dijkstra_adventure.airports import major_airports
from dijkstra_adventure.models import Fare, ProviderError, RateLimited
from dijkstra_adventure.providers import FliProvider

DAY = date.today() + timedelta(days=30)


@pytest.fixture
def provider():
    return FliProvider(seconds_between=0)


def fli_flight(*airports, price=120.0, currency="USD"):
    leaves = datetime(DAY.year, DAY.month, DAY.day, 20)
    legs = [
        FlightLeg(
            airline=Airline.BA,
            flight_number="178",
            departure_airport=Airport[a],
            arrival_airport=Airport[b],
            departure_datetime=leaves,
            arrival_datetime=leaves + timedelta(hours=12),
            duration=420,
        )
        for a, b in zip(airports, airports[1:], strict=False)
    ]
    return FlightResult(
        legs=legs, price=price, currency=currency, duration=420, stops=len(legs) - 1
    )


def returning(value):
    return lambda filters, currency: value


def test_flights(provider):
    results = [
        fli_flight("JFK", "LHR"),
        fli_flight("JFK", "LHR", price=None),
        fli_flight("JFK", "LGW"),
        fli_flight("JFK", "DUB", "LHR"),
    ]
    provider._flights.search = returning(results)
    [flight] = provider.flights("JFK", "LHR", DAY)
    assert flight.price == 120
    assert flight.segments[0].number == "BA 178"
    assert flight.arrives.date() == DAY + timedelta(days=1)


def test_no_flights_is_not_an_error(provider):
    provider._flights.search = returning(None)
    assert provider.flights("JFK", "LHR", DAY) == []


def test_layovers_are_kept_when_allowed():
    provider = FliProvider(allow_layovers=True, seconds_between=0)
    provider._flights.search = returning([fli_flight("JFK", "DUB", "LHR")])
    assert provider.flights("JFK", "LHR", DAY)[0].airports == {"JFK", "DUB", "LHR"}


def test_explore(provider):
    def place(**fields):
        return ExploreDestination(mid="/m/1", name="Somewhere", currency="USD", **fields)

    provider._explore.search = returning(
        ExploreResult(
            destinations=[
                place(destination_airport="CDG", price=99, arrival_date=str(DAY)),
                place(destination_airport="MAD", price=99, stops=1),
                place(destination_airport="FRA"),
                place(price=50),
            ]
        )
    )
    assert provider.explore("JFK", DAY) == [Fare("CDG", 99, DAY)]


def test_refusals_wrong_currency_and_bad_input_are_reported(provider):
    def refuse(filters, currency):
        raise SearchRejectedError(13)

    provider._explore.search = refuse
    with pytest.raises(ProviderError):
        provider.explore("JFK", DAY)
    provider._flights.search = returning([fli_flight("JFK", "LHR", currency="EUR")])
    with pytest.raises(ProviderError, match="EUR"):
        provider.flights("JFK", "LHR", DAY)
    with pytest.raises(ProviderError, match="ZZZ"):
        provider.flights("ZZZ", "LHR", DAY)
    with pytest.raises(ProviderError):
        provider.flights("JFK", "LHR", date(2020, 1, 1))


def test_rate_limit_is_recognised(provider):
    def limit(filters, currency):
        raise SearchHTTPError("too many", status_code=429)

    provider._flights.search = limit
    with pytest.raises(RateLimited):
        provider.flights("JFK", "LHR", DAY)


def test_every_listed_airport_is_known_to_fli():
    assert set(major_airports()) <= {name.removeprefix("_") for name in Airport.__members__}
