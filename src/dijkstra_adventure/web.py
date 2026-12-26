"""The local web app. It only listens on this computer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import date
from importlib.resources import files
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .airports import major_airports
from .cache import Cache
from .models import Provider, Query
from .search import find_routes
from .views import route_data

logger = logging.getLogger(__name__)

ProviderFactory = Callable[[str, bool], Provider]


class SearchRequest(BaseModel):
    origin: str
    destination: str
    start: date
    end: date
    budget: float
    currency: str = Field("USD", pattern="^[A-Z]{3}$")
    max_stops: int = 1
    min_nights: int = 1
    max_nights: int | None = None
    exclude: list[str] = []
    only: list[str] = []
    allow_layovers: bool = False
    all_flights: bool = False
    max_airports: int = 8
    max_lookups: int = 300
    max_results: int = 100

    def query(self) -> Query:
        fields = self.model_dump(exclude={"currency", "allow_layovers"})
        fields["exclude"] = frozenset(self.exclude)
        fields["only"] = frozenset(self.only)
        return Query(**fields)


class Job:
    """One search running in the background. The page polls its events."""

    def __init__(self) -> None:
        self.id = uuid4().hex
        self.events: list[dict] = []
        self.done = False
        self.stop = threading.Event()

    def run(self, query: Query, provider: Provider, cache: Cache | None, currency: str) -> None:
        def emit(kind: str, value) -> None:
            if kind == "route":
                value = route_data(value, currency)
            self.events.append({"kind": kind, "value": value})

        try:
            _, summary = find_routes(query, provider, emit, cache, self.stop.is_set)
            emit("done", vars(summary))
        except Exception:
            logger.exception("Search failed")
            emit("error", "The search crashed. The terminal running the app has the details.")
        finally:
            self.done = True


def create_app(make_provider: ProviderFactory, cache: Cache | None, demo: bool = False) -> FastAPI:
    app = FastAPI(title="Dijkstra's Bizarre Adventure", docs_url=None, redoc_url=None)
    # Stops other websites from reaching the app by pointing their own domain at localhost.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    lock = threading.Lock()
    current: Job | None = None

    def get_job(job_id: str) -> Job:
        if current is None or current.id != job_id:
            raise HTTPException(404, "That search is no longer available")
        return current

    @app.get("/api/config")
    def config() -> dict:
        airports = [
            {"code": a.iata, "label": f"{a.city or a.name} – {a.name}"}
            for a in major_airports().values()
        ]
        return {"demo": demo, "airports": airports}

    @app.post("/api/searches")
    def start(request: SearchRequest) -> dict:
        nonlocal current
        try:
            query = request.query()
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if query.start < date.today():
            raise HTTPException(422, "The start date is in the past")
        with lock:
            # One at a time, so the pause between requests to Google is respected.
            if current and not current.done:
                raise HTTPException(409, "Another search is still running. Stop it first.")
            job = Job()
            provider = make_provider(request.currency, request.allow_layovers)
            current = job
        threading.Thread(
            target=job.run, args=(query, provider, cache, request.currency), daemon=True
        ).start()
        return {"id": job.id}

    @app.get("/api/searches/{job_id}")
    def events(job_id: str, after: int = 0) -> dict:
        job = get_job(job_id)
        done = job.done  # read first, so no event can slip in after the last poll
        return {"events": job.events[max(after, 0) :], "done": done}

    @app.delete("/api/searches/{job_id}")
    def stop(job_id: str) -> dict:
        get_job(job_id).stop.set()
        return {"stopping": True}

    static = files(__package__).joinpath("static")
    app.mount("/", StaticFiles(directory=str(static), html=True))
    return app
