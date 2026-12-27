"""Overhead aircraft (adsb.lol community ADS-B feed, no key).

One request a minute for every aircraft within `radius_nm` of the configured place, from adsb.lol, a free community
aggregator of volunteer ADS-B receivers. It has no SLA and may add limits or a key later, so the source is "fragile":
a failed or stale fetch shows as unknown, never as an empty sky. The query is centred on the same rounded coordinates the
relay publishes (about 11 km), and aircraft are reported as offsets in nautical miles from that point, so the panel
cannot reveal an exact address. Callsigns, registrations and hex codes are never kept or published.

Turns active for an emergency squawk (7500, 7600, 7700, or the transponder's own emergency flag) or for an aircraft
that stays low inside a small area for several minutes, which is how a helicopter or light aircraft orbiting a spot looks.
Traffic at a nearby airport also flies low and in circles, so expect some of that near an airfield; `ignore_near`
silences a spot.
"""
from __future__ import annotations

from math import atan2, cos, degrees, hypot, radians

from .base import Result, Source, SourceError

URL = "https://api.adsb.lol/v2/lat/{lat}/lon/{lon}/dist/{dist}"
PAGE = "https://adsb.lol/"
SQUAWK_WORDS = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}
FLAG_EMERGENCIES = {"general": "emergency", "nordo": "radio failure", "unlawful": "hijack", "downed": "downed aircraft"}
MAX_LISTED = 150  # aircraft in the published list, nearest first
MIN_SPEED_KT = 30  # slower than this and it is on the ground or hovering outside what the loiter rule describes


