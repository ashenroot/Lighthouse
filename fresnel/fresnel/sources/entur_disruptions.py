"""Public transport disruption notices from Entur's national SIRI situation feed (api.entur.io, no key).

Entur collects the notices that Norwegian transport authorities publish for ferries, buses, trains and trams, including
road closures that stop a route. The text is in Norwegian as published; the panel shows it unchanged.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from .base import Result, Source, SourceError

URL = "https://api.entur.io/realtime/v1/rest/sx"
PAGE = "https://entur.no/"
NS = {"s": "http://www.siri.org.uk/siri"}
SEVERITY = ["unknown", "noImpact", "verySlight", "slight", "normal", "severe", "verySevere"]
CLIENT = "ashenroot-lighthouse"  # Entur requires every client to identify itself with ET-Client-Name, as company-application


def _time(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None


def _clean(s: str | None, limit: int) -> str:
    out = re.sub(r"\s+", " ", s or "").strip()
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


class EnturDisruptions(Source):
    id = "entur_disruptions"
    page = PAGE
    title = "Transport disruptions (Entur)"
    panel = "transit"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 600
    # datasets: Entur codespaces for the transport authorities you follow (TRO is Troms).
    # Active at a notice of severity active_severity (severe or verySevere) that is in force now.
    # only_matching: {codespace: [words]} keeps only the notices of that codespace whose text (either language) holds one of the
    # words, for a national feed such as NSB (Vy) of which you want one region. A notice that names no place does not match.
    default_params = {"datasets": [], "active_severity": "severe", "max_items": 12, "upcoming_hours": 24, "only_matching": {}}
    needs = ("datasets",)

    async def fetch(self) -> Result:
        datasets = [str(d).strip().upper() for d in self.params["datasets"] if str(d).strip()]
        if not datasets or not all(d.isalnum() for d in datasets):
            raise SourceError("datasets needs Entur codespaces, such as TRO")
        floor = str(self.params["active_severity"])
        if floor not in SEVERITY:
            raise SourceError("active_severity must be one of " + ", ".join(SEVERITY))
        now = self.ctx.now()
        horizon = now + timedelta(hours=int(self.params["upcoming_hours"]))
        seen: dict[str, dict] = {}
        narrow = {str(k).upper(): [str(w).lower() for w in v if str(w).strip()] for k, v in dict(self.params["only_matching"]).items()}
        for ds in dict.fromkeys(datasets):
            resp = await self.ctx.client.get(URL, params={"datasetId": ds}, headers={"ET-Client-Name": CLIENT, "Accept": "application/xml"})
            resp.raise_for_status()
            try:
                root = ET.fromstring(resp.content)
                situations = root.findall(".//s:PtSituationElement", NS)
                if not situations and root.find(".//s:SituationExchangeDelivery", NS) is None:
                    raise ValueError
            except (ET.ParseError, ValueError):
                raise SourceError(f"unexpected response format for {ds}") from None
            for el in situations:
                get = lambda tag: (el.findtext(f"s:{tag}", default="", namespaces=NS) or "").strip()  # noqa: E731
                if get("Progress").lower() not in ("open", ""):
                    continue
                start, end = _time(el.findtext("s:ValidityPeriod/s:StartTime", namespaces=NS)), _time(el.findtext("s:ValidityPeriod/s:EndTime", namespaces=NS))
                if (end and end <= now) or (start and start > horizon):
                    continue
                if narrow.get(ds):
                    text = " ".join(el.itertext()).lower()
                    if not any(w in text for w in narrow[ds]):
                        continue
                sev = get("Severity")
                number = get("SituationNumber") or f"{ds}:{len(seen)}"
                seen.setdefault(number, {
                    "id": number, "dataset": ds, "severity": sev if sev in SEVERITY else "unknown",
                    "summary": _clean(get("Summary"), 120), "text": _clean(get("Description"), 240),
                    "from": start.isoformat() if start else None, "until": end.isoformat() if end else None,
                    "now": not start or start <= now})
        rank = {s: i for i, s in enumerate(SEVERITY)}
        items = sorted(seen.values(), key=lambda x: (-rank[x["severity"]], x["from"] or ""))
        hot = [x for x in items if x["now"] and rank[x["severity"]] >= rank[floor]]
        n = len(items)
        summary = "No disruption notices in force" if not n else f"{n} notice{'s' if n != 1 else ''}" + (f", {len(hot)} severe" if hot else "")
        return Result(data={"notices": items[: int(self.params["max_items"])], "total": n, "datasets": datasets},
                      summary=summary, status="active" if hot else "nominal", source_url=PAGE)
