"""Environment Agency flood warnings for England (environment.data.gov.uk, no key, Open Government Licence)."""
from __future__ import annotations

from .base import Result, Source, SourceError

URL = "https://environment.data.gov.uk/flood-monitoring/id/floods"
PAGE = "https://check-for-flooding.service.gov.uk/"
LEVELS = {1: "Severe flood warning", 2: "Flood warning", 3: "Flood alert"}


class EaFloods(Source):
    id = "ea_floods"
    page = PAGE
    title = "Flood warnings (Environment Agency)"
    panel = "water"
    default_on = False  # England only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # counties and areas: keep only flood areas whose county or EA area name contains one of these words. Empty keeps England.
    # active_max_level: 1 severe warning, 2 warning (the default), 3 alert.
    default_params = {"counties": [], "areas": [], "active_max_level": 2, "max_items": 25}

    async def fetch(self) -> Result:
        resp = await self.ctx.client.get(URL, params={"min-severity": 3})
        resp.raise_for_status()
        rows = resp.json()["items"]
        counties = [str(c).lower() for c in self.params["counties"]]
        areas = [str(a).lower() for a in self.params["areas"]]
        floor = int(self.params["active_max_level"])
        items = []
        for r in rows:
            level = r.get("severityLevel")
            if level not in LEVELS:
                continue
            county = str((r.get("floodArea") or {}).get("county") or "")
            area = str(r.get("eaAreaName") or "")
            if counties and not any(c in county.lower() for c in counties):
                continue
            if areas and not any(a in area.lower() for a in areas):
                continue
            fid = r.get("floodAreaID") or ""
            items.append({"id": fid, "name": r.get("description"), "county": county or None, "area": area or None,
                          "severity": LEVELS[level], "level": level, "changed": r.get("timeMessageChanged"),
                          "message": " ".join(str(r.get("message") or "").split())[:300],
                          "url": f"https://check-for-flooding.service.gov.uk/target-area/{fid}" if fid else PAGE})
        items.sort(key=lambda i: (i["level"], i["changed"] or ""), reverse=False)
        counts = {n: sum(1 for i in items if i["level"] == n) for n in LEVELS}
        if not items:
            summary = "No flood warnings or alerts"
        else:
            summary = ", ".join(f"{counts[n]} {LEVELS[n].lower()}{'s' if counts[n] != 1 else ''}" for n in LEVELS if counts[n])
        return Result(data={"items": items[: int(self.params["max_items"])], "counts": counts, "total": len(items)},
                      summary=summary, status="active" if any(i["level"] <= floor for i in items) else "nominal", source_url=PAGE)
