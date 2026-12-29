/* Lighthouse board. Reads Fresnel's /v1/snapshot and displays it. No status logic lives here:
   every status shown was computed by the relay. All content is inserted as text, never HTML. */
(function () {
  "use strict";

  const RELAY = (window.LIGHTHOUSE_RELAY || "").replace(/\/+$/, "");
  // With no relay URL set, the snapshot is fetched relative to this page, so the board works at / or under
  // a reverse-proxy prefix such as /fresnel/ without editing anything.
  const SNAPSHOT_URL = RELAY ? RELAY + "/v1/snapshot" : "v1/snapshot";
  const METRICS_URL = RELAY ? RELAY + "/v1/metrics" : "v1/metrics";
  const PREF_KEY = "lighthouse.prefs";
  const INTERVALS = [[0, "Off"], [1, "1m"], [5, "5m"], [15, "15m"], [30, "30m"], [60, "1h"]];
  const TITLES = {
    brief: "Keeper's Log", local: "Local", water: "Water", airfire: "Air & fire", transport: "Airports & weather", airspace: "Local airspace", military: "Military aircraft", relay: "Relay", grid: "Power grid", supply: "Supply chain", finance: "Finance", federal: "Federal actions", headlines: "Headlines",
    space: "Space weather", threat: "Threat level", transit: "Transit & roads", tropical: "Tropical", cyber: "Cyber", health: "Health",
    recalls: "Recalls", travel: "Travel advice", hazards: "Global hazards", geo: "Internet outages", cloud: "Cloud & services",
  };
  const DEFAULT_ORDER = ["brief", "threat", "transit", "local", "water", "airfire", "transport", "airspace", "military", "grid", "supply", "finance", "federal", "space", "tropical", "cyber", "cloud", "health", "recalls", "travel", "hazards", "geo", "headlines"];
  // Tabs group the panels by theme. A panel that is in no group still appears, under "Other", so a new source is never hidden.
  // The Keeper's Log (brief) is pinned above the tabs. The "All" tab is the whole board in one page.
  const GROUPS = [
    { id: "now", label: "Now", panels: ["threat", "transit", "local", "water", "airfire", "tropical"] },
    { id: "aviation", label: "Aviation", panels: ["transport", "airspace", "military"] },
    { id: "relay", label: "Relay", panels: ["relay"] },
    { id: "infra", label: "Infrastructure", panels: ["grid", "supply", "finance", "federal", "cyber", "cloud", "space"] },
    { id: "health", label: "Health", panels: ["health", "recalls"] },
    { id: "world", label: "World", panels: ["travel", "hazards", "geo", "headlines"] },
  ];
  const STATE_TEXT = { nominal: "● NOMINAL", active: "▲ ACTIVE", unknown: "? UNKNOWN", info: "ℹ INFO" };
  const SEVERITY = { Unknown: 0, Minor: 1, Moderate: 2, Severe: 3, Extreme: 4 };

  // ---------- small helpers ----------
  const $ = (id) => document.getElementById(id);

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  function safeUrl(u) {
    try {
      const x = new URL(u);
      return x.protocol === "https:" || x.protocol === "http:" ? x.href : null;
    } catch (_) {
      return null;
    }
  }

  const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
  const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—");
  const within = (dateStr, days) => Date.now() - Date.parse(dateStr) < days * 864e5;

  // ---------- preferences (this browser only) ----------
  function loadPrefs() {
    const base = { interval: 5, hidden: [], order: [], tab: "" };
    try {
      const p = JSON.parse(localStorage.getItem(PREF_KEY) || "null");
      if (!p) return base;
      if (INTERVALS.some(([m]) => m === p.interval)) base.interval = p.interval;
      if (Array.isArray(p.hidden)) base.hidden = p.hidden.filter((x) => typeof x === "string");
      if (typeof p.tab === "string") base.tab = p.tab;
      if (Array.isArray(p.order)) base.order = p.order.filter((x) => typeof x === "string");
    } catch (_) { /* storage blocked or corrupt: use defaults */ }
    return base;
  }
  const prefs = loadPrefs();
  function savePrefs() {
    try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (_) { /* ignore */ }
  }

  // ---------- place and owner key (this browser only) ----------
  // A ZIP code makes the relay show local data for that place. An owner key, if you have one, lifts the visitor limits.
  // Both live in this browser and are sent to the relay as headers, never in the address, so they stay out of server logs.
  const ZIP_KEY = "lighthouse.zip", OWNER_KEY = "lighthouse.owner";
  const mem = {};
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return mem[k] || null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) { mem[k] = v; } },
    del(k) { try { localStorage.removeItem(k); } catch (_) { delete mem[k]; } },
  };
  const zipOf = (s) => { const m = /^\s*(\d{5})(?:-\d{4})?\s*$/.exec(String(s || "")); return m ? m[1] : null; };
  // A link such as https://board.example/#key=abc or #zip=64111 is read once, saved, and removed from the address bar.
  function readFragment() {
    if (!location.hash || location.hash.length < 2) return false;
    const q = new URLSearchParams(location.hash.slice(1));
    let used = false;
    if (/^[A-Za-z0-9_-]{8,128}$/.test(q.get("key") || "")) { store.set(OWNER_KEY, q.get("key")); used = true; }
    if (zipOf(q.get("zip"))) { store.set(ZIP_KEY, zipOf(q.get("zip"))); used = true; }
    if (used) { try { history.replaceState(null, "", location.pathname + location.search); } catch (_) { /* ignore */ } }
    return used;
  }
  readFragment();
  const place = { zip: zipOf(store.get(ZIP_KEY)), key: store.get(OWNER_KEY) };

  // ---------- state ----------
  const state = { snap: null, etag: null, lastOk: null, error: null, notice: null, fast: 0, nextAt: null, loading: false, visible: [], refocus: null, setupOpen: false, folds: {}, metrics: null, metricsLoading: false };
  let dragId = null;

  // ---------- row renderers, one per source ----------
  function row(label, value, o) {
    o = o || {};
    const url = o.url ? safeUrl(o.url) : null;
    const cls = "row" + (o.tone ? " t-" + o.tone : "") + (o.stale ? " stale" : "") + (o.stack ? " stack" : "");
    const kids = [h("span", { class: "k" }, label), h("span", { class: "v" }, value)];
    return url ? h("a", { class: cls, href: url, target: "_blank", rel: "noopener" }, kids) : h("div", { class: cls }, kids);
  }

  // A collapsible group of rows. It remembers whether it is open across refreshes, and starts closed.
  function fold(key, label, value, rows, o) {
    o = o || {};
    const det = h("details", { class: "fold" + (o.tone ? " t-" + o.tone : "") },
      h("summary", { class: "row" }, h("span", { class: "k" }, label), h("span", { class: "v" }, value)),
      h("div", { class: "fold-body" }, rows));
    if (state.folds[key]) det.setAttribute("open", "");
    det.addEventListener("toggle", () => { state.folds[key] = det.open; });
    return det;
  }

  // Items that need attention stay visible; the quiet ones go into one collapsed group.
  function quietFold(key, label, noun, items, needsAttention, one) {
    const shown = items.filter(needsAttention), rest = items.filter((a) => !needsAttention(a));
    if (rest.length <= 3) return items.map(one);
    const word = shown.length ? `${rest.length} more ${noun}` : `${rest.length} ${noun}`;
    return shown.map(one).concat([fold(key, label, `${word} · none flagged`, rest.map(one))]);
  }
  const airportFold = (key, label, airports, needsAttention, one) => quietFold(key, label, "airports", airports, needsAttention, one);

  const outlookRows = (e, d, label) => d.days.every((day) => !day.unchecked && !day.category)
    ? [row(label, `No risk area · next ${d.days.length} days`, { url: e.source_url, tone: "ok" })]
    : d.days.map((day) => {
    const name = `${label} · ${day.when}`;
    if (day.unchecked) return row(name, "Not available", { url: e.source_url, tone: "unknown" });
    if (!day.category) return row(name, "No risk area", { url: e.source_url, tone: "ok" });
    const text = day.category.charAt(0).toUpperCase() + day.category.slice(1);
    return row(name, day.rank ? `${text} risk` : text, { url: e.source_url, tone: day.active ? "active" : null });
  });

  // The fuller FAA picture (closure windows, delay programs, runways, deicing, en-route programs, planned reroutes). Each part can be
  // missing on its own; the relay names what it could not read.
  function faaDetail(e, dt) {
    if (!dt) return { airports: [], rest: [] };
    const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const zt = (iso) => { const t = new Date(iso); return isNaN(t) ? "?" : `${t.getUTCDate()} ${mon[t.getUTCMonth()]} ${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")}Z`; };
    const span = (a, b) => `${zt(a)} to ${zt(b)}`;
    const rows = [], rest = [];
    Object.keys(dt.airports || {}).sort().forEach((code) => {
      const a = dt.airports[code];
      (a.notices || []).forEach((n) => rows.push(row(`${code} ${n.kind}`, `${clip(n.text, 60)} · ${span(n.start, n.end)}`, { url: e.source_url, stack: true })));
      if (a.ground_delay) {
        const g = a.ground_delay;
        rows.push(row(`${code} delay program`, [g.cause, g.avg != null ? `avg ${g.avg}m` : null, g.max != null ? `max ${g.max}m` : null, span(g.start, g.end), g.center, g.scope].filter(Boolean).join(" · "), { url: g.advisory || e.source_url, stack: true, tone: "active" }));
      }
      if (a.config) rows.push(row(`${code} runways`, `in ${a.config.arrival || "?"} · out ${a.config.departure || "?"}` + (a.config.aar != null ? ` · ${a.config.aar}/h` : ""), { url: e.source_url }));
      if (a.deicing) rows.push(row(`${code} deicing`, `since ${zt(a.deicing.since)}`, { url: e.source_url }));
    });
    (dt.enroute || []).forEach((p) => rest.push(row(`En-route ${p.name}`, [p.cause, p.avg != null ? `avg ${p.avg}m` : null, span(p.start, p.end)].filter(Boolean).join(" · "), { url: e.source_url, stack: true })));
    if (dt.plan && dt.plan.count) {
      const items = dt.plan.items.map((x) => row(x.time || "", x.text, { url: dt.plan.link || e.source_url }));
      rest.push(fold("faa_plan", "Planned reroutes", `${dt.plan.count} expected`, items));
    }
    if (dt.missing && dt.missing.length) rest.push(row("FAA detail", `unavailable: ${dt.missing.join(", ")}`, { url: e.source_url, tone: "unknown" }));
    return { airports: rows, rest };
  }

  const RENDER = {
    tfl_status(e, d) {
      const rows = d.trouble.map((l) => row(l.name, l.status + (l.reason ? " · " + clip(l.reason, 70) : ""), { url: e.source_url, tone: "active" }));
      if (!d.trouble.length) rows.push(row("Rail", `Good service on ${d.lines.length} lines`, { url: e.source_url, tone: "ok" }));
      if (!d.roads_checked) return rows;
      d.corridors.forEach((c) => rows.push(row(c.road, c.status, { url: "https://tfl.gov.uk/traffic/status", tone: "active" })));
      if (!d.roads.length && !d.corridors.length) return rows.concat([row("Roads", "No serious disruption", { url: "https://tfl.gov.uk/traffic/status", tone: "ok" })]);
      return rows.concat(d.roads.slice(0, 6).map((r) =>
        row(r.closure ? "Closure" : r.level, clip(r.where, 52) + (r.category ? " · " + r.category : ""), { url: "https://tfl.gov.uk/traffic/status", tone: r.level === "Serious" || r.level === "Severe" ? "active" : null })));
    },
    met_office_warnings(e, d) {
      if (!d.warnings.length) return [row("Met Office warnings", "None in force", { url: e.source_url, tone: "ok" })];
      return d.warnings.slice(0, 6).map((w) =>
        row(w.colour ? w.colour.charAt(0).toUpperCase() + w.colour.slice(1) : "Warning", clip(w.title, 70), { url: w.url, tone: !w.colour || w.colour !== "yellow" ? "active" : null }));
    },
    met_no_warnings(e, d) {
      if (!d.warnings.length) return [row("MET Norway warnings", "None in force", { url: e.source_url, tone: "ok" })];
      return d.warnings.slice(0, 6).map((w) =>
        row(w.colour ? w.colour.charAt(0).toUpperCase() + w.colour.slice(1) : "Warning", `${w.event} · ${clip(w.area, 44)}` + (w.until ? " · until " + w.until.slice(5, 16).replace("T", " ") : ""),
          { url: w.url, tone: !w.colour || w.colour !== "yellow" ? "active" : null }));
    },
    met_no_forecast(e, d) {
      const dir = (deg) => deg == null ? "" : ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(deg / 45) % 8] + " ";
      const span = (w) => w ? `${w.min} to ${w.max}°C` + (w.wind_max != null ? ` · wind up to ${w.wind_max} m/s` : "") + (w.precip_mm ? ` · ${w.precip_mm} mm` : "") : "";
      const rows = [row("Forecast · now", `${d.now.temp}°C` + (d.now.wind != null ? ` · wind ${dir(d.now.wind_dir)}${d.now.wind} m/s` : ""), { url: e.source_url })];
      if (d.next_24h) rows.push(row("Forecast · next 24 h", span(d.next_24h), { url: e.source_url }));
      if (d.following_24h) rows.push(row("Forecast · following 24 h", span(d.following_24h), { url: e.source_url }));
      return rows;
    },
    nve_varsom(e, d) {
      const lvl = (x) => x == null ? "no forecast" : x === 0 ? "not assessed" : ["", "low", "moderate", "considerable", "high", "very high"][x];
      const rows = d.avalanche.map((a) => {
        const same = a.today === a.tomorrow;
        return row(`Avalanche · ${a.region}`, same ? `${lvl(a.today)} (${a.today ?? "–"}/5) today and tomorrow` : `${lvl(a.today)} today · ${lvl(a.tomorrow)} tomorrow`,
          { url: e.source_url, tone: Math.max(a.today ?? 0, a.tomorrow ?? 0) >= 3 ? "active" : null });
      });
      const hazard = (label, items) => items.map((w) => row(`${label} · ${clip(w.municipality, 30)}`, `${w.name}${w.from ? " · " + w.from.slice(5) + (w.to && w.to !== w.from ? " to " + w.to.slice(5) : "") : ""}`, { url: e.source_url, tone: w.level >= 3 ? "active" : null }));
      if (d.checked_flood && !d.flood.length && !d.landslide.length) rows.push(row("Flood and landslide", "No warnings", { url: e.source_url, tone: "ok" }));
      return rows.concat(hazard("Flood", d.flood), hazard("Landslide", d.landslide));
    },
    avinor_flights(e, d) {
      const hm = (m) => m >= 60 ? `${Math.floor(m / 60)} h${m % 60 ? " " + (m % 60) + " min" : ""}` : `${m} min`;
      const rows = [];
      for (const a of d.airports) {
        const hot = a.cancelled_count >= 4;
        if (a.cancelled_count) rows.push(row(`${a.airport} · cancelled`, clip(a.cancelled.map((f) => `${f.flight} ${f.dir === "A" ? "from" : "to"} ${f.other}`).join(", "), 90) + (a.cancelled_count > a.cancelled.length ? ` · ${a.cancelled_count} in all` : ""), { url: e.source_url, tone: hot ? "active" : null, stack: true }));
        if (a.delayed_count) rows.push(row(`${a.airport} · delayed`, clip(a.delayed.map((f) => `${f.flight} ${hm(f.minutes)}`).join(", "), 90), { url: e.source_url, stack: true }));
      }
      if (!rows.length) rows.push(row("Flights", `No cancellations or delays over ${d.delay_minutes} min · ${d.airports.map((a) => a.airport).join(", ")}`, { url: e.source_url, tone: "ok" }));
      return rows.concat([row("Source", "Flight data from Avinor", { url: e.source_url })]);
    },
    entur_disruptions(e, d) {
      if (!d.notices.length) return [row("Ferries and buses", e.summary, { url: e.source_url, tone: "ok" })];
      const one = (n) => row(clip(n.summary, 60), clip(n.text, 110) + (n.until ? ` · until ${n.until.slice(5, 10)}` : ""), { url: e.source_url, stack: true, tone: n.now && (n.severity === "severe" || n.severity === "verySevere") ? "active" : null });
      return quietFold("entur_disruptions", "Other notices", "notices", d.notices, (n) => n.now && (n.severity === "severe" || n.severity === "verySevere"), one)
        .concat(d.total > d.notices.length ? [row("More", `${d.total - d.notices.length} further notices at Entur`, { url: e.source_url })] : []);
    },
    arva_outages(e, d) {
      const day = (t) => t ? t.slice(5, 10) : "";
      const rows = d.current.map((o) => row(`Outage · ${o.municipality}`, [o.type, o.customers ? `${o.customers} customers` : "", o.until ? `crew by ${day(o.until)}` : ""].filter(Boolean).join(" · ") + (o.text ? " · " + clip(o.text, 90) : ""),
        { url: e.source_url, tone: "active", stack: true }));
      if (!d.current.length) rows.push(row("Arva outages", "No current outages", { url: e.source_url, tone: "ok" }));
      const planned = d.planned.map((p) => row(`Planned · ${p.municipality}`, `${day(p.from)} ${p.from.slice(11, 16)}–${p.until ? p.until.slice(11, 16) : "?"} UTC`, { url: e.source_url }));
      if (planned.length) rows.push(fold("arva_outages", "Planned shutdowns", `${d.planned_total} planned`, planned));
      return rows.concat(d.links.map((l) => row(l.name, "Outage map", { url: l.url })));
    },
    grid_frequency(e, d) {
      const f = (x) => x.toFixed(2);
      return [row(`${d.grid} grid frequency`, `${f(d.hz)} Hz · ${d.window_minutes} min mean ${f(d.mean)} (${f(d.min)} to ${f(d.max)})` + (e.status === "active" ? ` · outside 50 ± ${d.band_hz} Hz` : ""),
        { url: e.source_url, tone: e.status === "active" ? "active" : "ok" })];
    },
    uk_frequency(e, d) { return RENDER.grid_frequency(e, d); },
    uk_power_price(e, d) {
      const hm = (t) => t.slice(11, 16), p = (x) => `£${Math.round(x)}`;
      return [row("Wholesale power · now", `${p(d.now.price)}/MWh`, { url: e.source_url, tone: e.status === "active" ? "active" : null }),
        row("Wholesale power · today so far", `${p(d.today.min)} to ${p(d.today.max)}/MWh · cheapest ${hm(d.today.cheapest)}, dearest ${hm(d.today.dearest)} UTC`, { url: e.source_url }),
        row("Source", "Contains BSC information that is available from Elexon at no charge and which is licensed under the Elexon Public Data Licence.", { url: e.source_url })];
    },
    spot_price(e, d) {
      const hh = (t) => t.slice(11, 16), k = (x) => x.toFixed(2);
      const rows = [row(`Electricity · ${d.zone} now`, `${k(d.now.nok)} NOK/kWh`, { url: e.source_url, tone: e.status === "active" ? "active" : null }),
        row("Electricity · today", `${k(d.today.min)} to ${k(d.today.max)} NOK/kWh · cheapest ${hh(d.today.cheapest)}, dearest ${hh(d.today.dearest)}`, { url: e.source_url })];
      if (d.tomorrow) rows.push(row("Electricity · tomorrow", `${k(d.tomorrow.min)} to ${k(d.tomorrow.max)} NOK/kWh · cheapest ${hh(d.tomorrow.cheapest)}, dearest ${hh(d.tomorrow.dearest)}`, { url: e.source_url }));
      return rows.concat([row("Source", "Strømpriser levert av Hva koster strømmen.no", { url: e.source_url })]);
    },
    barentswatch_ais(e, d) {
      const mix = (a) => ["cargo", "tanker", "passenger", "fishing"].filter((k) => a[k]).map((k) => `${a[k]} ${k}`).join(" · ");
      return d.areas.map((a) => row(a.name, a.total ? `${a.total} vessels · ${a.under_way} under way` + (mix(a) ? " · " + mix(a) : "") : "No vessels reporting", { url: e.source_url, stack: true }))
        .concat([row("Source", "Data levert av BarentsWatch", { url: e.source_url })]);
    },
    ea_floods(e, d) {
      if (!d.items.length) return [row("Flood warnings", "None in England", { url: e.source_url, tone: "ok" })];
      return d.items.slice(0, 6).map((i) =>
        row(["", "Severe", "Warning", "Alert"][i.level], clip(i.name, 44) + (i.county ? " · " + i.county : ""), { url: i.url, tone: i.level <= 2 ? "active" : null }));
    },
    uk_grid(e, d) {
      const top = d.generation.filter((g) => g.pct >= 1).slice(0, 4).map((g) => `${g.fuel} ${Math.round(g.pct)}%`).join(" · ");
      const rows = [row("Carbon intensity", `${d.carbon.value} gCO₂/kWh · ${d.carbon.index}`, { url: e.source_url }), row("Generation", top, { url: e.source_url })];
      if (!d.warnings.length) return rows.concat([row("System warnings", "None", { url: e.source_url, tone: "ok" })]);
      return rows.concat(d.warnings.slice(0, 4).map((w) => row(w.type, clip(w.text, 80), { url: e.source_url, tone: w.serious ? "active" : null })));
    },
    uk_threat_level(e, d) {
      const rows = [row("National", `${d.national.toUpperCase()} · ${d.meaning}`, { url: e.source_url, tone: e.status === "active" ? "active" : null })];
      if (d.northern_ireland) rows.push(row("Northern Ireland-related", `${d.northern_ireland.toUpperCase()} · ${d.northern_ireland_meaning}`, { url: e.source_url }));
      return rows;
    },
    ukhsa_respiratory(e, d) {
      return d.illnesses.map((i) => {
        const dir = i.value > i.previous ? "▲" : i.value < i.previous ? "▼" : "▬";
        return row(i.illness, `${i.value} ${dir} ${i.unit} · week of ${i.date}` + (i.revisable ? " (may be revised)" : ""), { url: e.source_url, tone: i.active ? "active" : null });
      });
    },
    fhi_respiratory(e, d) {
      const wk = (w) => w.replace(/^(\d+)-w0?(\d+)$/, "week $2");
      return d.illnesses.map((i) => {
        const dir = i.value > i.previous ? "▲" : i.value < i.previous ? "▼" : "▬";
        return row(i.illness, `${i.value}% ${dir} positive · ${wk(i.week)} · ${i.tests.toLocaleString()} tests`, { url: e.source_url, tone: i.active ? "active" : null });
      }).concat([row("Source", "MSIS lab database and Reference Laboratory for Influenza, FHI", { url: e.source_url })], (d.links || []).map((l) => row(l.name, "Open page", { url: l.url })));
    },
    gdacs_hazards(e, d) {
      if (!d.events.length) return [row("Global hazards", e.summary, { url: e.source_url, tone: "ok" })];
      const one = (x) => {
        const near = x.relevant && x.distance_km != null && x.distance_km < 2000 ? `${x.distance_km} km away` : "";
        const detail = [x.level, clip(x.country, 28), clip(x.severity, 34), near, x.date.slice(5)].filter(Boolean).join(" · ");
        return row(x.type_label, detail, { url: x.url, tone: x.active ? "active" : null });
      };
      return quietFold("gdacs_hazards", "Other alerts", "alerts", d.events, (x) => x.active, one);
    },
    fcdo_travel_advice(e, d) {
      const hot = (c) => c.countrywide || c.recent;
      const one = (c) => {
        const text = c.warnings.length ? c.warnings[0] : "No warnings";
        const note = c.recent && c.change ? ` · ${clip(c.change, 70)}` : ` · updated ${c.changed}`;
        return row(c.country, text + note, { url: c.url, tone: hot(c) ? "active" : null });
      };
      const shown = d.countries.filter(hot), rest = d.countries.filter((c) => !hot(c));
      if (!rest.length) return shown.map(one);
      const word = `${rest.length} ${rest.length === 1 ? "country" : "countries"}`;
      return shown.map(one).concat([fold("fcdo_travel_advice", "Travel advice", `${word}${shown.length ? " more" : ""} · no changes`, rest.map(one))]);
    },
    fsa_alerts(e, d) {
      if (!d.alerts.length) return [row("Food alerts", e.summary, { url: e.source_url, tone: "ok" })];
      return d.alerts.slice(0, 5).map((a) => row(`${a.kind_label} · ${a.date}`, clip(a.title, 80), { url: a.url, tone: a.kind === "FAFA" ? "active" : null }));
    },
    nws_alerts(e, d) {
      if (!d.alerts.length) return [row("NWS alerts", "None active", { url: e.source_url, tone: "ok" })];
      return d.alerts.slice(0, 6).map((a) =>
        row(a.event, clip(a.area, 60), { url: e.source_url, tone: (SEVERITY[a.severity] || 0) >= 2 ? "active" : null }));
    },
    openfema(e, d) {
      if (!d.declarations.length) return [row("FEMA declarations", "None this year", { url: e.source_url, tone: "ok" })];
      return d.declarations.slice(0, 4).map((x) =>
        row(`${x.type_label} ${x.number}`, `${clip(x.title, 40)} · ${x.declared}`, { url: x.url, tone: within(x.declared, 30) ? "active" : null }));
    },
    usgs_quakes(e, d) {
      if (!d.quakes.length) return [row("Earthquakes", e.summary, { url: e.source_url, tone: "ok" })];
      return d.quakes.slice(0, 5).map((q) => row(`M${q.mag}`, clip(q.place, 50), { url: q.url }));
    },
    usgs_gauges(e, d) {
      if (!d.gauges.length) return [row("Stream gauges", e.summary, { url: e.source_url })];
      const one = (g) => {
        const c = g.change_24h_ft;
        return row(clip(g.name, 42), `${g.height_ft.toFixed(2)} ft (${c >= 0 ? "+" : ""}${c.toFixed(2)}/24h)`,
          { url: g.url, tone: g.above_flood_stage ? "active" : null });
      };
      return quietFold("usgs_gauges", "Stream gauges", "gauges", d.gauges, (g) => g.above_flood_stage, one);
    },
    river_stages(e, d) {
      if (!d.gauges.length) return [row("River gauges", e.summary, { url: e.source_url })];
      const WORDS = { no_flooding: "no flooding", low_threshold: "low water", action: "action stage", minor: "minor flooding",
        moderate: "moderate flooding", major: "major flooding", not_defined: "no flood stage set" };
      const RANK = { action: 1, minor: 2, moderate: 3, major: 4 };
      const floor = RANK[d.active_min] || 2;
      const one = (g) => {
        if (!g.reporting) return row(clip(g.name, 40), "Not reporting", { url: g.url, tone: "unknown" });
        const bits = [WORDS[g.observed.category] || g.observed.category];
        if (g.observed.stage != null && g.observed.stage > -900) bits.push(`${g.observed.stage} ${g.observed.unit || "ft"}`);
        if (g.forecast.category) bits.push(`forecast ${g.forecast.category}`);
        return row(clip(g.name, 40), bits.join(" · "), { url: g.url, tone: g.rank >= floor ? "active" : g.rank >= 1 ? null : "ok" });
      };
      const rows = quietFold("river_stages", "River gauges", "gauges", d.gauges, (g) => !g.reporting || g.rank >= 1, one);
      rows.push(row("Gauges reporting", `${d.total - d.not_reporting} of ${d.total} within ${d.radius_km} km`,
        { url: e.source_url, tone: d.not_reporting ? "unknown" : null }));
      return rows;
    },
    service_status(e, d) {
      const tone = { major: "active", minor: null, unreachable: "unknown", limited: "unknown", ok: "ok" };
      const word = { major: "Major outage", minor: "Degraded", unreachable: "Unreachable", limited: "Limited coverage" };
      const loud = d.providers.filter((p) => p.level !== "ok");
      const quiet = d.providers.filter((p) => p.level === "ok");
      const rows = loud.map((p) => row(p.name, `${word[p.level]} · ${clip(p.detail, 60)}`,
        { url: p.url, tone: tone[p.level], stack: true }));
      if (!loud.length) rows.push(row("Providers", `${quiet.length} operating normally`, { url: e.source_url, tone: "ok" }));
      else if (quiet.length) rows.push(quiet.length > 3
        ? fold("service_status", "Operating normally", `${quiet.length} providers`, [row("", quiet.map((p) => p.name).join(", "), { url: e.source_url, stack: true })])
        : row("Operating normally", quiet.map((p) => p.name).join(", "), { url: e.source_url, stack: true }));
      return rows;
    },
    cbp_border_waits(e, d) {
      const opts = (c) => ({ url: e.source_url, tone: c.delay_min >= d.delay_min ? "active" : c.delay_min === 0 ? "ok" : null });
      const one = (c) => row(clip(c.label, 42), `${c.delay_min} min${c.lanes_open != null ? ` · ${c.lanes_open} lane${c.lanes_open === 1 ? "" : "s"}` : ""}`, opts(c));
      const all = d.crossings || d.listed;
      const long = all.filter((c) => c.delay_min >= d.delay_min), delayed = all.filter((c) => c.delay_min > 0 && c.delay_min < d.delay_min), clear = all.filter((c) => c.delay_min === 0);
      const rows = [row("Border truck waits", `${d.delayed} of ${d.reporting} crossings delayed${d.long_waits ? ` · ${d.long_waits} at ${d.delay_min}+ min` : ""}`, { url: e.source_url, tone: d.long_waits ? "active" : null })];
      // Long waits stay in view; with none, the few longest show. Everything else is one tap away.
      const head = long.length ? long : delayed.slice(0, 3);
      const rest = long.length ? delayed : delayed.slice(head.length);
      head.forEach((c) => rows.push(one(c)));
      if (rest.length) rows.push(fold("cbp_delayed", "Other delays", `${rest.length} crossing${rest.length === 1 ? "" : "s"}`, rest.map(one)));
      if (clear.length) rows.push(fold("cbp_clear", "No delay", `${clear.length} crossing${clear.length === 1 ? "" : "s"}`, clear.map(one)));
      if (d.closed.length) rows.push(fold("cbp_closed", "Ports closed", `${d.closed.length}`, d.closed.map((name) => row(clip(name, 42), "Closed", { url: e.source_url, tone: "active" })), { tone: "active" }));
      const quiet = [d.pending ? `${d.pending} update pending` : "", d.lanes_closed ? `${d.lanes_closed} lanes closed` : ""].filter(Boolean).join(" · ");
      if (quiet) rows.push(row("Not reporting a wait", quiet, { url: e.source_url }));
      return rows;
    },
    adsb_airspace(e, d) {
      const SVG = "http://www.w3.org/2000/svg";
      const sv = (tag, attrs, text) => { const n = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v)); if (text != null) n.textContent = text; return n; };
      const W = 1000, H = Math.round((W * d.height_nm) / d.width_nm);
      const svg = sv("svg", { class: "map", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Map of ${d.count} aircraft in view, about ${Math.round(d.width_nm)} by ${Math.round(d.height_nm)} nautical miles` });
      svg.style.aspectRatio = `${W} / ${H}`;
      svg.append(sv("title", {}, `${d.count} aircraft in view`));
      // Basemap tiles come from the relay, which keeps them cached; if they do not load the aircraft still show on the dark ground.
      if (d.map) {
        const [x0, y0, x1, y1] = d.map.view, k = W / (x1 - x0), base = RELAY ? RELAY + "/v1/map/" : "v1/map/";
        const tiles = sv("g", { class: "tiles" });
        d.map.tiles.forEach(([tx, ty]) => {
          const img = sv("image", { href: `${base}${d.map.z}/${tx}/${ty}.png`, x: ((tx - x0) * k).toFixed(2), y: ((ty - y0) * k).toFixed(2), width: (k + 0.6).toFixed(2), height: (k + 0.6).toFixed(2) });
          img.addEventListener("error", () => img.remove());
          tiles.append(img);
        });
        svg.append(tiles);
      }
      const where = (x) => { const m = Math.hypot(x.x, x.y); return m < 1 ? "overhead" : `${m.toFixed(0)} nm ${["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(((Math.atan2(x.x, x.y) * 180 / Math.PI + 360) % 360) / 45) % 8]}`; };
      const name = (a) => a.call || a.reg || "unidentified";
      const marks = new Map(), rows = new Map(), tags = new Map(), status = new Map();
      const byIndex = new Map(d.aircraft.map((a) => [a.i, a]));
      const top = sv("g", { class: "labels", "aria-hidden": "true" });
      const light = (i, on) => {
        const m = marks.get(i), r = rows.get(i);
        if (m) { m.classList.toggle("hl", on); }
        const t = tags.get(i);
        if (t) t.classList.toggle("hl", on);
        // An aircraft lights the status lines it counts toward, and a status line lights its aircraft.
        const a = byIndex.get(i);
        if (a) a.tags.forEach((k) => { const s = status.get(k); if (s) s.classList.toggle("hl", on); });
        if (r) r.classList.toggle("hl", on);
      };
      let pinned = null;
      const pin = (i) => { if (pinned != null) light(pinned, false); pinned = pinned === i ? null : i; if (pinned != null) light(pinned, true); };
      // Aircraft are triangles pointing along their track; a ring marks the ones that turn the panel active.
      d.aircraft.forEach((a) => {
        const g = sv("g", { class: "ac " + a.state + (a.mil ? " mil" : ""), transform: `translate(${(a.u * W).toFixed(1)} ${(a.v * H).toFixed(1)})` });
        if (a.state === "emergency" || a.state === "loiter") g.append(sv("circle", { class: "halo", r: 17 }));
        g.append(sv("circle", { class: "hit", r: 15 }));
        g.append(sv("polygon", { points: "0,-10 7,8 -7,8", transform: `rotate(${a.trk == null ? 0 : a.trk})` }));
        // Labels live in a layer above every marker so a label is never covered by another aircraft.
        const anchor = a.u > 0.85 ? "end" : a.u < 0.15 ? "start" : "middle";
        const tag = sv("g", { class: "tag", transform: `translate(${(a.u * W).toFixed(1)} ${(a.v * H + (a.v * H > 50 ? -22 : 34)).toFixed(1)})` });
        tag.append(sv("text", { class: "tagbg", "text-anchor": anchor }, name(a)), sv("text", { class: "tagfg", "text-anchor": anchor }, name(a)));
        top.append(tag);
        tags.set(a.i, tag);
        g.addEventListener("pointerenter", () => light(a.i, true));
        g.addEventListener("pointerleave", () => { if (pinned !== a.i) light(a.i, false); });
        g.addEventListener("click", () => pin(a.i));
        marks.set(a.i, g);
        svg.append(g);
      });
      svg.append(top);
      svg.addEventListener("click", (ev) => { if (!ev.target.closest(".ac") && pinned != null) pin(pinned); });
      const alt = (a) => (a.alt == null ? "—" : a.alt >= 18000 ? `FL${Math.round(a.alt / 100)}` : `${a.alt.toLocaleString()} ft`);
      const list = h("div", { class: "aclist", role: "list" },
        h("div", { class: "ac-row ac-head", role: "presentation" }, ["Aircraft", "Type", "Alt", "Speed", "Heading", "From centre"].map((t) => h("span", {}, t))),
        d.aircraft.map((a) => {
          const r = h("div", { class: "ac-row " + a.state, role: "listitem", tabindex: "0", title: [a.reg, a.state === "low" ? "low" : a.state === "emergency" ? "emergency" : a.state === "loiter" ? "circling" : ""].filter(Boolean).join(" · ") || null },
            h("span", { class: "nm" }, name(a), a.call && a.reg ? h("span", { class: "sub" }, " " + a.reg) : null, a.mil ? h("span", { class: "mil-chip", title: "Flagged military in adsb.fi's aircraft database" }, "MIL") : null),
            h("span", {}, a.type || "—"), h("span", {}, alt(a)), h("span", {}, a.gs == null ? "—" : `${a.gs} kt`),
            h("span", {}, a.trk == null ? "—" : `${String(a.trk).padStart(3, "0")}°`), h("span", {}, where(a)));
          r.addEventListener("pointerenter", () => light(a.i, true));
          r.addEventListener("pointerleave", () => { if (pinned !== a.i) light(a.i, false); });
          r.addEventListener("focus", () => light(a.i, true));
          r.addEventListener("blur", () => { if (pinned !== a.i) light(a.i, false); });
          r.addEventListener("click", () => pin(a.i));
          rows.set(a.i, r);
          return r;
        }));
      if (!d.aircraft.length) list.append(h("div", { class: "sub ac-none" }, "No aircraft in view."));
      // Every condition the relay checks is listed, quiet or not, so a viewer can see what is being watched.
      const U = e.source_url, hit = (x) => x ? { url: U, tone: "active" } : { url: U, tone: "ok" };
      const lines = (items) => items.map((t) => h("div", {}, t));
      const detail = (x) => `${where(x)}${x.alt != null ? ` · ${x.alt.toLocaleString()} ft` : ""}`;
      // A status line and the aircraft counted in it light each other up.
      const line = (key, label, value, o) => {
        const r = row(label, value, o), members = d.aircraft.filter((a) => a.tags.includes(key));
        status.set(key, r);
        const on = (v) => { members.forEach((a) => light(a.i, v)); r.classList.toggle("hl", v); };
        if (members.length) {
          r.addEventListener("pointerenter", () => on(true));
          r.addEventListener("pointerleave", () => { on(false); if (pinned != null) light(pinned, true); });
        }
        return r;
      };
      const side = [row("Aircraft in view", `${d.count}`, { url: U }),
        line("low", `Low, below ${d.low_ft.toLocaleString()} ft`, d.low ? `${d.low}` : "None", { url: U, tone: d.low ? null : "ok" }),
        line("mil", "Military in view", d.military ? lines(d.aircraft.filter((a) => a.mil).map((a) => `${name(a)}${a.type ? " · " + a.type : ""} · ${detail(a)}`)) : "None", { url: U, tone: d.military ? null : "ok" })];
      [["7500", "hijack"], ["7600", "radio failure"], ["7700", "emergency"]].forEach(([code, word]) => {
        const f = d.emergencies.filter((x) => x.key === code);
        side.push(line(code, `Squawk ${code} (${word})`, f.length ? lines(f.map(detail)) : "None", hit(f.length)));
      });
      const other = d.emergencies.filter((x) => x.key === "flag");
      side.push(line("flag", "Transponder emergency flag", other.length ? lines(other.map((x) => `${x.what} · ${detail(x)}`)) : "None", hit(other.length)));
      side.push(line("loiter", `Low and circling, ${d.loiter_min}+ min`, d.loitering.length ? lines(d.loitering.map((x) => `${detail(x)} · ${x.minutes}+ min`)) : "None", hit(d.loitering.length)));
      const attribution = d.map ? h("a", { class: "map-credit", href: "https://www.openstreetmap.org/copyright", target: "_blank", rel: "noopener" }, d.map.attribution) : null;
      return h("div", { class: "air" },
        h("div", { class: "air-main" }, h("div", { class: "map-wrap" }, svg, attribution),
          h("div", { class: "sub scope-key" }, "North is up · triangles point along the track · teal = low · ringed = emergency or circling · centre is approximate"),
          list),
        h("div", { class: "air-side" }, side));
    },
    mil_air(e, d) {
      const SVG = "http://www.w3.org/2000/svg";
      const sv = (tag, attrs) => { const n = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v)); return n; };
      const ROLE = { tanker: "tankers", transport: "transports", patrol: "patrol and surveillance", fighter: "fighters and bombers", helicopter: "helicopters", other: "other" };
      // One week of hourly averages. The dashed line is the usual level for this hour of the day.
      const spark = (s, tall) => {
        const W = 300, H = 36, vals = s.trend, top = Math.max(1, s.usual || 0, ...vals.filter((v) => v != null));
        const x = (i) => ((i / (vals.length - 1)) * W).toFixed(1), y = (v) => (H - 2 - ((H - 4) * v) / top).toFixed(1);
        const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "mil-spark" + (tall ? " tall" : ""), preserveAspectRatio: "none", role: "img", "aria-label": `${s.name}: military aircraft airborne over the last 14 days` });
        if (s.usual != null) svg.appendChild(sv("line", { x1: 0, x2: W, y1: y(s.usual), y2: y(s.usual), class: "usual" }));
        let run = [];
        const flush = () => { if (run.length > 1) svg.appendChild(sv("polyline", { points: run.join(" "), class: "line" })); run = []; };
        vals.forEach((v, i) => { if (v == null) flush(); else run.push(`${x(i)},${y(v)}`); });
        flush();
        return svg;
      };
      // A square window on the region: relay-cached OpenStreetMap tiles, a dashed ring where the counting stops, and one mark per aircraft.
      // Each role has its own shape as well as its own colour.
      const mark = (role) => ({
        tanker: () => sv("polygon", { points: "0,-11 11,0 0,11 -11,0" }), transport: () => sv("circle", { r: 8 }),
        patrol: () => sv("rect", { x: -8, y: -8, width: 16, height: 16 }), fighter: () => sv("polygon", { points: "0,-11 9,8 -9,8" }),
        helicopter: () => sv("path", { d: "M-10,-3 H-3 V-10 H3 V-3 H10 V3 H3 V10 H-3 V3 H-10 Z" }), other: () => sv("circle", { r: 4.5 }),
      }[role] || (() => sv("circle", { r: 4.5 })))();
      // The map marks and the list rows of one series light each other up on hover or focus.
      const linker = () => {
        const marks = new Map(), rows = new Map();
        const light = (i, on) => { const m = marks.get(i), r = rows.get(i); if (m) m.classList.toggle("hl", on); if (r) r.classList.toggle("hl", on); };
        const bind = (el, i) => { for (const [on, off] of [["mouseenter", "mouseleave"], ["focus", "blur"]]) { el.addEventListener(on, () => light(i, true)); el.addEventListener(off, () => light(i, false)); } };
        return { marks, rows, bind };
      };
      // Date marks under a trend: six evenly spaced points over the 14 days, the last one "now".
      const days = () => {
        const now = Date.now(), at = (f) => new Date(now - (1 - f) * 14 * 86400e3).toLocaleDateString(undefined, { month: "short", day: "numeric" });
        return h("div", { class: "mil-days", "aria-hidden": "true" }, [0, 0.2, 0.4, 0.6, 0.8].map((f) => h("span", {}, at(f))).concat([h("span", {}, "now")]));
      };
      const num0 = (n) => n.toLocaleString();
      const acRow = (a, link) => {
        const kind = a.desc || a.type, sub = [a.reg && a.reg !== a.call ? a.reg : null, a.country, a.op, a.alt != null ? num0(a.alt) + " ft" : null, a.gs != null ? a.gs + " kt" : null, a.trk != null ? String(a.trk).padStart(3, "0") + "°" : null].filter(Boolean);
        const el = h("div", { class: "mil-ac", tabindex: 0 },
          h("div", { class: "ma-top" }, h("span", { class: "rd r-" + a.role, title: ROLE[a.role] }), h("span", { class: "ma-nm" }, a.call || a.reg || "unidentified"), kind ? h("span", { class: "ma-ty" }, kind) : null),
          sub.length ? h("div", { class: "ma-sub" }, sub.join(" · ")) : null);
        link.rows.set(a.i, el);
        link.bind(el, a.i);
        return el;
      };
      const regionMap = (s, link) => {
        const W = 1000, [x0, y0, x1, y1] = s.map.view, k = W / (x1 - x0), H = Math.round(W * (y1 - y0) / (x1 - x0)), base = RELAY ? RELAY + "/v1/map/" : "v1/map/";
        const svg = sv("svg", { class: "map mil-map", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Map of the ${s.count} military aircraft in ${s.name}` });
        svg.style.aspectRatio = `${W} / ${H}`;
        const tiles = sv("g", { class: "tiles" });
        s.map.tiles.forEach(([tx, ty]) => {
          const img = sv("image", { href: `${base}${s.map.z}/${tx}/${ty}.png`, x: ((tx - x0) * k).toFixed(2), y: ((ty - y0) * k).toFixed(2), width: (k + 0.6).toFixed(2), height: (k + 0.6).toFixed(2) });
          img.addEventListener("error", () => img.remove());
          tiles.append(img);
        });
        svg.append(tiles);
        // An area (the country) shows its border, since the count stops there; a circle needs no outline.
        (s.outline || []).forEach((poly) => svg.append(sv("polygon", { class: "outline", points: poly.map(([u, v]) => `${(u * W).toFixed(1)},${(v * H).toFixed(1)}`).join(" ") })));
        s.aircraft.forEach((a) => {
          const g = sv("g", { class: "mm r-" + a.role, transform: `translate(${(a.u * W).toFixed(1)} ${(a.v * H).toFixed(1)})` });
          const t = sv("title", {});
          t.textContent = [a.call, a.type, ROLE[a.role], a.alt != null ? a.alt.toLocaleString() + " ft" : null, a.gs != null ? a.gs + " kt" : null].filter(Boolean).join(" · ");
          g.append(t, mark(a.role));
          link.marks.set(a.i, g);
          link.bind(g, a.i);
          svg.append(g);
        });
        const credit = h("a", { class: "map-credit below", href: "https://www.openstreetmap.org/copyright", target: "_blank", rel: "noopener" }, s.map.attribution);
        return h("div", { class: "map-wrap" }, svg, credit);
      };
      const rows = d.surges.map((s) => row(`${s.series}: ${s.what}`, `${s.now} airborne · ${s.usual >= 0.5 ? "usual ~" + s.usual : "usually none"}`, { url: e.source_url, tone: "active" }));
      if (d.learning) rows.push(row("Normal level", `learning · ${d.learned_days} of ${d.need_days} days on file`, { url: e.source_url }));
      // The first region is featured: its map and its open aircraft list sit side by side with a wide trend beneath.
      // The worldwide card puts its counts beside a wide trend. Other regions are compact cards with their lists folded.
      const featured = d.series.find((x) => x.kind !== "world" && x.map);
      const blocks = d.series.map((s) => {
        const roles = Object.entries(s.roles).map(([r, n]) => h("span", { class: "rl r-" + r }, `${n} ${ROLE[r] || r}`));
        const link = linker();
        const map = s.map ? regionMap(s, link) : null;
        const list = s.aircraft.map((a) => acRow(a, link));
        const world = s.kind === "world", feature = s === featured;
        const head = row(s.name, `${s.count} airborne` + (s.usual != null ? ` · usual ~${s.usual}` : ""), { url: e.source_url, tone: s.hot ? "active" : null });
        const cls = "mil" + (s.hot || s.hot_tankers ? " hot" : "") + (world ? " world" : "") + (feature ? " feature" : "");
        if (world) return h("div", { class: cls }, head,
          h("div", { class: "mil-wtop" }, roles.length ? h("div", { class: "mil-roles col" }, roles) : null, h("div", { class: "mil-wtrend" }, spark(s, true), days())));
        if (feature) return h("div", { class: cls }, head, roles.length ? h("div", { class: "mil-roles" }, roles) : null,
          h("div", { class: "mil-two" }, map,
            h("div", { class: "mil-side" }, h("div", { class: "mil-lhead" }, h("span", {}, "Aircraft"), h("span", {}, `${s.aircraft.length}${s.count > s.aircraft.length ? " of " + s.count : ""}`)),
              list.length ? h("div", { class: "mil-list" }, list) : h("div", { class: "mil-none" }, "None airborne"),
              list.length ? h("div", { class: "mil-cap" }, "Hover a row to find it on the map.") : null)),
          spark(s, true), days());
        return h("div", { class: cls }, head, roles.length ? h("div", { class: "mil-roles" }, roles) : null, map, spark(s),
          // A compact card's list starts folded; opening it lights the marks on its map by hover.
          list.length ? fold("mil_" + s.name, "Aircraft", `${s.aircraft.length}${s.count > s.aircraft.length ? " of " + s.count : ""}`, [h("div", { class: "mil-list" }, list)]) : null);
      });
      rows.push(h("div", { class: "mil-grid" }, blocks));
      rows.push(h("div", { class: "mil-cap" }, "Trend: last 14 days, hourly average. The dashed line is the usual level for this hour of the day."));
      return rows;
    },
    stb_rail_service(e, d) {
      const fmt = (n, unit) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toFixed(1)}${unit}`;
      const cell = (m, big, unit) => {
        if (!m) return h("span", { class: "rc" }, h("span", { class: "big" }, "—"), h("span", { class: "sub" }, "no data"));
        const sub = m.change != null ? fmt(m.change, unit) : "not rated";
        return h("span", { class: "rc" + (m.active ? " t-active" : "") }, h("span", { class: "big" }, big(m.value)), h("span", { class: "sub" }, m.current ? sub : `${sub} · ${m.week}`));
      };
      const one = (r) => h("a", { class: "rail-row", href: safeUrl(e.source_url), target: "_blank", rel: "noopener" },
        h("span", { class: "nm" + (r.active ? " t-active" : "") }, r.name),
        cell(r.ontime, (v) => `${(v * 100).toFixed(1)}%`, " pts"), cell(r.dwell, (v) => `${v.toFixed(1)} h`, "%"));
      return [
        h("div", { class: "rail-head", title: `Each railroad against its own ${d.baseline_weeks}-week median` }, h("span", {}, "Freight rail"), h("span", {}, "On-time"), h("span", {}, "Dwell")),
        ...d.railroads.map(one),
        row("Rail data through", `${d.through} (${d.age_days} days ago)`, { url: e.source_url }),
      ];
    },
    chokepoints(e, d) {
      const pct =(v) => { const n = Math.round(v); return `${n > 0 ? "+" : ""}${n === 0 ? 0 : n}%`; };
      const rows = d.chokepoints.map((c) => {
        if (!c.rated) return row(c.name, `Not rated (${c.reason})`, { url: e.source_url, tone: "unknown" });
        const bits = [`${Math.round(c.recent_avg)}/day`, `${pct(c.change_pct)} ${d.baseline_days}d`];
        if (c.year_change_pct != null) bits.push(`${pct(c.year_change_pct)} 1y`);
        return row(c.name, bits.join(" · "), { url: e.source_url, tone: c.active ? "active" : "ok" });
      });
      rows.push(row("Data through", `${d.through} (${d.age_days} days ago)`, { url: e.source_url }));
      return rows;
    },
    ioda_outages(e, d) {
      const span = (s) => { const m = Math.floor(s / 60); return m < 90 ? `${m} min` : m < 2880 ? `${Math.floor(m / 60)} h` : `${Math.floor(m / 1440)} days`; };
      const one = (c) => {
        const more = c.more ? ` (+${c.more} more)` : "";
        if (c.state === "clear") return row(c.name, "No outage", { url: e.source_url, tone: "ok" });
        if (c.state === "unchecked") return row(c.name, "Not checked", { url: e.source_url, tone: "unknown" });
        if (c.state === "ended") return row(c.name, `Outage ended ${span(c.ended_ago_s)} ago (lasted ${span(c.duration_s)})${more}`, { url: e.source_url });
        const brief = c.state === "running" ? " (under the alert minimum)" : "";
        return row(c.name, `Outage running ${span(c.duration_s)} · ${c.source}${brief}${more}`, { url: e.source_url, tone: c.state === "outage" ? "active" : null });
      };
      const quiet = (c) => c.state === "clear" || c.state === "unchecked";
      const shown = d.countries.filter((c) => !quiet(c)), rest = d.countries.filter(quiet);
      if (!rest.length) return shown.map(one);
      const word = `${rest.length} ${rest.length === 1 ? "country" : "countries"}`;
      return shown.map(one).concat([fold("ioda_outages", "Internet outages", `${word}${shown.length ? " more" : ""} · no outage`, rest.map(one))]);
    },
    airnow_aqi(e, d) {
      const rows = [row("US AQI", `${d.aqi} · ${d.category} · ${d.dominant}`, { url: e.source_url, tone: e.status === "active" ? "active" : d.aqi <= 50 ? "ok" : null })];
      d.readings.filter((x) => x.pollutant !== d.dominant).forEach((x) => rows.push(row(x.pollutant, `${x.aqi} · ${x.category}`, { url: e.source_url })));
      return rows.concat([row("Monitors", `${d.area} area`, { url: e.source_url })]);
    },
    air_quality(e, d) {
      const rows = [row("US AQI (modeled)", `${d.aqi} · ${d.category}`,
        { url: e.source_url, tone: e.status === "active" ? "active" : d.aqi <= 50 ? "ok" : null })];
      if (d.pm2_5 != null) rows.push(row("PM2.5", `${d.pm2_5} µg/m³`, { url: e.source_url }));
      return rows;
    },
    nifc_wildfires(e, d) {
      if (!d.fires.length) return [row("Wildfires", e.summary, { url: e.source_url })];
      return d.fires.map((f) => {
        const size = f.acres != null ? `${Math.round(f.acres).toLocaleString()} ac` : "size ?";
        const held = f.percent_contained != null ? `${Math.round(f.percent_contained)}%` : "? %";
        return row(clip(`${f.name}, ${f.county || ""} ${f.state}`.trim(), 40), `${size} · ${held} · ${Math.round(f.distance_km)} km`,
          { url: f.url, tone: f.big ? "active" : null });
      });
    },
    fdic_failures(e, d) {
      const money = (v) => (v >= 1e9 ? `$${(v / 1e9).toFixed(1)}B` : `$${Math.round(v / 1e6)}M`);
      const rows = d.failures.slice(0, 4).map((f) => row(clip(`${f.name}, ${f.place || ""}`, 40),
        `${f.date}${f.assets_usd ? " · " + money(f.assets_usd) : ""}`, { url: e.source_url, tone: f.days_ago <= d.active_days ? "active" : null }));
      rows.push(row("Since last failure", `${d.days_since_last} days · ${d.window_count} in ${d.window_days} days`, { url: e.source_url }));
      return rows;
    },
    federal_register(e, d) {
      const rows = [
        ...d.emergencies.map((x) => row(`Emergency ${x.date}`, clip(x.title, 56), { url: x.url, tone: "active" })),
        ...d.orders.map((x) => row(`EO ${x.number || ""} · ${x.date}`.trim(), clip(x.title, 56), { url: x.url })),
      ];
      return rows.length ? rows : [row("Presidential docs", e.summary, { url: e.source_url })];
    },
    spc_storm_reports(e, d) {
      if (!d.reports.length) return [row("Storm reports", e.summary, { url: e.source_url })];
      const ago = (m) => (m < 60 ? `${m} min ago` : `${Math.floor(m / 60)} h ago`);
      const rows = d.reports.slice(0, 5).map((r) => row(r.detail.charAt(0).toUpperCase() + r.detail.slice(1),
        `${Math.round(r.distance_km)} km · ${ago(r.age_min)}`, { url: e.source_url, tone: r.significant && r.age_min <= d.active_hours * 60 ? "active" : null }));
      rows.push(row("Reports in range", `${d.in_range} of ${d.nationwide} nationwide`, { url: e.source_url }));
      return rows;
    },
    rss_headlines(e, d) {
      const rows = d.headlines.map((x) => row(x.outlet, clip(x.title, 120), { url: x.url, stack: true }));
      for (const f of d.feeds) if (!f.ok) rows.push(row(f.name, f.problem, { tone: "unknown", stack: true }));
      return rows.length ? rows : [row("Headlines", e.summary, { url: e.source_url })];
    },
    drought(e, d) {
      const p = d.percent_area;
      return [
        row("Drought", e.summary, { url: e.source_url, tone: e.status === "active" ? "active" : null }),
        row("Area (cumulative)", `D0 ${p.d0.toFixed(0)}% · D1 ${p.d1.toFixed(0)}% · D2 ${p.d2.toFixed(0)}% · D3 ${p.d3.toFixed(0)}%`, { url: e.source_url }),
        row("Map date", d.map_date, { url: e.source_url }),
      ];
    },
    faa_airports(e, d) {
      const covered = d.detail && d.detail.airports ? (x) => /ground delay|closure/i.test(x.kind) : () => false;  // the detail rows below say this with more
      const own = !d.airports.length ? [] : !d.events.length ? [row(d.airports.join(", "), "No delays", { url: e.source_url, tone: "ok" })] : d.events.filter((x) => !covered(x)).map((x) => {
        const closure = x.kind.toLowerCase().includes("closure");
        return row(x.airport, `${x.kind}${x.reason && !closure ? ": " + clip(x.reason, 40) : ""}`, { url: e.source_url, tone: closure ? null : "active" });
      });
      const n = d.national, c = n.counts, hm = (m) => (m >= 60 ? `${Math.floor(m / 60)}h${m % 60 ? String(m % 60).padStart(2, "0") : ""}` : `${m}m`);
      const rows = [row("Nationwide", `${c.stops} ground stop${c.stops === 1 ? "" : "s"} · ${c.ground_delay_programs} delay programs · ${c.long_delays} long delays`, { url: e.source_url, tone: n.active ? "active" : null })];
      if (n.equipment.length) rows.push(row("Equipment", n.equipment.map((x) => x.airport).join(", "), { url: e.source_url, tone: n.equipment.length >= n.thresholds.equip_active ? "active" : null }));
      if (n.stops.length) rows.push(row("Ground stops", clip(n.stops.map((x) => x.airport).join(", "), 90), { url: e.source_url, tone: c.stops >= n.thresholds.stops_active ? "active" : null }));
      if (n.long_delays.length) rows.push(row("Longest delays", clip(n.long_delays.map((x) => `${x.airport} ${hm(x.minutes)}${x.trend ? " " + x.trend.toLowerCase() : ""}`).join(", "), 90), { url: e.source_url, stack: true }));
      const more = faaDetail(e, d.detail);
      return own.concat(more.airports, rows, more.rest);
    },
    aviation_weather(e, d) {
      const one = (a) => {
        if (!a.category) return row(a.airport, "No recent report", { url: e.source_url, tone: "unknown" });
        const parts = [a.category];
        if (a.visibility_sm != null) parts.push(`vis ${a.visibility_sm} mi`);
        if (a.ceiling_ft != null) parts.push(`ceiling ${a.ceiling_ft.toLocaleString()} ft`);
        return row(a.airport, parts.join(" · "), { url: e.source_url, tone: a.active ? "active" : a.category === "VFR" ? "ok" : null });
      };
      return airportFold("aviation_weather", "Airport weather", d.airports, (a) => a.active || !a.category, one);
    },
    spc_outlook(e, d) { return outlookRows(e, d, "Severe storms"); },
    wpc_rainfall_outlook(e, d) { return outlookRows(e, d, "Flash flooding"); },
    eia_fuel_prices(e, d) {
      const sgn = (n) => (n == null ? "n/a" : `${n >= 0 ? "+" : ""}${n.toFixed(0)}%`);
      const rows = d.products.map((p) => p.rated
        ? row(`${p.label} (${d.region.name})`, `$${p.price.toFixed(2)} · ${sgn(p.change_weeks_pct)} in ${d.weeks} wk · ${sgn(p.vs_year_pct)} vs year` + (p.national ? ` · US $${p.national.price.toFixed(2)}` : ""), { url: e.source_url, tone: p.active ? "active" : null })
        : row(p.label, "No recent data", { url: e.source_url, tone: "unknown" }));
      return rows.concat([row("Week of", d.week, { url: e.source_url })]);
    },
    eia_grid_demand(e, d) {
      const gw = (mwh) => `${(mwh / 1000).toFixed(1)} GW`;
      const rows = [row(`${d.ba} demand`, `${gw(d.demand_mwh)} · ${d.pct_of_peak.toFixed(0)}% of one-year peak`, { url: e.source_url, tone: d.pct_of_peak >= d.peak_pct ? "active" : null })];
      if (d.forecast) rows.push(row("Day-ahead forecast", `peak ${gw(d.forecast.max_mwh)} (${d.forecast.pct_of_peak.toFixed(0)}%)`, { url: e.source_url, tone: d.forecast.pct_of_peak >= d.peak_pct ? "active" : null }));
      return rows.concat([row("Operator", d.name || d.ba, { url: e.source_url })]);
    },
    aviation_forecast(e, d) {
      const hhz = (ts) => new Date(ts * 1000).toISOString().slice(11, 13) + "Z";
      const one = (a) => {
        if (!a.forecast) return row(a.airport, "No forecast", { url: e.source_url, tone: "unknown" });
        const maybe = a.possible ? ` · ${a.possible} possible (TEMPO)` : "";
        if (a.active) return row(a.airport, `${a.bad_category} forecast from ${hhz(a.bad_from)}${maybe}`, { url: e.source_url, tone: "active" });
        return row(a.airport, `${a.worst} through ${a.hours} h${maybe}`, { url: e.source_url, tone: a.worst === "VFR" && !a.possible ? "ok" : null });
      };
      return airportFold("aviation_forecast", "Airport forecast", d.airports, (a) => a.active || !a.forecast || a.possible, one);
    },
    cdc_hospital_load(e, d) {
      const rows = [];
      if (d.beds_pct != null) rows.push(row("Inpatient beds", `${d.beds_pct.toFixed(0)}% occupied`, { url: e.source_url, tone: d.beds_active ? "active" : null }));
      if (d.icu_pct != null) rows.push(row("ICU beds", `${d.icu_pct.toFixed(0)}% occupied`, { url: e.source_url, tone: d.icu_active ? "active" : null }));
      d.pathogens.forEach((p) => rows.push(p.patients == null
        ? row(p.pathogen, "No data", { url: e.source_url, tone: "unknown" })
        : row(p.pathogen, `${p.patients.toLocaleString()} in hospital` + (p.change_pct == null ? "" : ` · ${p.change_pct >= 0 ? "+" : ""}${p.change_pct.toFixed(0)}% in ${d.weeks} wk`), { url: e.source_url, tone: p.rising ? "active" : null })));
      return rows.concat([row("Week ending", d.week_end, { url: e.source_url })]);
    },
    fda_drug_shortages(e, d) {
      const tone = (a) => (a === "Unavailable" ? "active" : a === "Limited Availability" ? "active" : "ok");
      const rows = [row("On shortage list", `${d.total} drugs · ${d.counts.Unavailable} with an unavailable product · ${d.counts["Limited Availability"]} limited`, { url: e.source_url })];
      const quiet = d.watch.filter((w) => !w.listed);
      d.watch.filter((w) => w.listed).forEach((w) => rows.push(
        row(`Watching ${w.term}`, clip(w.matches.map((m) => `${m.name}: ${m.availability.toLowerCase()}`).join("; "), 90), { url: e.source_url, tone: tone(w.matches[0].availability) })));
      if (quiet.length) rows.push(row(`Watching ${quiet.length} drug${quiet.length === 1 ? "" : "s"}`, `Not on the shortage list: ${quiet.map((w) => w.term).join(", ")}`, { url: e.source_url, tone: "ok", stack: true }));
      const names = (list) => list.map((m) => m.name.replace(/, /g, " + ")).join(", ");
      const groups = [["Unavailable", "Product unavailable"], ["Limited Availability", "Limited"], ["Available", "Available"]].map(([key, label]) => {
        const hit = d.drugs.filter((m) => m.availability === key);
        return hit.length ? row(`${label} (${hit.length})`, names(hit), { url: e.source_url, stack: true }) : null;
      }).filter(Boolean);
      if (groups.length) rows.push(fold("fda_drug_list", "Full shortage list", `${d.drugs.length} drugs`, groups));
      if (!d.new_total) rows.push(row(`New in ${d.new_days} days`, "None", { url: e.source_url }));
      d.new.forEach((m) => rows.push(row(`New ${m.posted}`, clip(`${m.name} · ${m.availability.toLowerCase()}`, 80), { url: e.source_url, tone: d.new_active ? "active" : null })));
      return rows;
    },
    cdc_wastewater(e, d) {
      const names = Object.keys(d.pathogens);
      return names.map((n) =>
        row(n, `${d.pathogens[n].median_level} · ${d.pathogens[n].sites} sites`,
          { url: e.source_url, tone: d.elevated.includes(n) ? "active" : null }))
        .concat([row("Week ending", d.week_end, { url: e.source_url })]);
    },
    fda_recalls(e, d) {
      if (!d.recalls.length) return [row("FDA recalls", e.summary, { url: e.source_url, tone: "ok" })];
      return d.recalls.slice(0, 5).map((r) =>
        row(r.class || "Recall", clip(`${r.firm}: ${r.product}`, 80), { url: r.url, tone: r.class === "Class I" ? "active" : null }));
    },
    cpsc_recalls(e, d) {
      if (!d.recalls.length) return [row("CPSC recalls", e.summary, { url: e.source_url, tone: "ok" })];
      return d.recalls.slice(0, 5).map((r) => row(r.date, clip(r.title, 80), { url: r.url }));
    },
    cisa_kev(e, d) {
      if (!d.recent.length) return [row("CISA KEV", e.summary, { url: e.source_url, tone: "ok" })];
      return d.recent.slice(0, 6).map((v, i) =>
        row(v.cve, clip(`${v.vendor} ${v.product}`, 50), { url: v.url, tone: i < d.newest_count ? "active" : null }));
    },
    odin_outages(e, d) {
      const url = e.source_url, hot = e.status === "active" ? "active" : null;
      const where = d.state.reporting
        ? `${d.state.customers_out.toLocaleString()} out` + (d.county.reporting ? ` · ${d.county.customers_out.toLocaleString()} in county` : "")
        : "None reported";
      return [
        row(`${d.state.abbr} customers (reported)`, where, { url, tone: hot }),
        row("US (reported)", `${d.national.customers_out.toLocaleString()} · ${d.national.states_reporting} states`, { url }),
        row("Coverage", "Voluntary. A floor, not an all-clear.", { url }),
      ];
    },
    doe_202c(e, d) {
      const rows = [row("Orders in force", String(d.in_force), { url: e.source_url })];
      const KIND = { "retirement deferral": "plant kept open", "event dispatch": "event", "capacity assurance": "capacity" };
      d.orders.slice(0, 3).forEach((o) => {
        const fresh = d.fresh.includes(o.id);
        rows.push(row(o.date, clip(`${o.recipient || o.id} · ${KIND[o.character] || "unclassified"}`, 60), { url: e.source_url, tone: fresh ? "active" : null }));
      });
      if (d.read < d.on_page) rows.push(row("Orders read", `${d.read} of ${d.on_page} on the page`, { url: e.source_url }));
      return rows;
    },
    nerc_alerts(e, d) {
      return d.alerts.slice(0, 3).map((a) => row(a.date, clip(a.title, 60), { url: a.url }));
    },
    grid_operators(e, d) {
      const chips = d.links.map((l) => {
        const u = safeUrl(l.url);
        return u ? h("a", { href: u, target: "_blank", rel: "noopener", title: l.region || l.name }, l.name) : null;
      });
      return [h("div", { class: "chips" }, h("span", { class: "k" }, "Regional dashboards"), h("div", {}, chips))];
    },
    swpc_kp(e) {
      return [row("Planetary Kp", e.summary, { url: e.source_url, tone: e.status === "active" ? "active" : null })];
    },
    swpc_scales(e, d) {
      const f = d.forecast[0];
      const out = [row("R / S / G now", e.summary, { url: e.source_url, tone: e.status === "active" ? "active" : null })];
      if (f && f.date) out.push(row("Next day odds", `R1+ ${f.r_minor_prob ?? "—"}% · R3+ ${f.r_major_prob ?? "—"}% · S1+ ${f.s_prob ?? "—"}%`, { url: e.source_url }));
      return out;
    },
    nhc_storms(e, d) {
      if (!d.storms.length) return [row("Tropical cyclones", "None active", { url: e.source_url, tone: "ok" })];
      return d.storms.slice(0, 6).map((s) =>
        row(`${s.classification || "TC"} ${s.name || s.id}`, `${s.basin.toUpperCase()} · ${s.intensity_kt ?? "?"} kt`,
          { url: s.advisory_url || e.source_url, tone: d.watched_basins.includes(s.basin) ? "active" : null }));
    },
  };

  function sourceRows(e) {
    const fallback = () => [row(e.title, e.summary, { url: e.source_url })];
    if (e.status === "unknown" && !e.data) return [row(e.title, e.summary, { url: e.source_url, tone: "unknown" })];
    let rows;
    try {
      rows = (RENDER[e.id] || fallback)(e, e.data || {});
    } catch (_) {
      rows = [row(e.title, "Unreadable data from relay", { tone: "unknown" })];
    }
    if (e.status === "unknown") {
      rows.forEach((r) => r.classList.add("stale"));
      rows.unshift(row(e.title, e.summary, { tone: "unknown" }));
    }
    return rows;
  }

  // ---------- keeper's log ----------
  function inline(s) {
    const out = [];
    const re = /\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>"'\)]+)/g;
    let last = 0, m;
    while ((m = re.exec(s))) {
      if (m.index > last) out.push(s.slice(last, m.index));
      if (m[1]) out.push(h("strong", {}, m[1]));
      else if (m[4]) {
        const u = safeUrl(m[4]);
        out.push(u ? h("a", { href: u, target: "_blank", rel: "noopener" }, clip(m[4], 80)) : m[4]);
      } else {
        const u = safeUrl(m[3]);
        out.push(u ? h("a", { href: u, target: "_blank", rel: "noopener" }, m[2]) : m[0]);
      }
      last = re.lastIndex;
    }
    if (last < s.length) out.push(s.slice(last));
    return out;
  }

  // Plain-text briefs arrive as long paragraphs. Make them scannable: join hard-wrapped lines,
  // turn bullet runs into lists, bold a leading "Label:", and break long paragraphs at sentence ends.
  const ABBR = /(?:\b[A-Za-z]|\bU\.S|\bMr|\bMrs|\bMs|\bDr|\bSt|\bNo|\bvs|\bInc|\bCo|\bCorp|\bGen|\bSen|\bRep|\bGov|\bJan|\bFeb|\bAug|\bSept?|\bOct|\bNov|\bDec)\.$/;
  const BULLET = /^\s*(?:[-*\u2022\u2013]|\d{1,2}[.)])\s+/;
  function sentences(p) {
    const parts = p.split(/(?<=[.!?])\s+(?=[A-Z0-9"\u201c(])/), out = [];
    for (const part of parts) {
      if (out.length && ABBR.test(out[out.length - 1])) out[out.length - 1] += " " + part;
      else out.push(part);
    }
    return out;
  }
  function chunks(p) {
    if (p.length <= 420) return [p];
    const out = []; let cur = "";
    for (const sent of sentences(p)) {
      if (cur && (cur + " " + sent).length > 340) { out.push(cur); cur = sent; }
      else cur = cur ? cur + " " + sent : sent;
    }
    if (cur) out.push(cur);
    return out;
  }
  function labelled(p) {
    const m = /^([A-Z][A-Za-z0-9 \/&'\u2019().-]{1,40}):\s+(\S[\s\S]*)$/.exec(p);
    if (!m || /https?$/i.test(m[1])) return inline(p);
    return [h("strong", { class: "lbl" }, m[1] + ": "), ...inline(m[2])];
  }
  function readable(text) {
    const out = [];
    for (const block of text.split(/\n{2,}/)) {
      let para = [], list = [];
      const flushPara = () => {
        if (!para.length) return;
        for (const c of chunks(para.join(" ").replace(/\s+/g, " ").trim())) out.push(h("p", {}, labelled(c)));
        para = [];
      };
      const flushList = () => {
        if (list.length) out.push(h("ul", { class: "pts" }, list.map((l) => h("li", {}, labelled(l)))));
        list = [];
      };
      for (const line of block.split("\n")) {
        if (!line.trim()) continue;
        if (BULLET.test(line)) { flushPara(); list.push(line.replace(BULLET, "").trim()); }
        else if (list.length && /^\s{2,}\S/.test(line)) list[list.length - 1] += " " + line.trim();
        else { flushList(); para.push(line.trim()); }
      }
      flushPara(); flushList();
    }
    return out;
  }

  function markdown(text, format) {
    if (format === "text") return readable(text);
    return text.split(/\n{2,}/).map((block) => {
      const lines = block.split("\n").filter(Boolean);
      if (lines.length && lines.every((l) => /^\s*[-*]\s+/.test(l)))
        return h("ul", {}, lines.map((l) => h("li", {}, inline(l.replace(/^\s*[-*]\s+/, "")))));
      if (/^#{1,6}\s/.test(block)) return h("h3", {}, inline(block.replace(/^#{1,6}\s+/, "")));
      return h("p", {}, inline(lines.join(" ")));
    });
  }

  // ---------- brief sections: a list with a rating pill, each opening in a popout ----------
  const LEVELS = ["critical", "elevated", "notable", "quiet"];
  const pillText = (c) => (c ? c.toUpperCase() : "UNRATED");

  let popout = null;
  function openSection(sec, format) {
    if (!popout) {
      popout = h("dialog", { class: "pop", "aria-labelledby": "pop-title" });
      popout.addEventListener("click", (ev) => { if (ev.target === popout) popout.close(); });
      document.body.append(popout);
    }
    popout.replaceChildren(
      h("div", { class: "pop-head" },
        h("h2", { id: "pop-title" }, sec.title || "Section"),
        sec.criticality || !sec.sources.length ? h("span", { class: "pill " + (sec.criticality || "unrated") }, pillText(sec.criticality)) : null,
        h("button", { class: "btn mv", type: "button", "aria-label": "Close", onclick: () => popout.close() }, "✕")),
      h("div", { class: "pop-body" },
        sec.sources.length
          ? h("ul", { class: "links" }, sec.sources.map((u) => { const su = safeUrl(u); return su ? h("li", {}, h("a", { href: su, target: "_blank", rel: "noopener" }, clip(su, 110))) : null; }))
          : markdown(sec.body || "", format)));
    popout.showModal();
  }

  function sectionList(sections, format) {
    const counts = {};
    for (const s of sections) if (s.criticality) counts[s.criticality] = (counts[s.criticality] || 0) + 1;
    const summary = LEVELS.filter((l) => counts[l]).map((l) => `${counts[l]} ${l}`).join(" · ");
    const out = [];
    if (summary) out.push(h("div", { class: "sub mono" }, summary));
    let group = null;
    const list = h("div", { class: "secs" });
    for (const s of sections) {
      if (s.group && s.group !== group) list.append(h("div", { class: "eyebrow mono grp" }, s.group));
      group = s.group || group;
      const sec = { ...s, sources: s.sources || [] };
      list.append(h("button", { class: "sec", type: "button", onclick: () => openSection(sec, format) },
        h("span", { class: "num mono" }, s.number != null ? String(s.number) : ""),
        h("span", { class: "ttl" }, s.title || "Section"),
        s.criticality || s.number != null
          ? h("span", { class: "pill " + (s.criticality || "unrated") }, pillText(s.criticality))
          : h("span", { class: "sub" }, `${sec.sources.length} links`),
        h("span", { class: "go", "aria-hidden": "true" }, "›")));
    }
    out.push(list);
    return out;
  }

  function briefPanel(env, snap) {
    const d = env && env.data;
    const main = h("div", { class: "main" });
    if (!d) {
      main.append(h("p", { class: "muted" }, "No brief has been received yet."));
    } else {
      main.append(h("div", { class: "sub mono" }, `${d.title} · generated ${new Date(d.generated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`));
      if (env.fetch.stale) main.append(h("p", { class: "warn" }, "This brief is out of date. The producer may have stopped."));
      if (d.body && d.body.trim() !== (d.title || "").trim()) main.append(...markdown(d.body, d.format));
      const secs = d.sections || [];
      if (secs.length) main.append(...sectionList(secs, d.format));
      if ((d.source_notes || []).length) main.append(h("div", { class: "sub" }, "Sources: " + d.source_notes.join(" · ")));
    }
    const live = Object.values(snap.sources).filter((s) => s.status === "active");
    const side = h("div", { class: "side" },
      h("div", { class: "eyebrow mono flush" }, "Live now"),
      live.length
        ? live.map((s) => h("div", {}, h("span", { class: "muted" }, s.title + ": "), s.summary))
        : h("div", { class: "muted" }, "No live source is active."));
    return { body: h("div", { class: "log" }, main, side), foot: null };
  }

  function contextPanel(env) {
    const items = (env && env.data && env.data.items) || [];
    if (!items.length) return h("div", { class: "empty" }, env && env.fetch.stale ? "Headlines are out of date." : "No headlines pushed yet.");
    return h("div", { class: "rows" }, items.slice(0, 8).map((i) =>
      row(clip(i.source || "", 24), clip(i.title, 90), { url: i.url, stale: env.fetch.stale })));
  }

  // ---------- assembling panels ----------
  function buildModel(snap) {
    const model = {};
    for (const [id, p] of Object.entries(snap.panels || {}))
      model[id] = { id, status: p.status, envs: p.sources.map((s) => snap.sources[s]).filter(Boolean) };
    for (const env of Object.values(snap.push || {})) {
      const m = model[env.panel] || (model[env.panel] = { id: env.panel, status: env.status, envs: [] });
      m.push = (m.push || []).concat(env);
      m.status = m.envs.length ? m.status : env.status;
    }
    if (snap.place && snap.place.role === "owner") model.relay = { id: "relay", status: "info", envs: [] };  // the owner's own view of relay use and feed reliability
    return model;
  }

  function tileDetail(m) {
    const live = m.envs.find((e) => e.status === "active") || m.envs[0] || (m.push && m.push[0]);
    return live ? live.summary : "";
  }

  function sourceFooter(envs) {
    return h("div", { class: "foot-src" }, envs.map((e) => {
      const f = e.fetch;
      const bad = f.error || f.stale;
      const url = safeUrl(e.source_url || "");
      const name = url ? h("a", { href: url, target: "_blank", rel: "noopener" }, e.title) : e.title;
      return h("span", {}, name, " · ", h("span", { class: bad ? "bad" : "" }, f.error ? "error: " + f.error : f.stale ? "stale" : "ok " + hhmm(f.fetched_at)));
    }));
  }

  function orderedIds(model) {
    const known = new Set(Object.keys(model));
    const out = [];
    for (const id of [...prefs.order, ...DEFAULT_ORDER, ...Object.keys(model)])
      if (known.has(id) && !out.includes(id)) out.push(id);
    return out;
  }

  function panelEl(m, snap, index) {
    const title = TITLES[m.id] || m.id.charAt(0).toUpperCase() + m.id.slice(1);
    let body, foot;
    if (m.id === "relay") {
      body = relayBody(); foot = null;
    } else if (m.id === "brief") {
      const r = briefPanel((m.push || []).find((e) => e.id === "brief"), snap);
      body = r.body; foot = null;
    } else if (!m.envs.length && m.push) {
      body = contextPanel(m.push[0]); foot = null;
    } else {
      // For another place, sources that cannot be computed for it are replaced by a link to the publisher's own page.
      const links = (snap.linked || []).filter((l) => l.panel === m.id && safeUrl(l.url || ""))
        .map((l) => row(clip(l.title, 42), "Publisher's page ↗", { url: l.url }));
      body = h("div", { class: "rows" + (m.id === "headlines" ? " multi" : "") }, m.envs.flatMap(sourceRows).concat(links));
      foot = sourceFooter(m.envs);
    }
    const mv = (dir, label) => h("button", { type: "button", class: "mv", "aria-label": `Move ${title} ${label}`, onclick: () => move(m.id, dir) }, dir < 0 ? "◀" : "▶");
    const header = h("header", { draggable: "true", ondragstart: (ev) => {
      dragId = m.id; ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", m.id);
      ev.dataTransfer.setDragImage(el, 20, 20); el.classList.add("dragging");
    }, ondragend: () => { dragId = null; document.querySelectorAll(".panel").forEach((p) => p.classList.remove("dragging", "over")); } },
      h("h2", {}, title),
      h("div", { class: "hd-right" }, mv(-1, "earlier"), mv(1, "later"), h("span", { class: "badge " + m.status }, STATE_TEXT[m.status] || m.status)));
    const el = h("section", { class: "panel" + (m.id === "brief" || m.id === "headlines" || m.id === "airspace" || m.id === "military" || m.id === "relay" ? " wide" : ""), id: "panel-" + m.id, "aria-label": title,
      ondragover: (ev) => { if (dragId && dragId !== m.id) { ev.preventDefault(); el.classList.add("over"); } },
      ondragleave: () => el.classList.remove("over"),
      ondrop: (ev) => { ev.preventDefault(); el.classList.remove("over"); if (dragId) reorder(dragId, m.id); } },
      header, body, foot);
    el.style.order = String(index);
    el.hidden = prefs.hidden.includes(m.id);
    return el;
  }

  function reorder(from, to) {
    const ids = orderedIds(buildModel(state.snap));
    ids.splice(ids.indexOf(from), 1);
    ids.splice(ids.indexOf(to), 0, from);
    prefs.order = ids; state.repack = true; savePrefs(); render();
  }

  function move(id, dir) {
    const vis = state.visible;
    const i = vis.indexOf(id), j = i + dir;
    if (i < 0 || j < 0 || j >= vis.length) return;
    const all = orderedIds(buildModel(state.snap));
    const x = all.indexOf(vis[i]), y = all.indexOf(vis[j]);
    [all[x], all[y]] = [all[y], all[x]];
    prefs.order = all; state.repack = true; savePrefs(); render();
  }

  function toggle(id) {
    const i = prefs.hidden.indexOf(id);
    if (i >= 0) prefs.hidden.splice(i, 1); else prefs.hidden.push(id);
    savePrefs(); render();
  }

  // ---------- tabs ----------
  const WORST = ["nominal", "info", "unknown", "active"];

  function tabList(model) {
    const ids = Object.keys(model).filter((id) => id !== "brief");
    const grouped = new Set(GROUPS.flatMap((g) => g.panels));
    const tabs = GROUPS.map((g) => ({ id: g.id, label: g.label, panels: g.panels.filter((id) => ids.includes(id)) }));
    const other = ids.filter((id) => !grouped.has(id));
    if (other.length) tabs.push({ id: "other", label: "Other", panels: other });
    const shown = tabs.filter((t) => t.panels.length);
    shown.push({ id: "all", label: "All", panels: ids });
    return shown;
  }

  function tabBadge(t, model) {
    const live = t.panels.filter((id) => !prefs.hidden.includes(id)).map((id) => model[id].status);
    const n = (s) => live.filter((x) => x === s).length;
    if (n("active")) return { cls: "active", text: `${n("active")} active` };
    if (n("unknown")) return { cls: "unknown", text: `${n("unknown")} unknown` };
    return { cls: live.some((x) => x === "info") ? "info" : "nominal", text: live.length ? "●" : "–" };
  }

  function selectTab(id) { prefs.tab = id; savePrefs(); render(); }

  function renderTabs(tabs, current, model) {
    const bar = $("tabs");
    const held = document.activeElement && document.activeElement.id && document.activeElement.id.startsWith("tab-") ? document.activeElement.id.slice(4) : null;
    if (held && !state.refocus) state.refocus = held;  // a redraw must not drop keyboard focus from the tab bar
    bar.replaceChildren(...tabs.map((t, i) => {
      const badge = tabBadge(t, model);
      const on = t.id === current;
      return h("button", {
        type: "button", role: "tab", id: "tab-" + t.id, class: "tab", "aria-selected": String(on), tabindex: on ? "0" : "-1",
        "aria-controls": "panels", "aria-label": `${t.label}, ${badge.cls === "active" || badge.cls === "unknown" ? badge.text : "all nominal"}`,
        onclick: () => { state.refocus = t.id; selectTab(t.id); },
        onkeydown: (ev) => {
          const step = ev.key === "ArrowRight" ? 1 : ev.key === "ArrowLeft" ? -1 : 0;
          if (!step) return;
          ev.preventDefault();
          const next = tabs[(i + step + tabs.length) % tabs.length];
          state.refocus = next.id; selectTab(next.id);
        },
      }, h("span", {}, t.label), h("span", { class: "tab-badge " + badge.cls, "aria-hidden": "true" }, badge.text));
    }), h("span", { class: "tab-hint mono" }, "drag a panel, or use ◀ ▶, to rearrange"));
    if (state.refocus) { const el = $("tab-" + state.refocus); if (el) el.focus(); state.refocus = null; }
  }

  // Sources that need a free API key are listed here, once, instead of as empty panels.
  function renderSetup(items) {
    const box = $("setup");
    if (!items.length) { box.hidden = true; box.replaceChildren(); return; }
    box.hidden = false;
    const n = items.length;
    const det = h("details", { class: "setup-box" },
      h("summary", { class: "mono" }, `Setup · ${n} source${n === 1 ? " is" : "s are"} waiting for a free API key`),
      h("div", { class: "setup-list" }, items.map((it) => {
        const url = safeUrl(it.signup_url || "");
        return h("div", { class: "setup-row" },
          h("span", { class: "setup-t" }, it.title),
          h("code", {}, it.command),
          url ? h("a", { href: url, target: "_blank", rel: "noopener" }, `Get a free key (${it.label})`) : null);
      })));
    if (state.setupOpen) det.setAttribute("open", "");
    det.addEventListener("toggle", () => { state.setupOpen = det.open; });
    box.replaceChildren(det);
  }

  // Pack panels into columns so a short panel next to a tall one leaves no gap. Each panel is given a column once (the
  // shortest at that moment) and keeps it across refreshes, folding and hiding; only a new tab, a reorder or a change in the
  // number of columns deals the columns out again. A panel whose height changes therefore moves only the panels beneath it in
  // its own column, and nothing jumps to another column. Rows are 4px units, and each panel spans the rows its height needs
  // plus the 16px gap. Without ResizeObserver the plain grid layout stays.
  let pack = null;
  const packer = typeof ResizeObserver === "function" ? new ResizeObserver(() => placePanels()) : null;
  const shownPanels = () => [...$("panels").querySelectorAll(":scope > .panel")].filter((el) => !el.hidden);
  const columnCount = () => Math.max(1, getComputedStyle($("panels")).gridTemplateColumns.split(" ").filter(Boolean).length);
  function placePanels() {
    if (!pack) return;
    const ends = new Array(pack.n).fill(0);
    shownPanels().forEach((el) => {
      const span = Math.max(1, Math.ceil((el.getBoundingClientRect().height + 16) / 4));
      if (el.classList.contains("wide")) {
        const top = Math.max(...ends);
        el.style.gridColumn = "1 / -1"; el.style.gridRow = `${top + 1} / span ${span}`;
        ends.fill(top + span);
        return;
      }
      let c = pack.col[el.id];
      if (c === undefined || c >= pack.n) { c = ends.indexOf(Math.min(...ends)); pack.col[el.id] = c; }
      el.style.gridColumn = String(c + 1); el.style.gridRow = `${ends[c] + 1} / span ${span}`;
      ends[c] += span;
    });
  }
  function packPanels(tab, fresh) {
    const box = $("panels");
    if (!packer) return;
    packer.disconnect();
    const n = columnCount();
    if (fresh || !pack || pack.tab !== tab || pack.n !== n) pack = { tab, n, col: {} };
    const panels = shownPanels();
    box.classList.toggle("packed", panels.length > 0);
    placePanels();
    panels.forEach((el) => packer.observe(el));
  }
  window.addEventListener("resize", () => { if (pack && columnCount() !== pack.n) packPanels(pack.tab, false); });

  // ---------- rendering ----------
  // A deployment can rename the board (config: board). The page ships with Lighthouse's own words, which stay if the relay sends none.
  function applyBranding(b) {
    if (!b) return;
    if (b.name) { document.title = b.name; document.querySelector(".brand h1").textContent = b.name.toUpperCase(); }
    if (b.tagline) $("tagline").textContent = b.tagline;
    if (b.brief_title) TITLES.brief = b.brief_title;
  }

  function renderHeader() {
    const s = state.snap;
    const p = s && s.place;
    if (s) {
      const shown = place.zip && p && p.ok;
      $("where").textContent = s.location.name + (s.location.county_fips ? ` · county ${s.location.county_fips}` : "") + (shown ? ` · ZIP ${place.zip}` : "") +
        (shown && p.loading ? ` · loading local data (${p.loading})` : "");
      $("role").hidden = !(p && p.role === "owner");
    }
    $("zipform").hidden = s ? s.zip_lookup === false : false;
    $("zip-reset").hidden = !place.zip;
    if (document.activeElement !== $("zip")) $("zip").value = place.zip || "";
    const now = new Date();
    $("when").textContent = now.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) +
      (state.lastOk ? ` · updated ${hhmm(state.lastOk)}` : "");
    const banner = $("banner");
    banner.classList.remove("note");
    if (state.error) {
      banner.hidden = false;
      banner.textContent = `Cannot reach the relay (${state.error}). ` + (s ? "Showing the last data received, which may be out of date." : "Nothing to show yet.");
    } else if (state.notice) {
      banner.hidden = false; banner.classList.add("note");
      banner.textContent = state.notice;
    } else banner.hidden = true;
  }

  function renderIntervals() {
    const box = $("intervals");
    box.replaceChildren(...INTERVALS.map(([m, label]) =>
      h("button", { type: "button", "aria-pressed": String(prefs.interval === m), onclick: () => { prefs.interval = m; savePrefs(); schedule(); renderIntervals(); tick(); } }, label)));
  }

  function render() {
    renderHeader();
    const snap = state.snap;
    if (!snap) return;
    const model = buildModel(snap);
    const ids = orderedIds(model);
    $("tiles").replaceChildren(...ids.map((id) => {
      const m = model[id];
      const on = !prefs.hidden.includes(id);
      return h("button", { type: "button", class: "tile " + m.status, "aria-pressed": String(on), onclick: () => toggle(id) },
        h("div", { class: "st" }, STATE_TEXT[m.status] || m.status),
        h("div", { class: "lb" }, TITLES[id] || id),
        h("div", { class: "dt" }, clip(tileDetail(m), 60)));
    }));
    const tabs = tabList(model);
    const current = (tabs.find((t) => t.id === prefs.tab) || tabs[0]).id;
    renderTabs(tabs, current, model);
    const inTab = new Set(tabs.find((t) => t.id === current).panels);
    const mine = ids.filter((id) => inTab.has(id));
    state.visible = mine.filter((id) => !prefs.hidden.includes(id));
    $("pinned").replaceChildren(...(model.brief ? [panelEl(model.brief, snap, 0)] : []));
    $("panels").setAttribute("aria-labelledby", "tab-" + current);
    $("panels").replaceChildren(...(mine.length && !state.visible.length
      ? [h("div", { class: "empty wide-note" }, "Every panel in this tab is hidden. Click its tile above to show it again.")]
      : mine.map((id, i) => panelEl(model[id], snap, i))));
    packPanels(current, state.repack); state.repack = false;
    if (model.relay && (current === "relay" || current === "all") && !state.metricsLoading && (!state.metrics || Date.now() - state.metrics.at > 120000)) loadMetrics();
    renderSetup(snap.setup || []);
    $("relay-info").textContent = `Fresnel relay · schema ${snap.schema} · ${Object.keys(snap.sources).length} sources`;
  }

  // ---------- relay usage (owner only) ----------
  async function loadMetrics() {
    state.metricsLoading = true;
    try {
      const r = await fetch(METRICS_URL + "?days=30", { headers: { Authorization: "Bearer " + place.key }, cache: "no-store" });
      if (r.ok) state.metrics = { at: Date.now(), data: await r.json() };
      else state.metrics = { at: Date.now(), error: r.status === 404 ? "Relay metrics are turned off on the relay (metrics.enabled)." : `The relay answered HTTP ${r.status}.` };
    } catch (err) {
      state.metrics = { at: Date.now(), error: "Cannot reach the relay." };
    } finally {
      state.metricsLoading = false;
      render();
    }
  }

  function relayBody() {
    const m = state.metrics;
    if (!m) return h("div", { class: "empty" }, "Loading…");
    if (m.error) return h("div", { class: "empty" }, m.error);
    const d = m.data, days = d.days, today = days[days.length - 1], t = d.totals, n = (v) => Number(v).toLocaleString();
    const SVG = "http://www.w3.org/2000/svg";
    const sv = (tag, attrs, text) => { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, String(v)); if (text != null) e.textContent = text; return e; };
    // One series as thin bars on a quiet baseline; each bar names its own value on hover, and the numbers are in the table below.
    const bars = (values, labels, title, unit) => {
      const W = 1200, H = 150, top = 14, bottom = 16, max = Math.max(1, ...values), gap = 4, bw = (W - 30) / values.length - gap;
      const svg = sv("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title });
      svg.append(sv("text", { class: "ax", x: 0, y: 9 }, n(max)), sv("line", { class: "base", x1: 30, y1: H - bottom, x2: W, y2: H - bottom }));
      values.forEach((v, i) => {
        const bh = Math.max(v ? 2 : 0, ((H - top - bottom) * v) / max), x = 30 + i * (bw + gap), g = sv("g", { class: "bar" });
        g.append(sv("title", {}, `${labels[i]}: ${n(v)} ${unit}`), sv("rect", { class: "hit", x, y: 0, width: bw + gap, height: H - bottom }),
          sv("rect", { class: "fill", x, y: H - bottom - bh, width: bw, height: bh, rx: Math.min(3, bw / 2) }));
        svg.append(g);
      });
      svg.append(sv("text", { class: "ax", x: 30, y: H - 3 }, labels[0]), sv("text", { class: "ax", x: W, y: H - 3, "text-anchor": "end" }, labels[labels.length - 1]));
      return svg;
    };
    const kpi = (label, value, sub) => h("div", { class: "kpi" }, h("div", { class: "kv" }, typeof value === "number" ? n(value) : value), h("div", { class: "kl" }, label), h("div", { class: "sub" }, sub));
    const up = d.uptime_s >= 86400 ? `${Math.floor(d.uptime_s / 86400)} d ${Math.floor((d.uptime_s % 86400) / 3600)} h` : `${Math.floor(d.uptime_s / 3600)} h ${Math.floor((d.uptime_s % 3600) / 60)} min`;
    // Every feed, worst first, so a source that keeps failing is at the top.
    const feeds = Object.entries(d.fetches).map(([sid, [ok, bad]]) => ({ sid, ok, bad, pct: ok + bad ? (100 * ok) / (ok + bad) : 100 })).sort((a, b) => a.pct - b.pct || a.sid.localeCompare(b.sid));
    const places = d.places;
    return h("div", { class: "traffic" },
      h("div", { class: "kpis" }, kpi("API requests today", today.api_requests, "visitors and widgets, not you"), kpi("ZIP lookups today", today.zip_lookups, "places visitors asked for"),
        kpi("Map tiles today", today.tiles, "served from the relay's cache"), kpi("Server errors today", today.errors, "HTTP 5xx"), kpi("Uptime", up, `Fresnel ${d.version}`)),
      h("div", { class: "tcard wide" }, h("h3", {}, "API requests per day"), bars(days.map((x) => x.api_requests), days.map((x) => x.day.slice(5)), "API requests per day", "requests")),
      h("div", { class: "tgrid" },
        h("div", { class: "tcard" }, h("h3", {}, "Feed reliability, " + days.length + " days"),
          feeds.length ? feeds.map((f) => row(clip(f.sid, 28), `${f.pct.toFixed(f.pct === 100 ? 0 : 1)}% · ${n(f.bad)} failed of ${n(f.ok + f.bad)}`, { tone: f.bad ? "active" : "ok" })) : h("div", { class: "sub" }, "No fetches recorded yet.")),
        h("div", { class: "tcard" }, h("h3", {}, "Places visitors looked up"),
          places.length ? places.map(([z, c]) => row(z, n(c))) : h("div", { class: "sub" }, "No ZIP lookups yet.")),
        h("div", { class: "tcard" }, h("h3", {}, days.length + " day totals"), row("API requests", n(t.api_requests)), row("ZIP lookups", n(t.zip_lookups)), row("Map tiles served", n(t.tiles)), row("Server errors", n(t.errors)))),
      fold("relay_days", "Daily numbers", `${days.length} days`, [
        h("div", { class: "dtable", role: "table" }, h("div", { class: "dt-row dt-head", role: "row" }, ["Day", "API", "ZIP lookups", "Tiles", "Errors"].map((x) => h("span", { role: "columnheader" }, x))),
          days.slice().reverse().map((x) => h("div", { class: "dt-row", role: "row" }, [x.day, n(x.api_requests), n(x.zip_lookups), n(x.tiles), n(x.errors)].map((v) => h("span", { role: "cell" }, v)))))]),
      h("div", { class: "sub traf-note" }, "These are counts of what the relay served. Who visits the board (visitors, countries, referrers) is in your Cloudflare Web Analytics. Nothing here records an address, and your own requests are left out."));
  }

  // ---------- loading ----------
  async function load() {
    if (state.loading) return;
    state.loading = true;
    try {
      const headers = {};
      if (state.etag) headers["If-None-Match"] = state.etag;
      if (place.zip) headers["X-Lighthouse-Zip"] = place.zip;
      if (place.key) headers["Authorization"] = "Bearer " + place.key;
      const r = await fetch(SNAPSHOT_URL, { headers, cache: "no-store" });
      if (r.status === 304) {
        state.lastOk = new Date(); state.error = null;
      } else if (r.ok) {
        state.snap = await r.json();
        applyBranding(state.snap.board);
        state.etag = r.headers.get("ETag");
        state.lastOk = new Date(); state.error = null;
        placeNotice(state.snap.place);
      } else throw new Error("HTTP " + r.status);
    } catch (err) {
      state.error = err && err.message ? err.message : "network error";
    } finally {
      state.loading = false;
      schedule();
      render();
    }
  }

  // What the relay said about the place that was asked for. A ZIP that is not real is forgotten; a rejected owner key is dropped.
  function placeNotice(p) {
    state.notice = null;
    if (!p) { state.fast = 0; return; }
    if (p.token_rejected && place.key) {
      store.del(OWNER_KEY); place.key = null; state.etag = null;
      state.notice = "The owner key in this browser was not accepted by the relay, so it was removed.";
    }
    if (p.ok === false && place.zip) {
      if (p.reason === "unknown_zip") { store.del(ZIP_KEY); place.zip = null; state.etag = null; }
      const wait = p.retry_after ? ` Try again in about ${Math.max(1, Math.ceil(p.retry_after / 60))} min.` : "";
      state.notice = `${p.message || "That place cannot be shown."}${wait}`;
    }
    if (p.ok && p.loading > 0 && state.fast < 5) { state.fast += 1; setTimeout(load, 8000); }  // local data is still arriving
    else if (!(p.ok && p.loading > 0)) state.fast = 0;
  }

  function schedule() {
    state.nextAt = prefs.interval > 0 ? Date.now() + prefs.interval * 60000 : null;
  }

  function tick() {
    const next = $("next");
    if (state.nextAt) {
      const left = Math.max(0, Math.round((state.nextAt - Date.now()) / 1000));
      next.textContent = `next in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      if (left === 0) load();
    } else next.textContent = "manual";
  }

  function setZip(value) {
    place.zip = value; state.etag = null; state.fast = 0; state.notice = null;
    if (value) store.set(ZIP_KEY, value); else store.del(ZIP_KEY);
    load();
  }
  $("zipform").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const raw = $("zip").value.trim();
    if (!raw) return setZip(null);
    const z = zipOf(raw);
    if (!z) { state.notice = "Enter a 5-digit US ZIP code."; renderHeader(); return; }
    setZip(z);
  });
  $("zip-reset").addEventListener("click", () => setZip(null));
  window.addEventListener("hashchange", () => {  // a link pasted into a tab that is already open
    if (readFragment()) { place.zip = zipOf(store.get(ZIP_KEY)); place.key = store.get(OWNER_KEY); state.etag = null; state.fast = 0; load(); }
  });
  $("refresh-now").addEventListener("click", load);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.nextAt && Date.now() >= state.nextAt) load();
  });
  renderIntervals();
  setInterval(tick, 1000);
  setInterval(renderHeader, 30000);
  load();
})();
