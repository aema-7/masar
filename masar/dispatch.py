# picks a bus for each request (cheapest insertion)
from . import config

INFINITY = float("inf")


class Task:
    def __init__(self, rid, pickup, stop, party, requested):
        self.rid = rid
        self.pickup = pickup  # True = pick up, False = drop off
        self.stop = stop
        self.party = party
        self.requested = requested  # when the rider asked


class Start:
    def __init__(self, stop, time, load):
        self.stop = stop
        self.time = time
        self.load = load


def walk_plan(start, tasks, seconds):
    # goes through the plan and gives the time of each task
    times = []   # (task, time) pairs
    clock, here, i = start.time, start.stop, 0
    while i < len(tasks):
        stop = tasks[i].stop
        clock += seconds(here, stop)
        here, people = stop, 0
        while i < len(tasks) and tasks[i].stop == stop:
            people += tasks[i].party
            times.append((tasks[i], clock))
            i += 1
        clock += config.DWELL_SECONDS + config.BOARD_SECONDS * people
    return times


def price(start, tasks, seconds, capacity, limit=INFINITY):
    # sum of arrival times + penalty for long waits
    total, load = 0.0, start.load
    for task, when in walk_plan(start, tasks, seconds):
        if task.pickup:
            load += task.party
            if load > capacity:
                return INFINITY
            late = when - task.requested - config.MAX_WAIT_SECONDS
            if late > 0:
                total += 4 * late * task.party
        else:
            load -= task.party
            total += when * task.party
        if total >= limit:
            return INFINITY
    return total


def best_insertion(start, tasks, pickup, dropoff, seconds, capacity):
    # try every position for pickup and dropoff
    base = price(start, tasks, seconds, capacity)
    best, plan = INFINITY, None
    for i in range(len(tasks) + 1):
        for j in range(i, len(tasks) + 1):
            trial = tasks[:i] + [pickup] + tasks[i:j] + [dropoff] + tasks[j:]
            cost = price(start, trial, seconds, capacity, best)
            if cost < best:
                best, plan = cost, trial
    return best - base, plan


def assign(buses, pickup, dropoff, seconds, now):
    choice = None, None, INFINITY
    for bus in buses:
        extra, plan = best_insertion(bus.start(now), bus.tasks, pickup, dropoff, seconds, bus.capacity)
        if plan is not None and extra < choice[2]:
            choice = bus, plan, extra
    return choice


def reconsider(buses, bus, rid, seconds, now, gain=60):
    # move a waiting rider if another bus is better
    trip = [t for t in bus.tasks if t.rid == rid]
    if len(trip) != 2:
        return None
    start = bus.start(now)
    without = [t for t in bus.tasks if t.rid != rid]
    current = price(start, bus.tasks, seconds, bus.capacity) - price(start, without, seconds, bus.capacity)
    old, bus.tasks = bus.tasks, without
    new_bus, plan, extra = assign(buses, trip[0], trip[1], seconds, now)
    bus.tasks = old
    if new_bus is None or extra > current - gain:
        return None
    bus.tasks = without
    new_bus.give(plan, now)
    return new_bus
