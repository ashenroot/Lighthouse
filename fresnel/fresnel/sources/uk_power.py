"""Great Britain grid frequency and wholesale power price from Elexon's Insights API (data.elexon.co.uk, no key).

Elexon publishes both as open data under its BSC public data licence, which asks for the credit shown on the panel.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .base import Result, Source, SourceError
from .grid_frequency import read_frequency

API = "https://data.elexon.co.uk/bmrs/api/v1"
FREQ_PAGE = "https://bmrs.elexon.co.uk/system-frequency"
PRICE_PAGE = "https://bmrs.elexon.co.uk/market-index"
STAMP = "%Y-%m-%dT%H:%MZ"


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class UkFrequency(Source):
    id = "uk_frequency"
    page = FREQ_PAGE
    title = "GB grid frequency (Elexon)"
    panel = "grid"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 300
    # band_hz: the panel turns active when the window mean is further than this from 50 Hz. 0.2 matches the 49.8 to 50.2 Hz
    # operational limits as I understand them; GB frequency swings wider than the Nordic grid's, and the line is my choice.
    default_params = {"window_minutes": 5, "band_hz": 0.20, "max_age_minutes": 10}

    async def fetch(self) -> Result:
        now = self.ctx.now()
        start = now - timedelta(minutes=int(self.params["window_minutes"]) + 10)
        resp = await self.ctx.client.get(f"{API}/system/frequency", params={"from": start.strftime(STAMP), "to": now.strftime(STAMP), "format": "json"})
        resp.raise_for_status()
        try:
            rows = sorted(resp.json()["data"], key=lambda r: r["measurementTime"])
            values = [float(r["frequency"]) for r in rows if r.get("frequency") is not None]
            end = _utc(rows[-1]["measurementTime"]) if rows else now
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format") from None
        return read_frequency(values, end, now, self.params, "GB", FREQ_PAGE, 15)


class UkPowerPrice(Source):
    id = "uk_power_price"
    page = PRICE_PAGE
    title = "GB wholesale power price (Elexon)"
    panel = "grid"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 900
    # The market index price is the half-hourly short-term wholesale price, in pounds per megawatt hour. Only the APX provider
    # carries volume; the N2EX series is empty. active_gbp_per_mwh: the panel turns active at or above this price now; my starting point.
    # max_age_minutes: the newest half hour older than this is a failure.
    default_params = {"active_gbp_per_mwh": 250, "max_age_minutes": 120, "timezone": "Europe/London"}

    async def fetch(self) -> Result:
        now = self.ctx.now()
        try:
            tz = ZoneInfo(str(self.params["timezone"]))
        except Exception:
            raise SourceError("timezone is not a known time zone name") from None
        midnight = datetime.combine(now.astimezone(tz).date(), datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
        resp = await self.ctx.client.get(f"{API}/balancing/pricing/market-index",
                                         params={"from": midnight.strftime(STAMP), "to": now.strftime(STAMP), "format": "json"})
        resp.raise_for_status()
        try:
            rows = sorted(({"start": r["startTime"], "price": round(float(r["price"]), 2)} for r in resp.json()["data"]
                           if r.get("dataProvider") == "APXMIDP" and float(r.get("volume") or 0) > 0), key=lambda r: r["start"])
        except (ValueError, KeyError, TypeError):
            raise SourceError("unexpected response format") from None
        if not rows:
            raise SourceError("no prices returned for today")
        latest = rows[-1]
        age = (now - _utc(latest["start"])).total_seconds() / 60
        if age > int(self.params["max_age_minutes"]):
            raise SourceError(f"latest price is {round(age)} minutes old")
        lo, hi = min(rows, key=lambda r: r["price"]), max(rows, key=lambda r: r["price"])
        today = {"min": lo["price"], "max": hi["price"], "avg": round(sum(r["price"] for r in rows) / len(rows), 2), "cheapest": lo["start"], "dearest": hi["start"]}
        hot = latest["price"] >= float(self.params["active_gbp_per_mwh"])
        return Result(data={"now": latest, "today": today}, source_url=PRICE_PAGE, status="active" if hot else "nominal",
                      summary=f"£{latest['price']:.0f}/MWh now · today so far £{lo['price']:.0f} to £{hi['price']:.0f}")
