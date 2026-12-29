"""Ship traffic along the Norwegian coast from the Norwegian Coastal Administration's open AIS, via BarentsWatch.

Counts the vessels that reported a position in the last hour inside each area you name, split into cargo, tanker,
passenger and fishing. Open AIS covers the Norwegian economic zone and leaves out fishing vessels under 15 m and leisure
craft; ships with their transponder off are not seen. The panel informs and never turns active, since a count without a
long baseline says little about trouble. Needs a free BarentsWatch client (scope "ais"): the client id goes in config.yaml
and the secret in the key store (`fresnel key set barentswatch`).
"""
from __future__ import annotations

import math
from datetime import timedelta

from .base import KeyRejected, Result, Source, SourceError

TOKEN_URL = "https://id.barentswatch.no/connect/token"
LATEST = "https://live.ais.barentswatch.no/live/v1/latest/combined"
PAGE = "https://www.barentswatch.no/en/"
NM_KM = 1.852


def square(lat: float, lon: float, radius_nm: float) -> list[list[float]]:
    """A closed GeoJSON ring (lon, lat) for a square that reaches radius_nm from the centre in each direction."""
    dlat = radius_nm * NM_KM / 111.32
    dlon = dlat / max(math.cos(math.radians(lat)), 0.05)
    s, n, w, e = lat - dlat, lat + dlat, lon - dlon, lon + dlon
    return [[w, s], [e, s], [e, n], [w, n], [w, s]]


def category(ship_type) -> str:
    t = ship_type if isinstance(ship_type, int) else -1
    if t == 30:
        return "fishing"
    if 60 <= t <= 69:
        return "passenger"
    if 70 <= t <= 79:
        return "cargo"
    if 80 <= t <= 89:
        return "tanker"
    return "other"


class BarentswatchAis(Source):
    id = "barentswatch_ais"
    page = PAGE
    title = "Ship traffic (BarentsWatch AIS)"
    panel = "supply"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "fragile"
    default_interval = 600
    key = "barentswatch"
    # client_id: your BarentsWatch AIS client, as shown on MyPage (for example you@example.com:lighthouse-no).
    # areas: [{name, lat, lon, radius_nm}], each a square reaching radius_nm from its centre. window_minutes: a vessel counts
    # if it reported a position that recently. moving_knots: at or above this speed a vessel counts as under way.
    default_params = {"client_id": "", "areas": [], "window_minutes": 60, "moving_knots": 0.5}
    needs = ("client_id", "areas")

    _token: str | None = None
    _expires = None

    async def token(self) -> str:
        now = self.ctx.now()
        if self._token and self._expires and now < self._expires:
            return self._token
        resp = await self.ctx.client.post(TOKEN_URL, data={"grant_type": "client_credentials", "scope": "ais",
                                                            "client_id": str(self.params["client_id"]), "client_secret": self.api_key()})
        if resp.status_code in (400, 401, 403):
            raise KeyRejected("BarentsWatch rejected the client id or secret. Check client_id in config.yaml and run: fresnel key set barentswatch")
        resp.raise_for_status()
        try:
            body = resp.json()
            token, ttl = str(body["access_token"]), int(body.get("expires_in", 3600))
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format from the BarentsWatch login") from None
        self._token, self._expires = token, now + timedelta(seconds=max(ttl - 120, 60))
        return token

    async def fetch(self) -> Result:
        areas = self.params["areas"]
        for a in areas:
            if not isinstance(a, dict) or not a.get("name") or not all(isinstance(a.get(k), (int, float)) for k in ("lat", "lon", "radius_nm")) or not 1 <= a["radius_nm"] <= 300:
                raise SourceError("each area needs name, lat, lon and radius_nm (1 to 300)")
        since = (self.ctx.now() - timedelta(minutes=int(self.params["window_minutes"]))).strftime("%Y-%m-%dT%H:%M:%SZ")
        moving = float(self.params["moving_knots"])
        out = []
        for a in areas:
            body = {"modelType": "Simple", "modelFormat": "Json", "since": since,
                    "geometry": {"type": "Polygon", "coordinates": [square(a["lat"], a["lon"], a["radius_nm"])]}}
            resp = await self.ctx.client.post(LATEST, json=body, headers={"Authorization": f"Bearer {await self.token()}"})
            if resp.status_code == 401:
                self._token = None
                raise SourceError("BarentsWatch refused the access token; it will log in again at the next fetch")
            resp.raise_for_status()
            try:
                rows = resp.json()
                if not isinstance(rows, list):
                    raise ValueError
                counts = {"cargo": 0, "tanker": 0, "passenger": 0, "fishing": 0, "other": 0}
                under_way = 0
                for r in rows:
                    counts[category(r.get("shipType"))] += 1
                    sog = r.get("speedOverGround")
                    under_way += isinstance(sog, (int, float)) and sog >= moving
            except (ValueError, AttributeError, TypeError):
                raise SourceError(f"unexpected response format for {a['name']}") from None
            out.append({"name": str(a["name"])[:40], "total": len(rows), "under_way": under_way, **counts})
        total = sum(a["total"] for a in out)
        return Result(data={"areas": out, "window_minutes": int(self.params["window_minutes"])},
                      summary=f"{total} vessels in {len(out)} area{'s' if len(out) != 1 else ''} · " + ", ".join(f"{a['name']} {a['total']}" for a in out),
                      status="nominal", source_url=PAGE)
