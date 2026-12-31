"use strict";
(async () => {
  let config;
  while (!config) {
    try { config = await api("/api/config"); $("askError").textContent = ""; }
    catch (e) { $("askError").textContent = e.message; await new Promise(r => setTimeout(r, 3000)); }
  }
  $("campus").textContent = config.campus;
  let service = saved.get("service");
  if (!config.services[service]) service = null;
  let trip = saved.get("trip"), next = "origin", fitted = null, quoting = 0;
  const stopName = id => id === "METRO" ? "Metro Station" : `${id}, ${config.stops[id].name}`;

  const map = await makeMap($("map"), config, { onStop: id => {
    if (trip || !service || !config.services[service].stops.includes(id)) return;
    $(next).value = id; next = next === "origin" ? "target" : "origin"; changed();
  } }).catch(e => { $("askError").textContent = e.message; return null; });

  for (const [id, s] of Object.entries(config.services))
    $("services").append(el("label", {}, el("input", { type: "radio", name: "service", value: id, checked: id === service,
      onchange: () => { service = id; saved.set("service", id); fillStops(); changed(); } }), s.label));
  for (let n = 1; n <= 6; n++) $("party").append(el("option", { value: n, textContent: n }));

  function fillStops() {
    const ids = service ? config.services[service].stops : [];
    for (const name of ["origin", "target"]) {
      const old = $(name).value;
      $(name).replaceChildren(el("option", { value: "", textContent: service ? "Choose a stop" : "Choose a service first" }),
        ...ids.map(id => el("option", { value: id, textContent: `${stopName(id)}  ${config.stops[id].name_ar}` })));
      if (ids.includes(old)) $(name).value = old;
      $(name).disabled = !service;
    }
  }
  const body = () => ({ service, origin: $("origin").value, target: $("target").value, party: Number($("party").value) });

  async function changed() {
    const b = body(), mine = ++quoting;
    map?.setStops(service ? config.services[service].stops : Object.keys(config.stops), [b.origin, b.target]);
    $("askError").textContent = ""; $("send").disabled = true;
    if (!b.origin || !b.target) { $("quote").textContent = "Choose both stops to see when a bus can reach you."; return; }
    if (b.origin === b.target) { $("quote").textContent = "Those are the same stop. Pick two different ones."; return; }
    try {
      const q = await api("/api/quote", { method: "POST", body: b });
      if (mine !== quoting) return;
      $("quote").textContent = `A bus can be there in ${q.wait < 45 ? "under a minute" : "about " + minutes(q.wait)}. The ride takes ${minutes(q.ride)}.`;
      $("send").disabled = false;
    } catch (e) { if (mine === quoting) { $("quote").textContent = ""; $("askError").textContent = e.message; } }
  }
  for (const name of ["origin", "target", "party"]) $(name).onchange = () => { if (name !== "party") next = name === "origin" ? "target" : "origin"; changed(); };

  $("near").onclick = () => {
    if (!service) { $("askError").textContent = "Choose a service first."; return; }
    if (!navigator.geolocation) { $("askError").textContent = "This browser cannot share your location. Choose a stop from the list."; return; }
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      const far = id => Math.hypot(config.stops[id].lat - coords.latitude, (config.stops[id].lon - coords.longitude) * .9);
      const best = config.services[service].stops.reduce((a, b) => far(b) < far(a) ? b : a);
      if (far(best) > .02) { $("askError").textContent = "You seem to be off campus. Choose a stop from the list."; return; }
      $("origin").value = best; next = "target"; changed();
    }, () => { $("askError").textContent = "Your location is not available. Choose a stop from the list."; }, { timeout: 8000 });
  };

  $("ask").onsubmit = async event => {
    event.preventDefault(); $("send").disabled = true;
    try {
      const t = await api("/api/trips", { method: "POST", body: body() });
      trip = { id: t.id, secret: t.secret }; saved.set("trip", trip); fitted = null; show(t); document.querySelector(".panel").scrollTop = 0;
    } catch (e) { $("askError").textContent = e.message; $("send").disabled = false; }
  };

  function show(t) {
    $("ask").hidden = true; $("trip").hidden = false; $("tripError").textContent = "";
    const live = t.status === "assigned" || t.status === "onboard";
    $("cancel").hidden = t.status !== "assigned" || t.at_stop; $("again").hidden = live;
    $("code").hidden = t.status !== "assigned";
    $("code").replaceChildren(el("small", { textContent: "Your code" }), t.code);
    const to = stopName(t.target), from = stopName(t.origin);
    const text = {
      assigned: t.at_stop ? [`Bus ${t.bus} is at your stop`, "Get on now", `Show your code to the driver at ${from}.`]
        : [`Bus ${t.bus} reaches ${t.origin === "METRO" ? "the metro" : t.origin} in`, minutes(t.pickup_in), `Wait at ${from}. You should reach ${to} ${minutes(t.dropoff_in - t.pickup_in)} after getting on.`],
      onboard: ["You arrive in", minutes(t.dropoff_in), `Get off at ${to}.`],
      done: ["You have arrived", stopName(t.target).split(",")[0], t.waited === undefined ? "" : `You waited ${minutes(t.waited)} and rode for ${minutes(t.rode)}.`],
      cancelled: ["Trip cancelled", "No bus is coming", "Request a new bus whenever you are ready."],
      no_show: ["The bus left without you", "Trip closed", `The driver did not find you at ${from}. Request another bus if you still need one.`],
      interrupted: ["Trip interrupted", "Request again", "The service stopped while your trip was open."],
    }[t.status];
    $("lead").textContent = text[0]; $("big").textContent = text[1]; $("explain").textContent = text[2];
    const goal = t.status === "assigned" ? t.origin : t.target;
    $("strip").replaceChildren(...(live && !t.at_stop ? [
      el("li", { className: "bus" }, el("b", { textContent: `Bus ${t.bus} now` })),
      ...t.stops_before.map(s => el("li", { textContent: stopName(s) })),
      el("li", { className: "me" }, el("b", { textContent: stopName(goal) }), el("div", { className: "mute small", textContent: t.status === "assigned" ? "Your pickup" : "Your stop" })),
    ] : []));
    map?.setStops(config.services[t.service].stops, live ? [t.origin, t.target] : []);
    map?.setBuses(live ? [{ id: t.bus, service: t.service, at: t.bus_at }] : []);
    map?.setPath(live ? t.path : []);
    if (live && fitted !== t.status + t.bus) {
      fitted = t.status + t.bus;
      map?.fit([t.bus_at, ...[t.origin, t.target].map(s => [config.stops[s].lat, config.stops[s].lon])]);
    }
  }

  const headers = () => ({ "X-Secret": trip.secret });
  $("cancel").onclick = async () => {
    try { show(await api("/api/trips/" + trip.id, { method: "DELETE", headers: headers() })); saved.set("trip", null); }
    catch (e) { $("tripError").textContent = e.message; }
  };
  $("again").onclick = () => {
    trip = null; saved.set("trip", null); $("trip").hidden = true; $("ask").hidden = false; map?.setBuses([]); map?.setPath([]); changed();
  };

  fillStops(); changed();
  repeat(async () => {
    if (!trip) { if (!document.hidden && !$("send").disabled) await changed(); return; }
    const asked = trip;
    try {
      const t = await api("/api/trips/" + asked.id, { headers: headers() });
      if (trip === asked) { show(t); if (!["assigned", "onboard"].includes(t.status)) saved.set("trip", null); }
    } catch (e) {
      if (trip !== asked) return;
      if (e.status === 404) { trip = null; saved.set("trip", null); $("trip").hidden = true; $("ask").hidden = false; changed(); }
      else $("tripError").textContent = e.message;
    }
  }, 2000);
})();
