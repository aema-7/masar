# travel times: google, osrm or our campus map
import asyncio
import heapq
import json
import logging
import math
import time


from . import config

log = logging.getLogger("masar.routing")


def metres(a, b):
    dlat = (a[0] - b[0]) * 110770
    dlon = (a[1] - b[1]) * 111320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dlat, dlon)


def decode_polyline(text):
    # google polyline format
    points, index, lat, lon = [], 0, 0, 0
    while index < len(text):
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                byte = ord(text[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append([lat / 1e5, lon / 1e5])
    return points


def point_along(path, fraction):
    if len(path) < 2:
        return path[0]
    lengths = [metres(a, b) for a, b in zip(path, path[1:])]
    left = max(0.0, min(1.0, fraction)) * sum(lengths)
    for a, b, length in zip(path, path[1:], lengths):
        if left <= length and length > 0:
            f = left / length
            return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]
        left -= length
    return path[-1]


def progress_along(path, point):
    # how far along the path the point is (0-1)
    total = sum(metres(a, b) for a, b in zip(path, path[1:])) or 1
    best, best_distance, walked = 0.0, float("inf"), 0.0
    kx = math.cos(math.radians(path[0][0]))
    for a, b in zip(path, path[1:]):
        length = metres(a, b)
        dx, dy = (b[1] - a[1]) * kx, b[0] - a[0]
        square = dx * dx + dy * dy
        f = 0 if not square else (((point[1] - a[1]) * kx * dx) + (point[0] - a[0]) * dy) / square
        f = max(0, min(1, f))
        spot = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]
        distance = metres(spot, point)
        if distance < best_distance:
            best, best_distance = (walked + f * length) / total, distance
        walked += length
    return best


def bus_seconds(distance, driving=0.0):
    # Map services assume a car. A campus bus is never planned faster than BUS_SPEED_KMH.
    return max(driving, distance / (config.BUS_SPEED_KMH / 3.6))


