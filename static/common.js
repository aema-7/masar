"use strict";
const $ = id => document.getElementById(id);

// textContent only, no innerHTML
function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter(k => k !== null && k !== undefined));
  return node;
}

async function api(path, { method = "GET", body, headers = {} } = {}) {
  let reply;
  try {
    reply = await fetch(path, {
      method, body: body && JSON.stringify(body),
      headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...headers },
    });
  } catch {
    throw Object.assign(new Error("No connection to the server. Check your internet; this page will keep trying."), { status: 0 });
  }
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    const text = typeof data.detail === "string" ? data.detail : "That was not accepted. Check what you entered.";
    throw Object.assign(new Error(text), { status: reply.status });
  }
  return data;
}

const saved = {
  get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
  set(key, value) { try { value === null ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } },
};

function minutes(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 45) return "under 1 min";
  return Math.round(seconds / 60) + " min";
}

// poll without overlapping
function repeat(job, every) {
  let stopped = false;
  (async () => { while (!stopped) { await job(); await new Promise(r => setTimeout(r, every)); } })();
  return () => { stopped = true; };
}

// leaflet or google, same methods
async function makeMap(node, config, options = {}) {
  if (config.map === "google" && config.google_key) return new GoogleMap(node, config, options, await loadGoogle(config.google_key));
  return new OpenMap(node, config, options);
}

class OpenMap {
  constructor(node, config, options) {
    this.options = options; this.stops = {}; this.buses = {}; this.queue = {};
    const points = Object.values(config.stops).map(s => [s.lat, s.lon]);
    this.map = L.map(node, { zoomControl: false, zoomSnap: .25, attributionControl: true });
    this.map.attributionControl.setPrefix(false);
    L.control.zoom({ position: "topleft" }).addTo(this.map);
    this.map.fitBounds(points, { paddingTopLeft: [30, 30], paddingBottomRight: [56, 40] });
    // our own roads, works offline
    const roads = L.layerGroup(config.roads.flatMap(r => [
      L.polyline(r, { color: "#b4c0cd", weight: 9, interactive: false })]).concat(config.roads.map(r =>
      L.polyline(r, { color: "#fff", weight: 6, interactive: false })))).addTo(this.map);
    if (config.map === "osrm") {
      const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: "© <a href='https://www.openstreetmap.org/copyright'>OpenStreetMap</a> contributors" });
      tiles.once("tileload", () => roads.remove());
      let failed = 0;
      tiles.on("tileerror", () => { if (++failed === 4) { tiles.remove(); roads.addTo(this.map); } });
      tiles.addTo(this.map);
    }
    this.path = L.polyline([], { color: "#0b4ea2", weight: 6, opacity: .9, interactive: false }).addTo(this.map);
    for (const [id, s] of Object.entries(config.stops)) {
      const marker = L.marker([s.lat, s.lon], { icon: this.pin(""), title: `${id} ${s.name}`, alt: s.name, keyboard: false }).addTo(this.map);
      marker.bindTooltip(id === "METRO" ? "Metro" : id, { permanent: true, direction: "right", className: "pinlabel", offset: [6, 0] });
      if (options.onStop) marker.on("click", () => options.onStop(id));
      this.stops[id] = marker;
    }
    new ResizeObserver(() => this.map.invalidateSize()).observe(node);
  }
  pin(kind) { const s = kind === "on" ? 22 : 15; return L.divIcon({ className: "pin " + kind, iconSize: [s, s] }); }
  setStops(ids, chosen = []) {
    for (const [id, m] of Object.entries(this.stops)) {
      const kind = chosen.includes(id) ? "on" : ids.includes(id) ? "" : "off";
      if (m.kind !== kind) { m.kind = kind; m.setIcon(this.pin(kind)); }
    }
  }
  setBuses(list, selected) {
    const seen = new Set();
    for (const b of list) {
      seen.add(b.id);
      const look = `busmark ${b.service}${b.id === selected ? " sel" : ""}${b.idle ? " idle" : ""}`;
      let m = this.buses[b.id];
      if (!m) {
        m = this.buses[b.id] = L.marker(b.at, { icon: L.divIcon({ className: "busmark" }), zIndexOffset: 500, title: "Bus " + b.id, alt: "Bus " + b.id, keyboard: false }).addTo(this.map);
        if (this.options.onBus) m.on("click", () => this.options.onBus(b.id));
      }
      if (m.look !== look) { m.look = look; m.setIcon(L.divIcon({ className: look, iconSize: [30, 20], html: el("span", { textContent: b.id }) })); }
      m.setLatLng(b.at);
    }
    for (const id of Object.keys(this.buses)) if (!seen.has(id)) { this.buses[id].remove(); delete this.buses[id]; }
  }
  setPath(points) { this.path.setLatLngs(points || []); }
  setQueue(counts) {
    for (const id of Object.keys(this.stops)) {
      const n = counts[id] || 0, old = this.queue[id];
      if (old && old.n === n) continue;
      old?.marker.remove(); delete this.queue[id];
      if (n) this.queue[id] = { n, marker: L.marker(this.stops[id].getLatLng(), { interactive: false, keyboard: false, zIndexOffset: 300,
        icon: L.divIcon({ className: "queue", iconSize: [18, 18], iconAnchor: [20, 20], html: el("span", { textContent: n }) }) }).addTo(this.map) };
    }
  }
  fit(points) { if (points.length > 1) this.map.fitBounds(points, { padding: [40, 40], maxZoom: 17 }); }
}

