"""Weather and sea warnings from MET Norway (api.met.no MetAlerts, no key)."""
from __future__ import annotations

import re

from .base import Result, Source, SourceError

URL = "https://api.met.no/weatherapi/metalerts/2.0/current.json"
PAGE = "https://www.met.no/en"
COLOURS = ("yellow", "orange", "red")


def colour_of(level: str) -> str | None:
    m = re.search(r"\b(yellow|orange|red)\b", level or "", re.I)
    return m.group(1).lower() if m else None


def clean(text, limit: int) -> str:
    out = re.sub(r"\s+", " ", str(text or "")).strip()
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


class MetNoWarnings(Source):
    id = "met_no_warnings"
    page = PAGE
    title = "Weather warnings (MET Norway)"
    panel = "local"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # counties: Norwegian county numbers ("55" Troms, "56" Finnmark, "18" Nordland, "03" Oslo); empty for the whole country.
    # marine_areas: pieces of a coastal forecast area's name to include sea warnings for (they carry no county); empty for none.
    default_params = {"counties": [], "marine_areas": [], "active_min_colour": "orange"}

    async def fetch(self) -> Result:
        counties = {str(c).strip().zfill(2) for c in self.params["counties"] if str(c).strip()}
        marine = [str(a).lower() for a in self.params["marine_areas"] if str(a).strip()]
        floor = str(self.params["active_min_colour"]).lower()
        if floor not in COLOURS:
            raise SourceError("active_min_colour must be yellow, orange or red")
        resp = await self.ctx.client.get(URL, params={"lang": "en"})
        resp.raise_for_status()
        try:
            body = resp.json()
            features = body["features"]
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format") from None
        if not isinstance(features, list):
            raise SourceError("unexpected response format")
        seen: dict[str, dict] = {}
        for f in features:
            p = f.get("properties") if isinstance(f, dict) else None
            if not isinstance(p, dict) or str(p.get("status", "Actual")).lower() != "actual":
                continue
            domain = str(p.get("geographicDomain") or "").lower()
            area = clean(p.get("area"), 90)
            if domain == "marine":
                if not any(m in area.lower() for m in marine):
                    continue
            elif counties and not counties & {str(c).zfill(2) for c in (p.get("county") or [])}:
                continue
            colour = colour_of(p.get("awareness_level"))
            interval = (f.get("when") or {}).get("interval") or [None, None]
            seen.setdefault(str(p.get("id") or area + str(p.get("event"))), {
                "colour": colour, "event": clean(p.get("eventAwarenessName") or p.get("event"), 40), "area": area, "marine": domain == "marine",
                "from": interval[0], "until": p.get("eventEndingTime") or (interval[1] if len(interval) > 1 else None),
                "text": clean(p.get("description"), 280), "advice": clean(p.get("instruction"), 200),
                "url": clean(p.get("web"), 300) or PAGE})
        rank = {c: i for i, c in enumerate(COLOURS)}
        warnings = sorted(seen.values(), key=lambda w: (-rank.get(w["colour"], -1), w["from"] or ""))
        active = [w for w in warnings if w["colour"] is None or rank[w["colour"]] >= rank[floor]]  # a colour that cannot be read is not played down
        counts = {c: sum(1 for w in warnings if w["colour"] == c) for c in COLOURS}
        if not warnings:
            summary = "No weather warnings in force"
        else:
            parts = [f"{n} {c}" for c, n in reversed(list(counts.items())) if n]
            summary = f"{len(warnings)} weather warning{'s' if len(warnings) != 1 else ''}: " + ", ".join(parts or ["level not stated"])
        return Result(data={"warnings": warnings[:20], "counts": counts, "counties": sorted(counties)},
                      summary=summary, status="active" if active else "nominal", source_url=PAGE)
