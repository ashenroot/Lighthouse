"""Global natural hazards from GDACS, the UN and European Commission disaster alert system (gdacs.org RSS, no key).

GDACS rates each earthquake, cyclone, flood, volcano, drought and wildfire green, orange or red by its likely humanitarian
impact. Most events are green and say little, so the panel keeps orange and red alerts, plus anything at any level in the
countries you watch or near home.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import timedelta
from email.utils import parsedate_to_datetime

from ..geo import haversine_km
from .base import Result, Source, SourceError

URL = "https://www.gdacs.org/xml/rss.xml"
PAGE = "https://www.gdacs.org/"
NS = {"g": "http://www.gdacs.org", "geo": "http://www.w3.org/2003/01/geo/wgs84_pos#"}
TYPES = {"EQ": "Earthquake", "TC": "Cyclone", "FL": "Flood", "VO": "Volcano", "DR": "Drought", "WF": "Wildfire"}
LEVELS = {"Red": 2, "Orange": 1, "Green": 0}


def _text(item: ET.Element, tag: str) -> str:
    el = item.find(tag, NS)
    return (el.text or "").strip() if el is not None else ""


def _when(item: ET.Element, tag: str):
    try:
        return parsedate_to_datetime(_text(item, tag))
    except (TypeError, ValueError):
        return None


class GdacsHazards(Source):
    id = "gdacs_hazards"
    page = PAGE
    title = "Global hazards (GDACS)"
    panel = "hazards"
    tier = "primary"
    default_interval = 1800
    # watch_countries: ISO 3166 three-letter codes (USA, GBR, KEN). Events there are listed at any alert level.
    # near_km: events this close to the home point are listed at any alert level.
    # active_types: orange alerts of these types turn the panel active. Orange earthquakes come every week or two and
    # droughts and wildfires stay on for months, so those only do when watched or near home. A red alert anywhere always does.
    default_params = {"window_days": 7, "watch_countries": [], "near_km": 500, "active_types": ["TC", "FL", "VO"], "max_items": 15}

    async def fetch(self) -> Result:
        resp = await self.ctx.client.get(URL)
        resp.raise_for_status()
        try:
            items = ET.fromstring(resp.content).findall("./channel/item")
        except ET.ParseError:
            raise SourceError("unexpected response format") from None
        if not items:
            raise SourceError("the GDACS feed has no events")
        loc, now = self.ctx.location, self.ctx.now()
        since = now - timedelta(days=int(self.params["window_days"]))
        watch = {str(c).upper() for c in self.params["watch_countries"]}
        active_types = {str(t).upper() for t in self.params["active_types"]}
        events, quiet = [], 0
        for it in items:
            kind, level = _text(it, "g:eventtype"), _text(it, "g:alertlevel")
            modified = _when(it, "g:datemodified") or _when(it, "pubDate")
            if kind not in TYPES or level not in LEVELS or _text(it, "g:iscurrent") != "true" or modified is None or modified < since:
                continue
            try:
                lat, lon = float(_text(it, "geo:Point/geo:lat")), float(_text(it, "geo:Point/geo:long"))
            except ValueError:
                lat = lon = None
            km = None if lat is None else haversine_km(loc.lat, loc.lon, lat, lon)
            near = km is not None and km <= float(self.params["near_km"])
            watched = _text(it, "g:iso3").upper() in watch
            if LEVELS[level] == 0 and not (near or watched):
                quiet += 1
                continue
            started = _when(it, "g:fromdate") or modified
            sev = it.find("g:severity", NS)
            try:
                severity = "" if sev is None or float(sev.get("value", "0")) == 0 else (sev.text or "").strip()  # floods report a magnitude of 0
            except ValueError:
                severity = (sev.text or "").strip() if sev is not None else ""
            events.append({
                "type": kind, "type_label": TYPES[kind], "level": level, "country": _text(it, "g:country"),
                "severity": severity, "population": _text(it, "g:population"), "date": started.strftime("%Y-%m-%d"),
                "lat": lat, "lon": lon, "distance_km": None if km is None else round(km), "relevant": near or watched,
                "url": _text(it, "link").replace("http://", "https://"),
            })
        events.sort(key=lambda e: e["date"], reverse=True)  # newest first; the next sort is stable, so ties keep this order
        events.sort(key=lambda e: (-LEVELS[e["level"]], not e["relevant"]))
        for e in events:
            e["active"] = e["level"] == "Red" or (LEVELS[e["level"]] >= 1 and (e["type"] in active_types or e["relevant"]))
        flagged = [e for e in events if LEVELS[e["level"]] >= 1]
        hot = [e for e in events if e["active"]]
        if hot:
            summary = "; ".join(f"{e['level']} {e['type_label'].lower()}, {e['country']}" for e in hot[:3]) + (f" and {len(hot) - 3} more" if len(hot) > 3 else "")
        elif flagged:
            summary = f"{len(flagged)} orange alert{'s' if len(flagged) != 1 else ''}, none urgent"
        else:
            summary = "No orange or red alerts"
        if quiet:
            summary += f" · {quiet} green event{'s' if quiet != 1 else ''} elsewhere"
        return Result(data={"events": events[: int(self.params["max_items"])], "total": len(events), "quiet": quiet}, summary=summary,
                      status="active" if hot else "nominal", source_url=PAGE)
