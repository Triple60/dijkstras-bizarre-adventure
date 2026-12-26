"""Large commercial airports, from OurAirports (public domain)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str
    lat: float
    lon: float


@cache
def major_airports() -> dict[str, Airport]:
    text = files(__package__).joinpath("data/airports.csv").read_text(encoding="utf-8")
    return {
        row["iata"]: Airport(
            row["iata"],
            row["name"],
            row["city"],
            row["country"],
            float(row["lat"]),
            float(row["lon"]),
        )
        for row in csv.DictReader(text.splitlines())
    }
