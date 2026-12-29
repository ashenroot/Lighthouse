"""Overhead aircraft (adsb.fi open data, no key).

One request a minute for the aircraft around the configured place, from adsb.fi, a free community aggregator of volunteer
ADS-B receivers. It has no SLA and may add limits or a key later, so the source is "fragile": a failed or stale fetch shows
as unknown, never as an empty sky. The panel draws a `width_nm` by `height_nm` window of map centred on the same rounded
coordinates the relay publishes (about 11 km), so it cannot reveal an exact address, and lists every aircraft in it with
the callsign, registration and type the aircraft itself broadcasts. The hex code is used inside the relay to follow an
aircraft from one fetch to the next and is never published.

Turns active for an emergency squawk (7500, 7600, 7700, or the transponder's own emergency flag) or for an aircraft
that stays low inside a small area for several minutes, which is how a helicopter or light aircraft orbiting a spot looks.
Traffic at a nearby airport also flies low and in circles, so expect some of that near an airfield; `ignore_near`
silences a spot. Emergencies and loitering are judged over everything the feed returns, which reaches a little past the
window's corners, and are named in text even when the aircraft is just outside the picture.
"""
from __future__ import annotations

import asyncio
import fcntl
import os
import time
from math import atan2, ceil, cos, degrees, hypot, radians

from .. import basemap
from .base import RateLimited, Result, Source, SourceError

URL = "https://opendata.adsb.fi/api/v2/lat/{lat}/lon/{lon}/dist/{dist}"
PAGE = "https://adsb.fi/"
SQUAWK_WORDS = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}
FLAG_EMERGENCIES = {"general": "emergency", "nordo": "radio failure", "unlawful": "hijack", "downed": "downed aircraft"}
MAX_LISTED = 150  # aircraft in the published list, nearest first
MIN_SPEED_KT = 30  # slower than this and it is on the ground or hovering outside what the loiter rule describes
MAX_QUERY_NM = 100
MIN_TRACK_POINTS = 3  # fixes on one aircraft before it can be called loitering


GAP_S = 1.2  # adsb.fi allows one request a second; every source that asks it waits its turn
_next_slot = 0.0


def gate_path() -> str | None:
    """A file that relays on the same machine share, so their adsb.fi requests queue together. systemd provides the folder
    (RuntimeDirectory=lighthouse in every unit); without it only this process's own requests are spaced."""
    folder = os.environ.get("RUNTIME_DIRECTORY")
    return os.path.join(folder.split(":")[0], "adsbfi.gate") if folder else None


def _locked(path: str, change):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o660)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # held for a moment; closing the file releases it
        try:
            current = float(os.read(fd, 32) or 0)
        except ValueError:
            current = 0.0
        result, new = change(current)
        os.lseek(fd, 0, 0)
        os.ftruncate(fd, 0)
        os.write(fd, repr(new).encode())
        return result
    finally:
        os.close(fd)


def reserve_slot(path: str, gap: float, now: float) -> float:
    """The wall-clock time this request may start. The next request, from any process using the file, starts `gap` after it."""
    def change(nxt):
        slot = max(now, nxt)
        return slot, slot + gap
    return _locked(path, change)


def hold_off(seconds: float) -> None:
    """adsb.fi said stop: no request from any relay on this machine starts for `seconds`."""
    global _next_slot
    _next_slot = max(_next_slot, time.monotonic() + seconds)
    path = gate_path()
    if path:
        try:
            _locked(path, lambda nxt: (None, max(nxt, time.time() + seconds)))
        except OSError:
            pass


async def throttled_get(client, url: str, **kw):
    """GET that never starts within GAP_S of the previous adsb.fi request from this machine, whichever source or relay made it."""
    global _next_slot
    path = gate_path()
    if path:
        try:
            delay = reserve_slot(path, GAP_S, time.time()) - time.time()
            if delay > 0:
                await asyncio.sleep(delay)
            return await client.get(url, **kw)
        except OSError:
            pass  # the gate file is unusable; fall back to spacing this process's own requests
    now = time.monotonic()
    slot = max(now, _next_slot)
    _next_slot = slot + GAP_S  # reserved before waiting, so concurrent callers queue up behind each other
    if slot > now:
        await asyncio.sleep(slot - now)
    return await client.get(url, **kw)


def num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def clean(value, limit: int) -> str | None:
    """Letters, digits and hyphens only, so a callsign from the air can never carry markup."""
    text = "".join(c for c in str(value or "") if c.isascii() and (c.isalnum() or c == "-"))[:limit]
    return text or None


