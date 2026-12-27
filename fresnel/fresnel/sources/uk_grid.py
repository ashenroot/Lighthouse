"""Great Britain power grid: system warnings (Elexon BMRS) and carbon intensity (api.carbonintensity.org.uk). No keys."""
from __future__ import annotations

import re
from datetime import timedelta

from .base import Result, Source

WARNINGS = "https://data.elexon.co.uk/bmrs/api/v1/datasets/SYSWARN"
INTENSITY = "https://api.carbonintensity.org.uk/intensity"
GENERATION = "https://api.carbonintensity.org.uk/generation"
PAGE = "https://bmrs.elexon.co.uk/system-warnings"
# SO-to-SO trade notices are routine settlement paperwork and are left out entirely.
ROUTINE = {"SO-SO TRADES"}


class UkGrid(Source):
    id = "uk_grid"
    page = PAGE
    title = "Great Britain grid (Elexon, Carbon Intensity)"
    panel = "grid"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # alert_pattern: a system warning whose type matches this turns the panel active for active_hours. It is my reading of the
    # serious notices (margin, demand control, emergency), not an official list; change it if you want more or fewer.
    default_params = {"window_hours": 48, "active_hours": 12, "max_items": 8,
                      "alert_pattern": r"MARGIN|DEMAND CONTROL|EMERGENCY|DISCONNECTION|BLACK START|SYSTEM STRESS"}

    async def fetch(self) -> Result:
        now = self.ctx.now()
        start = now - timedelta(hours=int(self.params["window_hours"]))
        warn = await self.ctx.client.get(WARNINGS, params={"format": "json", "publishDateTimeFrom": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                          "publishDateTimeTo": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")})
        warn.raise_for_status()
        cur = await self.ctx.client.get(INTENSITY)
        cur.raise_for_status()
        mix = await self.ctx.client.get(GENERATION)
        mix.raise_for_status()

        pattern = re.compile(str(self.params["alert_pattern"]), re.I)
        active_start = (now - timedelta(hours=int(self.params["active_hours"]))).strftime("%Y-%m-%dT%H:%M:%SZ")
        warnings = []
        for w in warn.json()["data"]:
            kind = str(w.get("warningType") or "").upper()
            if kind in ROUTINE:
                continue
            published = str(w.get("publishTime") or "")
            text = " ".join(str(w.get("warningText") or "").replace("\\n", " ").split())
            warnings.append({"type": kind.title(), "published": published, "text": text[:300],
                             "serious": bool(pattern.search(kind)) and published >= active_start})
        warnings.sort(key=lambda w: w["published"], reverse=True)

        reading = cur.json()["data"][0]["intensity"]
        generation = sorted(({"fuel": g["fuel"], "pct": g["perc"]} for g in mix.json()["data"]["generationmix"]), key=lambda g: -g["pct"])
        carbon = reading.get("actual") if reading.get("actual") is not None else reading.get("forecast")
        serious = [w for w in warnings if w["serious"]]
        summary = f"Carbon intensity {carbon} gCO2/kWh ({reading.get('index')}); " + (
            f"{len(serious)} serious system warning{'s' if len(serious) != 1 else ''}" if serious else "no serious system warnings")
        return Result(data={"carbon": {"value": carbon, "index": reading.get("index"), "forecast": reading.get("forecast")},
                            "generation": generation, "warnings": warnings[: int(self.params["max_items"])]},
                      summary=summary, status="active" if serious else "nominal", source_url=PAGE)
