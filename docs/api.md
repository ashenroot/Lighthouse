# API

Fresnel serves JSON over HTTP. The board uses it, and so can anything else: a phone shortcut, a status display, a monitoring check. Everything is under `/v1`. Responses are JSON. Schemas are in [`contract/`](../contract).

All `GET` routes are open and read-only. Only `PUT /v1/push/{slot}` needs a token.

## `GET /v1/snapshot`

Everything the board needs, in one document.

```json
{
  "schema": "...",
  "generated_at": "2026-10-14T18:40:02Z",
  "location": {"name": "Kansas City, MO", "state": "MO", "county_fips": "29095",
               "approx_lat": 39.1, "approx_lon": -94.6},
  "panels": {"local": {"status": "nominal", "sources": ["nws_alerts", "openfema"]}, ...},
  "sources": {"nws_alerts": { ... }, ...},
  "setup": [{"id": "...", "title": "...", "panel": "...", "key": "eia", "label": "EIA", "signup_url": "...", "command": "fresnel key set eia"}],
  "push": { "brief": { ... }, "context": { ... } }
}
```

`location` is public, so the coordinates are rounded to 0.1 degree. `panels` maps each panel to its worst status and its source ids; `sources` maps each enabled source id to its envelope; `setup` lists sources that are waiting for a free API key (see [API keys](keys.md)); they are left out of `sources` and `panels`. `push` holds what outside producers sent.

The response has an `ETag`. Send it back as `If-None-Match` and an unchanged snapshot answers `304` with no body. The board does this on every refresh.

### Another place, and the owner

Two optional request headers change the answer:

| Header | Effect |
|---|---|
| `X-Lighthouse-Zip: 64111` | Recomputes the place-dependent sources for that US ZIP Code. `location` becomes that place's county and state (the ZIP itself is never echoed), `place` describes the result, and `linked` lists sources that cannot be shown for it, each with the publisher's page. Responses carry `Vary` on both headers and `Cache-Control: private`. |
| `Authorization: Bearer TOKEN` | A token with the `admin` slot is the owner: every placeable source, no visitor limits. A token that is not one is treated as a visitor, with `place.token_rejected: true`. |

```json
"place": {"role": "visitor", "ok": true, "name": "Jackson County, MO", "state": "MO", "ttl_seconds": 3600, "loading": 0},
"linked": [{"id": "eia_fuel_prices", "title": "Fuel prices (EIA)", "panel": "supply", "url": "https://www.eia.gov/petroleum/gasdiesel/"}]
```

When a place cannot be shown, `place.ok` is `false` and the snapshot is the default one. `place.reason` is `unknown_zip`, `disabled`, `not_allowed`, `rate_limited`, `new_places_limit` or `error` (something went wrong building the place; the relay logs it); `message` says it in words and `retry_after` (seconds) is set when waiting helps. `loading` counts local sources still being fetched for the first time; ask again in a few seconds. Without the ZIP header the response has no `place` or `linked` fields, except `place.role` when a token was sent.

## Source envelope

`GET /v1/sources/{id}` (or an entry of `sources`) returns one source:

| Field | Meaning |
|---|---|
| `id`, `title`, `panel` | Which source this is. |
| `tier` | `push` for pushed slots, otherwise the source's tier. |
| `status` | `nominal`, `active`, `unknown` or `info`. |
| `summary` | One line, suitable for a notification. Starts with "Stale:" when the data is old. |
| `source_url` | The publisher's page. |
| `fetch` | `ok`, `fetched_at`, `last_attempt_at`, `stale_after` (seconds), `stale`, `error` (cleaned text or null), `consecutive_failures`. |
| `data` | The source's own rows, in the shape its board renderer expects. |

An unknown source id answers `404`.

## `GET /v1/health`

For monitoring. Always answers when the relay is running.

```json
{
  "ok": true, "degraded": false, "version": "0.1.0", "uptime_s": 86400,
  "sources": [{"id": "nws_alerts", "status": "nominal", "stale": false,
               "last_success": "...", "consecutive_failures": 0, "error": null}],
  "push": [{"slot": "brief", "received_at": "...", "stale": false}],
  "push_enabled": true,
  "mailbox": { ... },
  "brief_ntfy": { ... }
}
```

