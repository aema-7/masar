"use strict";
(async () => {
  let config, token = saved.get("control"), selected = null, filled = false, latest = null;
  while (!config) {
    try { config = await api("/api/config"); $("enterError").textContent = ""; }
    catch (e) { $("enterError").textContent = e.message; await new Promise(r => setTimeout(r, 3000)); }
  }
  $("campus").textContent = config.campus; $("sim").hidden = !config.demo;
  const names = Object.keys(config.services), name = id => id === "METRO" ? "Metro Station" : `${id}, ${config.stops[id].name}`;
  const map = await makeMap($("map"), config, { onBus: id => { selected = id; draw(latest); route(); } }).catch(e => { $("mapNote").textContent = e.message; return null; });
  const call = (path, options = {}) => api("/api/control" + path, { ...options, headers: { "X-Token": token } });

  $("enter").onsubmit = async event => {
    event.preventDefault();
    try { token = (await api("/api/control/sign-in", { method: "POST", body: { pin: $("pin").value } })).token; saved.set("control", token); $("enterError").textContent = ""; await refresh(); }
    catch (e) { $("enterError").textContent = e.message; }
  };

  $("head").append(el("th", { textContent: "Last hour" }), ...names.map(n => el("th", {}, el("span", { className: "key " + n }), config.services[n].label.replace(" service", ""))));
  const rows = [["Riders waiting", s => s.waiting], ["Riders aboard", s => s.aboard], ["Buses moving", s => `${s.moving} of ${s.buses}`],
    ["Drivers signed in", s => s.drivers], ["Trips completed", s => s.completed], ["Average wait", s => minutes(s.avg_wait)],
    ["Wait for the slowest 5%", s => minutes(s.slow_wait)], ["Average ride", s => minutes(s.avg_ride)], ["Distance since start-up", s => s.km + " km"]];
  const cells = rows.map(([label]) => { const c = names.map(() => el("td")); $("stats").append(el("tr", {}, el("td", { textContent: label }), ...c)); return c; });

  for (const x of [1, 5, 10, 20]) $("speed").append(el("label", {}, el("input", { type: "radio", name: "speed", value: x, onchange: () => change({ speed: x }) }), x + "x"));
  $("fields").append(el("span"), ...names.map(n => el("span", { className: "small", style: "text-align:right", textContent: config.services[n].label.replace(" service", "") })));
  for (const [key, label, max] of [["rates", "Simulated riders per hour", 1500], ["buses", "Buses", 60]])
    $("fields").append(el("span", { textContent: label }), ...names.map(n => el("input", { type: "number", id: key + n, min: key === "buses" ? 1 : 0, max, ariaLabel: `${label}, ${config.services[n].label}` })));
  const read = key => Object.fromEntries(names.map(n => [n, Math.round(Number($(key + n).value)) || 0]));
  $("apply").onclick = () => change({ rates: read("rates"), buses: read("buses") });
  async function change(body) {
    try { $("error").textContent = ""; draw(await call("/settings", { method: "POST", body })); }
    catch (e) { $("error").textContent = e.message; $("error").scrollIntoView({ block: "nearest" }); if (latest) setSpeed(latest.speed); }
  }
  const setSpeed = v => { for (const i of $("speed").querySelectorAll("input")) i.checked = Number(i.value) === v; };

  function draw(d) {
    if (!d) return; latest = d;
    $("enter").hidden = true; $("room").hidden = false;
    rows.forEach(([, value], i) => names.forEach((n, j) => { cells[i][j].textContent = value(d.services[n]); }));
    if (!filled) { filled = true; for (const n of names) { $("rates" + n).value = d.services[n].rate; $("buses" + n).value = d.services[n].buses; } preset(); }
    setSpeed(d.speed); $("mapNote").textContent = d.map_status;
    map?.setBuses(d.buses.map(b => ({ ...b, idle: !b.moving && !b.load && !b.plan.length })), selected);
    const queue = {}; for (const q of Object.values(d.queue)) for (const [s, n] of Object.entries(q)) queue[s] = (queue[s] || 0) + n;
    map?.setQueue(queue);
    const bus = d.buses.find(b => b.id === selected);
    $("busInfo").hidden = !bus;
    if (!bus) { selected = null; map?.setPath([]); return; }
    $("busTitle").textContent = `Bus ${bus.id}, ${bus.load} of ${bus.capacity} aboard${bus.driver ? ", driver signed in" : ""}`;
    $("busStrip").replaceChildren(...(bus.plan.length ? bus.plan.slice(0, 8).map(s => el("li", {}, el("b", { textContent: name(s.stop) }),
      el("div", { className: "mute small num", textContent: [minutes(s.in), s.on && `${s.on} getting on`, s.off && `${s.off} getting off`].filter(Boolean).join(", ") })))
      : [el("li", { textContent: `Parked at ${name(bus.stop)}` })]));
  }
  $("busClose").onclick = () => { selected = null; draw(latest); };
  async function route() { if (!selected) return; const id = selected; try { const r = await call(`/buses/${id}/route`); if (selected === id) map?.setPath(r.path); } catch { /* next refresh */ } }

  const usual = { men: [300, 15, 10], women: [900, 42, 21] };
  names.forEach((n, i) => $("cService").append(el("label", {}, el("input", { type: "radio", name: "cs", value: n, checked: !i, onchange: preset }), config.services[n].label)));
  const chosen = () => document.querySelector("[name=cs]:checked").value;
  function preset() { const [a, b, c] = usual[chosen()] || [200, config.services[chosen()].lines * 2, config.services[chosen()].lines]; $("cRate").value = a; $("cFixed").value = b; $("cDemand").value = c; }
  $("compare").onsubmit = async event => {
    event.preventDefault(); $("cRun").disabled = true; $("cRun").textContent = "Running…"; $("cError").textContent = "";
    try {
      const r = await call("/compare", { method: "POST", body: { service: chosen(), per_hour: Number($("cRate").value), fixed_buses: Number($("cFixed").value), demand_buses: Number($("cDemand").value), rush: $("cRush").checked } });
      const top = Math.max(r.fixed.total_min, r.on_demand.total_min), both = [r.fixed, r.on_demand];
      const bar = (label, x) => el("div", {}, el("p", { className: "num", textContent: `${label}: ${x.total_min} min` }),
        el("div", { className: "bar", role: "img", ariaLabel: `${x.wait_min} minutes waiting, ${x.ride_min} minutes riding` },
          el("i", { className: "wait", style: `width:${x.wait_min / top * 100}%` }), el("i", { style: `width:${x.ride_min / top * 100}%` })));
      const row = (label, f) => el("tr", {}, el("td", { textContent: label }), ...both.map(x => el("td", { textContent: f(x) })));
      $("result").replaceChildren(bar("Fixed lines", r.fixed), bar("On request", r.on_demand),
        el("p", { className: "small mute", textContent: "Average time per rider: waiting (light) plus riding (dark)." }),
        el("table", { className: "num" }, el("thead", {}, el("tr", {}, el("th"), el("th", { textContent: "Fixed" }), el("th", { textContent: "On request" }))),
          el("tbody", {}, row("Buses", x => x.buses), row("Wait", x => x.wait_min + " min"), row("Ride", x => x.ride_min + " min"), row("Slowest 5% of trips", x => `over ${x.slow_min} min`),
            row("Distance per hour", x => x.km_per_hour + " km"), row("Diesel per hour", x => x.litres_per_hour + " L"), row("CO₂ per hour", x => x.co2_kg_per_hour + " kg"))),
        el("p", { className: "small mute", textContent: `Based on ${r.riders} simulated riders. Assumes 20 km/h, full-size diesel buses at 45 L/100 km, and trips spread evenly between stops the fixed lines connect.` }));
      $("result").hidden = false; $("result").scrollIntoView({ block: "nearest" });
    } catch (e) { $("cError").textContent = e.message; }
    $("cRun").disabled = false; $("cRun").textContent = "Run comparison";
  };

  async function refresh() {
    try { draw(await call("")); $("error").textContent = ""; await route(); }
    catch (e) {
      if (e.status === 401) { token = null; saved.set("control", null); $("room").hidden = true; $("enter").hidden = false; }
      else $("error").textContent = e.message;
    }
  }
  repeat(async () => { if (token) await refresh(); }, 1000);
})();
