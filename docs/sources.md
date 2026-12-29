# Sources

A source is one public feed. Fresnel fetches each on its own schedule, judges it, and keeps the last good reading. None needs an API key. This page explains how status works, then lists every source with its settings.

## How status works

Every source is always in one of four states:

| Status | Colour on the board | Meaning |
|---|---|---|
| `nominal` | green | Fresh data, nothing needs attention. |
| `active` | amber | Fresh data, and it crossed the source's threshold. This is the state Foghorn alerts on. |
| `unknown` | grey, dashed | The data is old, or has never loaded. Treat it as "no information", not as "all clear". |
| `info` | blue | Content you pushed (the Keeper's Log). It never counts as an alert. |

A reading is **old** when it is more than `stale_after` seconds behind (three intervals, at least 15 minutes, unless you set it). Old readings still show, greyed out, with the last known values, so a short outage does not blank the board. A **panel** shows its worst source: active, then unknown, then nominal.

How fetching behaves:

- Each source runs on its own timer, started a little apart from the others so they do not all hit the network at once. Each wait varies by about 10% for the same reason.
- When a source fails, the relay keeps the last good data and tries again later, waiting longer after each failure. A source that normally runs every few minutes waits up to six times its interval. A slow source (an interval over 30 minutes) retries after 5 minutes, then 10, 20 and 30, and does not sit out its whole interval. The wait resets as soon as one fetch succeeds.
- Each source's last good reading is saved to disk, so a restart shows data immediately instead of an empty board. A restart does not re-send alerts for conditions that were already active.
- Error text shown on the board and in `/v1/health` is cleaned: it names the kind of failure (`HTTP 403`, `ConnectError`) and never contains a URL.

Every row on the board links to the publisher's page, even for a source that has not loaded yet.

Check live state any time with `curl -s http://127.0.0.1:8787/v1/health`.

## Setting a source's options

```yaml
sources:
  nws_alerts:
    interval: 300          # seconds between fetches (minimum 60)
    stale_after: 900       # seconds until a reading counts as old
    enabled: true
    params:
      active_min_severity: Severe
    proxy: socks5h://127.0.0.1:1080
```

`interval`, `stale_after`, `enabled` and `proxy` work for every source. `params` are listed below. See [Configuration](configuration.md#sources).

## The sources

### `nws_alerts` — National Weather Service alerts (panel: Local)

Active watches, warnings and advisories for your exact point, from `api.weather.gov`. Shown most severe first, with the event name, severity, headline and when it expires.

Goes **active** when any alert is at or above `active_min_severity`. Default interval 5 minutes.

| Param | Default | Meaning |
|---|---|---|
| `active_min_severity` | `Moderate` | `Minor`, `Moderate`, `Severe` or `Extreme`. Raise it to `Severe` to stop moderate alerts (such as a wind advisory) from turning the panel amber. |
| `max_items` | `20` | Most alerts listed. |

NWS requires your contact address in the User-Agent. Set `http.user_agent`.

### `openfema` — Disaster declarations (panel: Local)

FEMA disaster and emergency declarations that include your county, from OpenFEMA. Default interval 30 minutes.

Goes **active** when a declaration was made within `active_days`.

| Param | Default | Meaning |
|---|---|---|
| `active_days` | `30` | How recent a declaration must be to count. |
| `lookback_days` | `365` | How far back declarations are listed. |
| `max_items` | `10` | Most listed. |

### `usgs_quakes` — Earthquakes (panel: Local)

Recent earthquakes within a radius of your point, from the USGS. Default interval 10 minutes.

Goes **active** when an earthquake of at least `active_mag` happened within `active_hours`.

| Param | Default | Meaning |
|---|---|---|
| `radius_km` | `300` | Search radius around your point. |
| `lookback_days` | `7` | How far back quakes are listed. |
| `min_mag` | `2.5` | Smallest magnitude listed. |
| `active_mag` | `4.0` | Magnitude that can turn the panel active. |
| `active_hours` | `24` | How recent that quake must be. |
| `max_items` | `10` | Most listed. |

### `usgs_gauges` — Stream gauges (panel: Water)

Water height at USGS gauges near you, with the change over 24 hours. By default Fresnel picks the nearest gauges itself. Default interval 15 minutes.

Goes **active** only if you give a gauge a flood stage and it reaches it. With no stages set, the source shows readings and never turns amber, because "high" is different for every river.

| Param | Default | Meaning |
|---|---|---|
| `sites` | `[]` | USGS site numbers to show, as quoted strings. Empty means the nearest gauges. Find numbers at waterdata.usgs.gov. |
| `radius_deg` | `0.5` | How far, in degrees, to look for gauges when `sites` is empty. |
| `max_sites` | `4` | How many gauges to show when choosing automatically. |
| `skip_covered` | `true` | When choosing automatically, leave out any gauge within `cover_km` of one that `river_stages` already lists, so the same river is not shown twice. If `river_stages` is failing, nothing is left out. |
| `cover_km` | `1.0` | How close counts as the same gauge. |
| `flood_stage_ft` | `{}` | Flood stage per site, in feet: `{"02204130": 8.0}`. A gauge at or above its stage turns the panel active. |

```yaml
sources:
  usgs_gauges:
    params:
      sites: ["06893000"]
      flood_stage_ft: {"06893000": 21.0}
```

### `river_stages` — River flood stages (panel: Water)

Official NWS flood categories for the river forecast gauges around you, from NOAA's National Water Prediction Service. The category is NOAA's own call against each gauge's published flood thresholds: action stage, minor, moderate or major, for the observed stage and for the forecast where the NWS issues one. Default interval 15 minutes. No key.

It looks at every NWS gauge within `radius_km` of your location. A gauge that is out of service, or whose reading is older than `max_age_hours`, is counted as **not reporting** and said so in the summary, never as fine. A gauge with no flood thresholds defined is shown but not rated. If no gauge near you is reporting, the source fails (grey). If there are no NWS gauges inside the radius at all, the panel says that and stays nominal, so widen `radius_km` in rural areas.

Goes **active** when any gauge is at `active_min` or worse, now or in the NWS forecast. Action stage is a "get ready" level and is not active by default.

| Param | Default | Meaning |
|---|---|---|
| `radius_km` | `50` | Gauges within this distance of your location. |
| `active_min` | `minor` | `action`, `minor`, `moderate` or `major`: the lowest category that turns the panel active. |
| `max_age_hours` | `6` | An observation older than this means the gauge is not reporting. |
| `max_listed` | `4` | Most gauges listed: the worst first, then the nearest. `usgs_gauges` leaves out any gauge listed here. |

This works with `usgs_gauges`, which reports raw heights for the nearby USGS gauges that this source does not list.

### `airnow_aqi` — Air quality, measured (panel: Air & fire)

The closest EPA AirNow monitor reading for each pollutant (PM2.5, PM10, ozone and others) within 50 miles of your location, as the hourly NowCast AQI. Needs the free `airnow` key (see [keys](keys.md)). While the key is set it **replaces** the modeled `air_quality` source, so the Air & fire panel shows one air quality row set, not two. Without the key, `air_quality` stays.

Goes **active** when the highest pollutant AQI reaches `active_aqi`. Fails visibly when AirNow returns an error or no readings, or when the newest reading is older than `max_age_minutes`.

| Param | Default | Meaning |
|---|---|---|
| `active_aqi` | `101` | US AQI at which the panel turns active (101 is unhealthy for sensitive groups). |
| `max_age_minutes` | `240` | Age at which the newest reading counts as failed. |

### `air_quality` — Air quality (panel: Air & fire)

The US Air Quality Index at your location, from Open-Meteo's air quality API, with the pollutant that is driving it (PM2.5, PM10 or ozone). Default interval 1 hour. No key. The scale and category names are the EPA's.

These are **model estimates** (the Copernicus CAMS model), not readings from a monitor, so a local plume or thin wildfire smoke can be missed. The authoritative monitor network is AirNow, which needs a key, so Lighthouse does not use it. If the model run is older than `max_age_minutes`, or has no AQI value, the source fails (grey).

Goes **active** at `active_aqi` or higher. The default, 101, is "unhealthy for sensitive groups".

| Param | Default | Meaning |
|---|---|---|
| `active_aqi` | `101` | US AQI at which the panel turns active. |
| `max_age_minutes` | `180` | An older model run is a failure. |

### `nifc_wildfires` — Wildfires (panel: Air & fire)

Wildfire incidents near you from the National Interagency Fire Center's current-incident feed (WFIGS): name, size in acres, percent contained and distance. Default interval 30 minutes. No key.

Incidents are entered by dispatch centers and incident teams, so a new or small fire can take time to appear. **An empty list means none are reported, not that none are burning.** Fires at 100% contained, and incidents not updated for `max_age_days`, are left out. Fires with no containment figure are treated as uncontained. If the feed returns an error, the source fails (grey).

Goes **active** when an uncontained fire of at least `min_acres` is within `radius_km`. Smaller fires are listed without turning the panel active.

| Param | Default | Meaning |
|---|---|---|
| `radius_km` | `100` | Incidents within this distance of your location. |
| `min_acres` | `100` | Size at which an uncontained fire turns the panel active. |
| `max_age_days` | `7` | Incidents not updated for this long are ignored. |
| `max_listed` | `6` | Most fires kept in the data. |

### `drought` — Drought Monitor (panel: Water)

The share of your county in each drought category, from the US Drought Monitor. The map updates weekly, so the default interval is 6 hours.

Goes **active** when at least `active_pct` percent of the county is in `active_category` or a worse one.

| Param | Default | Meaning |
|---|---|---|
| `active_category` | `d2` | `d0` abnormally dry, `d1` moderate, `d2` severe, `d3` extreme, `d4` exceptional. |
| `active_pct` | `50` | Percent of the county that must be in that category or worse. |

### `eia_fuel_prices` — Fuel prices (panel: Supply chain)

Weekly retail regular gasoline and No. 2 diesel prices for your EIA price region, with the US average beside them. Needs the free `eia` key (see [keys](keys.md)). The region follows `location.state` unless you set `region` (for example `R20` for the Midwest, `R1Z` for the Lower Atlantic, `NUS` for the whole US). EIA publishes on Mondays, so the default interval is 6 hours.

Goes **active** when either fuel is up at least `rise_pct` percent over `weeks` weeks. Fails visibly when the newest data is older than `max_age_days`, when the region has no data, or when too little history exists.

| Param | Default | Meaning |
|---|---|---|
| `region` | from state | EIA price region code. |
| `rise_pct` | `10` | Rise over `weeks` that turns the panel active. |
| `weeks` | `4` | Window for the rise. |
| `max_age_days` | `14` | Age at which the data counts as failed. |

### `eia_grid_demand` — Grid demand (panel: Power grid)

Hourly electricity demand and the day-ahead forecast for your balancing authority (EIA-930), as a share of its one-year peak. Needs the free `eia` key and a `balancing_authority`; without one the source stays off. The peak is the 99.5th percentile of a year of hourly demand, so one bad reading cannot set it; it is fetched once a day.

Goes **active** when latest demand or the next 24 hours of forecast reach `peak_pct` percent of that peak.

| Param | Default | Meaning |
|---|---|---|
| `balancing_authority` | none | EIA code, such as `SOCO`, `PJM`, `MISO`, `ERCO`, `CISO`. |
| `peak_pct` | `90` | Share of the peak that turns the panel active. |
| `max_age_hours` | `12` | Age at which the latest reading counts as failed. |
| `baseline_days` | `365` | History used for the peak. |

### `faa_airports` — Airport status (panel: Airports & weather)

Ground stops, ground delay programs, delays and closures from the FAA's NAS status service. Default interval 5 minutes. Two views of one feed:

- **Your airports:** every program, delay and closure at the airports you list. Goes **active** for a delay or ground program there. Closure notices are listed but do not turn it active, because most are partial restrictions.
- **Nationwide:** counts across every airport in the feed (ground stops, delay programs, delays over an hour), plus the airports whose delay reason is **equipment** (the FAA's `EQ`, `STOP:EQ` and similar). This view is reported with no airports listed and turns the panel **active** when `equip_active` airports have equipment-caused delays or `stops_active` airports have ground stops. A system-wide communications or equipment failure shows up here even when your own airports are fine.

| Param | Default | Meaning |
|---|---|---|
| `airports` | `[]` | FAA codes, such as `[MCI, STL]`. Optional. |
| `equip_active` | `2` | Airports with equipment-caused delays or stops that turn the panel active. |
| `stops_active` | `5` | Airports with ground stops that turn it active. |
| `long_delay_min` | `60` | Minutes at which a delay counts as long in the nationwide counts. |
| `max_listed` | `6` | Most long delays listed. |

The feed may not carry a blanket nationwide stop issued as an advisory; it shows the airports the FAA lists.

**Detail.** The XML above has no closure times, runway data or deicing, so the source also reads three JSON feeds that the NAS status page itself uses (`/api/airport-events`, `/api/enroute-events`, `/api/operations-plan`):

- **Your airports:** closure notices with their NOTAM text and start and end times; the ground delay program with its cause, average and maximum delay, window, control center, scope and a link to the FAA advisory; the runway configuration in use with the arrival rate per hour; and deicing that has started and not yet expired. These replace the plain program and closure rows for an airport.
- **En-route programs:** airspace flow programs (delays on traffic crossing an area), up to `max_listed`, with cause, average delay and window.
- **Planned reroutes:** the command center's operations plan, folded.

These feeds are undocumented and the FAA publishes no terms for them, so they can change without notice. Each part fails alone: a part that cannot be read is named on the panel ("FAA detail unavailable: enroute") while the XML view and the panel's status carry on unchanged. Ground stops and arrival and departure delays at your airports still come from the XML, since I have not seen their JSON shape. The airport feed is only requested when you list airports.

The FAA's content network rejects many hosting providers' address ranges. See [When a feed blocks your server](#when-a-feed-blocks-your-server).

### `aviation_weather` — Airport weather (panel: Airports & weather)

The current METAR flight category at your airports, from the Aviation Weather Center: VFR (clear), MVFR (marginal), IFR (low visibility or cloud) or LIFR (very low), with visibility and the lowest cloud ceiling. Fog and low cloud cause delays before the FAA posts them, so this sits next to the FAA feed. Default interval 10 minutes. **Off until airports are set.**

It uses the same airports as `faa_airports` unless you give it its own list. Three-letter FAA codes in the contiguous US are looked up as their ICAO code (`MCI` becomes `KMCI`). For Alaska, Hawaii and anything else, give the four-letter ICAO code (`PANC`, `PHNL`). An airport with no report in the last `max_age_minutes` shows "No recent report" and is never counted as clear. If none of your airports returns a current report, the source fails (grey), not nominal.

Goes **active** when an airport is at `active_min` or worse. The default, IFR, is routine at some coastal airports in the morning; set `LIFR` if that is too noisy.

| Param | Default | Meaning |
|---|---|---|
| `airports` | the `faa_airports` list | FAA or ICAO codes. |
| `active_min` | `IFR` | `MVFR`, `IFR` or `LIFR`: the category at which the airport counts as active. |
| `max_age_minutes` | `180` | Reports older than this are ignored. |

### `spc_outlook` — Severe storm outlook (panel: Local)

The Storm Prediction Center's categorical convective outlook for your location, for today, tomorrow and the day after (`days`, 1 to 3). It comes ahead of watches and warnings, so it is the first sign that severe storms are coming. The categories run from general thunderstorms through marginal, slight, enhanced and moderate to high. Default interval 30 minutes. No key.

Goes **active** when any day reaches `active_min` (default `enh`, enhanced; `slgt` is routine in storm season). Each day shows as a row: its category, or "No risk area" when the forecasters outlined none at your point. Each day is also checked against the service's own valid and expire times. If today's outlook has expired or cannot be read, the source fails (grey), never calm. A later day that cannot be read shows "Not available" and is named in the summary. One limit: a layer with no areas at all is reported as no risk, which is what SPC publishes on a quiet day, but an empty layer caused by a broken upstream feed would look the same.

| Param | Default | Meaning |
|---|---|---|
| `active_min` | `enh` | `mrgl`, `slgt`, `enh`, `mdt` or `high`. |
| `days` | `3` | How many days ahead to show, 1 to 3. |

### `wpc_rainfall_outlook` — Flash flood outlook (panel: Water)

The Weather Prediction Center's Excessive Rainfall Outlook for your location: the chance that rainfall exceeds flash flood guidance within 25 miles of a point. The categories are marginal (at least 5%), slight (15%), moderate (40%) and high (70%). It sits next to river stages, so the panel says both what rain is forecast and what the rivers are doing. Default interval 30 minutes. No key.

Goes **active** when any day reaches `active_min` (default `moderate`). It is checked and fails the same way as `spc_outlook`.

| Param | Default | Meaning |
|---|---|---|
| `active_min` | `moderate` | `marginal`, `slight`, `moderate` or `high`. |
| `days` | `3` | How many days ahead to show, 1 to 3. |

### `aviation_forecast` — Airport forecast (panel: Airports & weather)

The TAF (terminal aerodrome forecast) at your airports, from the Aviation Weather Center. Where `aviation_weather` shows the conditions now, this shows what the airport's forecasters expect over the next `hours`, so a fog or low-cloud forecast shows up before it arrives. Default interval 30 minutes. **Off until airports are set**, and it uses the same list as `faa_airports` unless you give it its own.

A TAF carries no flight category, so it is worked out here from each period's visibility and lowest broken or overcast layer (or vertical visibility), by the standard thresholds: LIFR below 1 mile or 500 ft, IFR below 3 miles or 1,000 ft, MVFR up to 5 miles or 3,000 ft. Periods marked TEMPO or PROB are possible, not prevailing, so they are shown ("LIFR possible (TEMPO)") but do not turn the panel active. An airport with no current TAF, which is common at small fields, shows "No forecast" and is never counted as clear. If none of your airports has a current forecast, the source fails (grey).

Goes **active** when a prevailing forecast period reaches `active_min` within the window; the summary gives the hour (UTC) it begins.

| Param | Default | Meaning |
|---|---|---|
| `airports` | the `faa_airports` list | FAA or ICAO codes. |
| `active_min` | `IFR` | `MVFR`, `IFR` or `LIFR`: the forecast category at which the airport counts as active. |
| `hours` | `12` | How far ahead to look. |

### `adsb_airspace` — Overhead aircraft (panel: Local airspace)

Aircraft in a `width_nm` by `height_nm` window around your place, from adsb.fi, a free community aggregator of volunteer ADS-B receivers (no key, one request a minute; adsb.fi allows one a second). The panel shows the count, how many are low, a map with each aircraft pointing along its track, a list below it (callsign, registration, type, altitude, speed, heading, distance from the centre), and a status column that lists every condition checked (low aircraft, military aircraft in view, squawks 7500, 7600 and 7700, the transponder emergency flag, low and circling) with "None" when it is quiet. An aircraft that adsb.fi's database flags as military carries a MIL tag in the list and a blue marker on the map. The database has no flag for other government aircraft, and a military aircraft with its transponder off is not seen at all. The tag is information and never turns the panel active; the Military aircraft panel does the counting and trending. Hovering or focusing a list row highlights its aircraft on the map and the other way round, and hovering a status line highlights the aircraft counted in it (and the reverse); a click pins the highlight. The feed has no service guarantee and it has no service guarantee and may add limits later, so the source is marked fragile: a failed or stale fetch shows as unknown, never as an empty sky. When the feed answers 429 the relay waits as long as the provider says and shows the source as unknown with that reason. adsb.fi counts 429 answers toward a temporary address ban, so every relay on one machine spaces its requests through a shared file in `/run/lighthouse` (the units set `RuntimeDirectory=lighthouse`); a relay started by hand, without systemd, spaces only its own. Check adsb.fi's terms before showing the board publicly; the feed is for non-commercial use.

The request is centred on your place rounded to 0.1 degree, the same rounding the relay publishes, and the map is centred on that point, so it cannot reveal an exact address. Callsign, registration and type are what each aircraft broadcasts, and are published as received (with anything but letters, digits and hyphens removed). The hex code is used inside the relay to follow an aircraft between fetches and is never published.

A visitor who enters a ZIP code gets the same panel for that place, fetched on demand and reused for five minutes (`visitors.ttl_by_source`), so a place nobody looks at costs nothing. Because that view is sampled only when someone asks, a visitor's place needs at least three fixes on an aircraft before it can call it loitering.

The basemap is OpenStreetMap. Fresnel fetches the handful of tiles the window needs, with your `http.user_agent` (set a contact address there; OpenStreetMap asks for it), keeps them on disk under `data/tiles` for 30 days, and serves them from `GET /v1/map/{z}/{x}/{y}.png`, which answers only for tiles of a window being shown. Visitors' browsers never contact OpenStreetMap, and the board shows its attribution. If tiles cannot load, the aircraft still draw on a plain dark ground. Emergencies and circling aircraft are judged over the whole feed area, a little wider than the window, and are named in text even when just outside the picture. A visitor's ZIP view does not fetch this feed; it shows only for the owner's place.

Goes **active** when an aircraft squawks 7500, 7600 or 7700 (or the transponder's own emergency flag is general, nordo, unlawful or downed; "lifeguard" medevac is not an emergency), or when an aircraft stays below `low_ft` and within `orbit_nm` of its own average position for `loiter_min` minutes, which is how a helicopter or light aircraft orbiting a spot looks. Loiter tracking lives in the relay's memory, so a restart waits one full window before it can report. Traffic at a nearby airfield also flies low and in circles; list the field in `ignore_near` to silence it. Fails visibly when the response is the wrong shape or the feed's own clock is more than `max_feed_age_s` away from ours.

| Param | Default | Meaning |
|---|---|---|
| `width_nm` | `50` | Width of the map window in nautical miles, 10 to 140. |
| `height_nm` | `30` | Height of the map window, 10 to 140. |
| `low_ft` | `3000` | Altitude in feet above sea level below which an aircraft counts as low. Add your ground elevation. |
| `loiter_min` | `10` | Minutes an aircraft must stay low and in one small area. |
| `orbit_nm` | `3` | Largest distance from its own average position that still counts as one area. |
| `squawks` | `[7500, 7600, 7700]` | Transponder codes that turn the panel active. |
| `ignore_near` | `[]` | Spots, each `[east_nm, north_nm]` from the centre, where loitering is not reported (an airfield). |
| `ignore_nm` | `3` | Distance around each `ignore_near` spot that is silenced. |
| `max_feed_age_s` | `120` | Seconds the feed's clock may differ from ours before the fetch counts as failed. |

### `mil_air` — Military aircraft (panel: Military aircraft)

Military aircraft in the air worldwide and inside regions you name, with a trend, from adsb.fi's open data API (no key, one request every five minutes; adsb.fi allows one a second). The feed lists the aircraft that community receivers flag as military. The panel shows the count for each series, the mix by role (tankers, transports, patrol and surveillance, fighters and bombers, helicopters, other, sorted by the type code each aircraft broadcasts, with unknown types counted as other), and two weeks of hourly averages with the usual level marked. Each region also gets a map (OpenStreetMap tiles cached by the relay) with one mark per aircraft, shaped and coloured by role; hovering a mark gives its callsign, type, altitude and speed. A circular region's map is a square twice its radius across; an area's map is the box around its border, with the border drawn. A map shows up to 150 aircraft, nearest its centre first, and each series' list is folded until opened.

Under each map is a list of the same aircraft, and the worldwide row has a folded list of up to 150 (sorted by role, then country). Each entry shows what the aircraft broadcasts or the feed's database knows about it: callsign, the full type description (for example "Boeing KC-135R Stratotanker") or the type code, registration or tail number, country, operator where the database has one, altitude, ground speed and track. Hovering or focusing a list row highlights its mark on the map and the other way round. The country is the state the aircraft's transponder address was issued to (ICAO's allocation of the 24-bit address blocks, in `fresnel/icao.py`), which for a military aircraft is almost always the operating state. The feed rarely fills in an operator for military aircraft, and no origin or destination is available, since those come from flight plans that military flights do not file publicly. The hex code is used for the country lookup and is never published.

The relay keeps hourly averages in `data/mil_air.json` for `retention_days` (counts only; no aircraft, callsign or position is stored). For each series and each hour of the day, the usual level is the median of the same hour on the previous 14 days, and it needs 5 of them before it judges anything. Until then the panel says it is learning and never turns active. It goes **active** when the count is at least `surge_ratio` times the usual level and at least `surge_min` aircraft above it. Tankers are checked on their own with `surge_min_tanker`, because a tanker deployment is one of the earliest signs of a campaign. Weekends run quieter than weekdays, so a Monday morning is compared with a mixed baseline; that makes the check lean towards missing a small rise, not inventing one.

Read it as tempo seen by volunteer receivers. Many military flights fly with transponders off or are filtered from public feeds, so a quiet region proves nothing, coverage over open water is thin, and a rise is as often an exercise as a crisis. No region is set by default. Add regions in `config.yaml`:

```yaml
sources:
  mil_air:
    params:
      regions:
        - {name: "Cuba & Florida Straits", lat: 22.5, lon: -80.0, radius_nm: 300}
        - {name: "Gulf of Mexico", lat: 26.0, lon: -90.0, radius_nm: 300}
        - {name: "Continental US", area: conus}
```

A region is a circle (`lat`, `lon`, `radius_nm`) or a named `area`. The one built in is `conus`, the contiguous United States, counted inside its border (Natural Earth's 1:50m country outline, thinned; an aircraft just off the coast, over the Florida Keys or on a river border can fall on either side).

| Param | Default | Meaning |
|---|---|---|
| `regions` | `[]` | Places counted separately, each with a `name` and either `lat`, `lon` and `radius_nm` (25 to 1000, default 250) or an `area` (`conus`). Overlapping regions count an aircraft in each. |
| `surge_ratio` | `2.0` | Times the usual level that the count must reach. |
| `surge_min` | `5` | Aircraft above the usual level that the count must also reach. |
| `surge_min_tanker` | `3` | The same rise for tankers alone. |
| `retention_days` | `60` | Days of hourly averages kept (15 to 365). |
| `max_feed_age_s` | `300` | Seconds the feed's clock may differ from ours before the fetch counts as failed. |

### `cdc_hospital_load` — Hospital load (panel: Health)

Weekly statewide hospital data from the CDC's National Healthcare Safety Network: inpatient and ICU bed occupancy, and the number of patients in hospital with COVID-19, influenza and RSV, compared with the same state two weeks earlier. The state comes from `location.state`. The default interval is 6 hours because the data updates weekly.

Goes **active** when inpatient or ICU occupancy reaches its threshold, or when a pathogen's hospitalized patients rise at least `rise_pct` percent over `weeks` weeks with at least `min_patients` in hospital now. Fails visibly when the newest week is older than `max_age_days` or the state has no data.

| Param | Default | Meaning |
|---|---|---|
| `occupancy_pct` | `85` | Inpatient bed occupancy that turns the panel active. |
| `icu_pct` | `85` | ICU bed occupancy that turns the panel active. |
| `rise_pct` | `50` | Rise in a pathogen's hospitalized patients over `weeks`. |
| `weeks` | `2` | Comparison window. |
| `min_patients` | `50` | Patients in hospital now, so a small count cannot trip the rise rule. |
| `max_age_days` | `21` | Age at which the data counts as failed. |

### `service_status` — Cloud and service status (panel: Cloud & services)

The status of major cloud and SaaS providers, read from each provider's own public status feed: GitHub, Cloudflare, OpenAI, Claude, Atlassian, Discord, Dropbox, Twilio, Zoom, Akamai, Vercel, Slack, Stripe, Google Cloud, Google Workspace, AWS, Azure and Microsoft 365. Default interval 5 minutes. Providers that are not fine are listed first; the rest are folded into "Operating normally".

These feeds are the providers' own word, so they lag a real outage and cannot show a problem a provider has not declared. Three rules keep the panel honest:

- A provider that cannot be reached, or whose feed changed shape, is shown as **unreachable**. It is never counted as fine. A feed that lists only open incidents (Azure) but has stopped updating is unreachable, not "no incidents".
- **Microsoft 365 for business** is shown as **limited coverage** while quiet. Microsoft's public feed for it only says whether the admin center is reachable. It does not publish Teams or Exchange health, so it cannot say those are fine.
- If more than `max_unreachable_pct` of the providers are unreachable, the source fails as a whole.

Goes **active** only when a provider declares a major or critical outage. Degraded service shows in the list and in the summary but does not turn the panel active.

| Param | Default | Meaning |
|---|---|---|
| `exclude` | `[]` | Provider names to leave out (case-insensitive), for example `["Zoom"]`. |
| `add` | `[]` | Your own providers, each `{name, kind, url}`. Kinds: `statuspage` (an Atlassian Statuspage `/api/v2/summary.json`), `google_incidents`, `slack`, `stripe`, `rss_open`, `rss_recent`. |
| `recent_hours` | `6` | How recent an item in a history feed (AWS) must be to count. |
| `max_feed_age_hours` | `6` | An open-incident feed not rebuilt for this long is unreachable. |
| `max_unreachable_pct` | `50` | Share of providers that may be unreachable before the source fails. |

### `cbp_border_waits` — Border truck waits (panel: Supply chain)

Wait times for standard commercial (truck) lanes at the US land border crossings on the Canadian and Mexican borders, from CBP's public Border Wait Times feed, refreshed by CBP about hourly. The feed lists about 85 crossings. Many show "N/A" (no commercial lanes), "Update Pending" or "Lanes Closed" at any moment, so the panel ranks only crossings that report a number and counts the rest. Closed commercial lanes are routine at small ports and are never rated. The feed is stamped in Eastern time.

Goes **active** when any watched crossing has a commercial wait of at least `delay_min` minutes, or when a port is closed. Fails visibly when the feed is older than `max_age_minutes`, is not valid XML, or lists no crossings.

| Param | Default | Meaning |
|---|---|---|
| `delay_min` | `60` | Commercial wait, in minutes, that turns the panel active. |
| `borders` | both | `Canadian Border`, `Mexican Border`, or both. |
| `ports` | `[]` | Only these port names (for example `Detroit`). Empty means every crossing on the chosen borders. |
| `max_listed` | `5` | Crossings listed, longest wait first. |
| `max_age_minutes` | `240` | Age at which the feed counts as failed. |

### `stb_rail_service` — Freight rail service (panel: Supply chain)

How the Class I freight railroads (BNSF, Canadian National, CPKC, CSX, Norfolk Southern, Union Pacific) are running, from the Surface Transportation Board's Open Data Portal. The railroads report to the STB every week, and the portal republishes it a few days later. Two system-wide measures are used: on-time delivery (the share of manifest shipments delivered within 24 hours of the promised time, docket EP 787) and average terminal dwell in hours (docket EP 724). Default interval 6 hours. No key.

The data is weekly and runs a week or two behind, so this is a trend signal, not a live one. Each railroad is judged against its own median of the previous `baseline_weeks` weeks, because the railroads count these measures differently and cannot be compared with each other. A railroad with fewer than six prior weeks is shown but not rated; the on-time measure only began in July 2026.

Goes **active** when a railroad's newest week has on-time delivery `ontime_drop_points` or more under its norm, or terminal dwell `dwell_rise_pct` or more over it. Holiday weeks and winter storms can trigger the dwell rule. Fails visibly when the newest week ended more than `max_age_days` ago or the portal answers with something unexpected, so a stalled feed never looks like calm. A railroad that has not reported the newest week is named and never rated active.

| Param | Default | Meaning |
|---|---|---|
| `railroads` | all six | Railroad marks to watch: `BNSF`, `CN`, `CPKC`, `CSXT`, `NS`, `UP`. |
| `baseline_weeks` | `12` | Prior weeks whose median is a railroad's norm. |
| `ontime_drop_points` | `7` | Percentage points under the norm that turn on-time delivery active. |
| `dwell_rise_pct` | `15` | Percent over the norm that turns terminal dwell active. |
| `max_age_days` | `21` | Age of the newest week at which the data counts as failed. |

### `fda_drug_shortages` — Drug shortages (panel: Health)

Current US drug shortages from the FDA's shortage database (openFDA). The database lists one record per product presentation, so records are grouped by generic drug name. The panel shows how many drugs are on the list, how many have a product unavailable or limited, which drugs were newly listed recently, and the status of every drug on your `watch` list (including "not on the shortage list", so a quiet watch is visible). Default interval 6 hours. openFDA marks this data as unvalidated; it is situational awareness, not medical guidance.

Goes **active** when a watched drug is on the list with a product unavailable or limited, or when at least `new_active` drugs were newly listed (a new drug, or a new product of a listed one) within `new_days` days. Fails visibly when the database was last updated more than `max_age_days` ago or returns nothing.

| Param | Default | Meaning |
|---|---|---|
| `list` | `all` | `all` includes every drug on the shortage list, shown on the board as comma-separated lists of unavailable, limited and available drugs; `none` leaves it out. |
| `watch` | `[]` | Drug names to track; any part of the generic name, any case. |
| `new_days` | `30` | Window for "newly listed". |
| `new_active` | `2` | Newly listed drugs in that window that turn the panel active. |
| `max_age_days` | `14` | Age of the database at which it counts as failed. |
| `max_listed` | `6` | Most rows listed per section. |

### `cdc_wastewater` — Wastewater (panel: Health)

Viral activity in your state's wastewater, from the CDC: SARS-CoV-2, influenza A and RSV. The data updates weekly, so the default interval is 6 hours.

Goes **active** when the share of the state's sites reporting High or Very High for any one pathogen reaches `active_share`.

| Param | Default | Meaning |
|---|---|---|
| `active_share` | `0.5` | A fraction from 0 to 1. |

### `fda_recalls` — FDA recalls (panel: Recalls)

Recalls from the FDA enforcement reports whose distribution is nationwide or includes your state, one row per recall event. Default interval 2 hours.

Goes **active** when a Class I recall (the most serious class) was reported within `active_days`.

| Param | Default | Meaning |
|---|---|---|
| `categories` | `[food]` | Any of `food`, `drug`, `device`. |
| `lookback_days` | `30` | How far back recalls are listed. |
| `active_days` | `3` | How recent a Class I recall must be. |
| `max_items` | `10` | Most listed. |

### `cpsc_recalls` — Consumer product recalls (panel: Recalls)

Recent recalls from the Consumer Product Safety Commission. The CPSC does not grade severity, so this source is informational and stays nominal. Default interval 2 hours.

| Param | Default | Meaning |
|---|---|---|
| `lookback_days` | `14` | How far back recalls are listed. |
| `max_items` | `10` | Most listed. |

### `odin_outages` — Customer power outages (panel: Power grid)

Customers without power, as reported to ODIN, the Outage Data Initiative Nationwide run by Oak Ridge National Laboratory for the Department of Energy. Shows the total for your state, your county, and the country. Default interval 15 minutes. Uses about 200 of the portal's 5,000 daily calls.

**Utilities report to ODIN voluntarily**, so every number is a floor. A state or county with no record has no *reported* outage, which is not the same as no outage. The panel says so in its own words ("reported", "floor, not an all-clear"), and a state with no records shows "None reported" and stays nominal.

Goes **active** when customers out in your county reach `county_active`, or in your state reach `state_active`.

| Param | Default | Meaning |
|---|---|---|
| `county_active` | `1000` | Reported customers out in your county. |
| `state_active` | `25000` | Reported customers out in your state. |
| `max_items` | `5` | Most counties kept in the data. |

### `doe_202c` — DOE emergency orders (panel: Power grid)

Orders the Department of Energy issues under section 202(c) of the Federal Power Act, which let grid operators run plants past normal limits during an emergency, or keep a retiring plant running. Read from DOE's yearly register page, so this is the most fragile source: it parses a web page, and DOE can change the layout. It counts the orders it can read against the order numbers on the page and treats a page it cannot make sense of as a failure ("unexpected response format"), never as "no orders". Default interval 6 hours.

Each order is classified as event-driven (dispatching units, relaxing permit limits, emergency authorizations), a plant-retention order (keeping a plant open), or capacity. Plant-retention orders are renewed every 90 days and are never news.

Goes **active** when a new order that is not a plant-retention renewal appeared within `active_days`. An order it cannot classify counts as news, because an unknown order should not be assumed routine.

| Param | Default | Meaning |
|---|---|---|
| `active_days` | `14` | How long a new order counts as active. |
| `max_items` | `5` | Most orders listed. |

### `nerc_alerts` — NERC alerts (panel: Power grid)

The latest alerts from the North American Electric Reliability Corporation, such as Level 2 and Level 3 alerts. NERC builds its list in the browser, so Fresnel reads the JSON behind the site's own search. The dates are NERC's document dates, so this source is informational: it lists the latest alerts with links and stays nominal. If the search stops returning alert documents, that is reported as a failure. Default interval 6 hours.

| Param | Default | Meaning |
|---|---|---|
| `max_items` | `5` | Most alerts listed. |
| `pages` | `2` | Search result pages read per query. |

### `grid_operators` — Regional grid dashboards (panel: Power grid)

Links to the dashboards that each regional operator maintains: ERCOT, CAISO, PJM, MISO, SPP, NYISO, ISO-NE, and the EIA Grid Monitor, which covers every region including utilities outside the ISO markets (most of the Southeast and West). Nothing is fetched. Operators publish their emergency alerts in different formats or not at all, and some require accounts, so there is no reliable way to read them all. The panel links to the source of truth instead.

| Param | Default | Meaning |
|---|---|---|
| `operators` | all eight | Any of `ercot`, `caiso`, `pjm`, `miso`, `spp`, `nyiso`, `isone`, `eia`. Trim the list to your region. |
| `links` | `[]` | Your own links, as `{name: "My utility", url: "https://..."}`, such as your utility's outage map. |

```yaml
sources:
  grid_operators:
    params:
      operators: [eia]
      links:
        - {name: "Georgia Power outages", url: "https://outagemap.georgiapower.com"}
```

### `ioda_outages` — Internet outages (panel: Internet outages)

Country-level internet outage events from IODA, Georgia Tech's Internet Outage Detection and Analysis, which combines BGP routing, active probing, a network telescope and Google traffic. You choose the countries to watch; the defaults are the United States, Ukraine, Russia, Iran, Israel, Taiwan and Venezuela. Default interval 30 minutes. No key.

A watched country with an event still running (its end within `ongoing_slack_min` of now) and lasting at least `min_minutes` goes **active**. Every watched country gets a row, including those with no outage, so the panel always shows what is being watched: "No outage", "Outage running 3 h" with the measurement that saw it, "Outage ended 5 h ago", or "Not checked" when IODA did not answer for it. Scores have no fixed scale, so they are not shown or rated. Duration matters: an event lasting many days is usually a chronic condition (a blocked service, for example), while a new event in a normally steady country is the signal. A country that could not be checked is named in the summary. If none can be checked, or IODA returns an error, the source fails (grey), never calm.

| Param | Default | Meaning |
|---|---|---|
| `countries` | US, UA, RU, IR, IL, TW, VE | Two-letter country codes. |
| `window_hours` | `24` | How far back events are looked for. |
| `ongoing_slack_min` | `30` | An event ending within this many minutes of now counts as running. |
| `min_minutes` | `30` | Shorter events are listed but do not turn the panel active. |
| `max_listed` | `8` | Events listed. |

### `chokepoints` — Shipping chokepoints (panel: Supply chain)

Daily vessel transits through major shipping chokepoints, from the IMF's PortWatch, which counts them from satellite ship-tracking data. The default set is the Panama Canal, Suez Canal, Bab el-Mandeb Strait, Strait of Hormuz, Malacca Strait and Taiwan Strait. Default interval 6 hours. No key.

Each chokepoint is judged against its own history: the latest week's daily average against the 90 days before it, and against the year before it. The year window matters because a long disruption pulls the 90-day average down with it and would otherwise look normal after a few months. A drop of `drop_pct` against either goes **active**. The summary names the chokepoint and which baseline it fell against.

The data lags by a few days, and the summary says what date it runs through. If the newest data is older than `max_age_days`, the source fails (grey). A chokepoint without enough history, or averaging fewer than `min_baseline` transits a day, is listed as not rated rather than judged on noisy counts. Counts come from ship-tracking signals, so a lapse in tracking can look like a drop in traffic.

| Param | Default | Meaning |
|---|---|---|
| `names` | the six above | PortWatch chokepoint names. Others, such as `Dover Strait`, `Gibraltar Strait` or `Yucatan Channel`, can be added. |
| `drop_pct` | `30` | Percent below the baseline that counts as a drop. |
| `recent_days` | `7` | Days averaged for the current figure. |
| `baseline_days` | `90` | Days before that for the short baseline. |
| `year_days` | `365` | Days before that for the long baseline. |
| `max_age_days` | `10` | Older data is a failure. |
| `min_baseline` | `5` | Chokepoints averaging fewer daily transits are not rated. |

A chokepoint that has been down for months stays active until it recovers or you remove it from `names`.

PortWatch is served from an ArcGIS service shared by all of its users, with a quota of 6,000 request units a minute. The source asks the service for window totals (the latest day, the 7-day, 90-day and 1-year sums per chokepoint) instead of downloading a year of daily rows, so a fetch is four small requests. If the service answers `429` the source waits 65 seconds and retries, and the service sometimes rejects a valid query with a brief `400` or `499` that clears on the next try, so those retry after a few seconds. After four tries the source fails with "upstream is rate limiting requests, will retry" or "upstream refused the query" and tries again on the shorter retry schedule above.

### `fdic_failures` — Bank failures (panel: Finance)

Failed banks from the FDIC's failure list (`api.fdic.gov`), newest first, with the failure date and the bank's assets. Default interval 6 hours. No key. The list follows FDIC's own publication, which can run a few days behind a failure.

Failures are rare, so most days the panel shows how long it has been since the last one and how many happened in the past year. It goes **active** when a failure falls inside `active_days`.

| Param | Default | Meaning |
|---|---|---|
| `active_days` | `14` | A failure this recent turns the panel active. |
| `window_days` | `365` | The span for the failure count. |
| `max_items` | `5` | Most failures listed. |

### `federal_register` — Presidential documents (panel: Federal actions)

Recent executive orders from the Federal Register API (`federalregister.gov`), shown as plain headlines, and new national emergency declarations. Default interval 1 hour. No key. Documents reach the Federal Register a few days after they are signed.

It goes **active** only when a *new* national emergency is declared within `active_days`. The annual "Continuation of the National Emergency" notices are routine renewals and are ignored. The emergency test reads the document title ("Declaring…", "Declaration of…" plus "emergency"), so an emergency announced under an unusual title could be missed.

| Param | Default | Meaning |
|---|---|---|
| `window_days` | `21` | How far back executive orders are listed. |
| `active_days` | `7` | A new emergency declaration this recent turns the panel active. |
| `max_items` | `6` | Most executive orders listed. |

### `spc_storm_reports` — Storm reports (panel: Local)

Preliminary tornado, wind and hail reports from NOAA's Storm Prediction Center, within `radius_km` of your location. Default interval 10 minutes. No key. Reports come from spotters, the public and emergency managers, and are entered by NWS offices. They are **preliminary and unverified**, and an empty list means none were reported to the SPC, not that none occurred. The report day runs 12Z to 12Z.

It goes **active** when a significant report is within `radius_km` and newer than `active_hours`. Significant means any tornado, wind damage or a wind of `min_wind_mph` or more, or hail of `min_hail_in` inches or more. If the file has not been regenerated for `max_file_age_hours`, or its layout changes, the source fails (grey).

| Param | Default | Meaning |
|---|---|---|
| `radius_km` | `150` | Reports within this distance are listed. |
| `active_hours` | `6` | A significant report this recent turns the panel active. |
| `min_wind_mph` | `58` | Wind speed that counts as significant. |
| `min_hail_in` | `1.0` | Hail size in inches that counts as significant. |
| `max_items` | `8` | Most reports listed. |
| `max_file_age_hours` | `24` | A file not updated for this long is a failure. |

### `rss_headlines` — Headlines (panel: Headlines)

Headlines from RSS or Atom feeds that you choose, from the publishers' own feeds. Default interval 15 minutes. No key. The defaults are BBC World and NPR. Headlines are shown as headlines. They never change any panel's status and never trigger Foghorn, and outlets sometimes get breaking news wrong in the first minutes.

A feed whose newest item is older than `stale_days` is shown as **stale** and its items are left out, because some publishers leave a dead feed answering normally (CNN's top-stories feed, for one, still responds but has not had a new item since 2023). If no feed is current, the source fails (grey). A feed that includes a DTD is refused. RSS 2.0, Atom and RSS 1.0 (RDF) feeds are read.

```yaml
sources:
  rss_headlines:
    params:
      feeds:
        - name: BBC World
          url: https://feeds.bbci.co.uk/news/world/rss.xml
        - name: NPR
          url: https://feeds.npr.org/1001/rss.xml
          keywords: [grid, outage, storm]   # optional: keep only items mentioning one of these
          exclude_url: [/opinion/]          # optional: drop items whose link contains any of these
          max_items: 3
```

| Param | Default | Meaning |
|---|---|---|
| `feeds` | BBC World, NPR | List of `name` and `url`, plus optional `keywords`, `exclude_url` (drops items whose link contains any listed string, such as `/opinion/`), `max_items` (default 5), `stale_days` and `max_age_hours`. The last two override the settings below for one feed, which suits a weekly blog. |
| `stale_days` | `3` | A feed older than this is stale. |
| `max_age_hours` | `48` | Items older than this are dropped. |
| `max_items` | `12` | Most headlines shown in total. |

### `cisa_kev` — Known exploited vulnerabilities (panel: Cyber)

Vulnerabilities the US Cybersecurity and Infrastructure Security Agency has confirmed are being exploited. This is a national feed, not tied to your location. Default interval 30 minutes.

Goes **active** when entries were added within `active_days`.

| Param | Default | Meaning |
|---|---|---|
| `active_days` | `1` | How recent an addition must be. |
| `window_days` | `7` | How far back entries are listed. |
| `max_items` | `25` | Most listed. |

### `swpc_kp` — Geomagnetic activity (panel: Space)

The planetary K-index from NOAA's Space Weather Prediction Center, translated into the G scale (Kp 5 is G1, up to Kp 9 as G5). Relevant to HF radio and aurora. Default interval 5 minutes.

Goes **active** at `active_g` or higher.

| Param | Default | Meaning |
|---|---|---|
| `active_g` | `1` | G level (1 to 5). |
| `recent` | `8` | How many recent readings to include. |

### `swpc_scales` — Space weather scales (panel: Space)

NOAA's current radio blackout (R), solar radiation storm (S) and geomagnetic storm (G) levels. Default interval 5 minutes.

Goes **active** when any of the three reaches its threshold.

| Param | Default | Meaning |
|---|---|---|
| `active_r` | `2` | Radio blackout level. R1 flares are routine, so the default starts at R2. |
| `active_s` | `1` | Solar radiation storm level. |
| `active_g` | `1` | Geomagnetic storm level. |

### `nhc_storms` — Tropical storms (panel: Tropical)

Active tropical cyclones from the National Hurricane Center, with their category and position. Default interval 15 minutes.

Goes **active** when a storm is in a basin you watch. Storms elsewhere are listed but leave the panel nominal.

| Param | Default | Meaning |
|---|---|---|
| `basins` | `[al]` | `al` Atlantic, `ep` eastern Pacific, `cp` central Pacific. |

### `gdacs_hazards` — Global hazards (panel: Global hazards)

Earthquakes, tropical cyclones, floods, volcanoes, droughts and wildfires worldwide, from GDACS, the Global Disaster Alert and Coordination System run by the United Nations and the European Commission. Default interval 30 minutes. No key. GDACS rates each event green, orange or red by its likely humanitarian impact, and most events are green, so the panel lists only orange and red events, plus an event at any level in a country you watch or within `near_km` of home. Events GDACS no longer marks as current, or not updated in `window_days`, are dropped.

Goes **active** for a red alert anywhere, for an orange cyclone, flood or volcano anywhere, and for an orange alert of any type in a watched country or near home. Orange earthquakes (every week or two) and orange droughts and wildfires (they last months) are listed but do not turn the panel active on their own. Fails visibly when the feed is unreadable or empty.

| Param | Default | Meaning |
|---|---|---|
| `window_days` | `7` | Events not updated in this many days are dropped. |
| `watch_countries` | none | Three-letter country codes (USA, GBR, KEN). Their events show at any alert level. |
| `near_km` | `500` | Distance from `location` inside which an event shows at any alert level. |
| `active_types` | `[TC, FL, VO]` | Event types whose orange alerts turn the panel active (EQ, TC, FL, VO, DR, WF). |
| `max_items` | `15` | Most events listed. |

## Great Britain

These sources are off in a US install until you list them under `sources`, and a relay for Great Britain is described in [Running outside the US](configuration.md#running-outside-the-us). None needs a key. The Met Office, Environment Agency, Elexon, UKHSA, Food Standards Agency and GOV.UK data is published under the Open Government Licence; the Met Office asks that each warning links back to its own page, which the panel does.

### `uk_threat_level` — UK terrorism threat level (panel: Threat level)

The national threat level from GOV.UK's terrorism threat levels page (read through its content API), with the separate Northern Ireland-related level. The level is set by the Joint Terrorism Analysis Centre. Default interval 30 minutes. The text is read from the sentence "The threat to the UK ... from terrorism is *level*", so if GOV.UK rewords it the source fails (grey) with "could not read the threat level" instead of guessing. MI5's own page sits behind a bot check, which is why this reads GOV.UK.

| Param | Default | Meaning |
|---|---|---|
| `active_level` | `critical` | The level at which the panel turns active: `low`, `moderate`, `substantial`, `severe` or `critical`. The panel shows the current level whatever this is set to. |

### `met_office_warnings` — Weather warnings (panel: Local)

Met Office severe weather warnings from its RSS feeds. Default interval 10 minutes. A warning is yellow, amber or red, read from the headline. The feed is empty when nothing is in force. I have not seen an item in a live feed (none was in force when this was written), so the field handling follows the RSS format and is tested against a constructed sample.

| Param | Default | Meaning |
|---|---|---|
| `regions` | `[UK]` | Feed codes: `UK` (whole country), `ni`, `wl`, `sw`, `se` (London and South East England), `em`, `wm`, `ee`, `yh`, `ne`, `nw`, and for Scotland `ta` (Central, Tayside and Fife), `gr` (Grampian), `he` (Highlands and Eilean Siar), `st` (Strathclyde). Others may exist; an unknown code is reported as an error. |
| `active_min_colour` | `amber` | `yellow`, `amber` or `red`. A warning whose colour cannot be read counts as active. |

### `ea_floods` — Flood warnings (panel: Water)

Environment Agency flood warnings and alerts for England (Scotland, Wales and Northern Ireland have their own agencies, not covered here). Default interval 10 minutes. Severe flood warnings and flood warnings turn the panel active; flood alerts ("flooding is possible") are listed without turning it active, because dozens can be out in a wet week.

| Param | Default | Meaning |
|---|---|---|
| `counties`, `areas` | empty | Keep only flood areas whose county or EA area name contains one of these words (`[london]`, `[thames]`). Empty keeps all England. |
| `active_max_level` | `2` | `1` severe warning only, `2` warnings too, `3` alerts too. |
| `max_items` | `25` | Most areas listed. |

### `tfl_status` — London transport and roads (panel: Transit & roads)

Transport for London line status for the tube, Overground, Elizabeth line and DLR, plus road disruption across London. Default interval 5 minutes. No key; the data is TfL Open Data, so acknowledge "Powered by TfL Open Data" if you publish the board. London has engineering works every weekend, so part and planned closures and reduced service are not flagged. A line that is closed, suspended, part suspended or running severe delays turns the panel active, with TfL's own reason. For roads it lists disruptions at serious or severe level, plus any moderate disruption that has a closure, and any major road corridor TfL rates serious or severe.

| Param | Default | Meaning |
|---|---|---|
| `modes` | tube, overground, elizabeth-line, dlr | TfL modes to watch. |
| `disrupted_codes` | `[1, 2, 3, 6]` | TfL status codes that count as disrupted: 1 closed, 2 suspended, 3 part suspended, 6 severe delays. |
| `road_levels` | `[Serious, Severe]` | Road disruption levels that count. |
| `roads` | `true` | `false` leaves roads out. |
| `max_items` | `12` | Most road disruptions listed. |

### `uk_grid` — Great Britain grid (panel: Power grid)

System warnings from Elexon's BMRS, the grid's carbon intensity and the generation mix (the Carbon Intensity API). Default interval 10 minutes. Routine "SO-SO trades" notices are dropped. A warning counts as serious, and turns the panel active for `active_hours`, when its type matches `alert_pattern`. That pattern is my reading of the serious notices (electricity margin, demand control, emergency, disconnection, black start, system stress), not an official list, so check the warning types the panel shows and adjust it.

| Param | Default | Meaning |
|---|---|---|
| `window_hours` | `48` | How far back warnings are listed. |
| `active_hours` | `12` | How long a serious warning keeps the panel active. |
| `alert_pattern` | see above | A regular expression matched against the warning type. |
| `max_items` | `8` | Most warnings listed. |

### `uk_frequency` — GB grid frequency (panel: Power grid)

Great Britain's grid frequency from Elexon's Insights API (`data.elexon.co.uk`, no key), a reading every 15 seconds. The panel shows the latest reading and the mean, lowest and highest over the last `window_minutes` (5). **Active** when that mean is further than `band_hz` (0.20) from 50 Hz. GB frequency swings wider than the Nordic grid's, and the 49.8 to 50.2 Hz line is my reading of the operational limits, not an Elexon alert level. A reading older than `max_age_minutes` (10) is a failure and shows unknown. Default interval 5 minutes. **Off until listed** and Great Britain only.

### `uk_power_price` — GB wholesale power price (panel: Power grid)

The half-hourly market index price, the short-term wholesale price, from Elexon's Insights API (no key), in pounds per megawatt hour. The panel shows the latest half hour and today's range so far with the cheapest and dearest half hour (times in UTC). Only the APX series carries volume, so it is the one used. **Active** at `active_gbp_per_mwh` (250) or more; that is my starting point. A price older than `max_age_minutes` (120) is a failure and shows unknown. Elexon's data licence requires the credit the panel carries: "Contains BSC information that is available from Elexon at no charge and which is licensed under the Elexon Public Data Licence." Default interval 15 minutes. **Off until listed** and Great Britain only.

### `ukhsa_respiratory` — Respiratory illness, England (panel: Health)

Influenza and RSV hospital admission rates (per 100,000, weekly) and the COVID-19 test positivity rate (7-day rolling, sampled weekly) for England, from the UKHSA data dashboard API, with the last eight weeks as a trend. Default interval 1 hour; tier fragile, because the dashboard API is new and its metric names may change. The latest weeks can be revised, and the panel says so. COVID-19 hospital admissions are not used because that series was last updated on 31 October when I checked.

| Param | Default | Meaning |
|---|---|---|
| `active_at` | Influenza 10, RSV 10, COVID-19 15 | The level, in the unit shown, at which that illness turns the panel active. These are my starting points, not UKHSA thresholds. |
| `weeks` | `8` | Weeks in the trend. |

### `fcdo_travel_advice` — Travel advice (panel: Travel advice)

Foreign, Commonwealth & Development Office travel advice for the countries you list, from the GOV.UK content API. Default interval 1 hour. No key. Each row shows the country, the FCDO's warning for it (such as "Advises against all but essential travel to parts") and when and how the advice last changed. Goes **active** when a country has a whole-country warning (advise against all travel, or all but essential travel), or when a country's advice changed within `active_days`. Warnings that cover only parts of a country, such as Kenya's border areas, are shown but do not turn the panel active by themselves. It runs only when listed under `sources` with at least one country, and an unknown country name fails visibly.

| Param | Default | Meaning |
|---|---|---|
| `countries` | none | The last part of each country's address, for example `kenya`, `usa`, `france` (gov.uk/foreign-travel-advice/france). |
| `active_days` | `3` | A change in the advice within this many days turns the panel active. |

### `fsa_alerts` — Food alerts (panel: Recalls)

Food Standards Agency allergy alerts, product recalls and food alerts for action. Default interval 30 minutes. Allergy alerts and recalls are routine, so only a "food alert for action" turns the panel active, for `active_days` after it is issued or updated.

| Param | Default | Meaning |
|---|---|---|
| `window_days` | `14` | How far back alerts are listed. |
| `active_days` | `3` | How long an action alert keeps the panel active. |
| `active_kinds` | `[FAFA]` | Alert types that turn the panel active: `FAFA` (for action), `PRIN` (product recall information), `AA` (allergy alert). |
| `max_items` | `15` | Most alerts listed. |

## Norway

These sources are off in a US install until you list them under `sources`. A relay for Norway is described in [Running outside the US](configuration.md#running-outside-the-us), with [`config.no.example.yaml`](../fresnel/config.no.example.yaml) as its starting point. None needs a key. MET Norway's data is licensed under the Norwegian Licence for Open Government Data (NLOD) 2.0 and Creative Commons BY 4.0 and asks that you credit MET Norway, which the panel's source lines do. MET Norway also requires an identifying User-Agent with a contact address (generic ones are rate-limited or blocked); the relay sends the one in `http.user_agent`, so set it. Check NVE's terms on varsom.no before showing the board publicly.

### `met_no_warnings` — Weather warnings (panel: Local)

Weather warnings from MET Norway's MetAlerts feed, in English. Land warnings are kept for the counties you list under `counties` (Norway's county numbers: 55 Troms, 56 Finnmark, 18 Nordland, 03 Oslo, 46 Vestland; empty for the whole country). Sea warnings carry no county, so they appear only for coastal areas named in `marine_areas` (a piece of the area's name, matched without regard to case). Test messages are ignored. **Active** when a warning reaches `active_min_colour` (default orange), or has no readable level. Default interval 10 minutes.

### `met_no_forecast` — Forecast (panel: Local)

The forecast for your `location` from MET Norway's Locationforecast: temperature and wind now, then the range, peak wind and rain for the next 24 hours and the 24 hours after. It works for any place in the world, so another country's board can use it too. It informs and never turns the panel active; the warnings do that. Default interval 30 minutes.

### `nve_varsom` — Avalanche, flood and landslide (panel: Local)

NVE's Varsom warning service. `avalanche_regions` lists Varsom avalanche regions (3011 Tromsø, 3010 Lyngen, 3009 Nord-Troms, 3012 Sør-Troms, 3006 Finnmarkskysten, 3007 Vest-Finnmark); each row shows today's and tomorrow's danger on the 1 to 5 scale. `counties` lists county numbers for flood and landslide warnings, which are shown from yellow upward. **Active** at avalanche danger 3 (considerable) or flood and landslide level 3 (orange) or higher (`active_avalanche`, `active_level`). The three NVE interfaces are versioned; if NVE retires a version the source goes grey with a plain error, never an empty "all clear". Default interval 30 minutes.

### `avinor_flights` — Cancelled and delayed flights (panel: Airports & weather)

Avinor's open flight data feed (`asrv.avinor.no`, no key) for the airports in `airports`, given as three-letter codes (TOS Tromsø, BDU Bardufoss, EVE Evenes, ALF Alta, KKN Kirkenes, BOO Bodø). It checks flights from `hours_back` hours ago to `hours_ahead` hours ahead, and lists cancellations and delays of `delay_minutes` or more, since about half of all flights carry a small revised time. **Active** when one airport has `active_cancelled` cancellations. Avinor asks to be contacted before heavy use, so the default interval is 5 minutes, one small request per airport. The panel carries the credit "Flight data from Avinor". **Off until listed** and Norway only.

### `entur_disruptions` — Ferry, bus and train notices (panel: Transit & roads)

Disruption notices from Entur's national situation feed, for the Entur codespaces in `datasets` (TRO Troms, FIN Finnmark, NOR Nordland). Notices that have ended or start more than `upcoming_hours` ahead are left out, and the text is shown in Norwegian as published. **Active** while a notice of severity `active_severity` (severe or verySevere) is in force. `only_matching` keeps, for the codespaces you name, only the notices whose text (either language) contains one of your words, which suits a national feed such as `NSB` (Vy trains). Rail notices there are per departure and often name only stations, so a notice that names no place does not match. Entur requires every client to identify itself, so the relay sends `ET-Client-Name: ashenroot-lighthouse`. The data is open under NLOD. Default interval 10 minutes. **Off until listed** and Norway only.

### `arva_outages` — Power outages (panel: Power grid)

Current outages and planned shutdowns from Arva's public map layers (`arcgis.tromskraft.no`, no key). Arva publishes no terms, so the source polls gently every 10 minutes and shows unknown on a failure, never "no outages". Rows match on `municipalities` (names as Arva writes them, capitals, for example TROMSØ) or on `areas` (purchase area TROMS); list both because planned rows often carry no area. **Active** at `active_customers` customers or more in current outages. Texts are Norwegian as published. A start time in a current outage can lie in the future, so only the crew-by time is shown. `links` adds plain link rows for grid companies with no open feed, such as Vissi in Kåfjord. **Off until listed** and Norway only.

### `fhi_respiratory` — Respiratory illness, Norway (panel: Health)

The weekly share of laboratory tests that are positive for influenza, RSV and COVID-19, from the Norwegian Institute of Public Health's open statistics API (`statistikk-data.fhi.no`, no key, NLOD 2.0). The data comes from the MSIS laboratory database and FHI's influenza reference laboratory. FHI updates it on Thursdays and the latest week runs about two weeks behind, so each row names its week. `series` picks `NONSTL` (the default: samples from ordinary clinical care at every lab, thousands a week) or `STL` (the small sentinel series from GP clinics). `active_at` sets the percentage positive that turns the panel active for each illness; the defaults (influenza 10, RSV 10, COVID-19 15) are starting points of mine, not FHI thresholds. `links` adds plain link rows for related pages with no open feed. FHI asks to be credited, and the panel carries the credit. **Off until listed** and Norway only.

### `barentswatch_ais` — Ship traffic (panel: Supply chain)

Vessels reporting a position in the last hour inside each of your `areas` (`name`, `lat`, `lon`, `radius_nm`; each is a square reaching `radius_nm` from its centre), split into cargo, tanker, passenger and fishing, with the number under way. The data is the Norwegian Coastal Administration's open AIS, served by BarentsWatch under NLOD. It covers the Norwegian economic zone, leaves out fishing vessels under 15 m and leisure craft, and shows no ship with its transponder off, so it measures commercial shipping and not a threat picture. The panel informs and never turns active. It needs a free BarentsWatch client: log in at barentswatch.no/minside, register an **AIS-client** (grant type client_credentials, scope `ais`), put its id in `client_id` and store the secret with `fresnel key set barentswatch`. The panel carries BarentsWatch's required credit, "Data levert av BarentsWatch". Default interval 10 minutes. **Off until listed** and Norway only.

### `grid_frequency` — Nordic grid frequency (panel: Power grid)

The Nordic grid's frequency from the per-second reading behind Statnett's operating-data page (`driftsdata.statnett.no`, no key). The grid runs at 50 Hz; a sustained drift means generation and demand are out of balance. The panel shows the latest reading and the mean, lowest and highest over the last `window_minutes` (5). **Active** when that mean is further than `band_hz` (0.10) from 50 Hz, the edge of the Nordic normal band; that line is my choice, not a Statnett alert level. A reading older than `max_age_minutes` (10) is a failure and shows unknown. The endpoint is undocumented and Statnett publishes no terms for it, so it can change without notice; the source polls every 5 minutes. **Off until listed** and Norway only.

### `spot_price` — Electricity price (panel: Power grid)

Day-ahead spot prices for one Norwegian price zone from Hva koster strømmen.no (`hvakosterstrommen.no`, free and open, no key). `zone` is NO1 Oslo, NO2 Kristiansand, NO3 Trondheim, NO4 Tromsø (the default) or NO5 Bergen. The panel shows the price this hour, today's range with the cheapest and dearest hour, and tomorrow's range once it is published (from about 13:00 Oslo time). Prices are NOK per kWh without VAT, which NO4 does not pay; the site converts from ENTSO-E euro prices with the Norges Bank rate, so they can differ slightly from Nord Pool. **Active** at `active_nok_per_kwh` (1.5) or more this hour; that is my starting point for NO4, where prices are usually low. The site asks for a credit, and the panel carries "Strømpriser levert av Hva koster strømmen.no". Default interval 30 minutes. **Off until listed** and Norway only.

## When a feed blocks your server

Some publishers sit behind a content network that refuses addresses belonging to hosting providers. The source then shows **`HTTP 403`** in `/v1/health` and its panel row says unknown. Confirm it with:

```
curl -sS -i -m 20 https://THE-FEED-URL | head -20
```

An "Access Denied" page from a content network (for example `AkamaiGHost`) means the block is on your server's address. Changing the User-Agent does not help. You have three options.

**Turn it off.** The panel stops showing the source:

```yaml
sources:
  faa_airports:
    enabled: false
```

**Accept "unknown".** Leave it on. The row shows unknown with a link to the publisher's page, so one click gets you the live data. The relay is reported as `degraded` in `/v1/health` while a source is failing.

**Fetch it through another network.** Only that source goes through the proxy:

```yaml
sources:
  faa_airports:
    proxy: socks5h://127.0.0.1:1080
```

Proxies can be `http://`, `https://`, `socks5://` or `socks5h://` (the `h` makes the proxy look up the name, which is what you want). If you have a machine on a network the publisher accepts, such as a home computer, you do not need any proxy software. Run this on that machine:

```
ssh -N -R 127.0.0.1:1080 tunnel@your-server
```

The `-R` with only a port is a built-in SOCKS proxy (OpenSSH 7.6 or newer). The server then listens on `127.0.0.1:1080`, and requests exit from the home machine's connection. Test it on the server before putting it in the config:

```
curl -sS -m 20 -x socks5h://127.0.0.1:1080 -o /dev/null -w "%{http_code}\n" https://THE-FEED-URL
```

A `200` means it works. Use a dedicated SSH account with no shell for the tunnel, and run it as a service on the home machine so it restarts after a reboot or a dropped connection. If the tunnel is down, the source goes unknown and nothing else is affected. If the proxy URL carries a username and password, keep the config file private.

### Keeping the tunnel up

A laptop that sleeps drops the tunnel. Run it from a machine that stays on, such as a Raspberry Pi or a small home server. On a Linux machine with systemd, create `/etc/systemd/system/fresnel-tunnel.service`:

```ini
[Unit]
Description=Reverse SOCKS tunnel to the Lighthouse server
After=network-online.target
Wants=network-online.target

[Service]
User=pi
ExecStart=/usr/bin/ssh -N -R 127.0.0.1:1080 \
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes \
  -i /home/pi/.ssh/tunnel_key tunnel@your-server
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
```

Change `User`, the key path and the server address, then `sudo systemctl enable --now fresnel-tunnel`.

- Make the key with `ssh-keygen -t ed25519 -f ~/.ssh/tunnel_key -N ""` on the home machine, and add its public half to `~tunnel/.ssh/authorized_keys` on the server. Create that account with `sudo adduser --disabled-password --shell /usr/sbin/nologin tunnel`; `ssh -N` does not need a shell.
- On the server, prefix the key's line in `authorized_keys` with `restrict,port-forwarding,permitlisten="127.0.0.1:1080"` so the key can open that one port and nothing else (OpenSSH 8.0 or newer). Check that the tunnel still comes up afterwards, and remove the `permitlisten` part if your version rejects it.
- `ServerAliveInterval` lets the client notice a dead connection within about 90 seconds, and `ExitOnForwardFailure` makes it quit and retry if the server still holds the old connection's port.
- On a Mac, a launchd agent that runs the same `ssh` command with `KeepAlive` does the job, but the tunnel still drops whenever the Mac sleeps.


## Adding a source

Sources are small: one file in `fresnel/fresnel/sources/` that sets an `id`, `title`, `panel`, `page` (the publisher's page) and `default_interval`, and implements `async def fetch()` returning a `Result` with the data, a one-line summary, `nominal` or `active`, and a link. Register it in `fresnel/fresnel/sources/__init__.py`, give it fixture data in the tests, and add a renderer in `board/app.js` if the default rows do not suit it. `sources/cisa_kev.py` is a complete short example. This is for people running their own fork.
