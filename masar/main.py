import asyncio
import logging
import secrets
import time
from collections import defaultdict, deque

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config
from .compare import compare
from .engine import Engine, Problem
from .routing import Network
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("masar")
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC = config.ROOT / "static"


class State:
    engine: Engine
    driver_pin = control_pin = ""
    control_tokens: set = set()


async def run_clock(engine):
    while True:
        try:
            engine.tick()
        except Exception:
            log.exception("Tick failed; carrying on")
        await asyncio.sleep(0.25)


class Running:
    # the server calls __aenter__ when it starts and __aexit__ when it stops
    def __init__(self, app):
        self.client = None
        self.jobs = []

    async def __aenter__(self):
        network = Network()
        State.driver_pin, State.control_pin = config.pins()
        self.client = httpx.AsyncClient(timeout=15, headers={"User-Agent": "Masar campus shuttle prototype"})
        await network.load(self.client)
        State.engine = Engine(network, Store())
        State.engine.resume()
        self.jobs = [asyncio.create_task(run_clock(State.engine)),
                     asyncio.create_task(network.background(self.client))]
        print(f"\n  {network.status}\n  Driver PIN: {State.driver_pin}    Control PIN: {State.control_pin}\n", flush=True)

    async def __aexit__(self, *error):
        for job in self.jobs:
            job.cancel()
        await self.client.aclose()


# Every endpoint is async on purpose: the engine and SQLite are only ever touched
# from the event loop thread, so no locks are needed.
app = FastAPI(title="Masar", lifespan=Running)


async def show_problem(_, error):
    return JSONResponse({"detail": str(error)}, 400)


# limits
recent_calls = defaultdict(deque)


def limit(request, name, count, seconds):
    calls, now = recent_calls[name, request.client.host], time.monotonic()
    while calls and now - calls[0] > seconds:
        calls.popleft()
    if len(calls) >= count:
        raise HTTPException(429, "Too many tries. Wait a minute and try again.")
    calls.append(now)


def check_pin(request, given, expected):
    limit(request, "pin", 8, 60)
    if not secrets.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "That PIN is not right.")


# public
async def get_config():
    e = State.engine
    google = e.network.source == "google"
    roads = []
    for road in e.network.data["roads"]:
        line = []
        for node in road:
            if node in e.network.position:
                line.append(e.network.position[node])
            else:
                line.append(e.network.data["road_nodes"][node])
        roads.append(line)
    services = {}
    for name, s in e.services.items():
        services[name] = {"label": s["label"], "stops": s["stops"], "lines": len(s["fixed_lines"])}
    buses = []
    for b in e.buses.values():
        buses.append({"id": b.id, "service": b.service, "taken": b.id in e.drivers})
    return {"campus": e.network.data["campus"], "stops": e.network.stops, "demo": e.demo,
            "roads": roads, "services": services, "buses": buses,
            "map": e.network.source, "google_key": config.GOOGLE_BROWSER_KEY if google else None}


class TripIn(BaseModel):
    service: str
    origin: str
    target: str
    party: int = Field(1, ge=1, le=6)


async def quote(body: TripIn, request: Request):
    limit(request, "quote", 120, 60)
    return State.engine.quote(body.service, body.origin, body.target, body.party)


async def create_trip(body: TripIn, request: Request):
    limit(request, "trip", 30, 60)
    trip = State.engine.request(body.service, body.origin, body.target, body.party)
    return {**State.engine.rider_view(trip), "secret": trip.secret}


async def my_trip(trip_id: str, x_secret: str = Header("")):
    trip = State.engine.trips.get(trip_id)
    if not trip or not secrets.compare_digest(trip.secret.encode(), x_secret.encode()):
        raise HTTPException(404, "This trip is no longer available.")
    return trip


async def get_trip(trip=Depends(my_trip)):
    return State.engine.rider_view(trip)


async def cancel_trip(trip=Depends(my_trip)):
    State.engine.cancel(trip)
    return State.engine.rider_view(trip)


# driver
class SignIn(BaseModel):
    pin: str
    bus: str = ""
    stop: str = ""   # where the bus is parked now