function loadGoogle(key) {
  return new Promise((done, fail) => {
    window.mapReady = () => done(google.maps);
    document.head.append(el("script", { async: true, onerror: () => fail(new Error("Google Maps did not load.")),
      src: `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&callback=mapReady&loading=async` }));
  });
}

class GoogleMap {
  constructor(node, config, options, g) {
    this.g = g; this.options = options; this.stops = {}; this.buses = {}; this.queueCounts = {};
    this.map = new g.Map(node, { disableDefaultUI: true, zoomControl: true, clickableIcons: false });
    this.path = new g.Polyline({ map: this.map, strokeColor: "#0b4ea2", strokeWeight: 6 });
    for (const [id, s] of Object.entries(config.stops)) {
      const m = new g.Marker({ map: this.map, position: { lat: s.lat, lng: s.lon }, title: `${id} ${s.name}` });
      if (options.onStop) m.addListener("click", () => options.onStop(id));
      this.stops[id] = m;
    }
    this.fit(Object.values(config.stops).map(s => [s.lat, s.lon]));
    this.setStops(Object.keys(config.stops));
  }
  icon(fill, stroke, scale) { return { path: this.g.SymbolPath.CIRCLE, scale, fillColor: fill, fillOpacity: 1, strokeColor: stroke, strokeWeight: 3 }; }
  setStops(ids, chosen = []) {
    for (const [id, m] of Object.entries(this.stops))
      m.setIcon(chosen.includes(id) ? this.icon("#ffc52e", "#0b4ea2", 10) : this.icon("#fff", ids.includes(id) ? "#0b4ea2" : "#9aa7b5", 7));
  }
  setBuses(list, selected) {
    const seen = new Set();
    for (const b of list) {
      seen.add(b.id);
      const position = { lat: b.at[0], lng: b.at[1] };
      let m = this.buses[b.id];
      if (!m) {
        m = this.buses[b.id] = new this.g.Marker({ map: this.map, position, zIndex: 500, title: "Bus " + b.id,
          label: { text: b.id, fontSize: "11px", fontWeight: "700", color: "#1d2530" } });
        if (this.options.onBus) m.addListener("click", () => this.options.onBus(b.id));
      }
      m.setPosition(position);
      m.setIcon({ path: "M-15,-10 15,-10 15,10 -15,10z", fillColor: b.service === "women" ? "#f3c9e2" : "#ffc52e", fillOpacity: b.idle ? .6 : 1,
        strokeColor: b.id === selected ? "#0b4ea2" : "#1d2530", strokeWeight: b.id === selected ? 4 : 2 });
    }
    for (const id of Object.keys(this.buses)) if (!seen.has(id)) { this.buses[id].setMap(null); delete this.buses[id]; }
  }
  setPath(points) { this.path.setPath((points || []).map(p => ({ lat: p[0], lng: p[1] }))); }
  setQueue(counts) {
    for (const [id, m] of Object.entries(this.stops))
      m.setLabel(counts[id] ? { text: String(counts[id]), fontSize: "11px", fontWeight: "700", color: "#b3261e" } : null);
  }
  fit(points) {
    if (points.length < 2) return;
    const box = new this.g.LatLngBounds(); points.forEach(p => box.extend({ lat: p[0], lng: p[1] })); this.map.fitBounds(box, 40);
  }
}
