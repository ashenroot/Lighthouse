"""Nordic grid frequency from Statnett's operating-data site (driftsdata.statnett.no, no key).

The Nordic synchronous grid runs at 50 Hz. Frequency falls when generation trails demand and rises when it leads, so a
sustained drift is a direct sign of grid stress. Statnett publishes the per-second reading behind its public operating-data
page. The endpoint is undocumented and Statnett publishes no terms for it, so the source polls gently and shows unknown on any
failure or stale reading, never "normal".
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import fmean

from .base import Result, Source, SourceError

API = "https://driftsdata.statnett.no/restapi/Frequency/BySecond"
PAGE = "https://driftsdata.statnett.no/"
NOMINAL = 50.0


def read_frequency(values: list[float], end: datetime, now: datetime, params: dict, grid: str, page: str, tick_seconds: int) -> Result:
    """Judge a run of per-second or per-15-second readings: the latest, and the mean, low and high over the window.
    Shared by every grid-frequency source; `grid` names the synchronous area in the data for the board."""
    if not values:
        raise SourceError("no readings returned")
    age = (now - end).total_seconds() / 60
    if age > int(params["max_age_minutes"]):
        raise SourceError(f"latest reading is {round(age)} minutes old")
    recent = values[-max(1, round(int(params["window_minutes"]) * 60 / tick_seconds)):]
    if not all(45.0 <= v <= 55.0 for v in recent):
        raise SourceError("readings outside any plausible range")
    mean = fmean(recent)
    band = float(params["band_hz"])
    hot = abs(mean - NOMINAL) > band
    minutes = int(params["window_minutes"])
    data = {"grid": grid, "hz": round(values[-1], 3), "mean": round(mean, 3), "min": round(min(recent), 3), "max": round(max(recent), 3),
            "window_minutes": minutes, "band_hz": band, "at": end.isoformat()}
    return Result(data=data, source_url=page, status="active" if hot else "nominal",
                  summary=f"{values[-1]:.2f} Hz, {minutes} min mean {mean:.2f}" + (" · outside the normal band" if hot else ""))


class GridFrequency(Source):
    id = "grid_frequency"
    page = PAGE
    title = "Nordic grid frequency (Statnett)"
    panel = "grid"
    default_on = False  # Norway only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 300
    # window_minutes: the mean is taken over this many of the latest minutes.
    # band_hz: the panel turns active when that mean is further than this from 50 Hz. The Nordic normal band is 49.90 to 50.10;
    # using it as the line is my choice, not a Statnett alert level.
    # max_age_minutes: a reading older than this is a failure.
    default_params = {"window_minutes": 5, "band_hz": 0.10, "max_age_minutes": 10}

    async def fetch(self) -> Result:
        now = self.ctx.now()
        resp = await self.ctx.client.get(API, params={"From": now.date().isoformat()})
        resp.raise_for_status()
        try:
            body = resp.json()
            values = [float(v) for v in body["Measurements"] if v is not None]
            end = datetime.fromtimestamp(float(body["EndPointUTC"]) / 1000, tz=timezone.utc)
        except (ValueError, KeyError, TypeError, OSError):
            raise SourceError("unexpected response format") from None
        return read_frequency(values, end, now, self.params, "Nordic", PAGE, 1)