class Network:
    def __init__(self, data=None):
        self.data = data or json.loads((config.ROOT / "network.json").read_text(encoding="utf-8"))
        self.stops = self.data["stops"]
        self.position = {}
        for name, stop in self.stops.items():
            self.position[name] = [stop["lat"], stop["lon"]]
        self.source = "campus"
        self.status = "Using the built-in campus road map."
        self.shapes = {}
        self._wanted = set()
        self._build_campus()

    # used by the rest of the app
    def seconds(self, a, b):
        return self.time[a, b]

    def km(self, a, b):
        return self.dist[a, b] / 1000

    def shape(self, a, b):
        if a == b:
            return [self.position[a]]
        if (a, b) in self.shapes:
            return self.shapes[a, b]
        if self.source != "campus":
            self._wanted.add((a, b))
        return self.campus_shapes[a, b]

    # campus roads
    def _build_campus(self):
        nodes = dict(self.data["road_nodes"])
        nodes.update(self.position)
        graph = {}
        for n in nodes:
            graph[n] = []
        for road in self.data["roads"]:
            for a, b in zip(road, road[1:]):
                d = metres(nodes[a], nodes[b])
                graph[a].append((b, d))
                graph[b].append((a, d))
        self.campus_dist, self.campus_shapes = {}, {}
        for origin in self.stops:
            best, previous, queue = {origin: 0.0}, {}, [(0.0, origin)]
            while queue:
                d, node = heapq.heappop(queue)
                if d > best[node]:
                    continue
                for other, length in graph[node]:
                    if d + length < best.get(other, float("inf")):
                        best[other] = d + length
                        previous[other] = node
                        heapq.heappush(queue, (d + length, other))
            for target in self.stops:
                if target not in best:
                    raise ValueError(f"No road connects {origin} to {target} in network.json")
                line = [target]
                while line[-1] != origin:
                    line.append(previous[line[-1]])
                self.campus_dist[origin, target] = best[target]
                self.campus_shapes[origin, target] = [list(nodes[n]) for n in reversed(line)]
        self._use_campus()

    def _use_campus(self):
        self.dist = dict(self.campus_dist)
        self.time = {}
        for pair in self.dist:
            self.time[pair] = bus_seconds(self.dist[pair])

    def _apply(self, rows, source):
        # use the map times, fix bad ones
        dist, times, patched = {}, {}, 0
        for pair, campus in self.campus_dist.items():
            if pair[0] == pair[1]:
                dist[pair] = times[pair] = 0.0
                continue
            d, t = rows.get(pair) or (None, None)
            direct = metres(self.position[pair[0]], self.position[pair[1]])
            # Campus roads can be marked private, which sends cars around the outside.
            if d is None or t is None or d < direct * 0.6 or d > campus * 2 + 400:
                patched += 1
                d, t = campus, 0.0
                self.shapes[pair] = self.campus_shapes[pair]
            dist[pair], times[pair] = d, bus_seconds(d, t)
        total = len(self.stops) * (len(self.stops) - 1)
        if patched > total * 0.6:
            raise RuntimeError(f"{patched} of {total} trips came back unusable")
        self.dist, self.time, self.source = dist, times, source
        note = f" {patched} of {total} trips use the campus map instead." if patched else ""
        names = {"osrm": "OpenStreetMap", "google": "Google Maps"}
        self.status = f"Travel times from {names[source]}.{note}"
        log.info(self.status)

    # choosing and loading a source
    async def load(self, client):
        wanted = config.ROUTING
        google_ready = bool(config.GOOGLE_ROUTES_KEY and config.GOOGLE_BROWSER_KEY)
        order = {"google": ["google"], "osrm": ["osrm"], "campus": []}.get(
            wanted, ["google", "osrm"] if google_ready else ["osrm"])
        problems = []
        for source in order:
            if source == "google" and not google_ready:
                # Google's terms only allow its routes on a Google map, so both keys are needed.
                problems.append("Google needs both GOOGLE_ROUTES_KEY and GOOGLE_MAPS_BROWSER_KEY")
                continue
            try:
                self.shapes.clear()
                rows = await (self._google_matrix(client) if source == "google" else self._osrm_matrix(client))
                self._apply(rows, source)
                return
            except Exception as error:
                text = f"{type(error).__name__}: {error}"
                if config.GOOGLE_ROUTES_KEY:
                    text = text.replace(config.GOOGLE_ROUTES_KEY, "[key]")
                log.warning("%s did not work: %s", source, text[:300])
                name = {"osrm": "OpenStreetMap", "google": "Google Maps"}[source]
                problems.append(f"{name} did not answer; the reason is in the server log")
        self.shapes.clear()
        self.source = "campus"
        self._use_campus()
        self.status = "Using the built-in campus road map." + (" " + "; ".join(problems) + "." if problems else "")

    async def background(self, client):
        last_refresh = time.monotonic()
        while True:
            await asyncio.sleep(1.1)   # the public OSRM server asks for light use
            minutes = config.GOOGLE_REFRESH_MINUTES
            try:
                if self.source == "google" and minutes and time.monotonic() - last_refresh > minutes * 60:
                    last_refresh = time.monotonic()
                    self._apply(await self._google_matrix(client), "google")
                if self._wanted:
                    a, b = self._wanted.pop()
                    if (a, b) not in self.shapes:
                        fetch = self._google_shape if self.source == "google" else self._osrm_shape
                        self.shapes[a, b] = await fetch(client, a, b)
                        if self.source == "osrm":
                            self._save_osrm()
            except Exception as error:
                log.warning("Map refresh failed: %s", type(error).__name__)
                await asyncio.sleep(10)

    # OSRM
    def _osrm_cache(self):
        return config.DATA / "osrm_cache.json"

    def _cache_id(self):
        return config.OSRM_URL + json.dumps(self.position, sort_keys=True)

    def _save_osrm(self):
        shapes = []
        for (a, b), line in self.shapes.items():
            shapes.append([a, b, line])
        config.DATA.mkdir(parents=True, exist_ok=True)
        saved = {"id": self._cache_id(), "rows": self._rows, "shapes": shapes}
        self._osrm_cache().write_text(json.dumps(saved))

    def _osrm_rows(self):
        # rows as {(from, to): (metres, seconds)}
        rows = {}
        for a, b, d, t in self._rows:
            rows[a, b] = (d, t)
        return rows

    async def _osrm_matrix(self, client):
        ids = list(self.stops)
        try:
            saved = json.loads(self._osrm_cache().read_text())
            if saved["id"] == self._cache_id():
                self._rows = saved["rows"]
                for a, b, line in saved["shapes"]:
                    self.shapes[a, b] = line
                return self._osrm_rows()
        except (OSError, ValueError, KeyError):
            pass
        where = ";".join(f"{self.position[s][1]},{self.position[s][0]}" for s in ids)
        reply = await client.get(f"{config.OSRM_URL}/table/v1/driving/{where}",
                                 params={"annotations": "duration,distance"})
        reply.raise_for_status()
        body = reply.json()
        if body.get("code") != "Ok":
            raise RuntimeError(body.get("message", "no result"))
        self._rows = []
        for i, a in enumerate(ids):
            for j, b in enumerate(ids):
                self._rows.append([a, b, body["distances"][i][j], body["durations"][i][j]])
        self._save_osrm()
        return self._osrm_rows()

    async def _osrm_shape(self, client, a, b):
        where = ";".join(f"{self.position[s][1]},{self.position[s][0]}" for s in (a, b))
        reply = await client.get(f"{config.OSRM_URL}/route/v1/driving/{where}",
                                 params={"overview": "full", "geometries": "geojson"})
        reply.raise_for_status()
        return [[lat, lon] for lon, lat in reply.json()["routes"][0]["geometry"]["coordinates"]]

    # Google Routes API
    def _google_point(self, stop):
        lat, lon = self.position[stop]
        return {"location": {"latLng": {"latitude": lat, "longitude": lon}}}

    def _google_mode(self):
        return "TRAFFIC_AWARE" if config.GOOGLE_TRAFFIC else "TRAFFIC_UNAWARE"

    async def _google_matrix(self, client):
        ids = list(self.stops)
        rows, step = {}, max(1, 600 // len(ids))   # at most 625 elements per call
        for first in range(0, len(ids), step):
            origins = ids[first:first + step]
            reply = await client.post(
                "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix",
                headers={"X-Goog-Api-Key": config.GOOGLE_ROUTES_KEY,
                         "X-Goog-FieldMask": "originIndex,destinationIndex,status,condition,distanceMeters,duration"},
                json={"origins": [{"waypoint": self._google_point(s)} for s in origins],
                      "destinations": [{"waypoint": self._google_point(s)} for s in ids],
                      "travelMode": "DRIVE", "routingPreference": self._google_mode()})
            reply.raise_for_status()
            for item in reply.json():
                if item.get("condition") == "ROUTE_EXISTS":
                    pair = origins[item.get("originIndex", 0)], ids[item.get("destinationIndex", 0)]
                    rows[pair] = item.get("distanceMeters", 0), float(item["duration"].rstrip("s"))
        return rows

    async def _google_shape(self, client, a, b):
        reply = await client.post(
            "https://routes.googleapis.com/directions/v2:computeRoutes",
            headers={"X-Goog-Api-Key": config.GOOGLE_ROUTES_KEY,
                     "X-Goog-FieldMask": "routes.polyline.encodedPolyline"},
            json={"origin": self._google_point(a), "destination": self._google_point(b),
                  "travelMode": "DRIVE", "routingPreference": self._google_mode()})
        reply.raise_for_status()
        return decode_polyline(reply.json()["routes"][0]["polyline"]["encodedPolyline"])
