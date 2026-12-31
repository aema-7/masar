# live system
import random
import secrets
import time
from collections import deque

from . import config
from .compare import direct_pairs
from .dispatch import Task, assign, reconsider, walk_plan
from .fleet import Bus
from .routing import metres, point_along, progress_along


class Problem(Exception):
    pass


class Trip:
    def __init__(self, id, service, origin, target, party, requested, secret="", code="",
                 status="assigned", bus=None, created_at=0.0, picked=None, dropped=None, simulated=False):
        self.id = id
        self.service = service
        self.origin = origin
        self.target = target
        self.party = party
        self.requested = requested
        self.secret = secret
        self.code = code      # rider shows this to the driver
        self.status = status  # assigned, onboard, done, cancelled, no_show, interrupted
        self.bus = bus
        self.created_at = created_at
        self.picked = picked
        self.dropped = dropped
        self.simulated = simulated


class Clock:
    def __init__(self):
        self.base, self.mark, self.speed = 0.0, time.monotonic(), 1.0

    def now(self):
        return self.base + (time.monotonic() - self.mark) * self.speed

    def set_speed(self, speed):
        self.base, self.mark, self.speed = self.now(), time.monotonic(), speed


class Engine:
    def __init__(self, network, store=None, demo=config.DEMO):
        self.network, self.store, self.demo = network, store, demo
        self.services = network.data["services"]
        self.clock = Clock()
        self.buses, self.trips = {}, {}
        self.drivers = {}        # bus id -> {"token", "position", "seen"}
        self.finished = {}       # last trips of each service
        self.rates = {}          # simulated riders per hour
        self.pairs = {}          # trips simulated riders can ask for
        self.next_rider = {}
        self.rng = random.Random()
        self._last_review = 0.0
        for service in self.services:
            self.finished[service] = deque(maxlen=400)
            self.rates[service] = 0
            self.pairs[service] = direct_pairs(self.services[service])
            self.set_fleet(service, self.services[service]["buses"])

    def now(self):
        return self.clock.now()

    # fleet
    def set_fleet(self, service, count):
        mine = [b for b in self.buses.values() if b.service == service]
        stops, letter = self.services[service]["stops"], service[0].upper()
        number = 1
        while len(mine) < count:
            while f"{letter}{number}" in self.buses:
                number += 1
            stop = stops[len(mine) * len(stops) // max(count, 1) % len(stops)]
            bus = Bus(f"{letter}{number}", service, stop, self.services[service]["capacity"], self.now())
            self.buses[bus.id] = bus
            mine.append(bus)
        for bus in reversed(mine):
            if len(mine) <= count:
                break
            if not bus.tasks and not bus.leg and not bus.onboard and bus.id not in self.drivers:
                del self.buses[bus.id]
                mine.remove(bus)
        return len(mine)

    def working(self, service):
        return [b for b in self.buses.values() if b.service == service and (self.demo or b.id in self.drivers)]

    # riders
    def _check(self, service, origin, target, party):
        if service not in self.services:
            raise Problem("Choose a service first.")
        stops = self.services[service]["stops"]
        if origin not in stops or target not in stops:
            raise Problem("That stop is not on this service.")
        if origin == target:
            raise Problem("Pick two different stops.")
        if not 1 <= party <= 6:
            raise Problem("A request can cover 1 to 6 people.")

    def _tasks(self, trip):
        return (Task(trip.id, True, trip.origin, trip.party, trip.requested),
                Task(trip.id, False, trip.target, trip.party, trip.requested))

    def _place(self, trip):
        now = self.now()
        bus, plan, _ = assign(self.working(trip.service), *self._tasks(trip), self.network.seconds, now)
        if bus is None:
            raise Problem("No bus is running on this service right now.")
        bus.give(plan, now)
        trip.bus, trip.status = bus.id, "assigned"

    def request(self, service, origin, target, party=1, simulated=False):
        self._check(service, origin, target, party)
        trip = Trip(secrets.token_hex(6), service, origin, target, party, self.now(),
                    secrets.token_urlsafe(18), f"{secrets.randbelow(90) + 10}",
                    created_at=time.time(), simulated=simulated)
        self._place(trip)
        self.trips[trip.id] = trip
        self._save(trip)
        return trip

    def quote(self, service, origin, target, party=1):
        # doesn't change anything
        self._check(service, origin, target, party)
        now = self.now()
        trip = Trip("quote", service, origin, target, party, now)
        bus, plan, _ = assign(self.working(service), *self._tasks(trip), self.network.seconds, now)
        if bus is None:
            raise Problem("No bus is running on this service right now.")
        for task, when in walk_plan(bus.start(now), plan, self.network.seconds):
            if task.rid == "quote":
                if task.pickup:
                    pickup = when
                else:
                    dropoff = when
        return {"wait": pickup - now, "ride": dropoff - pickup,
                "direct": self.network.seconds(origin, target)}

    def cancel(self, trip):
        if trip.status != "assigned":
            raise Problem("This trip can no longer be cancelled.")
        self.buses[trip.bus].drop(trip.id)
        self._finish(trip, "cancelled")

    def _finish(self, trip, status):
        trip.status = status
        if status == "done":
            self.finished[trip.service].append(trip)
        if trip.simulated:
            self.trips.pop(trip.id, None)
        self._save(trip)

    def _save(self, trip):
        if self.store and not trip.simulated:
            self.store.save(trip)

    def resume(self):
        # after a restart
        if not self.store:
            return
        rows = self.store.unfinished()
        self.store.close_stale()
        for row in rows:
            if row["status"] == "assigned":
                row["requested"] = self.now()
                trip = Trip(**row)
                try:
                    self._place(trip)
                except Problem:
                    continue
                self.trips[trip.id] = trip
                self._save(trip)

    # time passing
    def on_event(self, bus, task, when):
        trip = self.trips.get(task.rid)
        if not trip:
            return
        if task.pickup:
            trip.status, trip.picked = "onboard", when
            self._save(trip)
        else:
            trip.dropped = when
            self._finish(trip, "done")

    def tick(self):
        now = self.now()
        self._simulate_riders(now)
        for bus in self.buses.values():
            if self.demo and bus.id not in self.drivers:
                bus.advance(now, self.network, self.on_event)
        if now - self._last_review > 15:
            self._last_review = now
            self._review(now)

    def _simulate_riders(self, now):
        for service, rate in self.rates.items():
            if not rate:
                self.next_rider.pop(service, None)
                continue
            due = self.next_rider.setdefault(service, now)
            while due <= now:
                try:
                    self.request(service, *self.rng.choice(self.pairs[service]), simulated=True)
                except Problem:
                    pass
                due += self.rng.expovariate(rate / 3600)
            self.next_rider[service] = due

    def _review(self, now):
        # check if someone waiting is better on another bus
        for service in self.services:
            fleet = self.working(service)
            waiting = [t for t in self.trips.values() if t.service == service and t.status == "assigned"]
            for trip in sorted(waiting, key=lambda t: t.requested)[:20]:
                bus = self.buses[trip.bus]
                if any(t.rid == trip.id for t in bus.boarding):
                    continue
                if (self.eta(trip, now)[0] or 0) < 180:
                    continue
                moved = reconsider(fleet, bus, trip.id, self.network.seconds, now)
                if moved and moved.id != trip.bus:
                    trip.bus = moved.id
                    self._save(trip)

    # driver
    def sign_in(self, bus_id, stop=""):
        if bus_id not in self.buses:
            raise Problem("There is no bus with that number.")
        if bus_id in self.drivers:
            raise Problem("Someone is already signed in to this bus.")
        bus = self.buses[bus_id]
        if stop:
            if stop not in self.services[bus.service]["stops"]:
                raise Problem("That stop is not on this bus's service.")
            if not (bus.leg or bus.tasks or bus.onboard):
                bus.stop = stop
        self.clock.set_speed(1.0)   # real people cannot drive at demo speed
        self.drivers[bus_id] = {"token": secrets.token_urlsafe(24), "position": None, "seen": 0.0}
        return self.drivers[bus_id]["token"]

    def sign_out(self, bus):
        if bus.onboard or bus.boarding:
            raise Problem("Drop everyone off before ending your shift.")
        del self.drivers[bus.id]
        if bus.leg:
            bus.reach(self.now())
        if not self.demo:
            left, bus.tasks = bus.tasks, []
            for task in left:
                if task.pickup and task.rid in self.trips:
                    trip = self.trips[task.rid]
                    try:
                        self._place(trip)
                        self._save(trip)
                    except Problem:
                        self._finish(trip, "interrupted")

    def _board_here(self, bus):
        for task in bus.take_tasks_here():
            if task.pickup:
                bus.boarding.append(task)
            else:
                bus.onboard.pop(task.rid, None)
                self.on_event(bus, task, self.now())

    def driver_depart(self, bus):
        if bus.leg:
            raise Problem("You are already on the way.")
        if bus.boarding:
            raise Problem("Mark every rider as aboard or not here first.")
        if not bus.tasks:
            raise Problem("There is nowhere to go yet. New trips will appear here.")
        if bus.tasks[0].stop == bus.stop:
            self._board_here(bus)
            return
        bus.depart(self.now(), self.network)
        self.drivers[bus.id]["position"] = None

    def driver_arrive(self, bus):
        if not bus.leg:
            raise Problem("You are already at a stop.")
        bus.reach(self.now())
        self._board_here(bus)

    def driver_check_in(self, bus, rid, aboard):
        task = next((t for t in bus.boarding if t.rid == rid), None)
        if not task:
            raise Problem("That rider is no longer on your list.")
        bus.boarding.remove(task)
        if aboard:
            bus.onboard[rid] = task.party
            self.on_event(bus, task, self.now())
        else:
            bus.drop(rid)
            if rid in self.trips:
                self._finish(self.trips[rid], "no_show")

    def driver_position(self, bus, lat, lon):
        # gps update
        driver, now = self.drivers[bus.id], self.now()
        if not bus.leg:
            return
        path = self.network.shape(bus.leg.origin, bus.leg.stop)
        done = progress_along(path, [lat, lon])
        if metres(point_along(path, done), [lat, lon]) > 400:
            return
        driver["position"], driver["seen"] = [lat, lon], now
        bus.leg.end = now + (1 - done) * self.network.seconds(bus.leg.origin, bus.leg.stop)

    # views
    def position(self, bus, now):
        if not bus.leg:
            return self.network.position[bus.stop]
        driver = self.drivers.get(bus.id)
        if driver and driver["position"] and now - driver["seen"] < 30:
            return driver["position"]
        fraction = (now - bus.leg.began) / max(1, bus.leg.end - bus.leg.began)
        return point_along(self.network.shape(bus.leg.origin, bus.leg.stop), min(fraction, 0.98))

    def plan(self, bus, now):
        stops = []
        for task, when in walk_plan(bus.start(now), bus.tasks, self.network.seconds):
            if not stops or stops[-1]["stop"] != task.stop:
                stops.append({"stop": task.stop, "in": max(0, round(when - now)), "on": 0, "off": 0, "trips": []})
            stops[-1]["on" if task.pickup else "off"] += task.party
            stops[-1]["trips"].append((task.rid, task.pickup))
        if bus.leg and (not stops or stops[0]["stop"] != bus.leg.stop):
            stops.insert(0, {"stop": bus.leg.stop, "in": max(0, round(bus.leg.end - now)), "on": 0, "off": 0, "trips": []})
        return stops

    def public_plan(self, plan):
        # same as plan() but without the trip ids
        stops = []
        for s in plan:
            stops.append({"stop": s["stop"], "in": s["in"], "on": s["on"], "off": s["off"]})
        return stops

    def route(self, bus, stops):
        line, here = [], bus.stop
        if bus.leg:
            shape = self.network.shape(bus.leg.origin, bus.leg.stop)
            line += [self.position(bus, self.now())] + shape[self._passed(bus, shape):]
            here = bus.leg.stop
        for stop in stops:
            line += self.network.shape(here, stop)
            here = stop
        return line

    def _passed(self, bus, shape):
        now, total, walked = self.now(), sum(metres(a, b) for a, b in zip(shape, shape[1:])) or 1, 0.0
        fraction = (now - bus.leg.began) / max(1, bus.leg.end - bus.leg.began)
        for i, (a, b) in enumerate(zip(shape, shape[1:])):
            walked += metres(a, b)
            if walked / total > fraction:
                return i + 1
        return len(shape) - 1

    def eta(self, trip, now):
        bus = self.buses[trip.bus]
        if any(t.rid == trip.id for t in bus.boarding):
            pickup, drop = 0, None
        else:
            pickup = drop = None
        for task, when in walk_plan(bus.start(now), bus.tasks, self.network.seconds):
            if task.rid == trip.id:
                if task.pickup:
                    pickup = max(0, when - now)
                else:
                    drop = max(0, when - now)
        return pickup, drop

    def rider_view(self, trip):
        now = self.now()
        view = {"id": trip.id, "service": trip.service, "origin": trip.origin, "target": trip.target,
                "party": trip.party, "status": trip.status, "code": trip.code, "bus": trip.bus}
        if trip.status in ("assigned", "onboard"):
            bus = self.buses[trip.bus]
            pickup, drop = self.eta(trip, now)
            stops = []
            goal = trip.origin if trip.status == "assigned" else trip.target
            for stop in self.plan(bus, now):
                stops.append(stop["stop"])
                if (trip.id, trip.status == "assigned") in stop["trips"]:
                    break
            here = any(t.rid == trip.id for t in bus.boarding)
            view.update(pickup_in=pickup, dropoff_in=drop, at_stop=here,
                        bus_at=self.position(bus, now), stops_before=[s for s in stops if s != goal],
                        path=[] if here else self.route(bus, stops))
        elif trip.status == "done":
            view.update(waited=trip.picked - trip.requested, rode=trip.dropped - trip.picked)
        return view

    def driver_view(self, bus):
        now = self.now()

        def people(tasks_or_ids):
            rows = []
            for rid in tasks_or_ids:
                t = self.trips.get(rid)
                if t:
                    rows.append({"id": rid, "code": t.code, "party": t.party, "origin": t.origin, "target": t.target})
            return rows

        plan = self.plan(bus, now)
        return {"bus": bus.id, "service": bus.service, "stop": bus.stop, "load": bus.load(), "capacity": bus.capacity,
                "heading": bus.leg.stop if bus.leg else None, "at": self.position(bus, now),
                "boarding": people(t.rid for t in bus.boarding),
                "plan": self.public_plan(plan),
                "path": self.route(bus, [s["stop"] for s in plan])}

    def control_view(self):
        now, services = self.now(), {}
        for name in self.services:
            waiting = [t for t in self.trips.values() if t.service == name and t.status == "assigned"]
            recent = [t for t in self.finished[name] if now - t.dropped < 3600]
            waits = sorted(t.picked - t.requested for t in recent)
            mine = [b for b in self.buses.values() if b.service == name]
            services[name] = {
                "buses": len(mine), "drivers": sum(b.id in self.drivers for b in mine),
                "moving": sum(bool(b.leg) for b in mine), "aboard": sum(b.load() for b in mine),
                "waiting": sum(t.party for t in waiting), "completed": len(recent),
                "longest_wait": max((now - t.requested for t in waiting), default=0),
                "avg_wait": sum(waits) / len(waits) if waits else None,
                "slow_wait": waits[int(len(waits) * 0.95)] if waits else None,
                "avg_ride": sum(t.dropped - t.picked for t in recent) / len(recent) if recent else None,
                "km": round(sum(b.km for b in mine), 1), "rate": self.rates[name]}
        queue = {}
        for t in self.trips.values():
            if t.status == "assigned":
                queue.setdefault(t.service, {}).setdefault(t.origin, 0)
                queue[t.service][t.origin] += t.party
        buses = []
        for b in self.buses.values():
            plan = self.plan(b, now)
            buses.append({"id": b.id, "service": b.service, "at": self.position(b, now), "load": b.load(),
                          "capacity": b.capacity, "stop": b.stop, "driver": b.id in self.drivers,
                          "moving": bool(b.leg), "plan": self.public_plan(plan)})
        return {"speed": self.clock.speed, "services": services, "buses": buses, "queue": queue,
                "map_status": self.network.status, "map_source": self.network.source}