def num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def compass(x: float, y: float) -> str:
    """Eight-point direction of an offset (x east, y north)."""
    names = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return names[int(((degrees(atan2(x, y)) + 22.5) % 360) // 45)]


class AdsbAirspace(Source):
    id = "adsb_airspace"
    title = "Overhead aircraft (adsb.lol)"
    panel = "airspace"
    page = PAGE
    tier = "fragile"
    default_interval = 60
    # The owner's place only: a visitor's ZIP does not make this feed fetch for their place.
    place = "admin"
    # radius_nm: how far out to look. low_ft: altitude (feet above sea level, so add your ground elevation) below which an
    # aircraft counts as low. loiter_min / orbit_nm: an aircraft low for this many minutes and never farther than this
    # from its own average position is loitering. squawks: codes that turn the panel active. ignore_near: places
    # (offset from the centre, nm, as [east, north]) within `ignore_nm` of which loitering is not reported.
    # max_feed_age_s: the feed's own clock may be this far behind ours before the fetch counts as failed.
    default_params = {
        "radius_nm": 25, "low_ft": 3000, "loiter_min": 10, "orbit_nm": 3, "squawks": ["7500", "7600", "7700"],
        "ignore_near": [], "ignore_nm": 3, "max_feed_age_s": 120,
    }

    def __init__(self, cfg, ctx):
        super().__init__(cfg, ctx)
        self.stale_after = cfg.stale_after or max(self.interval * 4, 300)  # a minute-old scope is a scope; a quarter-hour-old one is not
        self._tracks: dict[str, list[tuple[float, float, float]]] = {}  # per aircraft: (time, east_nm, north_nm), kept in memory only
        self._last_seen: dict[str, float] = {}

    async def fetch(self) -> Result:
        loc = self.ctx.location
        radius = max(5.0, min(100.0, float(self.params["radius_nm"])))
        lat0, lon0 = loc.public_lat, loc.public_lon
        resp = await self.ctx.client.get(URL.format(lat=lat0, lon=lon0, dist=int(radius)), headers={"Accept": "application/json"})
        resp.raise_for_status()
        body = resp.json()
        rows = body["ac"] if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise SourceError("unexpected response format")
        now = self.ctx.now().timestamp()
        feed_ms = body.get("now")
        if num(feed_ms) and abs(now - feed_ms / 1000) > float(self.params["max_feed_age_s"]):
            raise SourceError("the feed's clock is out of step with ours; its data may be stale")

        aircraft = []
        for a in rows:
            if not isinstance(a, dict) or not (num(a.get("lat")) and num(a.get("lon"))):
                continue
            if num(a.get("seen_pos")) and a["seen_pos"] > 60:
                continue  # a position last heard over a minute ago
            alt = a.get("alt_baro")
            if alt == "ground":
                continue
            alt_ft = int(alt) if num(alt) else None
            x = (a["lon"] - lon0) * cos(radians(lat0)) * 60
            y = (a["lat"] - lat0) * 60
            if hypot(x, y) > radius:
                continue
            aircraft.append({
                "hex": str(a.get("hex") or ""), "x": round(x, 1), "y": round(y, 1), "alt": alt_ft,
                "trk": int(a["track"]) if num(a.get("track")) else None,
                "gs": int(a["gs"]) if num(a.get("gs")) else None,
                "squawk": str(a["squawk"]) if a.get("squawk") else None, "flag": str(a.get("emergency") or "none").lower(),
            })

        emergencies = self.emergencies(aircraft)
        loitering = self.loitering(aircraft, now)
        low_ft = int(self.params["low_ft"])
        marked = {e["hex"] for e in emergencies}
        looping = {e["hex"] for e in loitering}
        listed = []
        for a in sorted(aircraft, key=lambda a: hypot(a["x"], a["y"]))[:MAX_LISTED]:
            low = a["alt"] is not None and a["alt"] < low_ft
            state = "emergency" if a["hex"] in marked else "loiter" if a["hex"] in looping else "low" if low else "normal"
            listed.append({k: a[k] for k in ("x", "y", "alt", "trk", "gs")} | {"state": state})
        for e in emergencies + loitering:
            e.pop("hex")  # nothing that identifies one aircraft leaves the relay

        low_count = sum(1 for a in aircraft if a["alt"] is not None and a["alt"] < low_ft)
        data = {
            "radius_nm": radius, "low_ft": low_ft, "count": len(aircraft), "low": low_count,
            "aircraft": listed, "emergencies": emergencies, "loitering": loitering,
            "loiter_min": int(self.params["loiter_min"]),
        }
        parts = [self.describe(e) for e in emergencies[:2]] + [self.describe_loiter(e) for e in loitering[:2]]
        summary = "; ".join(parts) if parts else f"{len(aircraft)} aircraft within {int(radius)} nm" + (f", {low_count} below {low_ft:,} ft" if low_count else "")
        return Result(data=data, summary=summary, status="active" if parts else "nominal", source_url=PAGE)

    def emergencies(self, aircraft: list[dict]) -> list[dict]:
        watch = {str(s) for s in self.params["squawks"]}
        out = []
        for a in aircraft:
            word = SQUAWK_WORDS.get(a["squawk"]) if a["squawk"] in watch else FLAG_EMERGENCIES.get(a["flag"])
            if word:
                out.append({"hex": a["hex"], "what": word, "squawk": a["squawk"], "x": a["x"], "y": a["y"], "alt": a["alt"]})
        return out

    def loitering(self, aircraft: list[dict], now: float) -> list[dict]:
        """Aircraft that have been low and within a small area for loiter_min minutes, tracked in memory across fetches."""
        low_ft, window = int(self.params["low_ft"]), int(self.params["loiter_min"]) * 60
        orbit = float(self.params["orbit_nm"])
        skip = [(float(p[0]), float(p[1])) for p in self.params["ignore_near"] if isinstance(p, (list, tuple)) and len(p) == 2]
        ignore_nm = float(self.params["ignore_nm"])
        seen = set()
        out = []
        for a in aircraft:
            key = a["hex"]
            fast_enough = a["gs"] is None or a["gs"] >= MIN_SPEED_KT
            if not key or a["alt"] is None or a["alt"] >= low_ft or not fast_enough:
                continue
            seen.add(key)
            self._last_seen[key] = now
            pts = self._tracks.setdefault(key, [])
            pts.append((now, a["x"], a["y"]))
            while pts and now - pts[0][0] > window + self.interval * 2:
                pts.pop(0)
            if now - pts[0][0] < window:
                continue
            cx, cy = sum(p[1] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts)
            if max(hypot(p[1] - cx, p[2] - cy) for p in pts) > orbit:
                continue
            if any(hypot(cx - sx, cy - sy) <= ignore_nm for sx, sy in skip):
                continue
            out.append({"hex": key, "x": round(cx, 1), "y": round(cy, 1), "alt": a["alt"], "minutes": int((now - pts[0][0]) // 60)})
        for key in [k for k, t in self._last_seen.items() if k not in seen and now - t > self.interval * 3]:
            self._tracks.pop(key, None)  # left the area, climbed out, or went quiet: its clock starts over
            self._last_seen.pop(key, None)
        return out

    @staticmethod
    def where(e: dict) -> str:
        d = hypot(e["x"], e["y"])
        return "overhead" if d < 1 else f"{d:.0f} nm {compass(e['x'], e['y'])}"

    def describe(self, e: dict) -> str:
        code = f"Squawk {e['squawk']} " if e.get("squawk") in SQUAWK_WORDS else ""
        alt = f" at {e['alt']:,} ft" if e.get("alt") is not None else ""
        return f"{code}({e['what']}) {self.where(e)}{alt}"

    def describe_loiter(self, e: dict) -> str:
        return f"Aircraft low and circling {self.where(e)} for {e['minutes']}+ min"
