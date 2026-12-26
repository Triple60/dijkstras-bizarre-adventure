"use strict";

const $ = (id) => document.getElementById(id);
const form = $("form");
const isoDay = (offset) => {
  const day = new Date();
  day.setDate(day.getDate() + offset);
  return new Date(day - day.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};

let search = null;
let groups = new Map();
let failures = [];

function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

const money = (amount, currency) => {
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
  } catch {
    return `${currency} ${amount.toFixed(2)}`;
  }
};
const showDate = (iso) =>
  new Date(`${iso.slice(0, 10)}T12:00`).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const codes = (text) => text.toUpperCase().split(/[\s,]+/).filter(Boolean);

function setStatus(text) {
  $("status").replaceChildren(el("p", "", text));
}

function legRow(leg, currency) {
  const link = el("a", "", "Check on Google Flights");
  link.href = leg.url;
  link.target = "_blank";
  link.rel = "noreferrer";
  const lines = leg.segments.map((s) => {
    const nextDay = s.arrives.slice(0, 10) === s.departs.slice(0, 10) ? "" : ` (${showDate(s.arrives)})`;
    return el("div", "", `${s.origin} ${s.departs.slice(11)} → ${s.destination} ${s.arrives.slice(11)}${nextDay}, ${s.airline} ${s.number}`);
  });
  if (!lines.length) lines.push(el("div", "", `${leg.origin} → ${leg.destination}, estimated price, times not checked`));
  return el("div", "leg",
    el("span", "", el("strong", "", showDate(leg.date)), ...lines, link),
    el("span", "", money(leg.price, currency)));
}

function routeCard(route) {
  const card = el("div", "route", el("h3", "", money(route.cost, route.currency)));
  route.legs.forEach((leg, i) => {
    card.append(legRow(leg, route.currency));
    if (i < route.nights.length) {
      card.append(el("p", "stay", `${plural(route.nights[i], "night")} in ${route.cities[i + 1]}`));
    }
  });
  return card;
}

function addRoute(route) {
  const key = route.airports.join("-");
  let group = groups.get(key);
  if (!group) {
    const count = el("small", "");
    const price = el("span", "");
    const node = el("details", "group",
      el("summary", "",
        el("span", "path", route.airports.join(" → "), el("small", "", route.cities.join(", "))),
        el("span", "price", price, count)));
    group = { node, price, count, routes: 0, lowest: Infinity };
    groups.set(key, group);
    $("results").append(node);
  }
  group.routes += 1;
  group.lowest = Math.min(group.lowest, route.cost);
  group.price.textContent = `from ${money(group.lowest, route.currency)}`;
  group.count.textContent = plural(group.routes, "option");
  group.node.append(routeCard(route));
}

function addNote(text) {
  $("notes").append(el("p", "note", text));
}

function handle({ kind, value }) {
  if (kind === "route") addRoute(value);
  if (kind === "warning") failures.push(value);
  if (kind === "error") { setStatus("The search failed."); addNote(value); }
  if (kind === "progress") {
    setStatus(`Checking ${value.message} (lookup ${value.lookups} of at most ${value.limit})`);
    $("bar").max = value.limit;
    $("bar").value = value.lookups;
  }
  if (kind === "done") {
    setStatus(value.routes
      ? `Found ${plural(value.routes, "route")} using ${plural(value.lookups, "price lookup")}.`
      : "No routes found. Try a larger budget, more stops or different dates.");
    if (value.notes.length) addNote(`Some routes may be missing. ${value.notes.join(". ")}.`);
    if (failures.length) {
      const list = el("details", "note", el("summary", "", "Failed lookups"));
      failures.forEach((text) => list.append(el("div", "", text)));
      $("notes").append(list);
    }
  }
}

function setRunning(running) {
  $("go").disabled = running;
  $("stop").hidden = !running;
  $("stop").disabled = false;
  $("bar").hidden = !running;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (response.ok) return body;
  const detail = Array.isArray(body.detail)
    ? body.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ")
    : body.detail;
  throw new Error(detail);
}

async function follow(id) {
  let after = 0;
  for (;;) {
    const { events, done } = await api(`/api/searches/${id}?after=${after}`);
    events.forEach(handle);
    after += events.length;
    if (done) return;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = new FormData(form);
  const number = (name) => (data.get(name) === "" ? null : Number(data.get(name)));
  const request = {
    origin: data.get("origin").trim().toUpperCase(),
    destination: data.get("destination").trim().toUpperCase(),
    start: data.get("start"),
    end: data.get("end"),
    budget: number("budget"),
    currency: data.get("currency").toUpperCase(),
    exclude: codes(data.get("exclude")),
    only: codes(data.get("only")),
    allow_layovers: data.has("allow_layovers"),
    all_flights: data.has("all_flights"),
  };
  for (const name of ["max_stops", "min_nights", "max_nights", "max_airports", "max_lookups", "max_results"]) {
    request[name] = number(name);
  }
  groups = new Map();
  failures = [];
  $("results").replaceChildren();
  $("notes").replaceChildren();
  $("bar").removeAttribute("value");
  setStatus("Starting…");
  setRunning(true);
  try {
    search = (await api("/api/searches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    })).id;
    await follow(search);
  } catch (error) {
    setStatus("The search could not continue.");
    addNote(error.message);
  } finally {
    setRunning(false);
  }
});

$("stop").addEventListener("click", () => {
  $("stop").disabled = true;
  api(`/api/searches/${search}`, { method: "DELETE" }).catch((error) => addNote(error.message));
});

function updateHint() {
  const days = Math.round((new Date(form.end.value) - new Date(form.start.value)) / 86400000) + 1;
  const lookups = days * (Number(form.max_stops.value) ? 2 : 1);
  const limit = Number(form.max_lookups.value);
  $("hint").textContent = !(days > 0) ? "" : lookups > limit
    ? `${days} days needs at least ${lookups} price lookups. Shorten the dates or raise the limit under More options.`
    : `Searching ${plural(days, "day")}. Longer date ranges take longer.`;
}
form.addEventListener("input", updateHint);

form.start.min = form.end.min = isoDay(0);
form.start.value = isoDay(30);
form.end.value = isoDay(39);
updateHint();

api("/api/config").then(({ demo, airports }) => {
  $("demo").hidden = !demo;
  $("airports").append(...airports.map(({ code, label }) => {
    const option = el("option", "", label);
    option.value = code;
    return option;
  }));
}).catch((error) => addNote(error.message));
