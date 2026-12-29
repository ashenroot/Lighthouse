"""Cancelled and long-delayed flights at Norwegian airports, from Avinor's flight data feed (asrv.avinor.no, no key).

Avinor publishes the timetable for its airports with a live status on each flight (departed, arrived, new expected time,
cancelled). The panel lists cancellations and long delays only, since about half of all flights carry a small "new time".
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime

from .base import Result, Source, SourceError

URL = "https://asrv.avinor.no/XmlFeed/v1.0"  # the path is case-sensitive
PAGE = "https://avinor.no/en/airport/"


def _time(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


class AvinorFlights(Source):
    id = "avinor_flights"
    page = PAGE
    title = "Flights (Avinor)"
    panel = "transport"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 300  # Avinor asks to be contacted before heavy use; one small request per airport every five minutes is light
    # airports: IATA codes (TOS Tromsø, BOO Bodø, EVE Evenes, BDU Bardufoss, ALF Alta, KKN Kirkenes, OSL Oslo).
    # Flights from hours_back ago to hours_ahead from now are checked. A delay counts from delay_minutes.
    # Active at active_cancelled cancellations in the window at one airport.
    default_params = {"airports": [], "hours_back": 1, "hours_ahead": 12, "delay_minutes": 60, "active_cancelled": 4, "max_listed": 8}
    needs = ("airports",)

    async def fetch(self) -> Result:
        airports = [str(a).strip().upper() for a in self.params["airports"] if str(a).strip()]
        if not airports or any(len(a) != 3 or not a.isalpha() for a in airports):
            raise SourceError("airports needs three-letter airport codes, such as TOS")
        back, ahead = int(self.params["hours_back"]), int(self.params["hours_ahead"])
        limit = int(self.params["delay_minutes"])
        out, newest = [], None
        for code in dict.fromkeys(airports):
            resp = await self.ctx.client.get(URL, params={"airport": code, "TimeFrom": back, "TimeTo": ahead})
            resp.raise_for_status()
            try:
                root = ET.fromstring(resp.content)
                if root.tag != "airport":
                    raise ValueError
                stamp = _time(root.find("flights").get("lastUpdate"))  # type: ignore[union-attr]
                flights = root.find("flights").findall("flight")  # type: ignore[union-attr]
            except (ET.ParseError, ValueError, AttributeError):
                raise SourceError(f"unexpected response format for {code}") from None
            if stamp and (newest is None or stamp > newest):
                newest = stamp
            cancelled, delayed = [], []
            for f in flights:
                sched, st = _time(f.findtext("schedule_time")), f.find("status")
                status = st.get("code") if st is not None else ""
                item = {"flight": (f.findtext("flight_id") or "").strip(), "other": (f.findtext("airport") or "").strip(),
                        "dir": f.findtext("arr_dep") or "", "time": sched.isoformat() if sched else None}
                if status == "C":
                    cancelled.append(item)
                elif status in ("E", "D", "A") and sched and st is not None:
                    actual = _time(st.get("time"))
                    if actual and (actual - sched).total_seconds() / 60 >= limit:
                        delayed.append({**item, "minutes": round((actual - sched).total_seconds() / 60), "done": status != "E"})
            delayed.sort(key=lambda x: -x["minutes"])
            out.append({"airport": code, "flights": len(flights), "cancelled": cancelled[:12], "cancelled_count": len(cancelled),
                        "delayed": delayed[: int(self.params["max_listed"])], "delayed_count": len(delayed)})
        if not any(a["flights"] for a in out):
            raise SourceError("Avinor returned no flights for the airports asked")
        hot = [a for a in out if a["cancelled_count"] >= int(self.params["active_cancelled"])]
        total_c, total_d = sum(a["cancelled_count"] for a in out), sum(a["delayed_count"] for a in out)
        if not total_c and not total_d:
            summary = f"No cancellations or delays over {limit} minutes at {', '.join(airports)}"
        else:
            summary = f"{total_c} cancelled, {total_d} delayed over {limit} min at " + ", ".join(a["airport"] for a in out if a["cancelled_count"] or a["delayed_count"])
        return Result(data={"airports": out, "delay_minutes": limit, "updated": newest.isoformat() if newest else None},
                      summary=summary, status="active" if hot else "nominal", source_url=PAGE)
