"""Command line: `dba` opens the web app and `dba search` prints routes."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import webbrowser
from datetime import date

from .cache import DEFAULT_MAX_AGE_HOURS, Cache, default_cache_path
from .models import Provider, Query, Route
from .providers import DemoProvider, FliProvider
from .search import find_routes
from .views import route_data


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    cache = None if args.demo or args.fresh else Cache(default_cache_path(), args.cache_hours)

    def make_provider(currency: str, allow_layovers: bool) -> Provider:
        return DemoProvider() if args.demo else FliProvider(currency, allow_layovers)

    if args.command == "search":
        return _search(args, make_provider, cache)
    return _serve(args, make_provider, cache)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dba", description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use made-up flights, with no network")
    parser.add_argument("--fresh", action="store_true", help="ignore saved prices")
    parser.add_argument(
        "--cache-hours",
        type=float,
        default=DEFAULT_MAX_AGE_HOURS,
        help="reuse prices up to this old (default: %(default)s)",
    )
    parser.add_argument("--port", type=int, default=8642, help="web app port")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    commands = parser.add_subparsers(dest="command")

    search = commands.add_parser("search", help="search from the terminal")
    search.add_argument("origin", type=str.upper)
    search.add_argument("destination", type=str.upper)
    search.add_argument("--start", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    search.add_argument("--end", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    search.add_argument("--budget", type=float, required=True)
    search.add_argument("--currency", type=str.upper, default="USD")
    search.add_argument("--stops", type=int, default=1, help="most places to stay on the way")
    search.add_argument("--min-nights", type=int, default=1)
    search.add_argument("--max-nights", type=int)
    search.add_argument("--exclude", type=_codes, default=frozenset(), metavar="AAA,BBB")
    search.add_argument(
        "--only", type=_codes, default=frozenset(), metavar="AAA,BBB", help="allowed stops"
    )
    search.add_argument("--layovers", action="store_true", help="allow flights with layovers")
    search.add_argument("--all-flights", action="store_true", help="list every flight combination")
    search.add_argument("--max-airports", type=int, default=8)
    search.add_argument("--max-lookups", type=int, default=300)
    search.add_argument("--max-results", type=int, default=100)
    search.add_argument("--json", action="store_true", help="print results as JSON")
    return parser


def _codes(text: str) -> frozenset[str]:
    return frozenset(code.strip().upper() for code in text.split(",") if code.strip())


def _search(args, make_provider, cache) -> int:
    try:
        query = Query(
            origin=args.origin,
            destination=args.destination,
            start=args.start,
            end=args.end,
            budget=args.budget,
            max_stops=args.stops,
            min_nights=args.min_nights,
            max_nights=args.max_nights,
            exclude=args.exclude,
            only=args.only,
            max_airports=args.max_airports,
            max_lookups=args.max_lookups,
            max_results=args.max_results,
            all_flights=args.all_flights,
        )
        if query.start < date.today():
            raise ValueError("The start date is in the past")
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    def emit(kind: str, value) -> None:
        if kind == "progress":
            print(f"[{value['lookups']}/{value['limit']}] {value['message']}", file=sys.stderr)
        elif kind == "warning":
            print(f"warning: {value}", file=sys.stderr)

    provider = make_provider(args.currency, args.layovers)
    routes, summary = find_routes(query, provider, emit, cache)
    if args.json:
        data = [route_data(route, args.currency) for route in routes]
        print(json.dumps({"routes": data, "summary": vars(summary)}, indent=2))
        return 0
    for route in routes:
        print(_describe(route, args.currency))
    print(f"{summary.routes} routes found with {summary.lookups} price lookups.")
    for note in summary.notes:
        print(f"Incomplete: {note}.")
    return 0


def _describe(route: Route, currency: str) -> str:
    lines = [f"{currency} {route.cost:,.2f}"]
    for leg in route.legs:
        if leg.flight:
            numbers = ", ".join(s.number for s in leg.flight.segments)
            times = f"{leg.flight.departs:%a %d %b %H:%M} → {leg.flight.arrives:%a %d %b %H:%M}"
        else:
            numbers, times = "estimate, check the times", f"{leg.departs:%a %d %b}"
        lines.append(f"  {leg.origin} → {leg.destination}  {times}  {leg.price:,.2f}  {numbers}")
    return "\n".join(lines) + "\n"


def _serve(args, make_provider, cache) -> int:
    import uvicorn

    from .web import create_app

    url = f"http://localhost:{args.port}"
    print(f"Dijkstra's Bizarre Adventure is running at {url} (press Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    app = create_app(make_provider, cache, demo=args.demo)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
