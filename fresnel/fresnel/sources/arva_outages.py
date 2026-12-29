"""Power outages from Arva, the grid company for Tromsø, Lyngen and nearby (arcgis.tromskraft.no, no key).

Arva publishes current outages and planned shutdowns as public map layers. No terms are published, so the source polls
gently and shows unknown on failure, never "no outages". Message texts are Norwegian, shown as published.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .base import Result, Source, SourceError

BASE = "https://arcgis.tromskraft.no/arcgis/rest/services/ADMS_Ekstern"
CURRENT = BASE + "/StromstansPublic/MapServer/0/query"
PLANNED = BASE + "/PlanlagtUtkoblingPublic/MapServer/0/query"
PAGE = "https://arva.no/stromstans"
QUERY = {"where": "1=1", "outFields": "*", "returnGeometry": "false", "f": "json"}


def _ms(v) -> str | None:
    try:
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


class ArvaOutages(Source):
    id = "arva_outages"
    page = PAGE
    title = "Power outages (Arva)"
    panel = "grid"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # municipalities: names as Arva writes them (TROMSØ, LYNGEN, BALSFJORD ...), case ignored.
    # areas: purchase areas (TROMS, NORDLAND); a row matches on either. Planned rows often lack the area, so list municipalities too.
    # links: [{name, url}] for grid companies with no open feed, shown as plain link rows.
    # Active at active_customers affected customers in current outages.
    default_params = {"municipalities": [], "areas": [], "active_customers": 100, "max_planned": 5, "links": []}
    needs = ("municipalities",)

    async def fetch(self) -> Result:
        muni = {str(m).strip().upper() for m in self.params["municipalities"] if str(m).strip()}
        areas = {str(a).strip().upper() for a in self.params["areas"] if str(a).strip()}
        if not muni:
            raise SourceError("municipalities needs names as Arva writes them, such as TROMSØ")
        out = {}
        for key, url in (("current", CURRENT), ("planned", PLANNED)):
            resp = await self.ctx.client.get(url, params=QUERY)
            resp.raise_for_status()
            try:
                body = resp.json()
                feats = [f["attributes"] for f in body["features"]]
            except (ValueError, KeyError, TypeError):
                raise SourceError("unexpected response format") from None
            rows = []
            for a in feats:
                if (a.get("MUNICIPAL_TXT") or "").upper() not in muni and (a.get("PURCHAREA_TXT") or "").upper() not in areas:
                    continue
                rows.append({"id": a.get("EVENTID"), "municipality": (a.get("MUNICIPAL_TXT") or "").title(), "type": a.get("TYPE_TXT") or "",
                             "state": a.get("STATE_TXT") or "", "customers": a.get("NUM_AB") or 0,
                             "from": _ms(a.get("STARTTIME")), "until": _ms(a.get("TIMELIMIT")),
                             "text": re.sub(r"\s+", " ", a.get("CUSTOMER_WEB_TEXT") or "").strip()[:200]})  # Norwegian, as published
            rows.sort(key=lambda r: r["from"] or "")
            out[key] = rows
        now = self.ctx.now().isoformat()
        planned = [p for p in out["planned"] if not p["until"] or p["until"] > now]
        customers = sum(r["customers"] for r in out["current"])
        hot = customers >= int(self.params["active_customers"])
        if out["current"]:
            summary = f"{len(out['current'])} outage{'s' if len(out['current']) != 1 else ''}" + (f", {customers} customers" if customers else "")
        else:
            summary = "No current outages" + (f" · {len(planned)} planned" if planned else "")
        links = [{"name": str(l["name"])[:40], "url": str(l["url"])} for l in self.params["links"]
                 if isinstance(l, dict) and l.get("name") and str(l.get("url", "")).startswith("https://")]
        return Result(data={"links": links, "current": out["current"], "planned": planned[: int(self.params["max_planned"])], "planned_total": len(planned)},
                      summary=summary, status="active" if hot else "nominal", source_url=PAGE)
