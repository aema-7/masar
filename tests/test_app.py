import asyncio
import json
import random

import httpx
import pytest

from masar import config
from masar.compare import compare
from masar.dispatch import Start, Task, best_insertion, price
from masar.engine import Engine, Problem
from masar.routing import Network, decode_polyline, metres, point_along, progress_along
from masar.store import Store


network = Network()


def make_engine(tmp_path):
    e = Engine(network, Store(tmp_path / "t.db"), demo=True)
    e.clock.time = 0.0
    e.clock.now = lambda: e.clock.time
    e.rng.seed(3)
    return e


def run(engine, seconds, step=1):
    for _ in range(int(seconds / step)):
        engine.clock.time += step
        engine.tick()


# map
def test_scale_matches_known_coordinates():
    # Metro stop to Sports Complex on the map should be a few hundred metres, not kilometres.
    assert 200 < metres(network.position["METRO"], network.position["A07"]) < 700


def test_every_trip_has_a_sensible_road_route():
    for a in network.stops:
        for b in network.stops:
            if a == b:
                continue
            direct = metres(network.position[a], network.position[b])
            assert direct * 0.99 <= network.dist[a, b] < direct * 2.5 + 400, (a, b)
            line = network.shape(a, b)
            assert line[0] == network.position[a] and line[-1] == network.position[b]


def test_position_and_progress_agree():
    line = network.shape("METRO", "C05")
    for f in (0, 0.25, 0.5, 0.9, 1):
        assert progress_along(line, point_along(line, f)) == pytest.approx(f, abs=0.02)


def test_google_polyline_example():
    # The worked example from Google's documentation of the format.
    assert decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@") == [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]


# dispatcher
def test_insertion_finds_the_true_best_plan():
    stops = network.data["services"]["men"]["stops"]
    rng = random.Random(5)
    for _ in range(40):
        a, b, c, d = rng.sample(stops, 4)
        start = Start(rng.choice(stops), 0, 0)
        tasks = [Task("1", True, a, 1, 0), Task("1", False, b, 1, 0)]
        p, q = Task("2", True, c, 1, 0), Task("2", False, d, 1, 0)
        extra, plan = best_insertion(start, tasks, p, q, network.seconds, 25)
        orders = [[tasks[0], tasks[1], p, q], [tasks[0], p, tasks[1], q], [tasks[0], p, q, tasks[1]],
                  [p, tasks[0], tasks[1], q], [p, tasks[0], q, tasks[1]], [p, q, tasks[0], tasks[1]]]
        best = min(price(start, o, network.seconds, 25) for o in orders)
        assert price(start, plan, network.seconds, 25) == pytest.approx(best)


def test_capacity_is_never_exceeded():
    start = Start("METRO", 0, 24)
    p, q = Task("x", True, "H10", 2, 0), Task("x", False, "B13", 2, 0)
    assert best_insertion(start, [], p, q, network.seconds, 25)[1] is None


def test_long_waits_are_penalised():
    start = Start("METRO", 0, 0)
    asked = -config.MAX_WAIT_SECONDS
    old = [Task("x", True, "H10", 1, asked), Task("x", False, "B13", 1, asked)]
    new = [Task("x", True, "H10", 1, 0), Task("x", False, "B13", 1, 0)]
    assert price(start, old, network.seconds, 25) > price(start, new, network.seconds, 25)


# live system
def test_every_rider_is_delivered_in_order(tmp_path):
    engine = make_engine(tmp_path)
    seen = []
    original = engine.on_event
    engine.on_event = lambda bus, task, when: (seen.append((task.rid, task.pickup, when, bus.load())), original(bus, task, when))
    trips = []
    stops = engine.services["men"]["stops"]
    for _ in range(60):
        a, b = engine.rng.sample(stops, 2)
        trips.append(engine.request("men", a, b))
        run(engine, 10)
    run(engine, 3600)
    assert all(t.status == "done" for t in trips)
    for t in trips:
        assert t.requested <= t.picked < t.dropped
        assert t.dropped - t.picked >= engine.network.seconds(t.origin, t.target) - 1
    assert len([s for s in seen if s[1]]) == 60 and len([s for s in seen if not s[1]]) == 60
    assert max(s[3] for s in seen) <= 25
    assert all(not b.onboard and not b.tasks for b in engine.buses.values())


