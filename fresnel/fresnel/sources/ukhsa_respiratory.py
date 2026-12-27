"""Respiratory illness in England from the UKHSA data dashboard API (api.ukhsa-dashboard.data.gov.uk, no key)."""
from __future__ import annotations

from .base import Result, Source, SourceError

BASE = "https://api.ukhsa-dashboard.data.gov.uk/themes/infectious_disease/sub_themes/respiratory/topics/{topic}/geography_types/Nation/geographies/England/metrics/{metric}"
PAGE = "https://ukhsa-dashboard.data.gov.uk/respiratory-viruses"
# name, topic, metric, unit, weekly rows (the others are daily and are sampled once a week)
METRICS = [
    ("Influenza", "Influenza", "influenza_healthcare_hospitalAdmissionRateByWeek", "per 100,000 admitted to hospital", True),
    ("RSV", "RSV", "RSV_healthcare_admissionRateByWeek", "per 100,000 admitted to hospital", True),
    ("COVID-19", "COVID-19", "COVID-19_testing_positivity7DayRolling", "% of tests positive", False),
]


class UkhsaRespiratory(Source):
    id = "ukhsa_respiratory"
    page = PAGE
    title = "Respiratory illness, England (UKHSA)"
    panel = "health"
    default_on = False  # England only: list it under `sources` to turn it on
    tier = "fragile"
    default_interval = 3600
    # active_at: the level that turns the panel active, per illness, in the unit shown for it. These are my starting points,
    # not official UKHSA thresholds; set your own.
    default_params = {"active_at": {"Influenza": 10.0, "RSV": 10.0, "COVID-19": 15.0}, "weeks": 8}

    async def rows(self, topic: str, metric: str, year: int) -> list[dict]:
        resp = await self.ctx.client.get(BASE.format(topic=topic, metric=metric),
                                         params={"year": year, "stratum": "default", "age": "all", "sex": "all", "page_size": 400},
                                         headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()["results"]

    async def fetch(self) -> Result:
        year = self.ctx.now().year
        weeks = int(self.params["weeks"])
        out = []
        for name, topic, metric, unit, weekly in METRICS:
            rows = await self.rows(topic, metric, year)
            if len(rows) < weeks * (1 if weekly else 7):
                rows = await self.rows(topic, metric, year - 1) + rows  # early in the year the trend reaches back into the last one
            rows = sorted((r for r in rows if r.get("metric_value") is not None), key=lambda r: r["date"])
            if not weekly:
                rows = rows[::-1][::7][::-1]  # one reading a week, counted back from the latest
            rows = rows[-weeks:]
            if len(rows) < 2:
                raise SourceError(f"no recent {name} data")
            last, before = rows[-1], rows[-2]
            limit = float(self.params["active_at"].get(name, 0) or 0)
            out.append({"illness": name, "unit": unit, "date": last["date"], "value": last["metric_value"], "previous": before["metric_value"],
                        "revisable": bool(last.get("in_reporting_delay_period")), "trend": [r["metric_value"] for r in rows],
                        "active": bool(limit) and last["metric_value"] >= limit})
        rising = [o["illness"] for o in out if o["active"]]
        summary = ", ".join(f"{o['illness']} {o['value']:g}" for o in out) + (f" · high: {', '.join(rising)}" if rising else "")
        return Result(data={"illnesses": out}, summary=summary, status="active" if rising else "nominal", source_url=PAGE)
