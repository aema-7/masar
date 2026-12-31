# fixed lines vs on demand, same riders
import math
import random

from . import config
from .dispatch import Task, assign
from .fleet import Bus

LARGE_BUS_L_PER_KM = 0.45   # assumption: full-size diesel, slow speeds, air conditioning
CO2_KG_PER_LITRE = 2.68


def direct_pairs(service):
    # every (from, to) that one of the fixed lines connects
    pairs = set()
    for line in service["fixed_lines"]:
        for a in line["stops"]:
            for b in line["stops"]:
                if a != b:
                    pairs.add((a, b))
    return sorted(pairs)


def make_riders(service, per_hour, hours, seed=1, rush=False):
    pairs = direct_pairs(service)
    rng, t, riders = random.Random(seed), 0.0, []
    while True:
        t += rng.expovariate(per_hour / 3600)
        if t > hours * 3600:
            break
        when = (t // 3600) * 3600 + (t % 3600) / 6 if rush else t
        riders.append((when, *rng.choice(pairs)))
    return sorted(riders)


def split_fleet(lines, buses):
    counts = [1] * len(lines)
    for _ in range(max(0, buses - len(lines))):
        i = max(range(len(lines)), key=lambda k: lines[k]["weight"] / counts[k])
        counts[i] += 1
    return counts


def run_fixed(network, service, riders, buses):
    # rider takes the first direct bus that gets there
    lines, counts = service["fixed_lines"], split_fleet(service["fixed_lines"], buses)
    dwell = config.DWELL_SECONDS + 5 * config.BOARD_SECONDS
    timetable, km_per_hour = [], 0.0
    for line, count in zip(lines, counts):
        stops, at, clock, km = line["stops"], [], 0.0, 0.0
        for a, b in zip(stops, stops[1:] + stops[:1]):
            at.append(clock)
            clock += dwell + network.seconds(a, b)
            km += network.km(a, b)
        timetable.append((stops, at, clock, count))
        km_per_hour += count * km / (clock / 3600)
    seats, waits, rides = {}, [], []
    for when, origin, target in riders:
        best = None
        for n, (stops, at, cycle, count) in enumerate(timetable):
            if origin not in stops or target not in stops:
                continue
            i, j = stops.index(origin), stops.index(target)
            hops, ride = (j - i) % len(stops), (at[j] - at[i]) % cycle
            for b in range(count):
                first = at[i] + cycle * b / count
                lap = math.ceil((when - first) / cycle)
                while best is None or first + lap * cycle + ride < best[0]:
                    legs = [(n, b, lap * len(stops) + i + h) for h in range(hops)]
                    if all(seats.get(leg, 0) < service["capacity"] for leg in legs):
                        best = (first + lap * cycle + ride, first + lap * cycle - when, ride, legs)
                        break
                    lap += 1
        for leg in best[3]:
            seats[leg] = seats.get(leg, 0) + 1
        waits.append(best[1])
        rides.append(best[2])
    return summary(waits, rides, km_per_hour, sum(counts))


def run_on_demand(network, service, riders, buses, hours):
    stops = service["stops"]
    fleet = [Bus(str(i), "", stops[i * len(stops) // buses % len(stops)], service["capacity"]) for i in range(buses)]
    picked, dropped = {}, {}

    def on_event(bus, task, when):
        (picked if task.pickup else dropped)[task.rid] = when

    for n, (when, origin, target) in enumerate(riders):
        for bus in fleet:
            bus.advance(when, network, on_event)
        bus, plan, _ = assign(fleet, Task(n, True, origin, 1, when), Task(n, False, target, 1, when),
                              network.seconds, when)
        bus.give(plan, when)
    for bus in fleet:
        bus.advance(float("inf"), network, on_event)
    km = sum(b.km for b in fleet) / hours
    waits = [picked[n] - r[0] for n, r in enumerate(riders)]
    rides = [dropped[n] - picked[n] for n in range(len(riders))]
    return summary(waits, rides, km, buses)


def summary(waits, rides, km_per_hour, buses):
    totals = sorted(w + r for w, r in zip(waits, rides))
    n = len(totals)
    litres = km_per_hour * LARGE_BUS_L_PER_KM
    return {"buses": buses, "wait_min": round(sum(waits) / n / 60, 1), "ride_min": round(sum(rides) / n / 60, 1),
            "total_min": round(sum(totals) / n / 60, 1), "slow_min": round(totals[int(n * 0.95)] / 60, 1),
            "km_per_hour": round(km_per_hour), "litres_per_hour": round(litres),
            "co2_kg_per_hour": round(litres * CO2_KG_PER_LITRE)}


def compare(network, service, per_hour, fixed_buses, demand_buses, rush=False, hours=2, seed=1):
    riders = make_riders(service, per_hour, hours, seed, rush)
    if len(riders) < 5:
        raise ValueError("Too few riders to compare")
    return {"riders": len(riders), "fixed": run_fixed(network, service, riders, fixed_buses),
            "on_demand": run_on_demand(network, service, riders, demand_buses, hours)}