def test_estimate_matches_what_happens(tmp_path):
    engine = make_engine(tmp_path)
    q = engine.quote("women", "D06", "METRO")
    trip = engine.request("women", "D06", "METRO")
    run(engine, 1800)
    assert trip.picked - trip.requested == pytest.approx(q["wait"], abs=2)
    assert trip.dropped - trip.picked == pytest.approx(q["ride"], abs=2)


def test_quote_changes_nothing(tmp_path):
    engine = make_engine(tmp_path)
    before = [list(b.tasks) for b in engine.buses.values()]
    engine.quote("men", "METRO", "H07")
    assert before == [list(b.tasks) for b in engine.buses.values()]


def test_heavy_simulation_with_reviews(tmp_path):
    engine = make_engine(tmp_path)
    engine.rates = {"men": 300, "women": 900}
    run(engine, 3600)
    engine.rates = {"men": 0, "women": 0}
    run(engine, 3600)
    assert not engine.trips
    assert len(engine.finished["men"]) > 200
    assert all(not b.onboard and not b.tasks for b in engine.buses.values())


def test_cancel(tmp_path):
    engine = make_engine(tmp_path)
    trip = engine.request("men", "I06", "A07")
    engine.cancel(trip)
    assert trip.status == "cancelled" and not any(b.tasks for b in engine.buses.values())
    with pytest.raises(Problem):
        engine.cancel(trip)


def test_bad_requests(tmp_path):
    engine = make_engine(tmp_path)
    for args in [("men", "METRO", "METRO"), ("men", "D06", "METRO"), ("x", "METRO", "H07"), ("men", "METRO", "H07", 9)]:
        with pytest.raises(Problem):
            engine.request(*args)


def test_driver_shift(tmp_path):
    engine = make_engine(tmp_path)
    engine.set_fleet("men", 1)
    bus = next(b for b in engine.buses.values() if b.service == "men")
    engine.sign_in(bus.id, "METRO")
    with pytest.raises(Problem):
        engine.sign_in(bus.id)
    here, gone = engine.request("men", "H10", "B13"), engine.request("men", "H10", "B03", 2)
    engine.driver_depart(bus)
    # GPS halfway along the road halves the remaining time.
    path = engine.network.shape("METRO", "H10")
    engine.driver_position(bus, *point_along(path, 0.5))
    assert bus.leg.end - engine.now() == pytest.approx(engine.network.seconds("METRO", "H10") / 2, rel=0.05)
    engine.driver_position(bus, 25.0, 51.0)   # nonsense is ignored
    assert bus.leg.end - engine.now() < 200
    engine.driver_arrive(bus)
    assert engine.rider_view(here)["at_stop"]
    with pytest.raises(Problem):
        engine.driver_depart(bus)   # riders not checked in yet
    engine.driver_check_in(bus, here.id, True)
    engine.driver_check_in(bus, gone.id, False)
    assert gone.status == "no_show" and here.status == "onboard" and bus.load() == 1
    engine.driver_depart(bus)
    with pytest.raises(Problem):
        engine.sign_out(bus)
    engine.driver_arrive(bus)
    assert here.status == "done" and not bus.tasks
    engine.sign_out(bus)


def test_real_operation_needs_a_driver():
    e = Engine(network, None, demo=False)
    with pytest.raises(Problem):
        e.request("men", "METRO", "H07")
    e.sign_in("M1")
    assert e.request("men", "METRO", "H07").bus == "M1"


def test_waiting_riders_survive_a_restart(tmp_path):
    first = Engine(network, Store(tmp_path / "r.db"), demo=True)
    trip = first.request("men", "METRO", "H07")
    second = Engine(network, Store(tmp_path / "r.db"), demo=True)
    second.resume()
    assert second.trips[trip.id].secret == trip.secret and second.trips[trip.id].status == "assigned"


def test_comparison():
    r = compare(network, network.data["services"]["men"], 200, 15, 10)
    assert r["on_demand"]["total_min"] < r["fixed"]["total_min"]
    assert r["on_demand"]["km_per_hour"] > 20


# map services, with stand-in servers
def load(network, handler):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await network.load(client)
    asyncio.run(go())


