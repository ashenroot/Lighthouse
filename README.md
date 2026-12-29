# Lighthouse

A preparedness and threat-awareness board you run yourself. It watches public feeds for your location and shows what needs attention on one page, grouped into tabs: what is happening near you now (weather alerts, storms, floods, air quality, wildfires, airports), the infrastructure around you (power grid, fuel prices, shipping, cyber, space weather), health (hospital load, wastewater, drug shortages, recalls) and the wider world (internet outages, headlines). A daily written briefing from any source you like appears above the tabs as the **Keeper's Log**, with each section rated so you can see at a glance what matters.

Nothing is hardcoded to one place. You give it a ZIP code and it works for any US location. Anyone who opens your board can also type a ZIP code to see local data for their own place, with rate limits that keep your server and the publishers from carrying the load (see [Places and visitors](docs/places.md)). It needs no accounts and no database, and most of it needs no API keys. A few sources use a free key you enter on the server; without one they wait quietly under a Setup line and everything else works (see [API keys](docs/keys.md)).

![The board](docs/board.png)

## The parts

```
 public feeds (NWS, USGS, FEMA, CISA, NOAA, FAA, CDC, FDA, DOE ...)
        │  fetched on a schedule
        ▼
 ┌─────────────────────────────┐        daily brief (optional)
 │  Fresnel — the relay        │◄────── push │ mailbox │ ntfy
 │  fetch · judge · cache      │
 │  serves JSON                │──────► Foghorn: phone alerts through ntfy
 └──────────────┬──────────────┘
                │  GET /v1/snapshot
                ▼
 ┌─────────────────────────────┐
 │  The board                  │   static page; displays what Fresnel decided
 └─────────────────────────────┘
```

