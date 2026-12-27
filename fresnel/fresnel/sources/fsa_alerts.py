"""Food Standards Agency food alerts and recalls (data.food.gov.uk, no key, Open Government Licence)."""
from __future__ import annotations

from datetime import timedelta

from .base import Result, Source

URL = "https://data.food.gov.uk/food-alerts/id"
PAGE = "https://www.food.gov.uk/news-alerts/search/alerts"
KINDS = {"AA": "Allergy alert", "PRIN": "Product recall", "FAFA": "Food alert for action"}


class FsaAlerts(Source):
    id = "fsa_alerts"
    page = PAGE
    title = "Food alerts (Food Standards Agency)"
    panel = "recalls"
    default_on = False  # Great Britain only: list it under `sources` to turn it on
    tier = "primary"
    default_interval = 1800
    # active_kinds: alert types that turn the panel active, for active_days after they are issued or updated. FAFA is the agency's "for action" alert; allergy alerts and recalls are routine.
    default_params = {"window_days": 14, "active_days": 3, "active_kinds": ["FAFA"], "max_items": 15}

    async def fetch(self) -> Result:
        resp = await self.ctx.client.get(URL, params={"_sort": "-modified", "_limit": 50})
        resp.raise_for_status()
        rows = resp.json()["items"]
        start = (self.ctx.now() - timedelta(days=int(self.params["window_days"]))).strftime("%Y-%m-%d")
        active_kinds = {str(k).upper() for k in self.params["active_kinds"]}
        active_start = (self.ctx.now() - timedelta(days=int(self.params["active_days"]))).strftime("%Y-%m-%d")
        alerts = []
        for r in rows:
            modified = str(r.get("modified") or "")
            if modified[:10] < start:
                continue
            kinds = [str(t).rsplit("/", 1)[-1].upper() for t in r.get("type") or []]
            kind = next((k for k in kinds if k in KINDS), "ALERT")
            alerts.append({"kind": kind, "kind_label": KINDS.get(kind, kind or "Alert"), "title": r.get("shortTitle") or r.get("title"),
                           "date": modified[:10], "url": r.get("alertURL") or PAGE})
        summary = f"{len(alerts)} in the last {self.params['window_days']} days" if alerts else "No alerts in the last %s days" % self.params["window_days"]
        return Result(data={"alerts": alerts[: int(self.params["max_items"])], "total": len(alerts)}, summary=summary,
                      status="active" if any(a["kind"] in active_kinds and a["date"] >= active_start for a in alerts) else "nominal", source_url=PAGE)