def label(value, limit: int) -> str | None:
    """Free text from the feed (a type description, an operator): letters, digits, spaces and a few marks, never markup."""
    text = "".join(c for c in str(value or "") if c.isascii() and (c.isalnum() or c in " -./+&'"))[:limit].strip()
    return text or None


def feed_rows(body) -> list | None:
    """The aircraft list. adsb.fi's area query calls it `aircraft` and its military query `ac`."""
    if not isinstance(body, dict):
        return None
    rows = body["ac"] if "ac" in body else body.get("aircraft")
    return rows if isinstance(rows, list) else None


def feed_seconds(body: dict) -> float | None:
    """The feed's own clock in seconds since the epoch. Some endpoints give milliseconds, others seconds."""
    now = body.get("now")
    if not num(now):
        return None
    return now / 1000 if now > 1e11 else float(now)


def compass(x: float, y: float) -> str:
    """Eight-point direction of an offset (x east, y north)."""
    names = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return names[int(((degrees(atan2(x, y)) + 22.5) % 360) // 45)]


def is_military(a: dict) -> bool:
    """adsb.fi's aircraft database marks military aircraft with bit 0 of dbFlags. It has no flag for other government aircraft."""
    try:
        return bool(int(a.get("dbFlags") or 0) & 1)
    except (TypeError, ValueError):
        return False


class AdsbAirspace(Source):
    id = "adsb_airspace"
    title = "Overhead aircraft (adsb.fi)"
    panel = "airspace"
    page = PAGE
    tier = "fragile"
    default_interval = 60  # adsb.fi allows one request a second
    # A visitor's ZIP gets its own picture, fetched at most once per `ttl_by_source` window (five minutes by default) and only
    # while someone is looking; the map tiles come from the relay's cache, so a visitor's browser never contacts OpenStreetMap.
    place = "visitor"
    # width_nm, height_nm: the window of map, in nautical miles. low_ft: altitude (feet above sea level, so add your
    # ground elevation) below which an aircraft counts as low. loiter_min / orbit_nm: an aircraft low for this many minutes
    # and never farther than this from its own average position is loitering. squawks: codes that turn the panel active.
    # ignore_near: places (offset from the centre, nm, as [east, north]) within `ignore_nm` of which loitering is not
    # reported. max_feed_age_s: the feed's own clock may be this far behind ours before the fetch counts as failed.
    default_params = {
        "width_nm": 50, "height_nm": 30, "low_ft": 3000, "loiter_min": 10, "orbit_nm": 3, "squawks": ["7500", "7600", "7700"],
        "ignore_near": [], "ignore_nm": 3, "max_feed_age_s": 120,
    }

    def __init__(self, cfg, ctx):
        super().__init__(cfg, ctx)
        self.stale_after = cfg.stale_after or max(self.interval * 4, 300)  # a minute-old picture is fine; a quarter-hour-old one is not
        self._tracks: dict[str, list[tuple[float, float, float]]] = {}  # per aircraft: (time, east_nm, north_nm), kept in memory only
        self._last_seen: dict[str, float] = {}
        self._plan: dict | None = None

    def window(self) -> tuple[float, float]:
        clamp = lambda v: max(10.0, min(140.0, float(v)))
        return clamp(self.params["width_nm"]), clamp(self.params["height_nm"])

    def plan(self) -> dict:
        """The map window: zoom, tiles and view rectangle. The relay serves exactly these tiles and no others."""
        if self._plan is None:
            w, h = self.window()
            loc = self.ctx.location
            self._plan = basemap.plan(loc.public_lat, loc.public_lon, w, h)
        return self._plan

    async def fetch(self) -> Result:
        loc = self.ctx.location
        width, height = self.window()
        lat0, lon0 = loc.public_lat, loc.public_lon
        query = min(MAX_QUERY_NM, ceil(hypot(width, height) / 2))
        resp = await throttled_get(self.ctx.client, URL.format(lat=lat0, lon=lon0, dist=query), headers={"Accept": "application/json"})
        if resp.status_code == 429:
            try:
                wait = float(resp.headers.get("retry-after") or resp.headers.get("x-ratelimit-reset") or 60)
            except ValueError:
                wait = 60.0
            hold_off(wait)
            raise RateLimited(f"adsb.fi's request limit is reached; asking again in {max(1, round(wait / 60))} min", wait)
        resp.raise_for_status()
        body = resp.json()
        rows = feed_rows(body)
        if rows is None:
            raise SourceError("unexpected response format")
        now = self.ctx.now().timestamp()
        feed_s = feed_seconds(body)
        if feed_s is not None and abs(now - feed_s) > float(self.params["max_feed_age_s"]):
            raise SourceError("the feed's clock is out of step with ours; its data may be stale")

        plan = self.plan()
        self.ctx.grant_tiles(plan["z"], plan["tiles"])
        aircraft = []
        for a in rows:
            if not isinstance(a, dict) or not (num(a.get("lat")) and num(a.get("lon"))):
                continue
            if num(a.get("seen_pos")) and a["seen_pos"] > 60:
                continue  # a position last heard over a minute ago
            alt = a.get("alt_baro")
            if alt == "ground":
                continue
            x = (a["lon"] - lon0) * cos(radians(lat0)) * 60
            y = (a["lat"] - lat0) * 60
            if hypot(x, y) > query:
                continue
            u, v = basemap.project(plan, a["lat"], a["lon"])
            aircraft.append({
                "hex": str(a.get("hex") or ""), "x": round(x, 1), "y": round(y, 1), "u": round(u, 4), "v": round(v, 4),
                "alt": int(alt) if num(alt) else None,
                "trk": int(a["track"]) % 360 if num(a.get("track")) else None,
                "gs": int(a["gs"]) if num(a.get("gs")) else None,
                "call": clean(a.get("flight"), 8), "reg": clean(a.get("r"), 10), "type": clean(a.get("t"), 4),
                "squawk": str(a["squawk"]) if a.get("squawk") else None, "flag": str(a.get("emergency") or "none").lower(),
                "mil": is_military(a),
            })

        emergencies = self.emergencies(aircraft)
        loitering = self.loitering(aircraft, now)
        low_ft = int(self.params["low_ft"])
        marked = {e["hex"]: e["key"] for e in emergencies}
        looping = {e["hex"] for e in loitering}
        in_view = [a for a in aircraft if 0 <= a["u"] <= 1 and 0 <= a["v"] <= 1]
        listed = []
        for rank, a in enumerate(sorted(in_view, key=lambda a: hypot(a["x"], a["y"]))[:MAX_LISTED]):
            low = a["alt"] is not None and a["alt"] < low_ft
            state = "emergency" if a["hex"] in marked else "loiter" if a["hex"] in looping else "low" if low else "normal"
            tags = [t for t in (marked.get(a["hex"]), "loiter" if a["hex"] in looping else None, "low" if low else None, "mil" if a["mil"] else None) if t]
            listed.append({"i": rank, **{k: a[k] for k in ("u", "v", "x", "y", "alt", "trk", "gs", "call", "reg", "type", "mil")}, "state": state, "tags": tags})
        for e in emergencies + loitering:
            e.pop("hex")

        low_count = sum(1 for a in in_view if a["alt"] is not None and a["alt"] < low_ft)
        data = {
            "width_nm": width, "height_nm": height, "low_ft": low_ft, "count": len(in_view), "low": low_count, "military": sum(1 for a in in_view if a["mil"]),
            "aircraft": listed, "emergencies": emergencies, "loitering": loitering, "loiter_min": int(self.params["loiter_min"]),
            "map": {"z": plan["z"], "tiles": plan["tiles"], "view": plan["view"], "attribution": basemap.ATTRIBUTION},
        }
        parts = [self.describe(e) for e in emergencies[:2]] + [self.describe_loiter(e) for e in loitering[:2]]
        summary = "; ".join(parts) if parts else f"{len(in_view)} aircraft in view" + (f", {low_count} below {low_ft:,} ft" if low_count else "")
        return Result(data=data, summary=summary, status="active" if parts else "nominal", source_url=PAGE)

    def emergencies(self, aircraft: list[dict]) -> list[dict]:
        watch = {str(s) for s in self.params["squawks"]}
        out = []
        for a in aircraft:
            by_squawk = a["squawk"] in watch and a["squawk"] in SQUAWK_WORDS
            word = SQUAWK_WORDS[a["squawk"]] if by_squawk else FLAG_EMERGENCIES.get(a["flag"])
            if word:
                # key: which status line this belongs to, the squawk code or "flag" for the transponder's own emergency flag
                out.append({"hex": a["hex"], "what": word, "key": a["squawk"] if by_squawk else "flag", "squawk": a["squawk"], "x": a["x"], "y": a["y"], "alt": a["alt"]})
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
            if now - pts[0][0] < window or len(pts) < MIN_TRACK_POINTS:
                continue  # a place nobody has looked at for a few minutes has too few fixes to say an aircraft is circling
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
