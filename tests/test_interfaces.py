import json
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from dijkstra_adventure.cli import main
from dijkstra_adventure.providers import DemoProvider
from dijkstra_adventure.web import create_app

START = date.today() + timedelta(days=30)
END = START + timedelta(days=7)
TRIP = {
    "origin": "JFK",
    "destination": "LHR",
    "start": str(START),
    "end": str(END),
    "budget": 900,
}


@pytest.fixture
def client():
    app = create_app(lambda currency, layovers: DemoProvider(), None, demo=True)
    return TestClient(app, base_url="http://localhost")


def finish(client, job_id):
    for _ in range(200):
        body = client.get(f"/api/searches/{job_id}").json()
        if body["done"]:
            return body["events"]
        time.sleep(0.05)
    raise AssertionError("the search did not finish")


def test_web_search(client):
    events = finish(client, client.post("/api/searches", json=TRIP).json()["id"])
    routes = [e["value"] for e in events if e["kind"] == "route"]
    assert routes and all(r["cost"] <= 900 for r in routes)
    assert events[-1]["kind"] == "done"
    assert events[-1]["value"]["routes"] == len(routes)


def test_web_rejects_bad_trips(client):
    assert client.post("/api/searches", json=TRIP | {"budget": -1}).status_code == 422
    past = {"start": "2020-01-01"}
    assert client.post("/api/searches", json=TRIP | past).status_code == 422
    assert client.get("/api/searches/nope").status_code == 404


def test_web_refuses_other_hosts(client):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400
    assert "Bizarre" in client.get("/").text


def test_only_one_search_runs_at_a_time():
    class Slow(DemoProvider):
        def flights(self, *args):
            time.sleep(0.05)
            return super().flights(*args)

    client = TestClient(
        create_app(lambda currency, layovers: Slow(), None), base_url="http://localhost"
    )
    job = client.post("/api/searches", json=TRIP).json()["id"]
    assert client.post("/api/searches", json=TRIP).status_code == 409
    client.delete(f"/api/searches/{job}")
    assert "stopped early" in finish(client, job)[-1]["value"]["notes"][0]


def test_command_line(capsys):
    trip = ["jfk", "lhr", "--start", str(START), "--end", str(END), "--budget", "900"]
    assert main(["--demo", "search", *trip, "--exclude", "cdg,fra", "--json"]) == 0
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert routes
    assert not {"CDG", "FRA"} & {code for r in routes for code in r["airports"]}
    assert main(["--demo", "search", *trip]) == 0
    assert "JFK → LHR" in capsys.readouterr().out
    assert main(["--demo", "search", *trip, "--stops", "9"]) == 2