def test_osrm(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "ROUTING", "osrm")
    n = Network()
    ids = list(n.stops)

    def handler(request):
        size = len(request.url.path.split("/")[-1].split(";"))
        assert size == len(ids) and "51." in request.url.path.split("/")[-1].split(",")[0]   # lon first
        d = [[n.campus_dist[a, b] * 1.1 for b in ids] for a in ids]
        d[0][1] = 9000   # a silly detour around the outside
        d[0][2] = None
        return httpx.Response(200, json={"code": "Ok", "distances": d, "durations": [[(x or 0) / 15 for x in r] for r in d]})
    load(n, handler)
    assert n.source == "osrm" and "2 of" in n.status
    assert n.dist[ids[0], ids[1]] == n.campus_dist[ids[0], ids[1]]
    assert n.dist[ids[1], ids[2]] == pytest.approx(n.campus_dist[ids[1], ids[2]] * 1.1)
    # A second start uses the saved copy and makes no call.
    again = Network()
    load(again, lambda r: pytest.fail("called the server"))
    assert again.source == "osrm"


def test_google(monkeypatch):
    for k, v in {"ROUTING": "auto", "GOOGLE_ROUTES_KEY": "secret-key", "GOOGLE_BROWSER_KEY": "b"}.items():
        monkeypatch.setattr(config, k, v)
    n = Network()
    ids = list(n.stops)

    def handler(request):
        assert request.headers["X-Goog-Api-Key"] == "secret-key" and "duration" in request.headers["X-Goog-FieldMask"]
        body = json.loads(request.content)
        assert len(body["origins"]) * len(body["destinations"]) <= 625
        out = []
        for i in range(len(ids)):
            for j in range(len(ids)):
                item = {"originIndex": i, "destinationIndex": j, "condition": "ROUTE_EXISTS",
                        "distanceMeters": round(n.campus_dist[ids[i], ids[j]]), "duration": "300s"}
                out.append({k: v for k, v in item.items() if v != 0})
        return httpx.Response(200, json=out)
    load(n, handler)
    assert n.source == "google" and n.time[ids[0], ids[1]] == 300


def test_map_failure_falls_back_and_hides_the_key(monkeypatch):
    for k, v in {"ROUTING": "google", "GOOGLE_ROUTES_KEY": "secret-key", "GOOGLE_BROWSER_KEY": "b"}.items():
        monkeypatch.setattr(config, k, v)
    n = Network()
    load(n, lambda r: httpx.Response(403, json={}))
    assert n.source == "campus" and "Google Maps did not answer" in n.status and "secret-key" not in n.status


# web API
def test_web(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from masar import main
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "ROUTING", "campus")
    monkeypatch.setenv("DRIVER_PIN", "1111")
    monkeypatch.setenv("CONTROL_PIN", "2222")
    with TestClient(main.app) as web:
        for path in ("/", "/driver", "/control", "/static/common.js", "/api/config"):
            assert web.get(path).status_code == 200
        body = {"service": "men", "origin": "METRO", "target": "H07"}
        assert web.post("/api/quote", json=body).json()["ride"] > 0
        trip = web.post("/api/trips", json=body).json()
        assert "secret" not in web.get(f"/api/trips/{trip['id']}", headers={"X-Secret": trip["secret"]}).json()
        assert web.get(f"/api/trips/{trip['id']}", headers={"X-Secret": "guess"}).status_code == 404
        assert web.post("/api/trips", json={**body, "target": "METRO"}).status_code == 400
        assert web.get("/api/control").status_code == 401
        assert web.get("/api/driver").status_code == 401
        t = web.post("/api/control/sign-in", json={"pin": "2222"}).json()["token"]
        h = {"X-Token": t}
        assert web.get("/api/control", headers=h).json()["services"]["men"]["waiting"] >= 0
        assert web.post("/api/control/settings", headers=h, json={"speed": 10}).json()["speed"] == 10
        d = web.post("/api/driver/sign-in", json={"pin": "1111", "bus": "m3"}).json()
        assert web.post("/api/control/settings", headers=h, json={"speed": 10}).status_code == 400
        assert web.get("/api/driver", headers={"X-Bus": "M3", "X-Token": d["token"]}).status_code == 200
        codes = [web.post("/api/driver/sign-in", json={"pin": "0", "bus": "M4"}).status_code for _ in range(12)]
        assert codes[0] == 401 and codes[-1] == 429