class Spot(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class CheckIn(BaseModel):
    aboard: bool


async def my_bus(x_bus: str = Header(""), x_token: str = Header("")):
    driver = State.engine.drivers.get(x_bus)
    if not driver or not secrets.compare_digest(driver["token"].encode(), x_token.encode()):
        raise HTTPException(401, "Your shift has ended. Sign in again.")
    return State.engine.buses[x_bus]


async def driver_sign_in(body: SignIn, request: Request):
    check_pin(request, body.pin, State.driver_pin)
    bus = body.bus.strip().upper()
    return {"bus": bus, "token": State.engine.sign_in(bus, body.stop)}


async def driver_state(bus=Depends(my_bus)):
    return State.engine.driver_view(bus)


async def driver_depart(bus=Depends(my_bus)):
    State.engine.driver_depart(bus)
    return State.engine.driver_view(bus)


async def driver_arrive(bus=Depends(my_bus)):
    State.engine.driver_arrive(bus)
    return State.engine.driver_view(bus)


async def driver_check_in(rid: str, body: CheckIn, bus=Depends(my_bus)):
    State.engine.driver_check_in(bus, rid, body.aboard)
    return State.engine.driver_view(bus)


async def driver_position(body: Spot, bus=Depends(my_bus)):
    State.engine.driver_position(bus, body.lat, body.lon)
    return {}


async def driver_sign_out(bus=Depends(my_bus)):
    State.engine.sign_out(bus)
    return {}


# control room
async def in_control(x_token: str = Header("")):
    if x_token not in State.control_tokens:
        raise HTTPException(401, "Sign in to the control room.")


class Settings(BaseModel):
    speed: float | None = Field(None, ge=1, le=30)
    rates: dict[str, int] | None = None
    buses: dict[str, int] | None = None


class CompareIn(BaseModel):
    service: str
    per_hour: int = Field(ge=20, le=1200)
    fixed_buses: int = Field(ge=1, le=80)
    demand_buses: int = Field(ge=1, le=80)
    rush: bool = False


async def control_sign_in(body: SignIn, request: Request):
    check_pin(request, body.pin, State.control_pin)
    token = secrets.token_urlsafe(24)
    State.control_tokens.add(token)
    return {"token": token}


async def control_state():
    return State.engine.control_view()


async def control_settings(body: Settings):
    e = State.engine
    if not e.demo and (body.speed or body.rates):
        raise Problem("Simulation is switched off (DEMO=0).")
    if body.speed is not None:
        if e.drivers and body.speed != 1:
            raise Problem("The clock stays at 1x while a driver is signed in.")
        e.clock.set_speed(body.speed)
    for service, rate in (body.rates or {}).items():
        if service in e.services:
            e.rates[service] = max(0, min(rate, 1500))
    for service, count in (body.buses or {}).items():
        if service in e.services:
            left = e.set_fleet(service, max(1, min(count, 60)))
            if left > count:
                raise Problem(f"{left} buses are still running. Busy buses are removed once they are empty; try again shortly.")
    return e.control_view()


async def bus_route(bus_id: str):
    e = State.engine
    bus = e.buses.get(bus_id)
    if not bus:
        raise HTTPException(404, "That bus has left the fleet.")
    return {"path": e.route(bus, [s["stop"] for s in e.plan(bus, e.now())])}


async def control_compare(body: CompareIn):
    e = State.engine
    if body.service not in e.services:
        raise Problem("Choose a service first.")
    lines = len(e.services[body.service]["fixed_lines"])
    if body.fixed_buses < lines:
        raise Problem(f"The fixed service has {lines} lines, so it needs at least {lines} buses.")
    # Runs in a thread so the live buses keep moving.
    return await asyncio.to_thread(compare, e.network, e.services[body.service], body.per_hour,
                                   body.fixed_buses, body.demand_buses, body.rush)


async def rider_page():
    return page("rider.html")


async def driver_page():
    return page("driver.html")


async def control_page():
    return page("control.html")


def page(name):
    return FileResponse(STATIC / name, headers={"Cache-Control": "no-cache"})


# all the urls
control_only = [Depends(in_control)]
app.add_exception_handler(Problem, show_problem)
app.add_api_route("/", rider_page, include_in_schema=False)
app.add_api_route("/driver", driver_page, include_in_schema=False)
app.add_api_route("/control", control_page, include_in_schema=False)
app.add_api_route("/api/config", get_config, methods=["GET"])
app.add_api_route("/api/quote", quote, methods=["POST"])
app.add_api_route("/api/trips", create_trip, methods=["POST"])
app.add_api_route("/api/trips/{trip_id}", get_trip, methods=["GET"])
app.add_api_route("/api/trips/{trip_id}", cancel_trip, methods=["DELETE"])
app.add_api_route("/api/driver/sign-in", driver_sign_in, methods=["POST"])
app.add_api_route("/api/driver", driver_state, methods=["GET"])
app.add_api_route("/api/driver/depart", driver_depart, methods=["POST"])
app.add_api_route("/api/driver/arrive", driver_arrive, methods=["POST"])
app.add_api_route("/api/driver/riders/{rid}", driver_check_in, methods=["POST"])
app.add_api_route("/api/driver/position", driver_position, methods=["POST"])
app.add_api_route("/api/driver/sign-out", driver_sign_out, methods=["POST"])
app.add_api_route("/api/control/sign-in", control_sign_in, methods=["POST"])
app.add_api_route("/api/control", control_state, methods=["GET"], dependencies=control_only)
app.add_api_route("/api/control/settings", control_settings, methods=["POST"], dependencies=control_only)
app.add_api_route("/api/control/buses/{bus_id}/route", bus_route, methods=["GET"], dependencies=control_only)
app.add_api_route("/api/control/compare", control_compare, methods=["POST"], dependencies=control_only)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
