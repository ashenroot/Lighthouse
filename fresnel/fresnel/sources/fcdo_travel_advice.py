"""Foreign, Commonwealth & Development Office travel advice for the countries you list (GOV.UK content API, no key, Open Government Licence)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import httpx

from .base import Result, Source, SourceError

API = "https://www.gov.uk/api/content/foreign-travel-advice/{slug}"
PAGE = "https://www.gov.uk/foreign-travel-advice"
WARNINGS = {
    "avoid_all_travel": "Advises against all travel",
    "avoid_all_but_essential_travel": "Advises against all but essential travel",
    "avoid_all_travel_to_parts": "Advises against all travel to parts",
    "avoid_all_but_essential_travel_to_parts": "Advises against all but essential travel to parts",
}
COUNTRYWIDE = {"avoid_all_travel", "avoid_all_but_essential_travel"}


class FcdoTravelAdvice(Source):
    id = "fcdo_travel_advice"
    page = PAGE
    title = "Travel advice (FCDO)"
    panel = "travel"
    default_on = False  # runs only when listed under `sources`, with the countries to watch
    tier = "primary"
    default_interval = 3600
    needs = ("countries",)
    # countries: the last part of each country's GOV.UK address, such as kenya, usa, france (gov.uk/foreign-travel-advice/<country>).
    # active_days: a country whose advice changed in this many days turns the panel active; a whole-country warning always does.
    default_params = {"countries": [], "active_days": 3}

    async def _one(self, slug: str) -> dict:
        try:
            resp = await self.ctx.client.get(API.format(slug=slug))
            if resp.status_code == 404:
                raise SourceError(f"no FCDO travel advice named {slug}")
            resp.raise_for_status()
            doc = resp.json()
        except httpx.HTTPError:
            raise SourceError(f"could not read the travel advice for {slug}") from None
        except ValueError:
            raise SourceError(f"unexpected response for {slug}") from None
        details = doc.get("details") or {}
        status = [str(s) for s in details.get("alert_status") or []]
        changed = str(doc.get("public_updated_at") or "")[:10]
        if not changed:
            raise SourceError(f"unexpected response for {slug}")
        return {
            "slug": slug,
            "country": (details.get("country") or {}).get("name") or str(doc.get("title") or slug).removesuffix(" travel advice"),
            "warnings": [WARNINGS.get(s, s.replace("_", " ").capitalize()) for s in status],
            "countrywide": any(s in COUNTRYWIDE for s in status),
            "changed": changed,
            "change": str(details.get("change_description") or "").strip(),
            "url": f"{PAGE}/{slug}",
        }

    async def fetch(self) -> Result:
        slugs = list(dict.fromkeys(str(s).strip().lower() for s in self.params["countries"] if str(s).strip()))  # a country listed twice shows once
        countries = await asyncio.gather(*(self._one(s) for s in slugs))
        since = (self.ctx.now() - timedelta(days=int(self.params["active_days"]))).strftime("%Y-%m-%d")
        for c in countries:
            c["recent"] = c["changed"] >= since
        flagged = [c for c in countries if c["countrywide"] or c["recent"]]
        if flagged:
            summary = "; ".join(f"{c['country']}: " + (c["warnings"][0].lower() if c["countrywide"] else "advice updated") for c in flagged)
        else:
            summary = f"No recent changes for {len(countries)} " + ("country" if len(countries) == 1 else "countries")
        return Result(data={"countries": countries}, summary=summary, status="active" if flagged else "nominal", source_url=PAGE)
