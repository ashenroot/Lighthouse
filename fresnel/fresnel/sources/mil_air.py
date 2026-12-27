"""Military aircraft airborne, with a trend (adsb.fi open data, no key).

Every five minutes the relay asks adsb.fi for the aircraft its community receivers flag as military, counts the ones in the
air worldwide and inside each region you name, and sorts them into roles by the aircraft type each one broadcasts (tanker,
transport, patrol and surveillance, fighter and bomber, helicopter, other). The counts are kept as hourly averages for
`retention_days` in `data/mil_air.json`.

The signal is the count against its own normal. For each series and each hour of the day, the usual level is the median of
the same hour on the previous 14 days (it needs 5 of them). The source turns active when the count now is at least
`surge_ratio` times the usual level and at least `surge_min` aircraft above it. Tankers are checked on their own with the
smaller `surge_min_tanker`, since a tanker deployment is among the earliest signs of a campaign. Until 5 days are on file the
panel says it is still learning what normal looks like and never turns active.

What the feed cannot see: aircraft with transponders off or filtered out of public feeds (many military flights), so a quiet
region proves nothing, and a rise can be a training exercise. It shows tempo as seen from volunteer receivers, and
coverage over open water is thin.
"""
from __future__ import annotations

import json
import os
from datetime import timedelta, timezone
from math import asin, atan, cos, degrees, pi, radians, sin, sinh, sqrt
from pathlib import Path
from statistics import median

from .. import basemap
from ..areas import AREAS, inside, thin
from ..icao import country
from .adsb_airspace import clean, feed_rows, feed_seconds, hold_off, label, throttled_get
from .base import RateLimited, Result, Source, SourceError

URL = "https://opendata.adsb.fi/api/v2/mil"
PAGE = "https://adsb.fi/"
ROLES = ("tanker", "transport", "patrol", "fighter", "helicopter", "other")
# ICAO type designators as aircraft report them. The feed is already limited to military aircraft, so a type that is
# civil elsewhere (an airliner, a business jet) is classified by how the military flies it. Anything not listed is "other".
TYPES = {
    "tanker": {"K35R", "K35T", "K35E", "DC10", "A332", "B762"},
    "transport": {"C130", "C30J", "C5M", "C5", "C17", "A400", "C295", "CN35", "C160", "IL76", "AN12", "AN26", "AN32", "C27J",
                  "C212", "BE20", "B350", "B737", "B738", "B752", "A310", "A319", "A320", "GLF5", "GLF4", "C750", "CL60"},
    "patrol": {"P8", "P3", "E3TF", "E3CF", "E3", "E6", "E8", "R135", "U2", "Q4", "RQ4", "MQ9", "MQ1", "E2", "E737", "GLEX", "B703"},
    "fighter": {"F16", "F15", "F18H", "F18S", "F22", "F35", "F14", "A10", "B1", "B2", "B52", "EUFI", "RAFL", "TORN", "JAS3",
                "SU27", "SU30", "SU34", "MG29", "MG31", "T95"},
    "helicopter": {"H60", "H64", "H47", "H53", "H1", "V22"},
}
ROLE_OF = {t: role for role, types in TYPES.items() for t in types}
MAX_LISTED = 150  # aircraft drawn per region map, nearest the centre first
HOURS = 336  # the trend drawn on the board: two weeks of hourly averages
BASE_DAYS = 14  # how far back the usual level looks
BASE_NEEDED = 5  # days of the same hour on file before the source judges anything
MIN_SAMPLES = 3  # fetches in an hour for it to count towards a usual level


def num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def role_of(a: dict) -> str:
    if a.get("category") == "A7":  # the aircraft says it is a rotorcraft
        return "helicopter"
    return ROLE_OF.get(str(a.get("t") or "").upper(), "other")


def miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles."""
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 3440.065 * asin(sqrt(a))


def hour_key(when) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")


class History:
    """Hourly sums per series: {hour: {"n": fetches, "s": {series: {"total": sum, "tanker": sum, ...}}}}."""

    def __init__(self, path: Path | None, keep_days: int):
        self.path, self.keep = path, keep_days
        self.hours: dict[str, dict] = {}
        if path is not None and path.exists():
            try:
                loaded = json.loads(path.read_text())
                if isinstance(loaded, dict) and isinstance(loaded.get("hours"), dict):
                    self.hours = loaded["hours"]
            except (OSError, ValueError):
                self.hours = {}  # a damaged file starts the history over; the next save replaces it

    def add(self, when, counts: dict[str, dict[str, int]]) -> None:
        bucket = self.hours.setdefault(hour_key(when), {"n": 0, "s": {}})
        bucket["n"] += 1
        for name, by_key in counts.items():
            sums = bucket["s"].setdefault(name, {})
            for key, n in by_key.items():
                sums[key] = sums.get(key, 0) + n
        cutoff = hour_key(when - timedelta(days=self.keep))
        for old in [h for h in self.hours if h < cutoff]:
            del self.hours[old]

    def mean(self, hour: str, series: str, key: str, minimum: int = 1) -> float | None:
        bucket = self.hours.get(hour)
        if not bucket or bucket["n"] < minimum or series not in bucket["s"]:
            return None
        return bucket["s"][series].get(key, 0) / bucket["n"]

    def usual(self, when, series: str, key: str) -> tuple[float | None, int]:
        """Median of the same hour of the day on the previous days, and how many days it rests on."""
        values = [m for d in range(1, BASE_DAYS + 1) if (m := self.mean(hour_key(when - timedelta(days=d)), series, key, MIN_SAMPLES)) is not None]
        return (median(values) if len(values) >= BASE_NEEDED else None), len(values)

    def trend(self, when, series: str) -> list[float | None]:
        out = []
        for back in range(HOURS - 1, -1, -1):
            m = self.mean(hour_key(when - timedelta(hours=back)), series, "total")
            out.append(None if m is None else round(m, 1))
        return out

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"hours": self.hours}, separators=(",", ":")))
        os.replace(tmp, self.path)


class MilAir(Source):
    id = "mil_air"
    title = "Military aircraft (adsb.fi)"
    panel = "military"
    page = PAGE
    tier = "fragile"
    default_interval = 300  # adsb.fi allows one request a second
    # regions: [{name, lat, lon, radius_nm}], places to count separately (radius 25 to 1000 nm, default 250).
    # surge_ratio / surge_min: active when the count is this many times the usual level and this many aircraft above it.
    # surge_min_tanker: the same rise for tankers alone. retention_days: how long hourly averages are kept.
    # max_feed_age_s: the feed's own clock may be this far behind ours before the fetch counts as failed.
    default_params = {"regions": [], "surge_ratio": 2.0, "surge_min": 5, "surge_min_tanker": 3, "retention_days": 60, "max_feed_age_s": 300}

    def __init__(self, cfg, ctx):
        super().__init__(cfg, ctx)
        self.stale_after = cfg.stale_after or max(self.interval * 3, 900)
        keep = max(BASE_DAYS + 1, min(365, int(self.params["retention_days"])))
        self.history = History(ctx.data_dir / "mil_air.json" if ctx.data_dir else None, keep)
        self._plans: dict[tuple, dict] = {}
        self._outlines: dict[str, list] = {}

    def plan(self, r: dict) -> dict:
        """The map window of a region: a square twice its radius across, or the box around its area. The relay serves exactly these tiles and no others."""
        key = (r["lat"], r["lon"], r["width_nm"], r["height_nm"])
        if key not in self._plans:
            self._plans[key] = basemap.plan(r["lat"], r["lon"], r["width_nm"], r["height_nm"])
        return self._plans[key]

    def outline(self, r: dict, plan: dict) -> list:
        """An area's border in map coordinates (0 to 1), thinned to what a map a few hundred pixels wide can show."""
        if r["name"] not in self._outlines:
            shapes = (thin([basemap.project(plan, la, lo) for la, lo in poly], 0.0012) for poly in r["area"])
            self._outlines[r["name"]] = [[[round(u, 4), round(v, 4)] for u, v in shape] for shape in shapes if len(shape) >= 3]  # an island that thins to a line is not drawn
        return self._outlines[r["name"]]

    def regions(self) -> list[dict]:
        out = []
        for r in self.params["regions"]:
            if not isinstance(r, dict):
                raise SourceError("regions: each needs a name and either lat, lon and radius_nm, or an area")
            name = "".join(c for c in str(r.get("name") or "") if c.isalnum() or c in " &-.,")[:40].strip()
            if not name or name == "Worldwide" or any(name == o["name"] for o in out):
                raise SourceError("regions: each needs its own name")
            if r.get("area"):
                polygons = AREAS.get(str(r["area"]).lower())
                if polygons is None:
                    raise SourceError(f"regions: unknown area (known: {', '.join(sorted(AREAS))})")
                lats, lons = [p[0] for poly in polygons for p in poly], [p[1] for poly in polygons for p in poly]
                # The map is a Mercator picture, so centre the window on the middle of the border as drawn (not the middle of
                # its latitudes) and size it from the drawn extent, with a little room around the border.
                y0, y1 = (basemap.tile_xy(la, 0.0, 4)[1] for la in (max(lats), min(lats)))
                lat = degrees(atan(sinh(pi * (1 - (y0 + y1) / 2 ** 4))))
                lon = (min(lons) + max(lons)) / 2
                k = 2 ** 4 / (21600 * cos(radians(lat)))
                out.append({"name": name, "lat": lat, "lon": lon, "radius_nm": None, "area": polygons,
                            "width_nm": (max(lons) - min(lons)) * 60 * cos(radians(lat)) * 1.06, "height_nm": (y1 - y0) / k * 1.06})
                continue
            if not (num(r.get("lat")) and num(r.get("lon")) and -90 <= r["lat"] <= 90 and -180 <= r["lon"] <= 180):
                raise SourceError("regions: each needs a name and either lat, lon and radius_nm, or an area")
            radius = max(25.0, min(1000.0, float(r["radius_nm"]) if num(r.get("radius_nm")) else 250.0))
            out.append({"name": name, "lat": float(r["lat"]), "lon": float(r["lon"]), "radius_nm": radius, "area": None, "width_nm": 2 * radius, "height_nm": 2 * radius})
        return out

    async def fetch(self) -> Result:
        regions = self.regions()
        resp = await throttled_get(self.ctx.client, URL, timeout=20)
        if resp.status_code == 429:
            try:
                wait = float(resp.headers.get("retry-after") or 60)
            except ValueError:
                wait = 60.0
            hold_off(wait)
            raise RateLimited(f"adsb.fi's request limit is reached; asking again in {max(1, round(wait / 60))} min", wait)
        resp.raise_for_status()
        body = resp.json()
        rows = feed_rows(body)
        if rows is None:
            raise SourceError("unexpected response format")
        when = self.ctx.now()
        feed_s = feed_seconds(body)
        if feed_s is not None and abs(when.timestamp() - feed_s) > float(self.params["max_feed_age_s"]):
            raise SourceError("the feed's clock is out of step with ours; its data may be stale")

        counts = {"Worldwide": {"total": 0}, **{r["name"]: {"total": 0} for r in regions}}
        shown: dict[str, list[tuple[float, dict]]] = {r["name"]: [] for r in regions}
        everyone: list[dict] = []
        plans = {r["name"]: self.plan(r) for r in regions}
        for r in regions:
            self.ctx.grant_tiles(plans[r["name"]]["z"], plans[r["name"]]["tiles"])

        def tally(name: str, role: str) -> None:
            counts[name]["total"] += 1
            counts[name][role] = counts[name].get(role, 0) + 1

        for a in rows:
            if not isinstance(a, dict) or not (num(a.get("lat")) and num(a.get("lon"))) or a.get("alt_baro") == "ground":
                continue
            if num(a.get("seen_pos")) and a["seen_pos"] > 60:
                continue
            role = role_of(a)
            tally("Worldwide", role)
            alt = a.get("alt_baro")
            detail = {  # what an aircraft says about itself; the hex code is used for the country and then dropped
                "role": role, "call": clean(a.get("flight"), 8), "type": clean(a.get("t"), 4), "desc": label(a.get("desc"), 40),
                "reg": clean(a.get("r"), 12), "country": country(a.get("hex")), "op": label(a.get("ownOp"), 40),
                "alt": int(alt) if num(alt) else None, "gs": int(a["gs"]) if num(a.get("gs")) else None,
                "trk": int(a["track"]) % 360 if num(a.get("track")) else None,
            }
            everyone.append(detail)
            for r in regions:
                dist = miles(r["lat"], r["lon"], a["lat"], a["lon"])
                if inside(r["area"], a["lat"], a["lon"]) if r["area"] else dist <= r["radius_nm"]:
                    tally(r["name"], role)
                    u, v = basemap.project(plans[r["name"]], a["lat"], a["lon"])
                    shown[r["name"]].append((dist, {**detail, "u": round(u, 4), "v": round(v, 4)}))
        if counts["Worldwide"]["total"] == 0:
            raise SourceError("the feed listed no airborne military aircraft")

        self.history.add(when, counts)
        self.history.save()

        ratio, rise, rise_tanker = float(self.params["surge_ratio"]), float(self.params["surge_min"]), float(self.params["surge_min_tanker"])
        hour = hour_key(when)
        series, surges, learned = [], [], 0
        for name, by_key in counts.items():
            usual, days = self.history.usual(when, name, "total")
            usual_tanker, _ = self.history.usual(when, name, "tanker")
            learned = max(learned, days)
            now_total = self.history.mean(hour, name, "total") or 0.0
            now_tanker = self.history.mean(hour, name, "tanker") or 0.0
            hot = usual is not None and now_total >= max(ratio * usual, usual + rise)
            hot_tanker = usual_tanker is not None and now_tanker >= max(ratio * usual_tanker, usual_tanker + rise_tanker)
            if hot:
                surges.append({"series": name, "what": "aircraft", "now": round(now_total, 1), "usual": round(usual, 1)})
            if hot_tanker:
                surges.append({"series": name, "what": "tankers", "now": round(now_tanker, 1), "usual": round(usual_tanker, 1)})
            series.append({
                "name": name, "kind": "world" if name == "Worldwide" else "region", "count": by_key["total"],
                "roles": {role: by_key[role] for role in ROLES if by_key.get(role)},
                "usual": None if usual is None else round(usual, 1), "usual_tankers": None if usual_tanker is None else round(usual_tanker, 1),
                "hot": hot, "hot_tankers": hot_tanker, "trend": self.history.trend(when, name),
            })
            if name in shown:
                plan = plans[name]
                series[-1]["map"] = {"z": plan["z"], "tiles": plan["tiles"], "view": plan["view"], "attribution": basemap.ATTRIBUTION}
                region = next(r for r in regions if r["name"] == name)
                if region["area"]:
                    series[-1]["outline"] = self.outline(region, plan)
                else:
                    series[-1]["radius_nm"] = region["radius_nm"]
                series[-1]["aircraft"] = [{"i": i, **a} for i, (_, a) in enumerate(sorted(shown[name], key=lambda t: t[0])[:MAX_LISTED])]
            else:
                order = {role: n for n, role in enumerate(ROLES)}
                ranked = sorted(everyone, key=lambda a: (order[a["role"]], a["country"] or "~", a["call"] or a["reg"] or "~"))[:MAX_LISTED]
                series[-1]["aircraft"] = [{"i": i, **a} for i, a in enumerate(ranked)]

        learning = learned < BASE_NEEDED
        data = {"airborne": counts["Worldwide"]["total"], "series": series, "surges": surges, "learning": learning,
                "learned_days": learned, "need_days": BASE_NEEDED, "hours": HOURS}
        if surges:
            s = surges[0]
            usual = f"about {s['usual']:g} usual" if s["usual"] >= 0.5 else "usually none"
            summary = f"{s['series']}: {s['now']:g} {s['what']} airborne, {usual}" + (f" (+{len(surges) - 1} more)" if len(surges) > 1 else "")
        else:
            places = ", ".join(f"{s['name']} {s['count']}" for s in series[1:3])
            summary = f"{data['airborne']} military aircraft airborne worldwide" + (f"; {places}" if places else "") + ("; learning what normal looks like" if learning else "")
        return Result(data=data, summary=summary, status="active" if surges else "nominal", source_url=PAGE)