| Part | What it is |
|---|---|
| **Fresnel** (`fresnel/`) | The relay. A small Python service that fetches the feeds, decides each one's status, remembers the last good reading, and serves everything as JSON. All logic and all secrets live here. |
| **The board** (`board/`) | A static web page (plain HTML and JavaScript, no build step). Panels are grouped into tabs, each tab shows how many of its panels are active, and the Keeper's Log stays pinned above them. It only displays what Fresnel gives it, and has a ZIP box for looking at another place. Serve it from Fresnel or from any web host. |
| **Keeper's Log** | A daily briefing written by something outside Lighthouse (a scheduled job, an AI assistant, a script) and delivered to Fresnel. Fresnel splits it into rated sections. |
| **Foghorn** | Optional phone notifications through [ntfy](https://ntfy.sh) when a source turns active or the brief goes missing. |

The relay and the board are deliberately separate. The board holds no secrets and makes no decisions, so it can sit on a different server than the relay, and a compromised page cannot reach anything private. API keys are kept only on the relay's server, in files only the service can read, and never appear in the config, the board or the JSON. The one credential a browser holds is the optional owner token (below), which carries no more access than the relay grants it.

## Quick start

On a Linux server with systemd and Python 3.10 or newer (Ubuntu 22.04+, Debian 12+):

```
curl -fsSLO https://raw.githubusercontent.com/ashenroot/Lighthouse/main/install.sh
sudo bash install.sh
```

The installer asks for your ZIP code, an optional airport code and a contact email. It then creates a service account, installs Fresnel, writes a config file, starts a `fresnel` service, and prints the next steps. Your county, state and coordinates come from the ZIP, so there is no code to hunt for.

Check it, then open the board:

```
fresnel check
curl -s http://127.0.0.1:8787/v1/health
```

The board is at `http://127.0.0.1:8787/` on that server. To reach it from your own computer, see [Hosting](docs/hosting.md). For an unattended install, a laptop trial, or a different install location, see [Install](docs/install.md).

Optional: a few extra sources (EIA fuel prices and grid demand, AirNow air quality) need a free key. Get one from the link the board's Setup line shows, then on the server run `sudo fresnel key set eia` (or `airnow`). Fresnel picks it up within a minute, with no restart. To use the board as the owner, create a token and open the board once with it. The owner can look up any ZIP code for every placeable source, with no limits; visitors get the keyless local sources, rate limited:

```
sudo fresnel token add me --slots admin
# then open https://your-board/#key=THE_TOKEN once; the board saves it and clears the address bar
```

Two settings are worth a look in [Sources](docs/sources.md): `balancing_authority` for the grid demand source, and a `watch` list of drugs for drug shortages.

Servers with less than about 1 GB of memory should add swap before installing. See [Small servers](docs/install.md#small-servers).

## Documentation

| Guide | What is in it |
|---|---|
| [Install and update](docs/install.md) | Requirements, installer options, manual install, updating, uninstalling, small servers |
| [Configuration](docs/configuration.md) | Every setting in `config.yaml`, with defaults and examples |
| [Sources](docs/sources.md) | Each feed: what it shows, when it turns active, its settings, and what to do when a feed blocks your server |
| [Places and visitors](docs/places.md) | Showing another US place by ZIP code, the owner and visitor roles, and the limits that keep load bounded |
| [The daily brief](docs/brief.md) | The Keeper's Log: three ways to deliver it, the section and rating format, and a prompt for the job that writes it |
| [Hosting](docs/hosting.md) | Reaching the board from outside: HTTPS, nginx, firewall, a dedicated port, hosting the board separately |
| [API keys](docs/keys.md) | The few sources that need a free key: how to set one, where it is kept, what the board shows without one |
| [Alerts](docs/alerts.md) | Foghorn phone notifications |
| [Commands](docs/cli.md) | Every `fresnel` command |
| [API](docs/api.md) | The JSON the relay serves, and how to push to it |
| [Privacy and security](docs/privacy-security.md) | What leaves your server, what is stored, how secrets are handled |
| [Troubleshooting](docs/troubleshooting.md) | Symptoms and fixes, collected from real installs |

The board itself is described in [`board/README.md`](board/README.md).

## What it reports

Each panel belongs to a tab. A tab's badge counts its active panels, and the **All** tab shows every panel. "Free key" marks the sources that need one; the rest work as installed.

### Now

| Panel | Feeds | Turns active when |
|---|---|---|
| Local | NWS alerts, FEMA declarations, USGS earthquakes, SPC storm reports, SPC severe storm outlook | an alert of moderate or higher severity, a recent declaration for your county, a nearby quake of M4 or more, a significant storm report within 150 km, or an enhanced or higher severe-storm outlook for your point in the next three days |
| Water | WPC flash flood outlook, NWS river flood stages, USGS stream gauges (those the river list does not already show), Drought Monitor | a nearby river gauge at minor flooding or worse (observed or forecast), half the county in severe drought, a moderate or higher flash flood outlook |
| Air & fire | air quality (EPA AirNow monitors with a free key, otherwise modeled), NIFC wildfires | US AQI of 101 or more, an uncontained fire of 100+ acres within 100 km |
| Tropical | National Hurricane Center | a storm in the basin you watch |

### Norway

A relay for Norway uses MET Norway warnings and forecast and NVE's avalanche, flood and landslide warnings, with the aircraft, military aircraft, space weather and headline sources that work anywhere. See [`config.no.example.yaml`](fresnel/config.no.example.yaml) and [Sources](docs/sources.md#norway).

### Great Britain

A relay set up for Great Britain (see [Running outside the US](docs/configuration.md#running-outside-the-us)) uses these in place of the US feeds. They are off in a US install unless you list them.

| Panel | Feeds | Turns active when |
|---|---|---|
| Threat level | UK national terrorism threat level, from GOV.UK | the level reaches the one you set (default critical; the panel always shows the current level) |
| Transit & roads | TfL line status (tube, Overground, Elizabeth line, DLR) and road disruption, for London | a line closed, suspended or running severe delays, or serious road disruption |
| Travel | Foreign Office travel advice for the countries you list | a whole-country warning, or advice changed in the last 3 days |
| Local | Met Office weather warnings | an amber or red warning (or a warning with no stated colour) |
| Water | Environment Agency flood warnings (England) | a flood warning or severe flood warning (alerts are listed, not flagged) |
| Power grid | Elexon system warnings, carbon intensity and generation mix | a serious system notice (margin, demand control, emergency) in the last 12 hours |
| Health | UKHSA influenza, RSV and COVID-19 trends for England | a level you set for an illness (starting points, not official thresholds) |
| Recalls | Food Standards Agency alerts | a food alert for action in the last 3 days |

### Aviation

| Panel | Feeds | Turns active when |
|---|---|---|
| Airports & weather | FAA airport status, airport weather (METAR), airport forecast (TAF) | a delay or ground program at an airport you list, IFR or worse weather there, or an IFR or worse forecast for later |
| Military aircraft | adsb.fi open ADS-B data: military aircraft airborne worldwide and in regions you name, by role, with a 14-day trend against the usual level for the hour | a region or tanker count at least double its usual level and 5 (tankers 3) aircraft above it, after 5 days of history |
| Local airspace | adsb.fi open ADS-B data: aircraft in a 50 x 30 nm window, drawn on a map and listed with callsign, type, altitude and speed | an emergency squawk (7500, 7600, 7700) in range, or an aircraft low and circling a small area for 10+ minutes |

### Infrastructure

| Panel | Feeds | Turns active when |
|---|---|---|
| Power grid | ODIN customer outages, DOE 202(c) emergency orders, NERC alerts, links to regional operators, EIA grid demand (free key) | reported outages reach a threshold in your county or state, a new DOE emergency order (not a plant-retention renewal), demand or its day-ahead forecast within 10% of your grid's one-year peak |
| Supply chain | IMF PortWatch shipping chokepoints, CBP truck waits at the land borders, STB freight railroad service, EIA retail gasoline and diesel prices (free key) | a major chokepoint's weekly traffic far below its norm, a border truck wait of an hour or more or a closed port, a Class I railroad's on-time delivery 7 points under its own recent norm or terminal dwell 15% over it, regional fuel prices up 10% or more over four weeks |
| Finance | FDIC bank failures | a bank failure in the last 14 days |
| Federal actions | Federal Register presidential documents | a new national emergency declaration |
| Cyber | CISA Known Exploited Vulnerabilities | new entries in the last day |
| Cloud & services | Official status feeds of major cloud and SaaS providers (GitHub, Cloudflare, AWS, Azure, Google Cloud, Microsoft 365 and others) | a provider declaring a major outage; unreachable and limited-coverage providers are shown, never counted as fine |
| Space | NOAA planetary K-index and scales | a geomagnetic storm of G1 or more, a radio blackout of R2 or more, a radiation storm of S1 or more |

### Health

| Panel | Feeds | Turns active when |
|---|---|---|
| Health | CDC wastewater, CDC hospital bed occupancy and COVID, flu and RSV patients, FDA drug shortages (every drug on the list, plus an optional watch list) | half the state's wastewater sites at high levels, hospital beds 85% full, a respiratory pathogen's hospital patients up 50% in two weeks, a watched drug short or two new shortage listings in 30 days |
| Recalls | FDA and CPSC | a Class I food recall reaching your state |

### World

| Panel | Feeds | Turns active when |
|---|---|---|
| Global hazards | GDACS (UN and European Commission): earthquakes, cyclones, floods, volcanoes, drought and wildfire worldwide, with the countries you list at every alert level | a red alert, an orange cyclone, flood or volcano, or an orange alert in a watched country |
| Internet outages | IODA (Georgia Tech), for the countries you list | a watched country has an internet outage event still running |
| Headlines | RSS feeds you choose (BBC and NPR by default) | never active; a stale feed shows as stale |

The **Keeper's Log** (your daily brief) is pinned above the tabs and is never active; it shows your rated sections.

For a visitor's ZIP, the sources that need a key or many calls (river stages, hospital load, power outages and the like) show a link to the publisher's page instead of data, and national feeds are unchanged. [Places and visitors](docs/places.md) has the full list. Your Keeper's Log and Foghorn alerts always concern your own place.

A source whose data is old, or has never loaded, shows as **unknown** rather than looking fine, and a failed fetch says what failed. Every row links to the publisher's page. All thresholds are settings; see [Sources](docs/sources.md).

Some publishers block requests from cloud and hosting addresses (the FAA airport feed, CISA, FEMA and a few others). When that happens the board shows the failure, and [Sources](docs/sources.md#when-a-feed-blocks-your-server) explains the options.

## Requirements

- A Linux server (a small VPS is enough), or any machine that can run Python 3.10+
- Outbound HTTPS to the public feeds
- For access from the internet: a domain name and a reverse proxy with a certificate ([Hosting](docs/hosting.md))

## Use it, fork it

Lighthouse is published for anyone to run and adapt, under the [MIT license](LICENSE). It is maintained by one person and is not open to outside pull requests or feature requests; fork it and make it yours.
