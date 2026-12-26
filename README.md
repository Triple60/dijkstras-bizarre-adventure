# Dijkstra's Bizarre Adventure

Give it a start and end airport, dates, a budget and how many places you'd like to stay on the
way. It finds the routes that fit, cheapest first, using live Google Flights prices. It runs on
your own computer.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
uv run dba
```

This opens the app at http://localhost:8642. To try it with made-up flights and no network:

```bash
uv run dba --demo
```

You can also search from the terminal. `uv run dba search --help` lists every option.

```bash
uv run dba search JFK LHR --start 2027-05-01 --end 2027-05-10 --budget 800 --stops 1 --exclude CDG,FRA
```

## What to expect

- **Stops are stays.** Each lasts at least one night, counted in local dates. Flights are nonstop
  unless you allow layovers. Excluded airports are never used, even for a layover, except that an
  estimated price (see below) can't be checked for layovers.
- **Searches take minutes.** Requests are at least a second apart. Prices are saved for 6 hours, so
  changing the budget or exclusions and searching again is much faster. Use `--fresh` to ignore
  saved prices.
- **Results may be incomplete.** Google's "anywhere" search lists popular destinations, not every
  route. There are also limits on lookups, stopover airports and results, which you can raise. The
  app tells you when a limit or a failed lookup may have hidden routes. If you name the airports
  under "Only stop at", each one is checked directly, which misses fewer routes.
- **Prices are for one adult, one way, per flight.** Check them on Google Flights before booking.
  An "estimated" price is the cheapest fare Google listed for that day; the exact flight and times
  could not be looked up.

## How it works

Each node is "at this airport, having arrived on this flight". Each edge is a later flight out. The
app repeatedly takes the cheapest unfinished path and extends it, which is Dijkstra's algorithm.
Unlike the textbook version it doesn't discard dearer paths to the same airport, because the goal is
every path within budget, not only the cheapest.

Prices are downloaded only when the search reaches an airport. Quick "cheapest that day" fares come
first, and they are swapped for exact flights once a complete route is next in line.

| File | Purpose |
|---|---|
| `search.py` | The search |
| `providers.py` | Google Flights (through Fli) and the demo data |
| `cache.py` | Saved prices |
| `web.py`, `static/` | The web app |
| `cli.py` | The command line |

To use another price source, write a class with the `explore` and `flights` methods described in
`models.py`.

## About Fli

[Fli](https://github.com/punitarani/fli) is an unofficial library that reverse engineers Google
Flights. It can break or be blocked at any time, and Google's terms restrict this kind of access. Keep
it to light personal use. The version is pinned; to upgrade, change it in `pyproject.toml`.

## Development

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run ruff format --check .
```

Airport data is from [OurAirports](https://ourairports.com/data/) (public domain).
