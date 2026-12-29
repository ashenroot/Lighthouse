"""Respiratory illness in Norway from FHI's open statistics API (statistikk-data.fhi.no, no key).

Weekly share of laboratory tests that are positive for influenza, RSV and SARS-CoV-2, from the MSIS laboratory database.
FHI updates the tables on Thursdays, about two weeks behind. The data is open under NLOD 2.0 and FHI asks to be credited.
"""
from __future__ import annotations

from .base import Result, Source, SourceError

BASE = "https://statistikk-data.fhi.no/api/open/v1/msis/Table"
PAGE = "https://www.fhi.no/publ/statusrapporter/luftveisinfeksjoner/"
# name, table id, the dimension that splits by type (its "all types" value), table title for the record
TABLES = [
    ("Influenza", 724, {"influenzatypeandsubtype": ["A+B"]}),
    ("RSV", 729, {"rsvtype": ["A+B"]}),
    ("COVID-19", 731, {}),
]
WEEK = "dateusedforstatistics"


def _position(category: dict, key: str) -> int:
    index = category["index"]
    if isinstance(index, dict):
        return int(index[key])
    return list(index).index(key)


def _cell(j: dict, **want: str):
    """The value at one coordinate of a JSON-stat dataset (row-major over `id` with sizes `size`)."""
    at, stride = 0, 1
    for dim, size in reversed(list(zip(j["id"], j["size"]))):
        at += _position(j["dimension"][dim]["category"], want[dim]) * stride
        stride *= size
    return j["value"][at]


class FhiRespiratory(Source):
    id = "fhi_respiratory"
    page = PAGE
    title = "Respiratory illness, Norway (FHI)"
    panel = "health"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "fragile"
    default_interval = 21600  # FHI publishes weekly, on Thursdays
    # series: NONSTL is the laboratory surveillance of ordinary clinical samples (thousands of tests a week); STL is the small
    # sentinel series from GP clinics (tens a week).
    # active_at: the share of positive tests, in per cent, that turns the panel active. These are my starting points, not FHI thresholds.
    # links: [{name, url}] shown as plain link rows, for related pages that have no open feed.
    default_params = {"series": "NONSTL", "weeks": 8, "active_at": {"Influenza": 10.0, "RSV": 10.0, "COVID-19": 15.0}, "links": []}

    async def table(self, table_id: int, weeks: int, narrow: dict) -> dict:
        resp = await self.ctx.client.get(f"{BASE}/{table_id}/query")
        resp.raise_for_status()
        try:
            body = resp.json()
            every = next(d for d in body["dimensions"] if d["code"] == WEEK)["values"]
        except (ValueError, KeyError, StopIteration, TypeError):
            raise SourceError("unexpected response format") from None
        chosen = sorted(every)[-weeks:]
        override = {WEEK: chosen, "aldersgruppe": ["Alle"], "surveillancetype": [str(self.params["series"])],
                    "MEASURE_TYPE": ["Detections", "Tests", "pos_rate"], **narrow}
        for d in body["dimensions"]:
            if d["code"] in override:
                d["values"] = override[d["code"]]
        body["response"] = {"format": "json-stat2", "maxRowCount": 50000}
        resp = await self.ctx.client.post(f"{BASE}/{table_id}/data", json=body)
        resp.raise_for_status()
        return {"json": resp.json(), "weeks": chosen}

    async def fetch(self) -> Result:
        weeks = int(self.params["weeks"])
        series = str(self.params["series"])
        out = []
        for name, table_id, narrow in TABLES:
            got = await self.table(table_id, weeks, narrow)
            j = got["json"]
            try:
                fixed = {"aldersgruppe": "Alle", "surveillancetype": series, **{k: v[0] for k, v in narrow.items()}}
                points = []
                for wk in got["weeks"]:
                    rate = _cell(j, **fixed, **{WEEK: wk}, MEASURE_TYPE="pos_rate")
                    tests = _cell(j, **fixed, **{WEEK: wk}, MEASURE_TYPE="Tests")
                    found = _cell(j, **fixed, **{WEEK: wk}, MEASURE_TYPE="Detections")
                    if isinstance(rate, (int, float)) and isinstance(tests, (int, float)) and tests > 0:
                        points.append({"week": wk, "rate": round(float(rate), 1), "tests": int(tests), "detections": int(found or 0)})
            except (KeyError, ValueError, TypeError, IndexError):
                raise SourceError(f"unexpected response format for {name}") from None
            if len(points) < 2:
                raise SourceError(f"no recent {name} data")
            last, before = points[-1], points[-2]
            limit = float(self.params["active_at"].get(name, 0) or 0)
            out.append({"illness": name, "unit": "% of tests positive", "week": last["week"], "value": last["rate"], "previous": before["rate"],
                        "tests": last["tests"], "detections": last["detections"], "trend": [p["rate"] for p in points],
                        "active": bool(limit) and last["rate"] >= limit})
        high = [o["illness"] for o in out if o["active"]]
        summary = ", ".join(f"{o['illness']} {o['value']:g}%" for o in out) + (f" · high: {', '.join(high)}" if high else "")
        links = [{"name": str(l["name"])[:40], "url": str(l["url"])} for l in self.params["links"]
                 if isinstance(l, dict) and l.get("name") and str(l.get("url", "")).startswith("https://")]
        return Result(data={"illnesses": out, "series": series, "links": links}, summary=summary, status="active" if high else "nominal", source_url=PAGE)
