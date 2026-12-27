"""London transport: TfL line status and road disruption (api.tfl.gov.uk, no key). Powered by TfL Open Data."""
from __future__ import annotations

from .base import Result, Source, SourceError

STATUS = "https://api.tfl.gov.uk/Line/Mode/{modes}/Status"
ROADS = "https://api.tfl.gov.uk/Road"
DISRUPTION = "https://api.tfl.gov.uk/Road/all/Disruption"
PAGE = "https://tfl.gov.uk/status-updates/"
ROAD_PAGE = "https://tfl.gov.uk/traffic/status"
# TfL's status codes. Weekend engineering work (part and planned closures, reduced service) is routine in London, so
# only a line that is closed, suspended or running severe delays counts as disrupted.
DISRUPTED = {1, 2, 3, 6}
RANK = {"Minimal": 0, "Moderate": 1, "Serious": 2, "Severe": 3}


def flag(value) -> bool:
    return value is True or str(value).lower() == "true"


class TflStatus(Source):
    id = "tfl_status"
    page = PAGE
    title = "London transport and roads (TfL)"
    panel = "transit"
    default_on = False  # London only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 300
    # modes: TfL rail modes to watch. disrupted_codes: line status codes that count (1 closed, 2 suspended, 3 part suspended,
    # 6 severe delays). road_levels: road disruption levels that count. roads: false leaves roads out.
    default_params = {"modes": ["tube", "overground", "elizabeth-line", "dlr"], "disrupted_codes": [1, 2, 3, 6],
                      "road_levels": ["Serious", "Severe"], "roads": True, "max_items": 12}

    async def fetch(self) -> Result:
        modes = [str(m) for m in self.params["modes"] if str(m).replace("-", "").isalnum()]
        if not modes:
            raise SourceError("modes needs at least one TfL mode, such as tube")
        codes = {int(c) for c in self.params["disrupted_codes"]}
        resp = await self.ctx.client.get(STATUS.format(modes=",".join(modes)))
        resp.raise_for_status()
        lines, trouble = [], []
        for line in resp.json():
            statuses = line.get("lineStatuses") or []
            worst = min(statuses, key=lambda s: s.get("statusSeverity", 99), default=None)
            if worst is None:
                continue
            code = worst.get("statusSeverity")
            row = {"name": line.get("name"), "mode": line.get("modeName"), "status": worst.get("statusSeverityDescription"), "code": code,
                   "reason": " ".join(str(worst.get("reason") or "").split())[:240] or None, "disrupted": code in codes}
            lines.append(row)
            if row["disrupted"]:
                trouble.append(row)
        if not lines:
            raise SourceError("unexpected response format")
        roads, corridors = [], []
        if self.params["roads"]:
            floor = RANK.get(str(min(self.params["road_levels"], key=lambda l: RANK.get(l, 9), default="Serious")), 2)
            disruption = await self.ctx.client.get(DISRUPTION)
            disruption.raise_for_status()
            for d in disruption.json():
                level = d.get("severity")
                if RANK.get(level, 0) >= floor or (flag(d.get("hasClosures")) and RANK.get(level, 0) >= 1):
                    roads.append({"id": d.get("id"), "where": " ".join(str(d.get("location") or "").split())[:120], "level": level,
                                  "category": d.get("category"), "closure": flag(d.get("hasClosures")),
                                  "note": " ".join(str(d.get("comments") or "").split())[:200] or None,
                                  "ends": d.get("endDateTime"), "updated": d.get("currentUpdateDateTime")})
            roads.sort(key=lambda r: (-RANK.get(r["level"], 0), not r["closure"]))
            summary_roads = await self.ctx.client.get(ROADS)
            summary_roads.raise_for_status()
            levels = {str(l) for l in self.params["road_levels"]}
            corridors = [{"road": c.get("displayName"), "status": c.get("statusSeverity")} for c in summary_roads.json() if c.get("statusSeverity") in levels]
        bits = []
        bits.append(f"{len(trouble)} of {len(lines)} lines disrupted" if trouble else f"Good service on {len(lines)} lines")
        if self.params["roads"]:
            bits.append(f"{len(roads)} serious road disruption{'s' if len(roads) != 1 else ''}" if roads else "no serious road disruption")
        active = bool(trouble or corridors or any(RANK.get(r["level"], 0) >= RANK["Serious"] for r in roads))
        return Result(data={"lines": lines, "trouble": trouble, "roads": roads[: int(self.params["max_items"])], "corridors": corridors,
                            "road_count": len(roads), "roads_checked": bool(self.params["roads"])},
                      summary="; ".join(bits), status="active" if active else "nominal", source_url=PAGE)
