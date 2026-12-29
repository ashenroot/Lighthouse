"""Avalanche, flood and landslide warnings from NVE's Varsom service (api01.nve.no, no key)."""
from __future__ import annotations

from datetime import timedelta

from .base import Result, Source, SourceError

PAGE = "https://www.varsom.no/en/"
BASE = "https://api01.nve.no/hydrology/forecast"
AVALANCHE = BASE + "/avalanche/v6.3.0/api/RegionSummary/Simple/2/{start}/{end}"
FLOOD = BASE + "/flood/v1.0.9/api/Warning/County/{county}/2/{start}/{end}"
LANDSLIDE = BASE + "/landslide/v1.0.10/api/Warning/County/{county}/2/{start}/{end}"
DANGER = {0: "Not assessed", 1: "Low", 2: "Moderate", 3: "Considerable", 4: "High", 5: "Very high"}
LEVEL = {1: "Green", 2: "Yellow", 3: "Orange", 4: "Red"}


def to_int(x) -> int | None:
    try:
        return int(str(x))
    except (TypeError, ValueError):
        return None


class NveVarsom(Source):
    id = "nve_varsom"
    page = PAGE
    title = "Avalanche, flood and landslide (NVE Varsom)"
    panel = "local"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 1800
    # avalanche_regions: Varsom avalanche region numbers (3011 Tromsø, 3010 Lyngen, 3009 Nord-Troms, 3012 Sør-Troms, 3006 Finnmarkskysten ...).
    # counties: county numbers for flood and landslide warnings ("55" Troms, "56" Finnmark, "18" Nordland).
    # Active at avalanche danger 3 (considerable) or flood and landslide level 3 (orange) or higher.
    default_params = {"avalanche_regions": [], "counties": [], "active_avalanche": 3, "active_level": 3}
    needs = ("avalanche_regions",)

    async def fetch(self) -> Result:
        regions = [to_int(r) for r in self.params["avalanche_regions"]]
        counties = [str(c).strip().zfill(2) for c in self.params["counties"] if str(c).strip()]
        if not regions or None in regions:
            raise SourceError("avalanche_regions needs Varsom region numbers, such as 3011")
        today = self.ctx.now().date()
        dates = {"start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat()}

        resp = await self.ctx.client.get(AVALANCHE.format(**dates))
        resp.raise_for_status()
        try:
            summary_rows = resp.json()
            by_id = {to_int(r["Id"]): r for r in summary_rows}
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format") from None
        avalanche = []
        for rid in regions:
            r = by_id.get(rid)
            if r is None:
                raise SourceError(f"Varsom has no avalanche region {rid}")
            days = {}
            for w in r.get("AvalancheWarningList") or []:
                level = to_int(w.get("DangerLevel"))
                if level is not None:
                    days[str(w.get("ValidFrom") or "")[:10]] = level
            levels = [days.get(dates["start"]), days.get(dates["end"])]
            avalanche.append({"id": rid, "region": str(r.get("Name") or rid), "today": levels[0], "tomorrow": levels[1],
                              "today_name": DANGER.get(levels[0]), "tomorrow_name": DANGER.get(levels[1])})

        flood, landslide = [], []
        for county in counties:
            for template, out in ((FLOOD, flood), (LANDSLIDE, landslide)):
                resp = await self.ctx.client.get(template.format(county=county, **dates))
                resp.raise_for_status()
                try:
                    rows = resp.json()
                    best: dict[str, dict] = {}
                    for w in rows:
                        level = to_int(w.get("ActivityLevel"))
                        if level is None or level < 2:
                            continue
                        muni = ", ".join(str(m.get("Name")) for m in (w.get("MunicipalityList") or []) if m.get("Name")) or str(w.get("MunicipalityCsvString") or county)
                        keep = best.get(muni)
                        if keep is None or level > keep["level"]:
                            best[muni] = {"municipality": muni[:60], "level": level, "name": LEVEL.get(level, str(level)),
                                          "from": str(w.get("ValidFrom") or "")[:10], "to": str(w.get("ValidTo") or "")[:10]}
                except (ValueError, TypeError, AttributeError):
                    raise SourceError("unexpected response format") from None
                out.extend(best.values())
        flood.sort(key=lambda w: -w["level"])
        landslide.sort(key=lambda w: -w["level"])

        av_floor, lv_floor = int(self.params["active_avalanche"]), int(self.params["active_level"])
        hot_av = [a for a in avalanche if any(x is not None and x >= av_floor for x in (a["today"], a["tomorrow"]))]
        hot_fl = [w for w in flood + landslide if w["level"] >= lv_floor]
        top = max((x for a in avalanche for x in (a["today"], a["tomorrow"]) if x is not None), default=None)
        parts = [f"avalanche danger up to {DANGER[top].lower()}" if top else "no avalanche forecast"]
        if flood or landslide:
            parts.append(f"{len(flood)} flood, {len(landslide)} landslide warning{'s' if len(flood) + len(landslide) != 1 else ''}")
        elif counties:
            parts.append("no flood or landslide warnings")
        return Result(data={"avalanche": avalanche, "flood": flood[:10], "landslide": landslide[:10], "counties": counties,
                            "checked_flood": bool(counties)},
                      summary="; ".join(parts), status="active" if hot_av or hot_fl else "nominal", source_url=PAGE)
