"use strict";
(async () => {
  let config, shift = saved.get("shift"), watch = null, lastSent = 0, busy = false;
  while (!config) {
    try { config = await api("/api/config"); $("enterError").textContent = ""; }
    catch (e) { $("enterError").textContent = e.message; await new Promise(r => setTimeout(r, 3000)); }
  }
  const name = id => id === "METRO" ? "Metro Station" : `${id}, ${config.stops[id].name}`;
  const map = await makeMap($("map"), config).catch(() => null);

  function fillBuses() {
    $("bus").replaceChildren(...config.buses.map(b => el("option", { value: b.id, disabled: b.taken,
      textContent: `${b.id}, ${config.services[b.service].label}${b.taken ? " (in use)" : ""}` })));
    const first = config.buses.find(b => !b.taken); if (first) $("bus").value = first.id;
    fillStops();
  }
  function fillStops() {
    const bus = config.buses.find(b => b.id === $("bus").value); if (!bus) return;
    $("stop").replaceChildren(...config.services[bus.service].stops.map(id => el("option", { value: id, textContent: name(id) })));
  }
  $("bus").onchange = fillStops;
  const call = (path, options = {}) => api("/api/driver" + path, { ...options, headers: { "X-Bus": shift.bus, "X-Token": shift.token } });

  $("enter").onsubmit = async event => {
    event.preventDefault();
    try {
      shift = await api("/api/driver/sign-in", { method: "POST", body: { bus: $("bus").value, stop: $("stop").value, pin: $("pin").value } });
      saved.set("shift", shift); $("pin").value = ""; $("enterError").textContent = ""; startGps(); show(await call(""));
    } catch (e) { $("enterError").textContent = e.message; }
  };

  async function leave(message = "") {
    shift = null; saved.set("shift", null); if (watch !== null) navigator.geolocation.clearWatch(watch); watch = null;
    $("shift").hidden = $("out").hidden = true; $("enter").hidden = false; $("enterError").textContent = message;
    map?.setBuses([]); map?.setPath([]);
    try { config.buses = (await api("/api/config")).buses; } catch { /* keep the old list */ }
    fillBuses();
  }

  async function act(path, body) {
    if (busy) return; busy = true;
    try { $("error").textContent = ""; show(await call(path, { method: "POST", body })); }
    catch (e) { e.status === 401 ? leave(e.message) : $("error").textContent = e.message; }
    busy = false;
  }

  function show(d) {
    $("enter").hidden = true; $("shift").hidden = $("out").hidden = false;
    const next = d.plan[0], here = !d.heading && next && next.stop === d.stop;
    $("lead").textContent = d.heading ? "Drive to" : d.boarding.length ? "Pick up at" : next && !here ? "Next stop" : "Waiting at";
    $("big").textContent = name(d.heading || (next && !d.boarding.length ? next.stop : d.stop));
    $("load").textContent = `${d.load} of ${d.capacity} aboard`;
    $("riders").replaceChildren(...d.boarding.map(r => {
      const mark = aboard => () => act("/riders/" + r.id, { aboard });
      return el("div", { className: "stack", style: "gap:8px;border-bottom:1px solid var(--line);padding-bottom:12px" },
        el("p", {}, el("b", { textContent: `Code ${r.code}` }), ` ${r.party === 1 ? "1 person" : r.party + " people"} to ${name(r.target)}`),
        el("div", { style: "display:grid;grid-template-columns:1fr 1fr;gap:8px" },
          el("button", { className: "btn", textContent: "Aboard", onclick: mark(true) }), el("button", { className: "btn plain", textContent: "Not here", onclick: mark(false) })));
    }));
    $("act").hidden = !!d.boarding.length || (!d.heading && !next);
    $("act").textContent = d.heading ? "I have arrived" : here ? "Show riders at this stop" : "Start driving";
    $("act").onclick = () => act(d.heading ? "/arrive" : "/depart");
    const plan = d.plan;
    $("nextTitle").textContent = plan.length ? "Next stops" : d.boarding.length ? "" : "No trips yet. New ones appear here by themselves.";
    $("strip").replaceChildren(...plan.map(s => el("li", {}, el("b", { textContent: name(s.stop) }),
      el("div", { className: "mute small num", textContent: [minutes(s.in), s.on && `${s.on} getting on`, s.off && `${s.off} getting off`].filter(Boolean).join(", ") }))));
    map?.setStops(config.services[d.service].stops, next ? [next.stop] : []);
    map?.setBuses([{ id: d.bus, service: d.service, at: d.at }]); map?.setPath(d.path);
  }

  function startGps() {
    if (!navigator.geolocation || !window.isSecureContext) { $("gps").textContent = "Live GPS needs a secure (https) address. Arrival times use the planned speed instead."; return; }
    watch = navigator.geolocation.watchPosition(p => {
      $("gps").textContent = "Sharing this phone's location while you are on shift.";
      if (!shift || Date.now() - lastSent < 4000) return;
      lastSent = Date.now(); call("/position", { method: "POST", body: { lat: p.coords.latitude, lon: p.coords.longitude } }).catch(() => {});
    }, () => { $("gps").textContent = "Location is off. Arrival times use the planned speed instead."; }, { enableHighAccuracy: true });
  }
  $("out").onclick = async () => { try { await call("/sign-out", { method: "POST" }); leave(); } catch (e) { e.status === 401 ? leave() : $("error").textContent = e.message; } };

  fillBuses(); if (shift) startGps();
  repeat(async () => {
    if (!shift || busy) return;
    try { const d = await call(""); if (!busy && shift) show(d); }
    catch (e) { e.status === 401 ? leave(e.message) : $("error").textContent = e.message; }
  }, 2000);
})();
