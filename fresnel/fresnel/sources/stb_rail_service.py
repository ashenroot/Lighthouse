"""Class I freight railroad service (Surface Transportation Board Open Data Portal, no key).

Each week the Class I railroads report their service performance to the STB (dockets EP 724 and EP 787) and the
STB republishes it on its Open Data Portal (an Opendatasoft API). Two system-wide measures per railroad are used:

- on-time delivery (EP 787): the share of manifest shipments delivered within 24 hours of the promised time
- terminal dwell (EP 724): the average hours a car sits in a terminal

The data is weekly and a week or two behind, so this is a trend signal, not a live one. A railroad is judged against
its own recent median, because the railroads measure these differently and cannot be compared with each other. It
turns active when on-time delivery falls well below that median or dwell rises well above it.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import median

from .base import Result, Source, SourceError

API = "https://opendata.stb.gov/api/explore/v2.1/catalog/datasets"
PAGE = "https://www.stb.gov/reports-data/rail-service-data/"
DWELL_SET = "ep724-average-terminal-dwell-time"
ONTIME_SET = "ep-787-rail-service-data-public"
ONTIME_MEASURE = "percentage_manifest_delivered_24_hours"
NAMES = {"BNSF": "BNSF", "CN": "Canadian National", "CPKC": "CPKC", "CSXT": "CSX", "NS": "Norfolk Southern", "UP": "Union Pacific"}
PAGE_SIZE = 100  # the portal's maximum per request
MIN_BASELINE = 6  # fewer prior weeks than this and a railroad is not rated


class StbRailService(Source):
    id = "stb_rail_service"
    title = "Freight rail service (STB)"
    panel = "supply"
    page = PAGE
    tier = "primary"
    default_interval = 21600
    # railroads: AAR marks to watch. baseline_weeks: how many prior weeks make the railroad's own norm (median).
    # ontime_drop_points: on-time delivery this many percentage points under the norm turns it active.
    # dwell_rise_pct: terminal dwell this percent over the norm turns it active.
    # max_age_days: data whose newest week ended longer ago than this is a failure.
    default_params = {"railroads": list(NAMES), "baseline_weeks": 12, "ontime_drop_points": 7, "dwell_rise_pct": 15, "max_age_days": 21}

    async def _rows(self, dataset: str, mark_field: str, where: str, start: date, marks: list[str]) -> list[dict]:
        quoted = ",".join(f'"{m}"' for m in marks)
        where = f'{mark_field} in ({quoted}) and {where} and report_period_end_date_analytics>="{start.isoformat()}"'
        out: list[dict] = []
        while True:
            resp = await self.ctx.client.get(f"{API}/{dataset}/records", params={
                "where": where, "order_by": "report_period_end_date_analytics desc", "limit": PAGE_SIZE, "offset": len(out),
            })
            resp.raise_for_status()
            try:
                page = resp.json()["results"]
            except (ValueError, KeyError, TypeError) as exc:
                raise SourceError("the STB portal answered with something unexpected") from exc
            out.extend(page)
            if len(page) < PAGE_SIZE or len(out) >= 1000:
                return out

    @staticmethod
    def _series(rows: list[dict], mark_field: str) -> dict[str, list[tuple[date, float]]]:
        """Per railroad, oldest week first. A restated week (amended flag 1) replaces the original."""
        picked: dict[tuple[str, date], tuple[int, float]] = {}
        for r in rows:
            try:
                mark, value = str(r[mark_field]).upper(), float(r["fact_value_analytics"])
                week = date.fromisoformat(str(r["report_period_end_date_analytics"])[:10])
            except (KeyError, TypeError, ValueError):
                continue  # a row with no number is left out, never counted as zero
            amended = 1 if r.get("report_amended_boolean") == 1 else 0
            if (mark, week) not in picked or amended >= picked[(mark, week)][0]:
                picked[(mark, week)] = (amended, value)
        series: dict[str, list[tuple[date, float]]] = {}
        for (mark, week), (_, value) in sorted(picked.items(), key=lambda kv: kv[0][1]):
            series.setdefault(mark, []).append((week, value))
        return series

    def _judge(self, series: list[tuple[date, float]] | None, through: date, kind: str) -> dict | None:
        if not series:
            return None
        week, value = series[-1]
        out: dict = {"week": week.isoformat(), "value": round(value, 4), "current": week == through}
        prior = [v for _, v in series[:-1]][-int(self.params["baseline_weeks"]):]
        if len(prior) < MIN_BASELINE:
            return {**out, "baseline": None, "change": None, "active": False}
        base = median(prior)
        if kind == "ontime":
            change = round((value - base) * 100, 1)  # percentage points
            active = change <= -float(self.params["ontime_drop_points"])
        else:
            change = round((value / base - 1) * 100, 1) if base else None  # percent
            active = change is not None and change >= float(self.params["dwell_rise_pct"])
        return {**out, "baseline": round(base, 4), "change": change, "active": bool(active and out["current"])}

    async def fetch(self) -> Result:
        marks = [str(m).upper() for m in self.params["railroads"]]
        if not marks or any(not re.fullmatch(r"[A-Z0-9]{1,6}", m) for m in marks):
            raise SourceError("railroads must be a list of railroad marks such as BNSF")
        today = self.ctx.now().date()
        start = today - timedelta(weeks=int(self.params["baseline_weeks"]) + 3)  # slack for weeks a railroad skipped
        ontime = self._series(await self._rows(
            ONTIME_SET, "railroad_aar_reporting_mark",
            f'measure_name_analytics="{ONTIME_MEASURE}" and lower(sub_measure_analytics)="system"', start, marks), "railroad_aar_reporting_mark")
        dwell = self._series(await self._rows(
            DWELL_SET, "railroad_mark", 'lower(sub_measure_analytics)="system"', start, marks), "railroad_mark")
        weeks = [s[-1][0] for group in (ontime, dwell) for s in group.values()]
        if not weeks:
            raise SourceError("the STB portal returned no rail service data")
        through = max(weeks)
        age = (today - through).days
        if age > int(self.params["max_age_days"]):
            raise SourceError(f"the newest STB week ended {age} days ago")

        railroads = []
        for mark in marks:
            o, d = self._judge(ontime.get(mark), through, "ontime"), self._judge(dwell.get(mark), through, "dwell")
            railroads.append({"mark": mark, "name": NAMES.get(mark, mark), "ontime": o, "dwell": d,
                              "active": bool((o and o["active"]) or (d and d["active"]))})
        railroads.sort(key=lambda r: (not r["active"], marks.index(r["mark"])))
        flagged = [r for r in railroads if r["active"]]
        missing = [r["name"] for r in railroads if not (r["ontime"] and r["ontime"]["current"]) and not (r["dwell"] and r["dwell"]["current"])]
        if flagged:
            bits = []
            for r in flagged:
                why = []
                if r["ontime"] and r["ontime"]["active"]:
                    why.append(f"on-time delivery {r['ontime']['value'] * 100:.0f}% ({r['ontime']['change']:+.0f} pts)")
                if r["dwell"] and r["dwell"]["active"]:
                    why.append(f"dwell {r['dwell']['value']:.1f} h ({r['dwell']['change']:+.0f}%)")
                bits.append(f"{r['name']}: {', '.join(why)}")
            summary = "; ".join(bits) + f" vs {int(self.params['baseline_weeks'])}-week norm"
        else:
            summary = f"No railroad far off its {int(self.params['baseline_weeks'])}-week norm; data through {through.isoformat()}"
        if missing:
            summary += f" · no current week: {', '.join(missing)}"
        return Result(
            data={"through": through.isoformat(), "age_days": age, "baseline_weeks": int(self.params["baseline_weeks"]),
                  "ontime_drop_points": float(self.params["ontime_drop_points"]), "dwell_rise_pct": float(self.params["dwell_rise_pct"]),
                  "railroads": railroads},
            summary=summary, status="active" if flagged else "nominal", source_url=PAGE,
        )
