"""Met Office weather warnings (metoffice.gov.uk RSS, no key)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .base import Result, Source, SourceError

URL = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/{region}"
PAGE = "https://www.metoffice.gov.uk/weather/warnings-and-advice/uk-warnings"
COLOURS = ("yellow", "amber", "red")


def colour_of(title: str) -> str | None:
    m = re.search(r"\b(yellow|amber|red)\b", title or "", re.I)
    return m.group(1).lower() if m else None


class MetOfficeWarnings(Source):
    id = "met_office_warnings"
    page = PAGE
    title = "Weather warnings (Met Office)"
    panel = "local"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # regions: Met Office feed codes ("UK" for the whole country, "se" for London & South East England, and so on).
    default_params = {"regions": ["UK"], "active_min_colour": "amber"}

    async def fetch(self) -> Result:
        regions = [str(r) for r in self.params["regions"] if re.fullmatch(r"[A-Za-z]{2}", str(r))]
        floor = str(self.params["active_min_colour"]).lower()
        if not regions or floor not in COLOURS:
            raise SourceError("regions needs Met Office region codes, and active_min_colour must be yellow, amber or red")
        seen: dict[str, dict] = {}
        for region in regions:
            resp = await self.ctx.client.get(URL.format(region=region))
            if resp.status_code == 404:
                raise SourceError(f"the Met Office has no warnings feed for region '{region}'")
            resp.raise_for_status()
            if b"<!DOCTYPE" in resp.content[:2000].upper():
                raise SourceError("unexpected response format")
            try:
                channel = ET.fromstring(resp.content).find("channel")
            except ET.ParseError:
                raise SourceError("unexpected response format") from None
            if channel is None:
                raise SourceError("unexpected response format")
            for item in channel.findall("item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                if not title:
                    continue
                seen.setdefault(link or title, {
                    "colour": colour_of(title), "title": title, "region": region, "url": link or PAGE,
                    "issued": (item.findtext("pubDate") or "").strip() or None})
        rank = {c: i for i, c in enumerate(COLOURS)}
        warnings = sorted(seen.values(), key=lambda w: -rank.get(w["colour"], -1))
        active = [w for w in warnings if w["colour"] is None or rank[w["colour"]] >= rank[floor]]  # a warning whose colour cannot be read is not played down
        counts = {c: sum(1 for w in warnings if w["colour"] == c) for c in COLOURS}
        if not warnings:
            summary = "No weather warnings in force"
        else:
            parts = [f"{n} {c}" for c, n in reversed(list(counts.items())) if n]
            summary = f"{len(warnings)} weather warning{'s' if len(warnings) != 1 else ''}: " + ", ".join(parts or ["colour not stated"])
        return Result(data={"warnings": warnings[:20], "counts": counts, "regions": regions}, summary=summary,
                      status="active" if active else "nominal", source_url=PAGE)