`degraded` is true if any source is stale or reporting an error. `mailbox` and `brief_ntfy` appear only when enabled. Point an uptime monitor at this and alert on `ok` missing or `degraded` staying true.

## `GET /v1/brief`

The latest brief, as a push envelope. `GET /v1/brief/YYYY-MM-DD` returns the archived brief for a date, or `404`.

## `GET /v1/map/{z}/{x}/{y}.png`

A basemap tile for the Airspace panel (OpenStreetMap, cached on the relay). It answers only for the tiles of a window the panel is currently showing (yours, or a ZIP place you are viewing as owner), listed in the `adsb_airspace` data under `map.tiles`, and is `404` for anything else.

## `GET /v1/metrics`

Traffic and relay health for the owner. Needs `Authorization: Bearer <token>` with the `admin` slot: `401` with no token, `403` with any other, `404` when `metrics.enabled` is false. `?days=N` sets the window (1 to `metrics.retention_days`, default 30). The response is never cached.

```json
{
  "timezone": "UTC", "version": "0.1.0", "uptime_s": 400000,
  "days": [{"day": "2026-12-27", "visitors": 41, "visits": 50, "page_loads": 82, "api_requests": 1200, "zip_lookups": 3, "tiles": 300, "bot_requests": 22, "errors": 0}],
  "totals": {"visits": 900, "page_loads": 1500, "api_requests": 20000, "zip_lookups": 44, "tiles": 5000, "bot_requests": 900, "owner_requests": 3000, "errors": 2, "visitor_days": 790},
  "top": {"referrers": [["(direct)", 310]], "browsers": [], "systems": [], "devices": [], "countries": [], "not_found": [["/.env", 14]]},
  "hours": [0, 0, 0],
  "fetches": {"adsb_airspace": [1400, 40]}
}
```

`visitor_days` is each day's visitors added up, so someone who came on two days counts twice; the relay cannot tell, by design. `hours` is page loads by UTC hour, summed over the window. `fetches` is `[succeeded, failed]` per source for the owner's own place. See [Configuration](configuration.md#metrics) for what is counted and what is never stored.

## `GET /v1/push/{slot}`

The latest content for a slot (`brief`, or `context` if you enabled it), wrapped in an envelope with `status: info`, when it was received, who sent it, and whether it is stale. An unknown slot is `404`.

## `PUT /v1/push/{slot}`

Writes a slot. Requires `Authorization: Bearer TOKEN` where the token allows that slot. The body is JSON, at most `push.SLOT.max_bytes` (default 200000).

**`brief` fields** (unknown fields are rejected):

| Field | Required | Notes |
|---|---|---|
| `generated_at` | yes | ISO 8601 time with a timezone. |
| `format` | no | `text` or `markdown` (default). Both are shown as plain text. |
| `title` | no | Up to 300 characters. |
| `model` | no | Free text naming the producer. |
| `body` | no | Up to 60000 characters. If `sections` is empty, Fresnel splits it into sections ([format](brief.md#the-brief-format)). Text before the first heading stays in `body`. |
| `sections` | no | Up to 30. Each: `body` (required, up to 20000), `title`, `number` (1 to 99), `group`, `criticality` (`quiet`, `notable`, `elevated`, `critical`), `panel`, `sources` (up to 100 `http(s)` links). |
| `source_notes` | no | Up to 50 short strings. |

**`context` fields** (only when `push.context` is enabled in the config): `generated_at` (required) and `items`, up to 50, each with `title` (required), `summary`, `url`, `source`, `published_at`.

Control characters are stripped from every string. Content is stored as text and never interpreted as HTML.

**Responses**

| Code | Meaning |
|---|---|
| 200 | Accepted. |
| 400 | Body is not JSON. |
| 401 | Token missing or wrong. |
| 403 | Token not allowed for this slot. |
| 404 | Unknown slot. |
| 413 | Body larger than the limit. |
| 422 | A field failed validation. The response lists each problem with its location. |
| 503 | No tokens exist yet. Create one with `fresnel token add`. |

## `GET /`

If the relay is not serving the board, answers with a small JSON description. If it is, `/` is the board and everything under `/v1` still takes precedence.

## Cross-origin access

Only `GET` is allowed from other origins, and only those in `server.cors_origins`. `If-None-Match`, `Authorization` and `X-Lighthouse-Zip` are permitted and `ETag` is exposed so a separately hosted board can revalidate and send a place or an owner token.
