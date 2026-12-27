"""UK terrorism threat level, read from GOV.UK's content API (gov.uk, no key)."""
from __future__ import annotations

import re

from .base import Result, Source, SourceError

URL = "https://www.gov.uk/api/content/terrorism-national-emergency"
PAGE = "https://www.gov.uk/terrorism-national-emergency/terrorism-threat-levels"
LEVELS = ["low", "moderate", "substantial", "severe", "critical"]
MEANING = {"low": "an attack is highly unlikely", "moderate": "an attack is possible but not likely", "substantial": "an attack is likely",
           "severe": "an attack is highly likely", "critical": "an attack is highly likely in the near future"}


def level_after(text: str, lead: str) -> str | None:
    m = re.search(lead + r"[^.]{0,120}?\bis\s+(" + "|".join(LEVELS) + r")\b", text, re.I)
    return m.group(1).lower() if m else None


class UkThreatLevel(Source):
    id = "uk_threat_level"
    page = PAGE
    title = "UK terrorism threat level"
    panel = "threat"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 1800
    # active_level: the panel goes active at this level or above (low, moderate, substantial, severe, critical).
    default_params = {"active_level": "critical"}

    async def fetch(self) -> Result:
        floor = str(self.params["active_level"]).lower()
        if floor not in LEVELS:
            raise SourceError("active_level must be one of " + ", ".join(LEVELS))
        resp = await self.ctx.client.get(URL)
        resp.raise_for_status()
        body = resp.json()
        part = next((p for p in (body.get("details") or {}).get("parts") or [] if p.get("slug") == "terrorism-threat-levels"), None)
        text = " ".join(re.sub(r"<[^>]+>", " ", str((part or {}).get("body") or "")).split())
        national = level_after(text, r"The threat to the UK")
        if national is None:
            raise SourceError("could not read the threat level from GOV.UK")
        ni = level_after(text, r"The threat to Northern Ireland from Northern Ireland-related terrorism")
        status = "active" if LEVELS.index(national) >= LEVELS.index(floor) else "nominal"
        summary = f"National threat level {national.upper()}: {MEANING[national]}"
        return Result(data={"national": national, "meaning": MEANING[national], "northern_ireland": ni,
                            "northern_ireland_meaning": MEANING.get(ni) if ni else None, "page_updated": body.get("updated_at")},
                      summary=summary, status=status, source_url=PAGE)
