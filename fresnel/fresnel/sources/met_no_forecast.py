"""Forecast for the owner's place from MET Norway (api.met.no Locationforecast, no key; works anywhere in the world)."""
from __future__ import annotations

from datetime import datetime

from .base import Result, Source, SourceError

URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
PAGE = "https://www.yr.no/en"


def num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


class MetNoForecast(Source):
    id = "met_no_forecast"
    page = PAGE
    title = "Forecast (MET Norway)"
    panel = "local"
    default_on = False  # a forecast for the owner's place, listed under `sources` where the national service is MET Norway's
    tier = "primary"
    default_interval = 1800
    default_params: dict = {}

    async def fetch(self) -> Result:
        loc = self.ctx.location
        resp = await self.ctx.client.get(URL, params={"lat": f"{loc.public_lat:.2f}", "lon": f"{loc.public_lon:.2f}"})
        resp.raise_for_status()
        try:
            series = resp.json()["properties"]["timeseries"]
            first = series[0]
            parse_time(first["time"])
        except (ValueError, KeyError, TypeError, IndexError):
            raise SourceError("unexpected response format") from None
        now = self.ctx.now()
        rows = []
        for s in series:
            try:
                t = parse_time(s["time"])
                d = s["data"]["instant"]["details"]
            except (KeyError, TypeError, ValueError):
                continue
            rows.append((t, d, s["data"]))
        rows = [r for r in rows if (r[0] - now).total_seconds() > -3600]
        if not rows:
            raise SourceError("the forecast has no future hours")
        t0, d0, full = rows[0]
        if not num(d0.get("air_temperature")):
            raise SourceError("unexpected response format")

        def window(lo: int, hi: int) -> dict | None:
            hrs = [r for r in rows if lo <= (r[0] - t0).total_seconds() / 3600 < hi]
            temps = [r[1]["air_temperature"] for r in hrs if num(r[1].get("air_temperature"))]
            if not temps:
                return None
            winds = [r[1]["wind_speed"] for r in hrs if num(r[1].get("wind_speed"))]
            precip = 0.0
            for r in hrs:  # hourly amounts while the feed gives them; its later steps are six-hourly, so those add by six
                one = ((r[2].get("next_1_hours") or {}).get("details") or {}).get("precipitation_amount")
                six = ((r[2].get("next_6_hours") or {}).get("details") or {}).get("precipitation_amount")
                if num(one):
                    precip += one
                elif num(six) and (r[0] - t0).total_seconds() / 3600 % 6 == 0:
                    precip += six
            return {"min": round(min(temps)), "max": round(max(temps)), "wind_max": round(max(winds)) if winds else None, "precip_mm": round(precip, 1)}

        symbol = ((full.get("next_1_hours") or full.get("next_6_hours") or {}).get("summary") or {}).get("symbol_code")
        data = {"now": {"temp": round(d0["air_temperature"]), "wind": round(d0["wind_speed"]) if num(d0.get("wind_speed")) else None,
                        "wind_dir": round(d0["wind_from_direction"]) if num(d0.get("wind_from_direction")) else None,
                        "symbol": str(symbol).split("_")[0] if symbol else None, "time": t0.isoformat()},
                "next_24h": window(0, 24), "following_24h": window(24, 48)}
        n = data["now"]
        summary = f"{n['temp']}°C" + (f", wind {n['wind']} m/s" if n["wind"] is not None else "")
        if data["next_24h"]:
            summary += f"; next 24 h {data['next_24h']['min']} to {data['next_24h']['max']}°C"
        return Result(data=data, summary=summary, status="nominal", source_url=PAGE)
