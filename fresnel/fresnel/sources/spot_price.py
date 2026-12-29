"""Norwegian spot electricity price from Hva koster strømmen.no (hvakosterstrommen.no, free and open, no key).

Day-ahead prices for one of the five Norwegian price zones (NO4 is Tromsø and the north), published as a static JSON file per
day. Prices are in NOK per kWh without VAT, which NO4 does not pay anyway; the site converts from ENTSO-E euro prices with the
Norges Bank rate, so they can differ slightly from Nord Pool's. Tomorrow's prices appear from about 13:00 Oslo time. The site
asks for a credit, and the panel carries it.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .base import Result, Source, SourceError

BASE = "https://www.hvakosterstrommen.no/api/v1/prices"
PAGE = "https://www.hvakosterstrommen.no/"


def _day(rows: list[dict]) -> dict:
    prices = [r["nok"] for r in rows]
    lo, hi = min(rows, key=lambda r: r["nok"]), max(rows, key=lambda r: r["nok"])
    return {"min": lo["nok"], "max": hi["nok"], "avg": round(sum(prices) / len(prices), 4), "cheapest": lo["start"], "dearest": hi["start"]}


class SpotPrice(Source):
    id = "spot_price"
    page = PAGE
    title = "Electricity spot price (Hva koster strømmen)"
    panel = "grid"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 1800
    # zone: NO1 Oslo, NO2 Kristiansand, NO3 Trondheim, NO4 Tromsø, NO5 Bergen.
    # active_nok_per_kwh: the panel turns active at or above this price now. My starting point for NO4, where prices are usually low.
    default_params = {"zone": "NO4", "timezone": "Europe/Oslo", "active_nok_per_kwh": 1.5}

    async def _day(self, day) -> list[dict] | None:
        zone = str(self.params["zone"]).upper()
        resp = await self.ctx.client.get(f"{BASE}/{day.year}/{day.month:02d}-{day.day:02d}_{zone}.json")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        try:
            rows = [{"start": r["time_start"], "end": r["time_end"], "nok": round(float(r["NOK_per_kWh"]), 4)} for r in resp.json()]
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format") from None
        return rows or None

    async def fetch(self) -> Result:
        zone = str(self.params["zone"]).upper()
        if not re.fullmatch(r"NO[1-5]", zone):
            raise SourceError("zone must be NO1 to NO5")
        try:
            tz = ZoneInfo(str(self.params["timezone"]))
        except Exception:
            raise SourceError("timezone is not a known time zone name") from None
        now = self.ctx.now()
        today = now.astimezone(tz).date()
        rows = await self._day(today)
        if rows is None:
            raise SourceError("no prices published for today")
        current = next((r for r in rows if datetime.fromisoformat(r["start"]) <= now < datetime.fromisoformat(r["end"])), None)
        if current is None:
            raise SourceError("today's prices do not cover the current hour")
        tomorrow = await self._day(today + timedelta(days=1))
        data = {"zone": zone, "now": current, "today": _day(rows), "tomorrow": _day(tomorrow) if tomorrow else None}
        hot = current["nok"] >= float(self.params["active_nok_per_kwh"])
        summary = f"{zone} {current['nok']:.2f} NOK/kWh now · today {data['today']['min']:.2f} to {data['today']['max']:.2f}"
        return Result(data=data, summary=summary, status="active" if hot else "nominal", source_url=PAGE)
